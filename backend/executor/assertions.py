"""Assertion evaluator for generated test cases (whitelisted operators only).

Supported JSONPath subset (kept intentionally small and deterministic so both
small local models and cloud models can use it reliably):

    $                     root value
    $.a.b                 object fields
    $.items[0].status     list index (object or root)
    $[0].id               index into a root JSON array
    $.items[]             list value itself
    $[].id / $[0].tags[]  projection over array items (returns a list)

Unsupported syntax (recursive descent, wildcards, filters) is rejected by the
upstream Validator so a malformed path is never sent to the executor.
"""
from __future__ import annotations

import re
from typing import Any

from backend.schemas.test_case import ALLOWED_ASSERTION_OPS
from backend.security.redaction import is_sensitive_key, redact_secrets

_KEY_RE = re.compile(r"[A-Za-z0-9_-]+")


def _parse_path(path: str) -> list[tuple[str, Any]] | None:
    if not path or not path.startswith("$"):
        return None
    segments: list[tuple[str, Any]] = []
    i = 1
    length = len(path)
    while i < length:
        ch = path[i]
        if ch == ".":
            i += 1
            match = _KEY_RE.match(path, i)
            if not match:
                return None
            segments.append(("key", match.group(0)))
            i = match.end()
        elif ch == "[":
            end = path.find("]", i + 1)
            if end == -1:
                return None
            token = path[i + 1:end]
            if token == "":
                segments.append(("all", None))
            elif token.isdigit():
                segments.append(("index", int(token)))
            else:
                return None
            i = end + 1
        else:
            return None
    return segments


def _walk(value: Any, segments: list[tuple[str, Any]]) -> tuple[bool, Any]:
    if not segments:
        return True, value
    kind, arg = segments[0]
    rest = segments[1:]
    if kind == "key":
        if not isinstance(value, dict) or arg not in value:
            return False, None
        return _walk(value[arg], rest)
    if kind == "index":
        if not isinstance(value, list) or arg >= len(value):
            return False, None
        return _walk(value[arg], rest)
    # kind == "all"
    if not isinstance(value, list):
        return False, None
    if not rest:
        return True, value
    projected: list[Any] = []
    for item in value:
        ok, resolved = _walk(item, rest)
        if not ok:
            return False, None
        projected.append(resolved)
    return True, projected


def is_valid_json_path(path: str) -> bool:
    """True when *path* is inside the supported JSONPath subset."""
    return isinstance(path, str) and _parse_path(path) is not None


def get_json_path(data: Any, path: str) -> tuple[bool, Any]:
    """Resolve the supported JSONPath subset; return ``(found, value)``."""
    segments = _parse_path(path)
    if segments is None:
        return False, None
    return _walk(data, segments)


def _short(value: Any, limit: int = 120) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "..."


def _sensitive_path(path: str) -> bool:
    tokens = re.findall(r"[A-Za-z0-9_-]+", str(path or ""))
    return any(is_sensitive_key(token) for token in tokens)


def _safe_short(value: Any, *, sensitive: bool, limit: int = 120) -> str:
    if sensitive and value not in (None, ""):
        return "'***'"
    return redact_secrets(_short(value, limit=limit))


def _type_matches(actual: Any, expected: Any) -> bool:
    expected_name = str(expected or "").strip().lower()
    if expected_name in {"object", "dict", "map"}:
        return isinstance(actual, dict)
    if expected_name in {"array", "list"}:
        return isinstance(actual, list)
    if expected_name in {"string", "str"}:
        return isinstance(actual, str)
    if expected_name in {"integer", "int"}:
        return isinstance(actual, int) and not isinstance(actual, bool)
    if expected_name in {"number", "float"}:
        return isinstance(actual, (int, float)) and not isinstance(actual, bool)
    if expected_name in {"boolean", "bool"}:
        return isinstance(actual, bool)
    if expected_name in {"null", "none"}:
        return actual is None
    return False


def evaluate_assertion(payload: Any, assertion: dict[str, Any]) -> str | None:
    """Return an error message, or None when the assertion passes."""
    path = assertion.get("path", "$")
    op = assertion.get("op")
    expected = assertion.get("value")
    if op not in ALLOWED_ASSERTION_OPS:
        return f"unsupported assertion operator: {op!r}"

    found, actual = get_json_path(payload, path)
    sensitive = _sensitive_path(path)
    if op == "exists":
        return None if found else f"assertion failed: {path} expected to exist"
    if op == "not_exists":
        return None if not found else f"assertion failed: {path} expected to be absent, got {_safe_short(actual, sensitive=sensitive)}"
    if not found:
        return f"assertion failed: path {path} not found in response"

    try:
        if op == "eq":
            ok = actual == expected and not (isinstance(actual, bool) != isinstance(expected, bool))
        elif op == "ne":
            ok = actual != expected
        elif op == "in":
            ok = isinstance(expected, (list, tuple, set, str, dict)) and actual in expected
        elif op == "contains":
            ok = isinstance(actual, (str, list, dict)) and expected in actual
        elif op == "gte":
            ok = float(actual) >= float(expected)
        elif op == "lte":
            ok = float(actual) <= float(expected)
        elif op == "type":
            ok = _type_matches(actual, expected)
        elif op == "min_length":
            ok = isinstance(actual, (str, list, dict)) and len(actual) >= int(expected)
        elif op == "max_length":
            ok = isinstance(actual, (str, list, dict)) and len(actual) <= int(expected)
        elif op == "matches":
            ok = isinstance(actual, str) and isinstance(expected, str) and re.search(expected, actual) is not None
        else:  # pragma: no cover - guarded above
            ok = False
    except (TypeError, ValueError, re.error) as exc:
        if sensitive:
            return f"assertion error at {path} ({op}): invalid value for a sensitive field"
        return f"assertion error at {path} ({op}): {redact_secrets(str(exc))}"

    if ok:
        return None
    return (
        f"assertion failed at {path}: expected {op} {_safe_short(expected, sensitive=sensitive)}, "
        f"got {_safe_short(actual, sensitive=sensitive)}"
    )


def evaluate_assertions(payload: Any, assertions: list[dict[str, Any]]) -> str | None:
    for assertion in assertions or []:
        message = evaluate_assertion(payload, assertion)
        if message:
            return message
    return None