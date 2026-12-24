"""Turn persisted test-case dicts into a fully resolved executable suite."""
from __future__ import annotations

from typing import Any

from backend.executor.fixtures import FixtureError, resolve_placeholders
from backend.executor.request_builder import RequestBuildError, render_path
from backend.schemas.test_case import TestCase


def build_suite(
    cases: list[dict[str, Any]],
    placeholder_map: dict[str, str],
    default_headers: dict[str, str] | None = None,
    errors: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build concrete requests; every path is rendered deterministically.

    When ``errors`` is provided, cases that cannot be built are appended there
    and skipped instead of failing the whole suite.
    """
    suite: list[dict[str, Any]] = []
    for raw in cases:
        case = TestCase.model_validate(raw)
        try:
            dumped = case.model_dump(by_alias=True)
            resolved_request = resolve_placeholders(dumped["request"], placeholder_map)
            resolved_expected = resolve_placeholders(dumped["expected"], placeholder_map)
            path_template = str(resolved_request.get("path") or "/")
            rendered_path = render_path(
                path_template,
                resolved_request.get("path_params") or {},
                case_key=case.case_key,
            )
            resolved_request["path"] = rendered_path
            resolved_request["path_template"] = path_template
            if default_headers:
                lowered = {str(k).lower() for k in (resolved_request.get("headers") or {})}
                merged = dict(resolved_request.get("headers") or {})
                for key, value in default_headers.items():
                    if key.lower() not in lowered:
                        merged[key] = value
                resolved_request["headers"] = merged
        except (RequestBuildError, FixtureError, ValueError) as exc:
            if errors is not None:
                errors.append({"case_key": case.case_key, "error": str(exc)})
                continue
            raise
        suite.append(
            {
                "case_key": case.case_key,
                "title": case.title,
                "request": resolved_request,
                "expected": resolved_expected,
            }
        )
    return suite


__all__ = ["build_suite", "FixtureError", "RequestBuildError"]