"""Deterministic normalisation, validation and semantic deduplication for LLM test cases.

This module is intentionally pure Python (no LLM calls).  It runs after the Test
Design Agent and before Human Review / Executor, and it never silently rewrites a
wrong expected status code to make a failing target look healthy.
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from backend.schemas.test_case import TestCase

_ANY_PLACEHOLDER_RE = re.compile(r"\{\{([^{}]+)\}\}")
_TEMPLATE_PARAM_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_ERROR_CODE_TOKEN_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
_LOGIN_PATHS = {"/api/login", "/base/login"}
_ORDER_PATH_RE = re.compile(r"^/api/orders/(\{\{[a-z0-9_]+:[a-z0-9_]+\}\}|\d+)(/cancel)?$")


# --------------------------------------------------------------------------- helpers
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


def _default_mock_contracts() -> list[dict[str, Any]]:
    from backend.executor.api_catalog import API_OPERATIONS

    return copy.deepcopy(API_OPERATIONS)


def _template_params(path: str) -> list[str]:
    return _TEMPLATE_PARAM_RE.findall(path or "")


def _match_template(template: str, path: str) -> tuple[bool, dict[str, str]]:
    """Match a path against a catalog template; return captured path params."""
    template = str(template or "")
    path = str(path or "")
    if template == path:
        return True, {}
    if "{" not in template:
        return False, {}
    parts = re.split(r"(\{[A-Za-z_][A-Za-z0-9_]*\})", template)
    regex = "^"
    names: list[str] = []
    for part in parts:
        if part.startswith("{") and part.endswith("}") and len(part) > 2:
            names.append(part[1:-1])
            regex += r"([^/]+)"
        else:
            regex += re.escape(part)
    regex += "$"
    matched = re.match(regex, path)
    if not matched:
        return False, {}
    return True, {name: value for name, value in zip(names, matched.groups())}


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


def _normalize_headers(case: dict[str, Any], auth_header: str, allowed_placeholders: set[str] | None = None) -> list[str]:
    """Align header names/schemes to the target contract."""
    actions: list[str] = []
    request = case.get("request") or {}
    headers = request.get("headers") or {}
    if not isinstance(headers, dict):
        request["headers"] = {}
        headers = {}
    auth_lower = (auth_header or "").lower()
    # Mock Shop keeps raw token values in fixtures, so a bare {{token:alice}} needs the Bearer scheme.
    # Configured targets keep "Bearer xxx" inside the fixture value and must not be prefixed twice.
    needs_bearer_prefix = {"token:alice", "token:bob"} <= set(allowed_placeholders or set())
    if auth_lower == "authorization" and needs_bearer_prefix:
        for key in list(headers):
            if key.lower() == "authorization":
                value = str(headers[key]).strip()
                if value.startswith("{{token:") and value.endswith("}}") and not value.lower().startswith("bearer "):
                    headers[key] = f"Bearer {value}"
                    actions.append("added Bearer scheme to Authorization placeholder")
        request["headers"] = headers
        return actions
    token_value = None
    for key in list(headers):
        if key.lower() == "authorization":
            value = str(headers.pop(key))
            found = re.search(r"\{\{token:[a-z0-9_]+\}\}", value)
            token_value = found.group(0) if found else value.replace("Bearer ", "").strip()
    if token_value and not any(k.lower() == auth_lower for k in headers):
        headers[auth_header] = token_value
        actions.append(f"mapped Authorization header to {auth_header}")
    request["headers"] = headers
    return actions


def _endpoint_contracts(
    endpoints: list[dict[str, Any]] | None,
    allowed_operations: set[tuple[str, str]] | None,
) -> list[dict[str, Any]]:
    if endpoints:
        return [dict(item) for item in endpoints]
    if allowed_operations is None:
        return _default_mock_contracts()
    return [{"method": m, "path": p} for m, p in sorted(allowed_operations)]


def _contract_error_field(contract: dict[str, Any]) -> str | None:
    errors = [e for e in (contract.get("errors") or []) if isinstance(e, dict)]
    if any("code" in e and e.get("code") is not None for e in errors):
        return "code"
    if any("error_code" in e and e.get("error_code") is not None for e in errors):
        return "error_code"
    return None


def _endpoint_error_codes(contract: dict[str, Any], field: str | None) -> set[str]:
    if not field:
        return set()
    values: set[str] = set()
    for error in contract.get("errors") or []:
        if not isinstance(error, dict):
            continue
        value = error.get(field)
        if value is not None and not isinstance(value, (dict, list)):
            values.add(str(value))
    return values


def _allowed_statuses(contract: dict[str, Any]) -> set[int]:
    statuses: set[int] = set()
    success = str(contract.get("success") or "")
    if "2xx" in success.lower():
        statuses.update(range(200, 300))
    for match in re.findall(r"\b([1-5]\d\d)\b", success):
        statuses.add(int(match))
    for error in contract.get("errors") or []:
        if not isinstance(error, dict):
            continue
        raw = error.get("http_status", error.get("status"))
        if raw is not None and str(raw).isdigit():
            statuses.add(int(raw))
    return statuses


def _auth_required(contract: dict[str, Any], auth_header: str) -> bool:
    auth = str(contract.get("auth") or "").lower().strip()
    if auth:
        return auth not in {"none", "public", "false", "0"}
    description = f"{contract.get('description', '')} {contract.get('success', '')}".lower()
    if auth_header and auth_header.lower() in description:
        return True
    return False


def _is_placeholder(value: Any) -> bool:
    return isinstance(value, str) and "{{" in value and "}}" in value


def _has_any_prefix(allowed_placeholders: set[str], prefix: str) -> bool:
    return any(key.startswith(prefix) for key in allowed_placeholders)


def _normalize_path(dumped: dict[str, Any], contracts: list[dict[str, Any]], actions: list[str]) -> tuple[dict[str, Any] | None, str | None]:
    """Return (matched_contract, note) and mutate the request path/path_params."""
    request = dumped["request"]
    method = str(request.get("method") or "GET").upper()
    path = str(request.get("path") or "")
    path_params = dict(request.get("path_params") or {})
    params = request.get("params")
    body = request.get("json")
    matched_contract: dict[str, Any] | None = None
    matched_caps: dict[str, str] = {}

    def find(m: str) -> tuple[dict[str, Any] | None, dict[str, str]]:
        for contract in contracts:
            if str(contract.get("method") or "").upper() != m:
                continue
            ok, caps = _match_template(str(contract.get("path") or ""), path)
            if ok:
                return contract, caps
        return None, {}

    matched_contract, matched_caps = find(method)
    if matched_contract is None:
        # Deterministic method correction only when the same concrete path exists for exactly one method.
        candidates: list[tuple[dict[str, Any], dict[str, str]]] = []
        for contract in contracts:
            ok, caps = _match_template(str(contract.get("path") or ""), path)
            if ok:
                candidates.append((contract, caps))
        methods = {str(c.get("method") or "").upper() for c, _ in candidates}
        if len(methods) == 1 and "{" not in path:
            matched_contract, matched_caps = candidates[0]
            method = str(matched_contract.get("method") or method).upper()
            request["method"] = method
            actions.append(f"normalized method to {method} for {path}")

    if matched_contract is None:
        # Common small-model omission: /api/orders with order_id left in params/json.
        for contract in contracts:
            if str(contract.get("method") or "").upper() != method:
                continue
            template = str(contract.get("path") or "")
            names = _template_params(template)
            if len(names) != 1:
                continue
            prefix = template.split("{", 1)[0].rstrip("/")
            if path.rstrip("/") != prefix:
                continue
            pname = names[0]
            value = None
            if isinstance(params, dict) and pname in params:
                value = params.pop(pname)
                actions.append(f"moved query param {pname} into path_params")
            elif isinstance(body, dict) and pname in body:
                value = body.pop(pname)
                actions.append(f"moved body field {pname} into path_params")
            if value is not None:
                path_params[pname] = value
                path = template
                matched_contract = contract
                matched_caps = {}
                break

    if matched_contract is not None:
        template = str(matched_contract.get("path") or path)
        for key, value in matched_caps.items():
            if key not in path_params or path_params.get(key) in (None, ""):
                path_params[key] = value
                actions.append(f"moved inline path value into path_params[{key}]")
        for pname in _template_params(template):
            if pname in path_params and path_params.get(pname) not in (None, ""):
                continue
            for container_name in ("params", "json"):
                container = request.get(container_name)
                if isinstance(container, dict) and pname in container:
                    path_params[pname] = container.pop(pname)
                    actions.append(f"moved {container_name}.{pname} into path_params")
                    break
        request["path"] = template
        path = template
        if path_params:
            request["path_params"] = path_params
        actions.append(f"normalized path to template {template}")
        return matched_contract, "path normalized"

    # Not matched: give a targeted hint when it looks like a template prefix.
    note = None
    for contract in contracts:
        if str(contract.get("method") or "").upper() != method:
            continue
        template = str(contract.get("path") or "")
        names = _template_params(template)
        if names:
            prefix = template.split("{", 1)[0].rstrip("/")
            if path.rstrip("/") == prefix:
                note = f"path {path} is missing path parameter {{{names[0]}}}; use template {template} with path_params"
                break
    request["path"] = path
    if path_params:
        request["path_params"] = path_params
    return None, note


def _scenario_key(case: dict[str, Any]) -> str:
    """Semantic identity of a test scenario; distinct users/states/expectations stay distinct."""
    request = case.get("request") or {}
    expected = case.get("expected") or {}
    path_params = {str(k): str(v) for k, v in (request.get("path_params") or {}).items()}
    headers = {str(k).lower(): str(v) for k, v in (request.get("headers") or {}).items()}
    body = request.get("json")
    payload = {
        "method": str(request.get("method") or "").upper(),
        "path": str(request.get("path") or ""),
        "path_params": path_params,
        "params": request.get("params") or {},
        "headers": headers,
        "json": body,
        "category": case.get("category") or "",
        "requirement_ids": sorted(str(x) for x in (case.get("requirement_ids") or [])),
        "status_code": expected.get("status_code"),
        "json_assertions": expected.get("json_assertions") or [],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _is_valid_json_path(path: str) -> bool:
    if not isinstance(path, str) or not path.startswith("$"):
        return False
    if path == "$":
        return True
    if not path.startswith("$."):
        return False
    body = path[2:]
    if not body:
        return False
    for segment in body.split("."):
        if not segment:
            return False
        if not re.match(r"^[A-Za-z0-9_-]+(\[(\d*)\])?$", segment):
            return False
    return True


def _validate_error_assertions(
    dumped: dict[str, Any],
    contract: dict[str, Any],
    allowed_placeholders: set[str],
    error_codes: list[str] | None,
    reasons: list[str],
    actions: list[str],
) -> None:
    expected = dumped["expected"]
    assertions = expected.get("json_assertions") or []
    preferred = _contract_error_field(contract)
    endpoint_codes = _endpoint_error_codes(contract, preferred)
    allowed_codes = set(endpoint_codes) | {str(c) for c in (error_codes or [])}
    status = int(expected.get("status_code") or 0)

    for assertion in assertions:
        path = str(assertion.get("path") or "")
        value = assertion.get("value")
        # Deterministically normalise error field aliases using the endpoint contract.
        if preferred == "error_code":
            if path == "$.code":
                assertion["path"] = "$.error_code"
                path = "$.error_code"
                actions.append("normalized assertion $.code -> $.error_code")
            elif path == "$.msg":
                assertion["path"] = "$.message"
                path = "$.message"
                actions.append("normalized assertion $.msg -> $.message")
            if path == "$.message" and isinstance(value, str) and _ERROR_CODE_TOKEN_RE.match(value):
                if not allowed_codes or value in allowed_codes:
                    assertion["path"] = "$.error_code"
                    actions.append("moved error_code token assertion from message to $.error_code")
                    path = "$.error_code"
            if path == "$.error_code" and value is not None and not _is_placeholder(value):
                if isinstance(value, (int, float, bool)):
                    reasons.append(f"assertion $.error_code expects non-string value {value!r}; use a documented error_code")
                elif allowed_codes and isinstance(value, str) and value not in allowed_codes:
                    reasons.append(f"unknown error_code {value!r}; allowed: {sorted(allowed_codes)}")
        elif preferred == "code":
            if path == "$.error_code":
                assertion["path"] = "$.code"
                path = "$.code"
                actions.append("normalized assertion $.error_code -> $.code")
            elif path == "$.message":
                assertion["path"] = "$.msg"
                path = "$.msg"
                actions.append("normalized assertion $.message -> $.msg")
            if path == "$.code" and value is not None and not _is_placeholder(value):
                allowed_code_values = {0} | {int(c) for c in endpoint_codes if str(c).isdigit()}
                try:
                    numeric = int(value)
                except (TypeError, ValueError):
                    reasons.append(f"assertion $.code expects invalid value {value!r}; allowed: {sorted(allowed_code_values)}")
                else:
                    if numeric not in allowed_code_values:
                        reasons.append(f"assertion $.code expects {numeric}, allowed: {sorted(allowed_code_values)}")

    if preferred and status >= 400:
        field_name = preferred
        has_error_assertion = any(
            str(a.get("path") or "") == f"$.{field_name}" and a.get("op") in {"eq", "in", "contains"} and a.get("value") not in (None, "")
            for a in assertions
        )
        if not has_error_assertion:
            reasons.append(f"4xx response requires an assertion on $.{field_name} (use the documented error code)")


def _validate_contract_semantics(
    dumped: dict[str, Any],
    contract: dict[str, Any],
    allowed_placeholders: set[str],
    auth_header: str,
    reasons: list[str],
) -> None:
    request = dumped["request"]
    method = str(request.get("method") or "").upper()
    path = str(request.get("path") or "")
    expected_status = int(dumped["expected"].get("status_code") or 0)
    body = request.get("json")
    headers = request.get("headers") or {}
    path_params = request.get("path_params") or {}

    # Request body schema against catalog example/required fields.
    contract_body = contract.get("request_body")
    if method in {"POST", "PUT", "PATCH"} and isinstance(contract_body, dict) and contract_body:
        if not isinstance(body, dict):
            reasons.append(f"request body must be a JSON object with fields: {sorted(contract_body)}")
        else:
            missing = [key for key in contract_body if key not in body]
            if missing:
                reasons.append(f"request body missing fields: {', '.join(missing)}")

    # Fixture discipline: tokens/order ids/credentials must come from fixture placeholders.
    has_token_fixtures = _has_any_prefix(allowed_placeholders, "token:")
    has_order_fixtures = _has_any_prefix(allowed_placeholders, "order:")
    has_user_fixtures = _has_any_prefix(allowed_placeholders, "username:") or _has_any_prefix(allowed_placeholders, "gva:")
    headers_any = {str(k).lower(): str(v) for k, v in headers.items()}
    auth_value = headers_any.get((auth_header or "").lower(), "")
    if has_order_fixtures:
        for key, value in (path_params or {}).items():
            if not _is_placeholder(value):
                reasons.append(f"path parameter {key} must use a fixture placeholder such as {{{{order:alice_paid}}}} (got {value!r})")
    if has_token_fixtures and auth_value and not _is_placeholder(auth_value):
        reasons.append(f"auth header {auth_header} must use a fixture token placeholder such as {{{{token:alice}}}}")
    if has_user_fixtures and path in _LOGIN_PATHS and isinstance(body, dict):
        for field in ("username", "password", "captcha", "captchaId", "captcha_id"):
            if field in body and isinstance(body[field], str) and body[field].strip() and not _is_placeholder(body[field]):
                reasons.append(f"login field {field} must use a fixture placeholder (got {body[field]!r})")

    # Login credential semantics: never accept valid credentials paired with an error expectation.
    if isinstance(body, dict) and body.get("username") and body.get("password"):
        username = str(body.get("username") or "")
        password = str(body.get("password") or "")
        pwd_lower = password.lower()
        invalid_password = "wrong" in pwd_lower or "invalid" in pwd_lower
        valid_looking = _is_placeholder(username) and _is_placeholder(password) and not invalid_password
        if valid_looking and expected_status >= 400:
            reasons.append(
                "valid credentials paired with an error expectation (e.g. 401); use {{password:wrong}} for a negative login case or expect 200"
            )
        elif invalid_password and _is_placeholder(password) and expected_status < 400:
            reasons.append("invalid/wrong password paired with a success expectation; negative login must expect 401")

    # Auth requirement vs expected success.
    requires_auth = _auth_required(contract, auth_header)
    if requires_auth and auth_header:
        if expected_status < 400:
            if not auth_value.strip():
                reasons.append(f"endpoint requires auth header {auth_header} but the case expects success {expected_status}")
            elif "{{token:invalid}}" in auth_value:
                reasons.append("invalid token placeholder paired with a success expectation")
        elif expected_status in {401, 403} and auth_value and "{{token:invalid}}" not in auth_value and not _is_placeholder(auth_value):
            reasons.append("negative auth case should omit the token or use {{token:invalid}}")

    # Status code must be documented by the endpoint contract (when statuses are known).
    allowed_statuses = _allowed_statuses(contract)
    if allowed_statuses and expected_status not in allowed_statuses:
        reasons.append(f"expected status {expected_status} is not documented for {method} {path}; allowed: {sorted(allowed_statuses)}")


# --------------------------------------------------------------------------- entrypoint
def validate_cases(
    raw_cases: list[TestCase],
    allowed_placeholders: set[str],
    knowledge_keys: set[str] | None = None,
    requirement_ids: set[str] | None = None,
    allowed_operations: set[tuple[str, str]] | None = None,
    auth_header: str = "Authorization",
    text_operations: set[tuple[str, str]] | None = None,
    placeholder_aliases: dict[str, str] | None = None,
    endpoints: list[dict[str, Any]] | None = None,
    error_codes: list[str] | None = None,
    audit: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (valid case dicts, rejected entries with reasons).

    If ``audit`` is provided it is filled with counts, rejected entries,
    deduplicated entries and per-case normalisation actions.
    """
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    normalizations: list[dict[str, Any]] = []
    audit_items: list[dict[str, Any]] = []
    seen_keys: dict[str, int] = {}
    seen_scenarios: dict[str, str] = {}

    contracts = _endpoint_contracts(endpoints, allowed_operations)
    if allowed_operations is not None:
        allowed_pairs = {(m.upper(), p) for m, p in allowed_operations}
    else:
        allowed_pairs = None

    for index, case in enumerate(raw_cases):
        reasons: list[str] = []
        actions: list[str] = []
        dumped = copy.deepcopy(case.model_dump(by_alias=True))
        raw_item = copy.deepcopy(dumped)
        raw_key = str(raw_item.get("case_key") or "")
        dumped = _apply_placeholder_aliases(dumped, placeholder_aliases or {})
        actions.extend(_normalize_headers(dumped, auth_header, allowed_placeholders))

        req = dumped.setdefault("request", {})
        req["method"] = str(req.get("method") or "GET").upper()
        contract, path_note = _normalize_path(dumped, contracts, actions)
        method = str(req.get("method") or "").upper()
        path = str(req.get("path") or "")

        # Verify the (normalised) path template and method are allowed by the target.
        if contract is None or (allowed_pairs is not None and (method, path) not in allowed_pairs):
            if path_note:
                reasons.append(path_note)
            if not any("interface not allowed" in r for r in reasons):
                reasons.append(f"interface not allowed: {method} {path}")
        if contract is not None and path_note and "missing path parameter" in path_note:
            reasons.append(path_note)

        # Path parameter completeness (catches unresolved {order_id} before execution).
        if contract is not None:
            for pname in _template_params(str(contract.get("path") or "")):
                value = (req.get("path_params") or {}).get(pname)
                if value is None or str(value).strip() == "":
                    reasons.append(f"unresolved path parameter: {pname} (provide request.path_params.{pname})")
                elif "{{" in str(value):
                    unknown_value = {m.group(1) for m in _ANY_PLACEHOLDER_RE.finditer(str(value)) if m.group(1) not in allowed_placeholders}
                    if unknown_value:
                        reasons.append("unknown placeholders: " + ", ".join(sorted(unknown_value)))

        serialized = json.dumps(dumped, ensure_ascii=False)
        unknown = sorted({m.group(1) for m in _ANY_PLACEHOLDER_RE.finditer(serialized) if m.group(1) not in allowed_placeholders})
        if unknown and not any("unknown placeholders" in r for r in reasons):
            reasons.append("unknown placeholders: " + ", ".join(unknown))

        if text_operations and (method, path) in text_operations:
            dumped["expected"]["json_assertions"] = []

        if contract is not None:
            req_body = contract.get("request_body")
            if req_body is None and method in {"POST", "PUT", "PATCH"} and req.get("json") is not None:
                # Endpoints explicitly documented as bodyless (e.g. order cancel) must not send stray JSON.
                if path.endswith("/cancel"):
                    reasons.append("endpoint expects no request body; remove request.json")
            _validate_error_assertions(dumped, contract, allowed_placeholders, error_codes, reasons, actions)
            _validate_contract_semantics(dumped, contract, allowed_placeholders, auth_header, reasons)

        if not str(dumped.get("title", "")).strip():
            reasons.append("empty title")

        for assertion in dumped["expected"].get("json_assertions", []) or []:
            if not _is_valid_json_path(str(assertion.get("path", ""))):
                reasons.append(f"invalid assertion path: {assertion.get('path')!r}")

        if requirement_ids is not None:
            raw_ids = [str(rid) for rid in (dumped.get("requirement_ids") or [])]
            filtered = [rid for rid in raw_ids if rid in requirement_ids]
            if not filtered:
                reasons.append(f"orphan case: requirement_ids {raw_ids or '[]'} do not reference a known requirement")
            dumped["requirement_ids"] = filtered

        if knowledge_keys is not None:
            dumped["knowledge_refs"] = [ref for ref in dumped.get("knowledge_refs", []) if ref in knowledge_keys]

        if reasons:
            entry = {"case_key": dumped.get("case_key") or raw_key or f"TC-{index + 1:03d}", "title": dumped.get("title", ""), "reasons": reasons}
            rejected.append(entry)
            audit_items.append({"index": index, "raw_case_key": raw_key, "raw": raw_item, "normalized": dumped, "status": "rejected", "reasons": reasons, "actions": actions})
            continue

        scenario_key = _scenario_key(dumped)
        if scenario_key in seen_scenarios:
            duplicate_of = seen_scenarios[scenario_key]
            entry = {
                "case_key": dumped.get("case_key") or raw_key or f"TC-{index + 1:03d}",
                "title": dumped.get("title", ""),
                "duplicate_of": duplicate_of,
                "reason": "same method/path/params/auth/expected scenario",
            }
            duplicates.append(entry)
            audit_items.append({"index": index, "raw_case_key": raw_key, "raw": raw_item, "normalized": dumped, "status": "deduplicated", "duplicate_of": duplicate_of, "actions": actions})
            continue
        seen_scenarios[scenario_key] = str(dumped.get("case_key") or raw_key or f"TC-{len(seen_scenarios) + 1:03d}")

        base_key = (dumped.get("case_key") or "").strip() or f"TC-{len(seen_keys) + 1:03d}"
        seen_keys[base_key] = seen_keys.get(base_key, 0) + 1
        if seen_keys[base_key] > 1:
            base_key = f"{base_key}-{seen_keys[base_key]}"
        dumped["case_key"] = base_key
        valid.append(dumped)
        if actions:
            normalizations.append({"case_key": base_key, "actions": actions})
        audit_items.append({"index": index, "raw_case_key": raw_key, "raw": raw_item, "normalized": dumped, "status": "valid", "actions": actions})

    if audit is not None:
        audit.update(
            {
                "raw_count": len(raw_cases),
                "valid_count": len(valid),
                "rejected_count": len(rejected),
                "deduplicated_count": len(duplicates),
                "rejected": rejected,
                "duplicates": duplicates,
                "normalizations": normalizations,
                "items": audit_items,
            }
        )
    return valid, rejected