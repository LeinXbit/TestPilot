"""Turn persisted test-case dicts into a fully resolved executable suite."""
from __future__ import annotations

import hashlib
import re
from typing import Any

from backend.executor.fixtures import FixtureError, resolve_placeholders
from backend.executor.request_builder import RequestBuildError, render_path
from backend.schemas.test_case import TestCase

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_STEP_REF_RE = re.compile(r"\{\{steps\.[A-Za-z_][A-Za-z0-9_-]*\.[A-Za-z_][A-Za-z0-9_]*\}\}")
_STEP_REF_FULL_RE = re.compile(r"^\{\{steps\.[A-Za-z_][A-Za-z0-9_-]*\.[A-Za-z_][A-Za-z0-9_]*\}\}$")


def _coerce_scalar(value: Any, kind: str) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return value
    try:
        if kind == "integer":
            return int(text)
        if kind == "number":
            return float(text)
        if kind == "boolean":
            lowered = text.lower()
            if lowered in {"true", "false"}:
                return lowered == "true"
    except ValueError:
        return value
    return value


def _apply_assertion_coercions(original_expected: dict[str, Any], resolved_expected: dict[str, Any]) -> None:
    original_assertions = original_expected.get("json_assertions") or []
    resolved_assertions = resolved_expected.get("json_assertions") or []
    for original, resolved in zip(original_assertions, resolved_assertions):
        if not isinstance(original, dict) or not isinstance(resolved, dict):
            continue
        coerce = original.get("coerce")
        if coerce:
            resolved["value"] = _coerce_scalar(resolved.get("value"), str(coerce))
        resolved.pop("coerce", None)


def _merge_default_headers(request: dict[str, Any], default_headers: dict[str, str] | None) -> None:
    if not default_headers:
        return
    lowered = {str(k).lower() for k in (request.get("headers") or {})}
    merged = dict(request.get("headers") or {})
    for key, value in default_headers.items():
        if key.lower() not in lowered:
            merged[key] = value
    request["headers"] = merged


def _apply_idempotency_header(
    request: dict[str, Any],
    idempotency_header: str | None,
    idempotency_scope: str,
    case_key: str,
    path_template: str,
    step_id: str = "",
) -> None:
    if not idempotency_header or str(request.get("method") or "").upper() not in WRITE_METHODS:
        return
    headers_now = request.get("headers") or {}
    if any(str(k).lower() == idempotency_header.lower() for k in headers_now):
        return
    identity = f"{idempotency_scope}:{case_key}:{step_id}:{request.get('method')}:{path_template}" if step_id else f"{idempotency_scope}:{case_key}:{request.get('method')}:{path_template}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    headers_now[idempotency_header] = f"tp-{digest}"
    request["headers"] = headers_now


def _build_step(
    raw_step: dict[str, Any],
    placeholder_map: dict[str, str],
    default_headers: dict[str, str] | None,
    idempotency_header: str | None,
    idempotency_scope: str,
    case_key: str,
) -> dict[str, Any]:
    step_id = str(raw_step.get("step_id") or "")
    resolved_request = resolve_placeholders(raw_step["request"], placeholder_map)
    resolved_expected = resolve_placeholders(raw_step["expected"], placeholder_map)
    _apply_assertion_coercions(raw_step["expected"], resolved_expected)
    path_template = str(resolved_request.get("path") or "/")
    # Validate path/template structure now without resolving runtime step variables.
    for token in re.findall(r"\{\{[^{}]+\}\}", path_template):
        if not _STEP_REF_FULL_RE.match(token):
            raise FixtureError(f"unresolved path placeholder in step {step_id}: {token}")
    preview_params = {
        key: (_STEP_REF_RE.sub("X", str(value)) if isinstance(value, str) else value)
        for key, value in (resolved_request.get("path_params") or {}).items()
    }
    preview_path = _STEP_REF_RE.sub("X", path_template)
    render_path(preview_path, preview_params, case_key=case_key)
    _merge_default_headers(resolved_request, default_headers)
    _apply_idempotency_header(
        resolved_request,
        idempotency_header,
        idempotency_scope,
        case_key,
        path_template,
        step_id=step_id,
    )
    return {
        "step_id": step_id,
        "title": raw_step.get("title") or step_id,
        "depends_on": raw_step.get("depends_on"),
        "extract": raw_step.get("extract") or [],
        "request": resolved_request,
        "expected": resolved_expected,
    }


def build_suite(
    cases: list[dict[str, Any]],
    placeholder_map: dict[str, str],
    default_headers: dict[str, str] | None = None,
    errors: list[dict[str, Any]] | None = None,
    idempotency_header: str | None = None,
    idempotency_scope: str = "",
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
            if case.steps:
                steps = [
                    _build_step(
                        step,
                        placeholder_map,
                        default_headers,
                        idempotency_header,
                        idempotency_scope,
                        case.case_key,
                    )
                    for step in dumped.get("steps") or []
                ]
                suite.append(
                    {
                        "case_key": case.case_key,
                        "title": case.title,
                        "steps": steps,
                    }
                )
                continue
            resolved_request = resolve_placeholders(dumped["request"], placeholder_map)
            resolved_expected = resolve_placeholders(dumped["expected"], placeholder_map)
            _apply_assertion_coercions(dumped["expected"], resolved_expected)
            path_template = str(resolved_request.get("path") or "/")
            rendered_path = render_path(
                path_template,
                resolved_request.get("path_params") or {},
                case_key=case.case_key,
            )
            resolved_request["path"] = rendered_path
            resolved_request["path_template"] = path_template
            _merge_default_headers(resolved_request, default_headers)
            _apply_idempotency_header(
                resolved_request,
                idempotency_header,
                idempotency_scope,
                case.case_key,
                path_template,
            )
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