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

from backend.executor.assertions import is_valid_json_path
from backend.schemas.test_case import TestCase

_ANY_PLACEHOLDER_RE = re.compile(r"\{\{([^{}]+)\}\}")
_TEMPLATE_PARAM_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_ERROR_CODE_TOKEN_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_LOGIN_PATHS = {"/api/login", "/base/login"}
_ORDER_PATH_RE = re.compile(r"^/api/orders/(\{\{[a-z0-9_]+:[a-z0-9_]+\}\}|\d+)(/cancel)?$")
_ORDER_PLACEHOLDER_RE = re.compile(r"\{\{order:([a-z0-9_]+)\}\}")
_TOKEN_PLACEHOLDER_RE = re.compile(r"\{\{token:([a-z0-9_]+)\}\}")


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
    if not auth_lower:
        # Query/Cookie API key targets declare their credential location through fixtures;
        # requests carry the placeholder in params/cookies rather than a header.
        request["headers"] = headers
        return actions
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
    if auth_lower == "authorization":
        # Configured/OpenAPI targets document the exact Authorization scheme (fixtures already
        # include it, or step-scoped placeholders build it at runtime); preserve it verbatim.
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


def _documented_success_fields(contract: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Return (object root fields, array item fields) documented by the endpoint contract."""
    schema = contract.get("response_schema") if isinstance(contract.get("response_schema"), dict) else {}
    object_fields = {str(name) for name in (schema.get("fields") or []) if isinstance(name, str) and name}
    item_fields = {str(name) for name in (schema.get("item_fields") or []) if isinstance(name, str) and name}
    # Preset adapters often document success responses as ``200 {order_id, status: PAID}``.
    success = str(contract.get("success") or "")
    for group in re.findall(r"\{([^{}]*)\}", success):
        for segment in group.split(","):
            match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_-]*)", segment)
            if not match:
                continue
            name = match.group(1)
            if schema.get("type") == "array":
                item_fields.add(name)
            else:
                object_fields.add(name)
    return object_fields, item_fields


def _schema_for_assertion_path(schema: dict[str, Any], assertion_path: str) -> dict[str, Any] | None:
    """Resolve a simple JSONPath against the endpoint's compact response schema."""
    if not isinstance(schema, dict):
        return None
    path = str(assertion_path or "").strip()
    if path in {"$", "$."}:
        return schema
    if not path.startswith("$"):
        return None
    tokens = re.findall(r"\.([A-Za-z_][A-Za-z0-9_-]*)|\[([^\]]*)\]", path[1:])
    if not tokens:
        return None
    cur: dict[str, Any] | None = schema
    for field_name, bracket in tokens:
        if cur is None:
            return None
        if bracket:
            if cur.get("type") != "array":
                return None
            cur = cur.get("items") if isinstance(cur.get("items"), dict) else None
            continue
        if cur.get("type") == "array":
            cur = cur.get("items") if isinstance(cur.get("items"), dict) else None
            if cur is None:
                return None
        props = cur.get("properties") if isinstance(cur.get("properties"), dict) else None
        if props is not None:
            child = props.get(field_name)
            if not isinstance(child, dict):
                return None
            cur = child
            continue
        # Compact preset schemas always carry properties for objects; unscoped paths stop here.
        return None
    return cur


def _value_matches_schema_type(value: Any, schema_type: str) -> bool:
    if schema_type in {"unknown", ""}:
        return True
    if "+" in schema_type:
        return any(_value_matches_schema_type(value, part) for part in schema_type.split("+"))
    if schema_type == "string":
        return isinstance(value, str)
    if schema_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if schema_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if schema_type == "boolean":
        return isinstance(value, bool)
    if schema_type == "array":
        return isinstance(value, list)
    if schema_type == "object":
        return isinstance(value, dict)
    if schema_type == "null":
        return value is None
    return True


def _validate_assertion_types(
    dumped: dict[str, Any],
    contract: dict[str, Any],
    reasons: list[str],
) -> None:
    expected = dumped["expected"]
    status = int(expected.get("status_code") or 0)
    if not (200 <= status < 300):
        return
    schema = contract.get("response_schema")
    if not isinstance(schema, dict):
        return
    for assertion in expected.get("json_assertions") or []:
        op = str(assertion.get("op") or "")
        value = assertion.get("value")
        path = str(assertion.get("path") or "")
        target = _schema_for_assertion_path(schema, path)
        if not target:
            continue
        documented_type = str(target.get("type") or "")
        numeric_types = {"integer", "number"}
        if op in {"min_length", "max_length", "matches", "contains"} and documented_type in numeric_types | {"boolean"}:
            reasons.append(
                f"assertion op {op} on {path} is incompatible with documented response type {documented_type}"
            )
            continue
        if op in {"gte", "lte"}:
            if documented_type in numeric_types and not _value_matches_schema_type(value, "number"):
                reasons.append(
                    f"assertion {path} {op} expects a numeric value for documented type {documented_type}, got {value!r}"
                )
                continue
            if documented_type == "string" and not isinstance(value, str):
                reasons.append(f"assertion {path} {op} expects a string value for documented type string")
                continue
        if op == "type":
            valid_types = {"string", "integer", "number", "boolean", "array", "object", "null"}
            if not isinstance(value, str) or value not in valid_types:
                reasons.append(f"assertion {path} has invalid type value {value!r}")
                continue
            if documented_type and documented_type not in {"unknown", ""} and value != documented_type:
                numeric_pair = {value, documented_type} == {"integer", "number"}
                if not numeric_pair:
                    reasons.append(
                        f"assertion {path} type expects {value!r} but documented response type is {documented_type!r}"
                    )
                    continue
        if op not in {"eq", "ne", "in"}:
            continue
        enum = target.get("enum") if isinstance(target.get("enum"), list) else []
        candidates = value if op == "in" and isinstance(value, list) else [value]
        for candidate in candidates:
            if _is_placeholder(candidate):
                # Whole-value fixture placeholders resolve to strings at execution time; record
                # the documented scalar type so the suite builder can coerce after substitution.
                if (
                    isinstance(value, str)
                    and re.fullmatch(r"\{\{[^{}]+\}\}", value.strip())
                    and documented_type in {"integer", "number", "boolean"}
                    and op in {"eq", "ne"}
                    and not str(value).strip().startswith("{{steps.")
                ):
                    assertion["coerce"] = documented_type
                continue
            if documented_type and not _value_matches_schema_type(candidate, documented_type):
                reasons.append(
                    f"assertion {path} value {candidate!r} ({type(candidate).__name__}) does not match documented response type {documented_type}"
                )
                break
            if enum and candidate not in enum:
                reasons.append(
                    f"assertion {path} value {candidate!r} is not in documented enum {enum[:12]}"
                )
                break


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


def _is_login_endpoint(path: str, contract: dict[str, Any] | None = None) -> bool:
    """Detect login endpoints without relying on hard-coded paths or a single framework."""
    clean = str(path or "").split("?", 1)[0].rstrip("/")
    if clean in _LOGIN_PATHS or clean.endswith("/login") or clean.endswith("/signin"):
        return True
    if isinstance(contract, dict):
        form_schema = contract.get("request_form_schema")
        if isinstance(form_schema, dict):
            props = form_schema.get("properties") or form_schema.get("fields") or {}
            fields: set[str] = set()
            if isinstance(props, dict):
                fields.update(str(k) for k in props)
            elif isinstance(props, list):
                fields.update(str(k) for k in props)
            if {"username", "password"} <= fields:
                return True
        cbody = contract.get("request_body")
        content_type = str(contract.get("request_content_type") or "").lower()
        if "form" in content_type and isinstance(cbody, dict):
            if {"username", "password"} <= set(str(k) for k in cbody):
                return True
    return False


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
    """Core HTTP behaviour identity used for semantic deduplication.

    Requirement IDs, category, title and preconditions are metadata: when two
    cases exercise the exact same request and expected status, we merge them
    and union their requirement links instead of losing coverage.  Identity of
    the acting user/token, order fixture/state, request body and expected
    status remain part of the key, so positive vs negative, alice vs bob and
    PAID vs SHIPPED scenarios are never merged.
    """
    steps = case.get("steps") or []
    if steps:
        normalized_steps = []
        for step in steps:
            step_request = step.get("request") or {}
            step_expected = step.get("expected") or {}
            normalized_steps.append(
                {
                    "step_id": step.get("step_id"),
                    "depends_on": step.get("depends_on"),
                    "extract": step.get("extract") or [],
                    "method": str(step_request.get("method") or "").upper(),
                    "path": str(step_request.get("path") or ""),
                    "path_params": {str(k): str(v) for k, v in (step_request.get("path_params") or {}).items()},
                    "params": step_request.get("params") or {},
                    "headers": {str(k).lower(): str(v).strip() for k, v in (step_request.get("headers") or {}).items()},
                    "cookies": step_request.get("cookies") or {},
                    "json": step_request.get("json"),
                    "form": step_request.get("form"),
                    "status_code": step_expected.get("status_code"),
                    "json_assertions": step_expected.get("json_assertions") or [],
                }
            )
        return json.dumps({"steps": normalized_steps}, ensure_ascii=False, sort_keys=True, default=str)
    request = case.get("request") or {}
    expected = case.get("expected") or {}
    path_params = {str(k): str(v) for k, v in (request.get("path_params") or {}).items()}
    headers = {str(k).lower(): str(v).strip() for k, v in (request.get("headers") or {}).items()}
    payload = {
        "method": str(request.get("method") or "").upper(),
        "path": str(request.get("path") or ""),
        "path_params": path_params,
        "params": request.get("params") or {},
        "headers": headers,
        "cookies": request.get("cookies") or {},
        "json": request.get("json"),
        "form": request.get("form"),
        "status_code": expected.get("status_code"),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _assertion_identity(assertion: dict[str, Any]) -> str:
    return json.dumps(
        [assertion.get("path"), assertion.get("op"), assertion.get("value")],
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _merge_assertions(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> tuple[int, str | None]:
    """Merge assertions into ``existing`` in place; return (added, conflict)."""
    eq_by_path = {
        str(a.get("path")): a.get("value")
        for a in existing
        if a.get("op") == "eq"
    }
    added = 0
    for assertion in incoming or []:
        path = str(assertion.get("path") or "")
        op = assertion.get("op")
        value = assertion.get("value")
        if op == "eq" and path in eq_by_path and eq_by_path[path] != value:
            return added, f"conflicting expectations for {path}: {eq_by_path[path]!r} vs {value!r}"
        if op == "not_exists" and (path in eq_by_path or any(a.get("path") == path and a.get("op") in {"eq", "ne", "contains", "gte", "lte", "exists"} for a in existing)):
            return added, f"conflicting expectations for {path}: not_exists vs existing assertion"
        existing_ids = {_assertion_identity(a) for a in existing}
        if _assertion_identity(assertion) in existing_ids:
            continue
        if op == "exists":
            # A stronger eq/ne/contains assertion on the same path already implies existence.
            if any(a.get("path") == path and a.get("op") in {"eq", "ne", "contains", "gte", "lte"} for a in existing):
                continue
        if op == "eq":
            # Replace weaker exists assertions on the same path with the concrete equality.
            existing[:] = [a for a in existing if not (a.get("path") == path and a.get("op") == "exists")]
            eq_by_path[path] = value
        existing.append(copy.deepcopy(assertion))
        added += 1
    return added, None


def _merge_duplicate(existing: dict[str, Any], duplicate: dict[str, Any]) -> tuple[int, str | None]:
    """Merge requirement links and assertions from a semantic duplicate."""
    req_ids = list(existing.get("requirement_ids") or [])
    for rid in duplicate.get("requirement_ids") or []:
        if rid not in req_ids:
            req_ids.append(rid)
    existing["requirement_ids"] = req_ids
    for field in ("knowledge_refs", "preconditions"):
        merged = list(existing.get(field) or [])
        for item in duplicate.get(field) or []:
            if item not in merged:
                merged.append(item)
        existing[field] = merged
    if existing.get("steps") or duplicate.get("steps"):
        # Scenario identity for multi-step cases already includes every step; merge metadata only.
        return 0, None
    added, conflict = _merge_assertions(
        existing["expected"].setdefault("json_assertions", []),
        (duplicate.get("expected") or {}).get("json_assertions") or [],
    )
    return added, conflict


def _unique_case_key(raw_key: str | None, used_keys: set[str], index: int) -> str:
    base = (raw_key or "").strip() or f"TC-{index:03d}"
    candidate = base
    suffix = 2
    while candidate in used_keys:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used_keys.add(candidate)
    return candidate


def _is_valid_json_path(path: str) -> bool:
    return is_valid_json_path(path)


def _contains_control_chars(value: Any) -> bool:
    text = str(value)
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _validate_request_shape(dumped: dict[str, Any], reasons: list[str]) -> None:
    """Target-agnostic request hygiene checks (runs even when no endpoint contract matches)."""
    request = dumped.get("request") or {}
    method = str(request.get("method") or "").upper()
    path = str(request.get("path") or "")
    if "?" in path:
        reasons.append("request.path must not contain a query string; move query keys into request.params")
    if _contains_control_chars(path):
        reasons.append("request.path contains control characters")

    headers = request.get("headers")
    if headers is not None and not isinstance(headers, dict):
        reasons.append("request.headers must be an object of header name -> string value")
    else:
        for name, value in (headers or {}).items():
            if not isinstance(name, str) or not _HEADER_NAME_RE.match(name):
                reasons.append(f"invalid header name: {name!r}")
            if not isinstance(value, str):
                reasons.append(f"header {name} value must be a string")
            elif _contains_control_chars(value):
                reasons.append(f"header {name} value contains control characters (CR/LF injection risk)")

    params = request.get("params")
    if params is not None:
        if not isinstance(params, dict):
            reasons.append("request.params must be an object of query parameter name -> value")
        else:
            for name, value in params.items():
                if not isinstance(name, str) or not name.strip():
                    reasons.append(f"invalid query parameter name: {name!r}")
                elif _contains_control_chars(name):
                    reasons.append(f"query parameter name contains control characters: {name!r}")
                values = value if isinstance(value, list) else [value]
                for item in values:
                    if item is None or isinstance(item, (dict, list)):
                        reasons.append(f"query parameter {name} must be a scalar or list of scalars (got {type(item).__name__})")
                    elif isinstance(item, str) and _contains_control_chars(item):
                        reasons.append(f"query parameter {name} contains control characters")

    cookies = request.get("cookies")
    if cookies is not None:
        if not isinstance(cookies, dict):
            reasons.append("request.cookies must be an object of cookie name -> string value")
        else:
            for name, value in cookies.items():
                if not isinstance(name, str) or not name.strip():
                    reasons.append(f"invalid cookie name: {name!r}")
                elif _contains_control_chars(name):
                    reasons.append(f"cookie name contains control characters: {name!r}")
                if not isinstance(value, str):
                    reasons.append(f"cookie {name} value must be a string")
                elif _contains_control_chars(value):
                    reasons.append(f"cookie {name} value contains control characters (CR/LF injection risk)")

    form = request.get("form")
    if form is not None:
        if not isinstance(form, dict):
            reasons.append("request.form must be an object of form field -> value")
        else:
            for name, value in form.items():
                if not isinstance(name, str) or not name.strip():
                    reasons.append(f"invalid form field name: {name!r}")
                elif _contains_control_chars(name):
                    reasons.append(f"form field name contains control characters: {name!r}")

    if request.get("json") not in (None, {}) and form not in (None, {}):
        reasons.append("request cannot contain both json and form bodies")
    if method in {"GET", "HEAD"} and request.get("json") not in (None, {}):
        reasons.append(f"{method} request must not send a JSON body")
    if method in {"GET", "HEAD"} and form not in (None, {}):
        reasons.append(f"{method} request must not send a form body")


def _documented_codes_for_status(contract: dict[str, Any], field: str, status: int) -> list[str]:
    """Return unique documented error codes for one status, preserving contract order."""
    codes: list[str] = []
    for error in contract.get("errors") or []:
        if not isinstance(error, dict):
            continue
        raw_status = error.get("http_status", error.get("status"))
        try:
            error_status = int(raw_status)
        except (TypeError, ValueError):
            continue
        if error_status != status:
            continue
        value = error.get(field)
        if value is None or isinstance(value, (dict, list)):
            continue
        text = str(value)
        if text and text not in codes:
            codes.append(text)
    return codes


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

    if status >= 400 and not preferred and not endpoint_codes and not allowed_codes:
        # The OpenAPI contract declares an HTTP error status (e.g. FastAPI's default 422)
        # without documenting any error body schema/code.  Generated assertions such as
        # ``$.detail`` or ``$.error_code`` would be guesses that turn a correct 4xx into a
        # false failure on targets with a custom error envelope.  Keep status/header
        # checks and drop only those ungrounded error-body field assertions.
        error_prefixes = ("$.error", "$.error_code", "$.detail", "$.message", "$.msg", "$.code", "$.errors")
        kept: list[dict[str, Any]] = []
        for assertion in assertions:
            path = str(assertion.get("path") or "").strip()
            if any(
                path == prefix or path.startswith(prefix + ".") or path.startswith(prefix + "[")
                for prefix in error_prefixes
            ):
                actions.append(f"removed undocumented error body assertion {path} for HTTP {status}")
                continue
            kept.append(assertion)
        if len(kept) != len(assertions):
            expected["json_assertions"] = kept
            assertions = kept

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
            # Deterministic contract completion: when this HTTP status maps to exactly one
            # documented business error code, attach that assertion before validation so a
            # correct case is not discarded merely for omitting a boilerplate field.  Ambiguous
            # statuses (several documented codes) still require the model to choose explicitly.
            documented = _documented_codes_for_status(contract, field_name, status)
            if len(documented) == 1:
                value: Any = documented[0]
                if field_name == "code" and str(value).isdigit():
                    value = int(value)
                assertions.append({"path": f"$.{field_name}", "op": "eq", "value": value})
                expected["json_assertions"] = assertions
                actions.append(
                    f"added documented ${field_name}={value} assertion for HTTP {status}"
                )
            else:
                reasons.append(f"4xx response requires an assertion on $.{field_name} (use the documented error code)")


def _validate_success_assertions(
    dumped: dict[str, Any],
    contract: dict[str, Any],
    reasons: list[str],
    *,
    text_response: bool = False,
) -> None:
    """A successful JSON response must be verified by at least one deterministic assertion.

    Without this gate a case that only expects ``200`` passes whenever any JSON body is
    returned, which turns real target defects (wrong status/state/field) into green tests
    and makes the Executor's assertion evidence meaningless.
    """
    expected = dumped.get("expected") or {}
    status = int(expected.get("status_code") or 0)
    if not (200 <= status < 300) or status in {204, 205}:
        return
    if text_response or str(contract.get("response_kind") or "").lower() == "text":
        return
    if expected.get("json_assertions"):
        return
    reasons.append(
        f"2xx response {status} requires at least one deterministic json_assertion "
        "(for empty/text responses declare the operation as text or return 204)"
    )


def _auth_uses_valid_credential(auth_value: str, auth_scheme: str = "") -> bool:
    """Best-effort deterministic check whether an Authorization value carries a valid credential."""
    raw = str(auth_value or "").strip()
    lower = raw.lower()
    if not lower:
        return False
    scheme = str(auth_scheme or "").strip().lower()
    expected_scheme = "bearer" if scheme in {"bearer", "jwt"} else ("basic" if scheme == "basic" else "")
    if expected_scheme:
        parts = raw.split(None, 1)
        if len(parts) >= 2 and parts[0].lower() in {"bearer", "basic"}:
            if parts[0].lower() != expected_scheme:
                return False
            if not parts[1].strip():
                return False
        elif len(parts) == 1 and parts[0].lower() == expected_scheme:
            # Scheme with no credentials is malformed, not a valid credential.
            return False
        elif not _ANY_PLACEHOLDER_RE.fullmatch(raw):
            # A bare credential without the expected scheme is malformed for this target.
            return False
    classic = list(_ANY_PLACEHOLDER_RE.finditer(raw))
    if classic:
        keys = [m.group(1) for m in classic]
        token_keys = [k.split(":", 1)[1] for k in keys if k.startswith("token:")]
        invalid_markers = ("invalid", "expired", "wrong", "missing", "notexist", "nonexistent")
        if token_keys:
            return any(not any(marker in key.lower() for marker in invalid_markers) for key in token_keys)
        step_vars = [k for k in keys if k.startswith("steps.")]
        if step_vars:
            return any(not any(marker in key.lower() for marker in invalid_markers) for key in step_vars)
        return False
    return not any(marker in lower for marker in ("invalid", "expired", "wrong", "missing", "notexist", "nonexistent"))


def _api_key_is_valid(value: str) -> bool:
    """Best-effort deterministic validation of an API key placeholder/value."""
    text = str(value or "").strip()
    if not text:
        return False
    lower = text.lower()
    invalid_markers = ("invalid", "expired", "wrong", "missing", "notexist", "nonexistent")
    matches = list(_ANY_PLACEHOLDER_RE.finditer(text))
    if matches:
        keys = [m.group(1).strip().lower() for m in matches]
        return any(not any(marker in key for marker in invalid_markers) for key in keys)
    return not any(marker in lower for marker in invalid_markers)


def _step_token_actor(dumped: dict[str, Any], auth_value: str) -> str | None:
    """Resolve the acting user for a {{steps.<id>.token}} auth header from that step's login body.

    Returns the username when the login step uses a username fixture/literal, ``__dynamic__``
    when the actor cannot be determined statically, or None when the header is not a step token.
    """
    match = None
    for candidate in _STEP_VAR_RE.finditer(auth_value):
        var_lower = candidate.group(2).lower()
        if var_lower in {"token", "access_token", "jwt", "bearer"} or "token" in var_lower:
            match = candidate
            break
    if match is None:
        return None
    if any(marker in match.group(2).lower() for marker in ("invalid", "expired", "wrong")):
        return "__invalid__"
    ref_step = match.group(1)
    for step in dumped.get("steps") or []:
        if str(step.get("step_id") or "") != ref_step:
            continue
        step_request = step.get("request") or {}
        body = step_request.get("json")
        if not isinstance(body, dict):
            body = step_request.get("form") or {}
        username = str(body.get("username") or "").strip() if isinstance(body, dict) else ""
        user_match = re.search(r"\{\{\s*username:([A-Za-z0-9_-]+)\s*\}\}", username)
        if user_match:
            return user_match.group(1)
        if username and not _is_placeholder(username):
            return username
        return "__dynamic__"
    return "__dynamic__"


def _validate_order_fixture_semantics(
    dumped: dict[str, Any],
    allowed_placeholders: set[str],
    auth_header: str,
    reasons: list[str],
) -> None:
    """Cross-check acting user vs order fixture owner/state for order endpoints.

    Deterministic guard for the common Mock Shop fixture contract:
    ``{{token:<user>}}`` and ``{{order:<owner>_<state>}}``.  This rejects
    self-contradictory cases (e.g. alice expects 403 on her own order, or a
    409 ORDER_NOT_CANCELABLE case on a PAID order) before they can be misread
    as target bugs.
    """
    if not any(key.startswith("order:") for key in allowed_placeholders):
        return
    request = dumped.get("request") or {}
    method = str(request.get("method") or "").upper()
    path = str(request.get("path") or "")
    if "/api/orders/" not in path:
        return
    order_key = None
    for value in (request.get("path_params") or {}).values():
        match = _ORDER_PLACEHOLDER_RE.search(str(value))
        if match:
            order_key = match.group(1)
            break
    if order_key is None:
        match = _ORDER_PLACEHOLDER_RE.search(path)
        if match:
            order_key = match.group(1)
    if order_key is None:
        return
    owner: str | None
    if order_key == "not_exist":
        owner, state = None, "not_exist"
    else:
        parts = order_key.split("_", 1)
        owner = parts[0]
        state = parts[1] if len(parts) > 1 else ""
    headers_any = {str(k).lower(): str(v) for k, v in (request.get("headers") or {}).items()}
    auth_value = headers_any.get((auth_header or "authorization").lower(), "")
    token_match = _TOKEN_PLACEHOLDER_RE.search(auth_value)
    token_user = token_match.group(1) if token_match else None
    has_invalid = "{{token:invalid}}" in auth_value or token_user == "invalid"
    if token_match is None:
        step_token = _step_token_actor(dumped, auth_value)
        if step_token is not None:
            token_user = step_token
            has_invalid = step_token == "__invalid__"
    dynamic_token = token_user == "__dynamic__"
    expected_status = int((dumped.get("expected") or {}).get("status_code") or 0)
    error_values = {
        str(a.get("value"))
        for a in ((dumped.get("expected") or {}).get("json_assertions") or [])
        if str(a.get("path") or "") == "$.error_code" and a.get("value") is not None
    }
    is_cancel = method == "POST" and path.endswith("/cancel")

    if expected_status == 401:
        if token_user and not has_invalid:
            reasons.append(
                "401 UNAUTHORIZED case must omit the auth header or use {{token:invalid}}; a valid token would be authenticated"
            )
        return
    if expected_status == 403:
        if not token_user or has_invalid:
            reasons.append("403 FORBIDDEN case requires a valid token of a different user (not missing/invalid token)")
            return
        if owner is None:
            reasons.append(f"403 FORBIDDEN cannot be expected for nonexistent order fixtures ({{{order_key}}})")
        elif not dynamic_token and owner == token_user:
            reasons.append(
                f"403 FORBIDDEN case uses {{{{token:{token_user}}}}} on its own {{{{order:{order_key}}}}}; use the other user's token or the other user's order fixture"
            )
        return
    if expected_status == 404:
        if not token_user or has_invalid:
            reasons.append("404 ORDER_NOT_FOUND case requires a valid authenticated token")
        if order_key != "not_exist":
            reasons.append(f"404 ORDER_NOT_FOUND must use {{{{order:not_exist}}}} (got {{{{order:{order_key}}}}})")
        return

    # 2xx / 409 expectations require valid authenticated ownership where applicable.
    if not token_user or has_invalid:
        reasons.append(f"expected status {expected_status} requires a valid token placeholder of the order owner")
        return
    if owner is None:
        reasons.append(f"expected status {expected_status} cannot be used with nonexistent order {{{{order:{order_key}}}}}")
        return
    if not dynamic_token and owner != token_user:
        reasons.append(
            f"order {{{{order:{order_key}}}}} belongs to {owner}, not token user {token_user}; a success/state-rule case must act as the order owner"
        )
    if expected_status == 200 and is_cancel and state != "paid":
        reasons.append(f"200 cancel success requires a PAID order fixture; {{{{order:{order_key}}}}} is {state.upper()}")
    if expected_status == 409 and is_cancel:
        if "ORDER_NOT_CANCELABLE" in error_values and state != "shipped":
            reasons.append(f"409 ORDER_NOT_CANCELABLE requires {{order:{owner}_shipped}}; got {{{{order:{order_key}}}}}")
        elif "ORDER_ALREADY_CANCELLED" in error_values and state != "cancelled":
            reasons.append(f"409 ORDER_ALREADY_CANCELLED requires {{order:{owner}_cancelled}}; got {{{{order:{order_key}}}}}")


def _validate_not_found_fixture_semantics(
    dumped: dict[str, Any],
    allowed_placeholders: set[str],
    reasons: list[str],
) -> None:
    """Reject 404/not-found cases that still reference a valid fixture placeholder.

    Mock Shop fixtures expose ``{{product:not_exist}}`` / ``{{order:not_exist}}`` for
    not-found scenarios. Using ``{{product:keyboard}}`` while expecting 404 is a
    self-contradictory case that would be misread as a target defect on a buggy target.
    """
    expected = dumped.get("expected") or {}
    status = int(expected.get("status_code") or 0)
    expected_codes = {
        str(a.get("value")).upper()
        for a in (expected.get("json_assertions") or [])
        if str(a.get("path") or "").endswith("error_code") and a.get("value") not in (None, "")
    }
    is_not_found = status == 404 or any(code.endswith("NOT_FOUND") for code in expected_codes)
    if not is_not_found:
        return
    placeholders: set[tuple[str, str]] = set()

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, str):
            for kind, key in re.findall(r"\{\{\s*(product|order|user)\s*:\s*([^{}]+?)\s*\}\}", value):
                placeholders.add((kind.lower(), key.strip()))

    collect(dumped.get("request") or {})
    invalid_names = {"not_exist", "not-exist", "nonexistent", "non_existent", "missing", "unknown", "invalid"}
    for kind, key in sorted(placeholders):
        if f"{kind}:not_exist" not in allowed_placeholders:
            continue
        if key.lower() not in invalid_names:
            reasons.append(
                f"404/not-found case must use {{{{{kind}:not_exist}}}} fixture placeholder, "
                f"not {{{{{kind}:{key}}}}} (a valid fixture would create a false positive)"
            )


def _validate_contract_semantics(
    dumped: dict[str, Any],
    contract: dict[str, Any],
    allowed_placeholders: set[str],
    auth_header: str,
    reasons: list[str],
    *,
    auth_scheme: str = "",
    auth_location: str = "",
    auth_name: str = "",
) -> None:
    request = dumped["request"]
    method = str(request.get("method") or "").upper()
    path = str(request.get("path") or "")
    expected_status = int(dumped["expected"].get("status_code") or 0)
    headers = request.get("headers") or {}
    path_params = request.get("path_params") or {}
    params = request.get("params") or {}
    cookies = request.get("cookies") or {}
    request_content_type = str(contract.get("request_content_type") or "").lower()
    form_contract = request_content_type in {"application/x-www-form-urlencoded", "multipart/form-data"} or isinstance(
        contract.get("request_form_schema"), dict
    )
    form_body = request.get("form")
    # For form-encoded endpoints the structured body is request.form; otherwise request.json.
    body = form_body if form_contract else request.get("json")

    # Request body schema against catalog example/required fields.
    if form_contract:
        contract_body = contract.get("request_body") if isinstance(contract.get("request_body"), dict) else {}
        form_schema = contract.get("request_form_schema") if isinstance(contract.get("request_form_schema"), dict) else {}
        documented_fields = list(contract_body or {}) or list(form_schema.get("fields") or form_schema.get("properties") or {})
        documented_names = {str(name) for name in documented_fields if str(name)}
        # Models occasionally put login/register form fields into request.json even when
        # the contract declares application/x-www-form-urlencoded.  For non-4xx cases
        # carrying only documented form keys, move the payload to request.form instead of
        # discarding an otherwise valid case.  Explicit 400/415/422 content-type tests
        # are left untouched so wrong-encoding negative tests remain enforceable.
        json_body = request.get("json")
        if (
            method in {"POST", "PUT", "PATCH"}
            and documented_names
            and isinstance(json_body, dict)
            and json_body
            and not (isinstance(form_body, dict) and form_body)
            and expected_status not in {400, 415, 422}
            and all(str(key) in documented_names for key, value in json_body.items() if value is not None)
        ):
            coerced_form = {str(key): value for key, value in json_body.items() if value is not None}
            if coerced_form:
                request["form"] = coerced_form
                request["json"] = {}
                form_body = coerced_form
                body = form_body
        if method in {"POST", "PUT", "PATCH"}:
            if not isinstance(form_body, dict):
                # A missing body is valid input for a 400/422 validation-error test.
                if not (form_body is None and expected_status in {400, 422}):
                    reasons.append(
                        f"request.form must be an object with fields: {sorted(documented_fields)} for {request_content_type or 'form'} endpoints"
                    )
                    if request.get("json") not in (None, {}):
                        reasons.append("form-encoded endpoint must use request.form, not request.json")
            else:
                required_fields = contract.get("request_body_required")
                if not isinstance(required_fields, list) or not required_fields:
                    required_fields = form_schema.get("required") if isinstance(form_schema.get("required"), list) else documented_fields
                missing = [key for key in required_fields if key not in form_body]
                if missing and expected_status not in {400, 422}:
                    reasons.append(f"request form missing fields: {', '.join(str(k) for k in missing)}")
                if request.get("json") not in (None, {}):
                    reasons.append("form-encoded endpoint must not send both json and form bodies")
    else:
        contract_body = contract.get("request_body")
        if method in {"POST", "PUT", "PATCH"} and isinstance(contract_body, dict) and contract_body:
            if not isinstance(body, dict):
                if not (body is None and expected_status in {400, 422}):
                    reasons.append(f"request body must be a JSON object with fields: {sorted(contract_body)}")
            else:
                required_fields = contract.get("request_body_required")
                required_keys = list(required_fields) if isinstance(required_fields, list) else list(contract_body)
                missing = [key for key in required_keys if key not in body]
                if missing and expected_status not in {400, 422}:
                    reasons.append(f"request body missing fields: {', '.join(missing)}")
        elif method in {"POST", "PUT", "PATCH"} and contract_body is None and (body not in (None, {}) or form_body not in (None, {})):
            # Bodyless mutation endpoint (e.g. /cancel) must not send stray JSON/form body.
            reasons.append("endpoint expects no request body; remove request.json / request.form")

    # OpenAPI query parameter contract: required params must be present.
    query_contract = [q for q in (contract.get("query_params") or []) if isinstance(q, dict) and q.get("name")]
    if isinstance(params, dict):
        missing_query = [str(q["name"]) for q in query_contract if q.get("required") and str(q["name"]) not in params]
        if missing_query and expected_status not in {400, 422}:
            reasons.append(f"missing required query parameters: {', '.join(missing_query)}")

    # Path params must be scalar and free of control characters.
    for key, value in (path_params or {}).items():
        if isinstance(value, (dict, list)) or value is None:
            reasons.append(f"path parameter {key} must be a scalar value")
        elif _contains_control_chars(value):
            reasons.append(f"path parameter {key} contains control characters")

    # Root JSON array contracts cannot be asserted with object-root paths such as $.id.
    response_schema = contract.get("response_schema") if isinstance(contract.get("response_schema"), dict) else {}
    if response_schema.get("type") == "array" and expected_status < 400:
        for assertion in dumped["expected"].get("json_assertions") or []:
            apath = str(assertion.get("path") or "")
            if apath.startswith("$."):
                reasons.append(
                    f"response schema is a JSON array; assertion {apath} uses object-root syntax — "
                    "use $[0].field / $[].field, or $ with type=array / min_length / max_length"
                )

    # ``exists`` assertions on success responses must refer to a documented field.
    # Fabricated aliases (e.g. $.id when the contract documents $.order_id) would
    # otherwise execute as false target defects.
    success_fields, item_fields = _documented_success_fields(contract)
    if expected_status < 400 and (success_fields or item_fields):
        for assertion in dumped["expected"].get("json_assertions") or []:
            if str(assertion.get("op") or "") != "exists":
                continue
            apath = str(assertion.get("path") or "").strip()
            root_match = re.fullmatch(r"\$\.([A-Za-z_][A-Za-z0-9_-]*)", apath)
            item_match = re.fullmatch(r"\$\[[^\]]*\]\.([A-Za-z_][A-Za-z0-9_-]*)", apath)
            if root_match and success_fields and response_schema.get("type") != "array":
                if root_match.group(1) not in success_fields:
                    reasons.append(
                        f"assertion {apath} exists is not a documented success response field "
                        f"({', '.join(sorted(success_fields))})"
                    )
            elif item_match and item_fields and item_match.group(1) not in item_fields:
                reasons.append(
                    f"assertion {apath} exists is not a documented array item field "
                    f"({', '.join(sorted(item_fields))})"
                )

    # Typed equality assertions must respect the documented response field type/enum.
    _validate_assertion_types(dumped, contract, reasons)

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
        malformed_negative = expected_status == 401 and not _auth_uses_valid_credential(auth_value, auth_scheme)
        if not malformed_negative:
            reasons.append(f"auth header {auth_header} must use a fixture token placeholder such as {{{{token:alice}}}}")
    if has_user_fixtures and _is_login_endpoint(path, contract) and isinstance(body, dict):
        for field in ("username", "password", "captcha", "captchaId", "captcha_id"):
            value = body.get(field)
            if not isinstance(value, str) or not value.strip() or _is_placeholder(value):
                continue
            # A literal nonexistent username or wrong password is a valid negative-login input.
            if expected_status >= 400 and field in {"username", "password"}:
                continue
            reasons.append(f"login field {field} must use a fixture placeholder (got {value!r})")

    # Login credential semantics: never accept valid credentials paired with an error expectation.
    if isinstance(body, dict) and body.get("username") and body.get("password"):
        username = str(body.get("username") or "")
        password = str(body.get("password") or "")
        pwd_lower = password.lower()
        invalid_password = "wrong" in pwd_lower or "invalid" in pwd_lower
        username_lower = username.lower()
        nonexistent_username = any(token in username_lower for token in ("notexist", "not_exist", "nonexistent"))
        valid_looking = (
            _is_placeholder(username)
            and _is_placeholder(password)
            and not invalid_password
            and not nonexistent_username
        )
        if nonexistent_username and expected_status < 400:
            reasons.append("nonexistent username paired with a success expectation; negative login must expect 401")
        elif valid_looking and expected_status >= 400:
            reasons.append(
                "valid credentials paired with an error expectation (e.g. 401); use {{password:wrong}} for a negative login case or expect 200"
            )
        elif invalid_password and _is_placeholder(password) and expected_status < 400:
            reasons.append("invalid/wrong password paired with a success expectation; negative login must expect 401")

    # Auth requirement vs expected success.
    is_api_key = str(auth_scheme or "").strip().lower() == "api_key" and bool(auth_name or auth_header)
    if is_api_key:
        location = str(auth_location or ("header" if auth_header else "query")).strip().lower()
        if location not in {"header", "query", "cookie"}:
            location = "header"
        key_name = str(auth_name or auth_header or "X-API-Key").strip()
        if location == "query":
            key_value = str((params or {}).get(key_name) or "") if isinstance(params, dict) else ""
        elif location == "cookie":
            key_value = str((cookies or {}).get(key_name) or "") if isinstance(cookies, dict) else ""
        else:
            header_lower = {str(k).lower(): str(v) for k, v in headers.items()}
            key_value = header_lower.get(key_name.lower(), "")
        requires_api_key = _auth_required(contract, key_name)
        if requires_api_key and expected_status < 400:
            if not key_value.strip():
                reasons.append(
                    f"endpoint requires API key in {location} `{key_name}` but the case expects success {expected_status}"
                )
            elif not _api_key_is_valid(key_value):
                reasons.append(f"invalid API key paired with a success expectation in {location} `{key_name}`")
            elif not _is_placeholder(key_value):
                reasons.append(
                    f"API key in {location} `{key_name}` must use a fixture placeholder such as {{{{api_key:valid}}}}"
                )
        elif requires_api_key and expected_status in {401, 403} and key_value.strip() and _api_key_is_valid(key_value):
            reasons.append(
                f"negative auth case should omit the API key in {location} `{key_name}` or use {{{{api_key:invalid}}}}"
            )
        if expected_status == 401 and key_value.strip() and _api_key_is_valid(key_value):
            reasons.append(
                "401 UNAUTHORIZED case must omit the API key or use {{api_key:invalid}}; a valid key would be authenticated"
            )
    else:
        requires_auth = _auth_required(contract, auth_header)
        if requires_auth and auth_header:
            if expected_status < 400:
                if not auth_value.strip():
                    reasons.append(f"endpoint requires auth header {auth_header} but the case expects success {expected_status}")
                elif "{{token:invalid}}" in auth_value:
                    reasons.append("invalid token placeholder paired with a success expectation")
            elif (
                expected_status in {401, 403}
                and auth_value
                and "{{token:invalid}}" not in auth_value
                and _auth_uses_valid_credential(auth_value, auth_scheme)
                and not _is_placeholder(auth_value)
            ):
                reasons.append("negative auth case should omit the token or use {{token:invalid}}")

        # A 401 expectation cannot carry a valid credential: valid fixture/step tokens prove authentication.
        if expected_status == 401 and auth_value.strip():
            if _auth_uses_valid_credential(auth_value, auth_scheme):
                reasons.append("401 UNAUTHORIZED case must omit the auth header or use {{token:invalid}}; a valid token would be authenticated")

    # Status code must be documented by the endpoint contract (when statuses are known),
    # except standard HTTP 4xx outcomes on explicit negative/auth/permission cases.
    # Real FastAPI/OpenAPI specs often omit 401/404/409 while requirements and README
    # documents still require them; blocking those makes negative testing impossible.
    allowed_statuses = _allowed_statuses(contract)
    standard_negative_statuses = {400, 401, 403, 404, 409, 422}
    negative_category = str(dumped.get("category") or "positive").lower() in {
        "negative",
        "boundary",
        "auth",
        "security",
        "permission",
    }
    if (
        allowed_statuses
        and expected_status not in allowed_statuses
        and not (negative_category and expected_status in standard_negative_statuses)
    ):
        reasons.append(f"expected status {expected_status} is not documented for {method} {path}; allowed: {sorted(allowed_statuses)}")

    # Actor/ownership/state consistency for order fixtures (prevents bad cases masquerading as target bugs).
    _validate_order_fixture_semantics(dumped, allowed_placeholders, auth_header, reasons)


# --------------------------------------------------------------------------- multi-step cases
_STEP_VAR_RE = re.compile(r"\{\{steps\.([A-Za-z_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_]*)\}\}")
_STEP_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_STEP_EXTRACT_PATH_RE = re.compile(r"^\$(\.[A-Za-z_][A-Za-z0-9_-]*|\[\d+\])+$")
_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_STEPS = 12


def _unknown_classic_placeholders(value: Any, allowed_placeholders: set[str]) -> set[str]:
    """Find unknown fixture placeholders while ignoring valid step-scoped references."""
    serialized = json.dumps(value, ensure_ascii=False)
    unknown: set[str] = set()
    for match in _ANY_PLACEHOLDER_RE.finditer(serialized):
        key = match.group(1)
        if key in allowed_placeholders:
            continue
        if _STEP_VAR_RE.fullmatch("{{" + key + "}}"):
            continue
        unknown.add(key)
    return unknown


def _normalize_step_dependencies(steps: list[dict[str, Any]]) -> None:
    for index, step in enumerate(steps):
        deps = step.get("depends_on")
        if deps is None:
            deps = [steps[index - 1].get("step_id")] if index > 0 and steps[index - 1].get("step_id") else []
        elif isinstance(deps, str):
            deps = [deps]
        elif not isinstance(deps, list):
            deps = []
        step["depends_on"] = [str(dep) for dep in deps if str(dep).strip()]


def _step_ancestors(step_id: str, graph: dict[str, list[str]]) -> set[str]:
    ancestors: set[str] = set()
    stack = list(graph.get(step_id) or [])
    while stack:
        current = stack.pop()
        if current in ancestors:
            continue
        ancestors.add(current)
        stack.extend(graph.get(current) or [])
    return ancestors


def _find_dependency_cycle(graph: dict[str, list[str]]) -> list[str] | None:
    """Return one cycle path when the step dependency graph is cyclic."""
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        path.append(node)
        for dep in graph.get(node) or []:
            if dep not in graph:
                continue
            if state.get(dep) == 1:
                start = path.index(dep)
                return path[start:] + [dep]
            if state.get(dep, 0) == 0:
                found = visit(dep)
                if found:
                    return found
        path.pop()
        state[node] = 2
        return None

    for node in graph:
        if state.get(node, 0) == 0:
            found = visit(node)
            if found:
                return found
    return None


def _validate_steps_case(
    dumped: dict[str, Any],
    contracts: list[dict[str, Any]],
    allowed_pairs: set[tuple[str, str]] | None,
    allowed_placeholders: set[str],
    auth_header: str,
    text_operations: set[tuple[str, str]] | None,
    error_codes: list[str] | None,
    reasons: list[str],
    actions: list[str],
    *,
    auth_scheme: str = "",
    auth_location: str = "",
    auth_name: str = "",
) -> None:
    """Validate a multi-step case: DAG dependencies, variable scope and per-step HTTP contracts."""
    steps = dumped.get("steps") or []
    if dumped.get("request") or dumped.get("expected"):
        reasons.append("multi-step case must define steps only, not top-level request/expected")
    if not isinstance(steps, list) or not steps:
        reasons.append("multi-step case requires a non-empty steps array")
        return
    if len(steps) > _MAX_STEPS:
        reasons.append(f"multi-step case has too many steps ({len(steps)} > {_MAX_STEPS})")
    _normalize_step_dependencies(steps)

    declared: dict[str, set[str]] = {}
    step_by_id: dict[str, dict[str, Any]] = {}
    for index, step in enumerate(steps, start=1):
        sid = str(step.get("step_id") or "").strip()
        label = sid or f"#{index}"
        if not sid:
            reasons.append(f"step #{index} is missing step_id")
        elif not _STEP_ID_RE.match(sid):
            reasons.append(f"step {label}: invalid step_id; use letters, digits, underscore or hyphen")
        elif sid in step_by_id:
            reasons.append(f"duplicate step_id: {sid}")
        else:
            step_by_id[sid] = step
        if not str(step.get("title") or "").strip():
            step["title"] = sid or f"步骤 {index}"
        extract_names: set[str] = set()
        for item in step.get("extract") or []:
            if not isinstance(item, dict):
                reasons.append(f"step {label}: extract entries must be objects with name/path")
                continue
            name = str(item.get("name") or "").strip()
            path = str(item.get("path") or "").strip()
            if not name or not _VAR_NAME_RE.match(name):
                reasons.append(f"step {label}: invalid extract variable name {name!r}")
            elif name in extract_names:
                reasons.append(f"step {label}: duplicate extract variable {name!r}")
            else:
                extract_names.add(name)
            if not _STEP_EXTRACT_PATH_RE.match(path):
                reasons.append(
                    f"step {label}: extract path {path!r} is outside the whitelist (only $.field, .nested, [index])"
                )
        if sid:
            declared[sid] = extract_names

    graph: dict[str, list[str]] = {}
    for index, step in enumerate(steps, start=1):
        sid = str(step.get("step_id") or "").strip() or f"#{index}"
        deps = step.get("depends_on") or []
        cleaned: list[str] = []
        for dep in deps:
            if dep == sid:
                reasons.append(f"step {sid}: cannot depend on itself")
            elif dep not in step_by_id:
                reasons.append(f"step {sid}: illegal dependency on unknown step {dep!r}")
            elif dep in cleaned:
                reasons.append(f"step {sid}: duplicate dependency {dep!r}")
            else:
                cleaned.append(dep)
        graph[sid] = cleaned

    cycle = _find_dependency_cycle(graph)
    if cycle:
        reasons.append("circular dependency between steps: " + " -> ".join(cycle))

    ancestors = {sid: _step_ancestors(sid, graph) for sid in graph}
    for index, step in enumerate(steps, start=1):
        sid = str(step.get("step_id") or "").strip() or f"#{index}"
        step_reasons: list[str] = []
        request = step.get("request") or {}
        expected = step.get("expected") or {}
        _validate_request_shape(step, step_reasons)

        # Step-scoped variable references must exist, be extracted upstream and be in dependency scope.
        serialized_step = {"request": request, "expected": expected}
        for match in _STEP_VAR_RE.finditer(json.dumps(serialized_step, ensure_ascii=False)):
            ref_step, ref_var = match.group(1), match.group(2)
            ref = f"{{{{steps.{ref_step}.{ref_var}}}}}"
            if ref_step == sid:
                step_reasons.append(f"step variable {ref} cannot reference the current step")
                continue
            if ref_step not in step_by_id:
                step_reasons.append(f"undefined step variable {ref}: step {ref_step!r} is not defined in this case")
                continue
            if ref_var not in declared.get(ref_step, set()):
                step_reasons.append(
                    f"undefined step variable {ref}: step {ref_step!r} does not extract {ref_var!r}"
                )
                continue
            if ref_step not in ancestors.get(sid, set()):
                step_reasons.append(
                    f"step variable {ref} is out of scope for step {sid!r}: "
                    f"step {ref_step!r} is not an upstream dependency (add it to depends_on)"
                )

        request_view = dict(step)
        request_view["steps"] = steps
        request_view["title"] = dumped.get("title", "")
        request_view["requirement_ids"] = dumped.get("requirement_ids") or []
        request_view["category"] = dumped.get("category") or "positive"
        request_view["priority"] = dumped.get("priority") or "P1"
        step_actions = _normalize_headers(request_view, auth_header, allowed_placeholders)
        contract, path_note = _normalize_path(request_view, contracts, step_actions)
        step["request"] = request_view.get("request") or {}
        method = str((step.get("request") or {}).get("method") or "").upper()
        path = str((step.get("request") or {}).get("path") or "")
        if contract is None or (allowed_pairs is not None and (method, path) not in allowed_pairs):
            if path_note:
                step_reasons.append(path_note)
            if not any("interface not allowed" in r for r in step_reasons):
                step_reasons.append(f"interface not allowed: {method} {path}")
        if contract is not None:
            for pname in _template_params(str(contract.get("path") or "")):
                value = ((step.get("request") or {}).get("path_params") or {}).get(pname)
                if value is None or str(value).strip() == "":
                    step_reasons.append(f"unresolved path parameter: {pname} (provide request.path_params.{pname})")
            is_text_operation = bool(text_operations and (method, path) in text_operations)
            if is_text_operation:
                expected["json_assertions"] = []
            _validate_error_assertions(request_view, contract, allowed_placeholders, error_codes, step_reasons, step_actions)
            _validate_success_assertions(request_view, contract, step_reasons, text_response=is_text_operation)
            _validate_contract_semantics(
                request_view,
                contract,
                allowed_placeholders,
                auth_header,
                step_reasons,
                auth_scheme=auth_scheme,
                auth_location=auth_location,
                auth_name=auth_name,
            )
            for assertion in expected.get("json_assertions", []) or []:
                if not _is_valid_json_path(str(assertion.get("path", ""))):
                    step_reasons.append(f"invalid assertion path: {assertion.get('path')!r}")
        actions.extend(action for action in step_actions if action not in actions)
        reasons.extend(f"step {sid}: {reason}" for reason in step_reasons)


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
    scenario_ids: set[str] | None = None,
    audit: dict[str, Any] | None = None,
    auth_scheme: str = "",
    auth_location: str = "",
    auth_name: str = "",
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
    used_keys: set[str] = set()
    seen_scenarios: dict[str, int] = {}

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
        steps = dumped.get("steps") or []
        if steps:
            _validate_steps_case(
                dumped,
                contracts,
                allowed_pairs,
                allowed_placeholders,
                auth_header,
                text_operations,
                error_codes,
                reasons,
                actions,
                auth_scheme=auth_scheme,
                auth_location=auth_location,
                auth_name=auth_name,
            )
        else:
            actions.extend(_normalize_headers(dumped, auth_header, allowed_placeholders))
            req = dumped.get("request") or {}
            dumped["request"] = req
            req["method"] = str(req.get("method") or "GET").upper()
            if not dumped.get("expected"):
                reasons.append("missing expected response definition")
                dumped["expected"] = {"status_code": 0, "json_assertions": []}
            _validate_request_shape(dumped, reasons)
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

            is_text_operation = bool(text_operations and (method, path) in text_operations)
            if is_text_operation:
                dumped["expected"]["json_assertions"] = []

            if contract is not None:
                _validate_error_assertions(dumped, contract, allowed_placeholders, error_codes, reasons, actions)
                _validate_success_assertions(dumped, contract, reasons, text_response=is_text_operation)
                _validate_contract_semantics(
                    dumped,
                    contract,
                    allowed_placeholders,
                    auth_header,
                    reasons,
                    auth_scheme=auth_scheme,
                    auth_location=auth_location,
                    auth_name=auth_name,
                )
                _validate_not_found_fixture_semantics(dumped, allowed_placeholders, reasons)

        # Only executable fields are scanned for fixture placeholders; rationale/preconditions
        # prose may legitimately mention template syntax such as "不使用 {{order:*}}".
        executable_payload = {
            "request": dumped.get("request"),
            "expected": dumped.get("expected"),
            "steps": dumped.get("steps"),
        }
        unknown = sorted(_unknown_classic_placeholders(executable_payload, allowed_placeholders))
        if unknown and not any("unknown placeholders" in r for r in reasons):
            reasons.append("unknown placeholders: " + ", ".join(unknown))
        if steps:
            for step in steps:
                for assertion in (step.get("expected") or {}).get("json_assertions", []) or []:
                    if not _is_valid_json_path(str(assertion.get("path", ""))):
                        reasons.append(f"step {step.get('step_id')}: invalid assertion path: {assertion.get('path')!r}")

        if not str(dumped.get("title", "")).strip():
            reasons.append("empty title")

        if not steps:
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

        if scenario_ids is not None:
            dumped["business_scenario_ids"] = [
                sid for sid in (dumped.get("business_scenario_ids") or []) if str(sid) in scenario_ids
            ]

        if reasons:
            entry = {
                "case_key": dumped.get("case_key") or raw_key or f"TC-{index + 1:03d}",
                "title": dumped.get("title", ""),
                "category": dumped.get("category") or "positive",
                "requirement_ids": list(dumped.get("requirement_ids") or []),
                "reasons": reasons,
            }
            rejected.append(entry)
            audit_items.append({"index": index, "raw_case_key": raw_key, "raw": raw_item, "normalized": dumped, "status": "rejected", "reasons": reasons, "actions": actions})
            continue

        scenario_key = _scenario_key(dumped)
        if scenario_key in seen_scenarios:
            existing = valid[seen_scenarios[scenario_key]]
            duplicate_of = existing["case_key"]
            added_assertions, conflict = _merge_duplicate(existing, dumped)
            if conflict:
                entry = {
                    "case_key": dumped.get("case_key") or raw_key or f"TC-{index + 1:03d}",
                    "title": dumped.get("title", ""),
                    "category": dumped.get("category") or "positive",
                    "requirement_ids": list(dumped.get("requirement_ids") or []),
                    "reasons": [f"conflicting duplicate of {duplicate_of}: {conflict}"],
                }
                rejected.append(entry)
                audit_items.append({"index": index, "raw_case_key": raw_key, "raw": raw_item, "normalized": dumped, "status": "rejected", "reasons": entry["reasons"], "actions": actions})
                continue
            entry = {
                "case_key": dumped.get("case_key") or raw_key or f"TC-{index + 1:03d}",
                "title": dumped.get("title", ""),
                "duplicate_of": duplicate_of,
                "reason": "same core request/auth/state/expected-status scenario; requirement links and assertions merged",
                "merged_requirement_ids": list(dumped.get("requirement_ids") or []),
                "merged_assertions": added_assertions,
            }
            duplicates.append(entry)
            audit_items.append({"index": index, "raw_case_key": raw_key, "raw": raw_item, "normalized": dumped, "status": "deduplicated", "duplicate_of": duplicate_of, "merged_into": existing, "actions": actions})
            continue

        base_key = _unique_case_key(str(dumped.get("case_key") or raw_key or ""), used_keys, index + 1)
        dumped["case_key"] = base_key
        seen_scenarios[scenario_key] = len(valid)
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