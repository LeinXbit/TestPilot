"""Turn persisted test-case dicts into a fully resolved executable suite."""
from __future__ import annotations

from typing import Any

from backend.executor.fixtures import FixtureError, resolve_placeholders
from backend.schemas.test_case import TestCase


def build_suite(cases: list[dict[str, Any]], placeholder_map: dict[str, str]) -> list[dict[str, Any]]:
    suite: list[dict[str, Any]] = []
    for raw in cases:
        case = TestCase.model_validate(raw)
        dumped = case.model_dump(by_alias=True)
        resolved_request = resolve_placeholders(dumped["request"], placeholder_map)
        resolved_expected = resolve_placeholders(dumped["expected"], placeholder_map)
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