"""Post-generation validation for LLM-produced test cases."""
from __future__ import annotations

import json
import re
from typing import Any

from backend.executor.fixtures import PLACEHOLDER_RE
from backend.schemas.test_case import TestCase

_ORDER_PATH_RE = re.compile(r"^/api/orders/(\{\{[a-z0-9_]+:[a-z0-9_]+\}\}|\d+)(/cancel)?$")


def _operation_allowed(method: str, path: str) -> bool:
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


def validate_cases(
    raw_cases: list[TestCase],
    allowed_placeholders: set[str],
    knowledge_keys: set[str] | None = None,
    requirement_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (valid case dicts, rejected entries with reasons)."""
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_keys: dict[str, int] = {}

    for case in raw_cases:
        reasons: list[str] = []
        method = case.request.method
        path = case.request.path
        if not _operation_allowed(method, path):
            reasons.append(f"interface not allowed: {method} {path}")

        dumped = case.model_dump(by_alias=True)
        serialized = json.dumps(dumped, ensure_ascii=False)
        unknown = sorted({m.group(1) for m in PLACEHOLDER_RE.finditer(serialized) if m.group(1) not in allowed_placeholders})
        if unknown:
            reasons.append("unknown placeholders: " + ", ".join(unknown))

        for assertion in dumped["expected"].get("json_assertions", []):
            if not str(assertion.get("path", "")).startswith("$"):
                reasons.append(f"invalid assertion path: {assertion.get('path')!r}")

        if reasons:
            rejected.append({"case_key": case.case_key, "title": case.title, "reasons": reasons})
            continue

        if knowledge_keys is not None:
            dumped["knowledge_refs"] = [ref for ref in dumped.get("knowledge_refs", []) if ref in knowledge_keys]
        if requirement_ids and dumped.get("requirement_ids"):
            kept = [rid for rid in dumped["requirement_ids"] if rid in requirement_ids]
            dumped["requirement_ids"] = kept

        base_key = (dumped.get("case_key") or "").strip() or f"TC-{len(seen_keys) + 1:03d}"
        seen_keys[base_key] = seen_keys.get(base_key, 0) + 1
        if seen_keys[base_key] > 1:
            base_key = f"{base_key}-{seen_keys[base_key]}"
        dumped["case_key"] = base_key
        valid.append(dumped)

    return valid, rejected