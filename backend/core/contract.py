"""API contract inspection for projects and built-in targets."""
from __future__ import annotations

from typing import Any

from backend.config import Settings, get_settings
from backend.core.errors import CoreError, CoreValidationError
from backend.core.views import require_project
from backend.services.target_access import TargetAccessError, resolve_task_target
from backend.services.targets import inspect_target


def analyze_contract(
    project_id: str | None = None,
    target_key: str | None = None,
    *,
    include_readiness: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    task: dict[str, Any] | None = None
    base_url = ""
    if project_id:
        task = require_project(project_id, settings)
        target_key = str(task.get("target_key") or "")
        base_url = str(task.get("target_base_url") or "")
    elif not target_key:
        raise CoreValidationError("provide project_id or target_key")
    key = str(target_key)
    try:
        resolved = resolve_task_target(target_key=key, settings=settings)
        adapter = resolved.adapter
        profile = adapter.profile(settings)
    except TargetAccessError as exc:
        raise CoreValidationError(str(exc)) from exc
    except ValueError as exc:
        raise CoreValidationError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise CoreError(f"failed to analyze API contract for {key}: {exc}") from exc

    raw_endpoints = list(profile.get("endpoints") or [])
    operations = [
        {
            "method": str(ep.get("method") or "GET").upper(),
            "path": str(ep.get("path") or ""),
            "description": str(ep.get("description") or "")[:240],
            "auth": str(ep.get("auth") or "none"),
            "safe_mutating": bool(ep.get("safe_mutating")),
            "request_body": ep.get("request_body"),
            "request_body_schema": ep.get("request_body_schema"),
            "request_body_required": list(ep.get("request_body_required") or []),
            "query_params": list(ep.get("query_params") or []),
            "success": str(ep.get("success") or "")[:240],
            "response_schema": ep.get("response_schema"),
            "errors": list(ep.get("errors") or [])[:12],
            "idempotency_header": str(ep.get("idempotency_header") or ""),
        }
        for ep in raw_endpoints[:200]
    ]
    response: dict[str, Any] = {
        "status": "ok",
        "project_id": project_id,
        "target_key": key,
        "name": profile.get("name") or key,
        "description": str(profile.get("description") or "")[:500],
        "base_url": base_url or profile.get("default_base_url") or adapter.default_base_url,
        "auth": {
            "scheme": profile.get("auth_scheme"),
            "header": profile.get("auth_header"),
            "location": profile.get("auth_location"),
            "name": profile.get("auth_name"),
        },
        "operation_count": len(raw_endpoints),
        "operations": operations,
        "fixtures": [
            {"placeholder": f.get("placeholder"), "meaning": f.get("meaning")}
            for f in (profile.get("fixtures") or [])[:80]
        ],
        "error_codes": list(profile.get("error_codes") or [])[:80],
        "discovery": profile.get("discovery") or {},
    }
    if include_readiness:
        try:
            readiness = inspect_target(key, settings)
            response["readiness"] = {
                "ready": readiness.get("ready"),
                "blocking_reasons": readiness.get("blocking_reasons") or [],
                "checks": [
                    {"id": c.get("id"), "status": c.get("status"), "detail": str(c.get("detail") or "")[:240], "blocking": c.get("blocking")}
                    for c in (readiness.get("checks") or [])
                ],
            }
        except Exception as exc:  # noqa: BLE001
            response["readiness"] = {"ready": False, "blocking_reasons": [f"readiness check failed: {exc}"], "checks": []}
    return response