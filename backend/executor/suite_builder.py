"""Turn persisted test-case dicts into a fully resolved executable suite."""
from __future__ import annotations

from typing import Any

from backend.executor.fixtures import FixtureError, resolve_placeholders
from backend.schemas.test_case import TestCase


def build_suite(
    cases: list[dict[str, Any]],
    placeholder_map: dict[str, str],
    default_headers: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    suite: list[dict[str, Any]] = []
    for raw in cases:
        case = TestCase.model_validate(raw)
        dumped = case.model_dump(by_alias=True)
        resolved_request = resolve_placeholders(dumped["request"], placeholder_map)
        resolved_expected = resolve_placeholders(dumped["expected"], placeholder_map)
        if default_headers:
            lowered = {str(k).lower() for k in (resolved_request.get("headers") or {})}
            merged = dict(resolved_request.get("headers") or {})
            for key, value in default_headers.items():
                if key.lower() not in lowered:
                    merged[key] = value
            resolved_request["headers"] = merged
        suite.append(
            {
                "case_key": case.case_key,
                "title": case.title,
                "request": resolved_request,
                "expected": resolved_expected,
            }
        )
    return suite


__all__ = ["build_suite", "FixtureError"]