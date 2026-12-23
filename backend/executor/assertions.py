"""Assertion evaluator for generated test cases (whitelisted operators only)."""
from __future__ import annotations

import re
from typing import Any

from backend.schemas.test_case import ALLOWED_ASSERTION_OPS

_INDEX_RE = re.compile(r"^([^\[\]]+)\[(\d+)\]$")


def get_json_path(data: Any, path: str) -> tuple[bool, Any]:
    """Very small JSONPath subset: ``$``, ``$.a.b``, ``$.items[0].status``."""
    if not path or not path.startswith("$"):
        return False, None
    if path == "$":
        return True, data
    current = data
    for raw_part in path[2:].split("."):
        if raw_part == "":
            return False, None
        match = _INDEX_RE.match(raw_part)
        if match:
            key, index = match.group(1), int(match.group(2))
            if not isinstance(current, dict) or key not in current:
                return False, None
            current = current[key]
            if not isinstance(current, list) or index >= len(current):
                return False, None
            current = current[index]
        else:
            key = raw_part[:-2] if raw_part.endswith("[]") else raw_part
            if not isinstance(current, dict) or key not in current:
                return False, None
            current = current[key]
            if raw_part.endswith("[]") and not isinstance(current, list):
                return False, None
    return True, current


def _short(value: Any, limit: int = 120) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "..."


def evaluate_assertion(payload: Any, assertion: dict[str, Any]) -> str | None:
    """Return an error message, or None when the assertion passes."""
    path = assertion.get("path", "$")
    op = assertion.get("op")
    expected = assertion.get("value")
    if op not in ALLOWED_ASSERTION_OPS:
        return f"unsupported assertion operator: {op!r}"

    found, actual = get_json_path(payload, path)
    if op == "exists":
        return None if found else f"assertion failed: {path} expected to exist"
    if op == "not_exists":
        return None if not found else f"assertion failed: {path} expected to be absent, got {_short(actual)}"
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
        else:  # pragma: no cover - guarded above
            ok = False
    except (TypeError, ValueError) as exc:
        return f"assertion error at {path} ({op}): {exc}"

    if ok:
        return None
    return f"assertion failed at {path}: expected {op} {_short(expected)}, got {_short(actual)}"


def evaluate_assertions(payload: Any, assertions: list[dict[str, Any]]) -> str | None:
    for assertion in assertions or []:
        message = evaluate_assertion(payload, assertion)
        if message:
            return message
    return None