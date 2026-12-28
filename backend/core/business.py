"""Core facade wrappers for business understanding (REST/MCP share the same service)."""
from __future__ import annotations

from typing import Any

from backend.config import Settings, get_settings
from backend.core.errors import ConfirmationRequired, CoreValidationError
from backend.core.views import require_project
from backend.services import business as business_service


def business_brief(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    data = business_service.get_business_analysis(project_id, settings or get_settings())
    if not data.get("available"):
        return {"available": False}
    return {
        "available": True,
        "summary": data.get("summary") or "",
        "source": data.get("source") or "",
        "confirmation_summary": data.get("confirmation_summary") or {},
        "coverage": (data.get("coverage") or {}).get("summary") or {},
        "next_actions": data.get("next_actions") or [],
    }


def get_business_understanding(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    """Read persisted entities/rules/transitions/actions/scenarios plus live coverage."""
    settings = settings or get_settings()
    require_project(project_id, settings)
    return business_service.get_business_analysis(project_id, settings)


def confirm_business_items(
    project_id: str,
    *,
    rule_ids: list[str] | None = None,
    transition_ids: list[str] | None = None,
    scenario_ids: list[str] | None = None,
    confirm_all: bool = False,
    confirmed: bool = False,
    note: str = "",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Record explicit user confirmation for extracted business items (MCP callers only)."""
    settings = settings or get_settings()
    require_project(project_id, settings)
    if confirmed is not True:
        raise ConfirmationRequired(
            "explicit confirmed=true is required to confirm business items; ask the user which rule/scenario/transition IDs they approve."
        )
    try:
        result = business_service.confirm_business_items(
            project_id,
            rule_ids=rule_ids,
            transition_ids=transition_ids,
            scenario_ids=scenario_ids,
            confirm_all=confirm_all,
            confirmed=True,
            note=note,
            confirmed_by="mcp",
            settings=settings,
        )
    except ValueError as exc:
        raise CoreValidationError(str(exc)) from exc
    return {
        **result,
        "status": "ok",
        "project_id": project_id,
        "next_actions": ["Call get_generated_cases(project_id) or get_test_report(project_id) to see updated confirmation and coverage."],
    }