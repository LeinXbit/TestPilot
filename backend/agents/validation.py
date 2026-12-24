"""Post-generation validation and deterministic normalisation for LLM-produced test cases."""
from __future__ import annotations

import json
import re
from typing import Any

from backend.executor.fixtures import PLACEHOLDER_RE
from backend.schemas.test_case import TestCase

_ORDER_PATH_RE = re.compile(r"^/api/orders/(\{\{[a-z0-9_]+:[a-z0-9_]+\}\}|\d+)(/cancel)?$")
_ANY_PLACEHOLDER_RE = re.compile(r"\{\{([^{}]+)\}\}")


def _mock_shop_operation_allowed(method: str, path: str) -> bool:
    if method == "POST" and path == "/api/login":
        return True
    match = _ORDER_PATH_RE.match(path)
    if not match:
        return False
    has_cancel = bool(match.group(2))
    if method == "GET":
        return not has_cancel
    if method == "POST":
        return has_cancel
    return False


def _match_template_path(template: str, path: str) -> bool:
    if template == path:
        return True
    if "{" not in template:
        return False
    parts = re.split(r"(\{[^/{}]+\})", template)
    regex = "^" + "".join(
        r"(?:\{\{[a-z0-9_]+:[a-z0-9_]+\}\}|[0-9A-Za-z_-]+)" if part.startswith("{") and part.endswith("}") else re.escape(part)
        for part in parts
    ) + "$"
    return bool(re.match(regex, path))


def _apply_placeholder_aliases(value: Any, aliases: dict[str, str]) -> Any:
    if not aliases:
        return value
    if isinstance(value, str):
        def repl(match: re.Match[str]) -> str:
            key = match.group(1).strip()
            return "{{" + aliases.get(key, key) + "}}"
        return _ANY_PLACEHOLDER_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _apply_placeholder_aliases(v, aliases) for k, v in value.items()}
    if isinstance(value, list):
        return [_apply_placeholder_aliases(v, aliases) for v in value]
    return value


def _normalize_headers(case: dict[str, Any], auth_header: str) -> None:
    """Small models often default to Authorization; align to target auth header."""
    if auth_header.lower() == "authorization":
        return
    headers = case.get("request", {}).get("headers") or {}
    if not isinstance(headers, dict):
        case["request"]["headers"] = {}
        return
    token_value = None
    for key in list(headers):
        if key.lower() == "authorization":
            value = str(headers.pop(key))
            if "{{token:" in value:
                token_value = re.search(r"\{\{token:[a-z0-9_]+\}\}", value)
                token_value = token_value.group(0) if token_value else value.replace("Bearer ", "").strip()
    if token_value and not any(k.lower() == auth_header.lower() for k in headers):
        headers[auth_header] = token_value
    case["request"]["headers"] = headers


def validate_cases(
    raw_cases: list[TestCase],
    allowed_placeholders: set[str],
    knowledge_keys: set[str] | None = None,
    requirement_ids: set[str] | None = None,
    allowed_operations: set[tuple[str, str]] | None = None,
    auth_header: str = "Authorization",
    text_operations: set[tuple[str, str]] | None = None,
    placeholder_aliases: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (valid case dicts, rejected entries with reasons)."""
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_keys: dict[str, int] = {}

    for case in raw_cases:
        reasons: list[str] = []
        dumped = _apply_placeholder_aliases(case.model_dump(by_alias=True), placeholder_aliases or {})
        _normalize_headers(dumped, auth_header)
        method = str(dumped["request"].get("method", "")).upper()
        path = str(dumped["request"].get("path", ""))
        if allowed_operations is not None:
            allowed = any(m == method and _match_template_path(p, path) for m, p in allowed_operations)
            if not allowed:
                # Small-model guardrail: when a path has exactly one allowed method (e.g. gin
                # whitelist), deterministically correct GET/POST confusion instead of dropping.
                exact = [(m, p) for m, p in allowed_operations if _match_template_path(p, path)]
                methods = {m for m, p in exact}
                if len(methods) == 1 and "{" not in exact[0][1]:
                    method = exact[0][0]
                    dumped.setdefault("request", {})["method"] = method
                    allowed = True
        else:
            allowed = _mock_shop_operation_allowed(method, path)
        if not allowed:
            reasons.append(f"interface not allowed: {method} {path}")
        if text_operations and (method, path) in text_operations:
            # Contract is plain text (not JSON); JSON assertions cannot apply.
            dumped["expected"]["json_assertions"] = []

        serialized = json.dumps(dumped, ensure_ascii=False)
        unknown = sorted({m.group(1) for m in _ANY_PLACEHOLDER_RE.finditer(serialized) if m.group(1) not in allowed_placeholders})
        if unknown:
            reasons.append("unknown placeholders: " + ", ".join(unknown))

        if not str(dumped.get("title", "")).strip():
            reasons.append("empty title")
        assertions = dumped["expected"].get("json_assertions", [])
        for assertion in assertions:
            if not str(assertion.get("path", "")).startswith("$"):
                reasons.append(f"invalid assertion path: {assertion.get('path')!r}")

        if reasons:
            rejected.append({"case_key": dumped.get("case_key") or "TC-?", "title": dumped.get("title", ""), "reasons": reasons})
            continue

        if knowledge_keys is not None:
            dumped["knowledge_refs"] = [ref for ref in dumped.get("knowledge_refs", []) if ref in knowledge_keys]
        if requirement_ids and dumped.get("requirement_ids"):
            dumped["requirement_ids"] = [rid for rid in dumped["requirement_ids"] if rid in requirement_ids]

        base_key = (dumped.get("case_key") or "").strip() or f"TC-{len(seen_keys) + 1:03d}"
        seen_keys[base_key] = seen_keys.get(base_key, 0) + 1
        if seen_keys[base_key] > 1:
            base_key = f"{base_key}-{seen_keys[base_key]}"
        dumped["case_key"] = base_key
        valid.append(dumped)

    return valid, rejected