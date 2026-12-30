"""Models and read-only view builders shared by the core service facade."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.config import Settings
from backend.core.errors import CoreValidationError, ProjectNotFound
from backend.services import tasks as task_service
from backend.services.project_artifacts import load_approval


class ProjectCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200, description="Short project/test-plan name")
    requirement_text: str = Field(min_length=1, max_length=200_000, description="Requirement document content inline (not a local file path)")
    target_key: str | None = Field(default=None, max_length=120, description="mock_shop, gin_vue_admin or configured tgt:<id>")
    target_id: str | None = Field(default=None, max_length=64, description="Authorized configured target id")
    base_url: str | None = Field(default=None, max_length=500, description="Base URL override on an allowed host")
    model_override: str | None = Field(default=None, max_length=160, description="Optional built-in LLM override, e.g. cloud:deepseek-chat")


def require_project(project_id: str, settings: Settings) -> dict[str, Any]:
    if not project_id or not str(project_id).strip():
        raise CoreValidationError("project_id is required")
    task = task_service.get_task(str(project_id).strip())
    if task is None:
        raise ProjectNotFound(f"project {project_id} not found")
    return task


def compact_task(task: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "title",
        "status",
        "current_node",
        "target_key",
        "target_id",
        "target_name",
        "target_base_url",
        "model_name",
        "model_override",
        "error",
        "report_path",
        "token_in",
        "token_out",
        "trace_id",
        "trace_provider",
        "created_at",
        "updated_at",
        "finished_at",
    )
    return {key: task.get(key) for key in keys}


def effective_approval(
    settings: Settings,
    task_id: str,
    task: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Return the recorded approval regardless of whether it was created by Web/REST or MCP.

    The sidecar file is the richer audit record, but database/checkpoint approval
    state is authoritative for consistency across adapters (including legacy tasks
    approved before the sidecar was written from Web/REST).
    """
    sidecar = load_approval(settings, task_id)
    if sidecar and sidecar.get("approved_case_ids"):
        return sidecar
    task_data = task if task is not None else task_service.get_task(task_id)
    if not task_data or str(task_data.get("approval_status") or "") != "approved":
        return sidecar
    cases = task_service.list_cases(task_id)
    approved = [str(c["case_key"]) for c in cases if str(c.get("status") or "") == "approved"]
    rejected = [str(c["case_key"]) for c in cases if str(c.get("status") or "") == "rejected"]
    if not approved:
        return sidecar
    return {
        "task_id": task_id,
        "approved_case_ids": approved,
        "rejected_case_ids": rejected,
        "source": "database",
        "note": "",
        "approved_at": task_data.get("approved_at"),
    }


def approval_view(approval: dict[str, Any] | None) -> dict[str, Any]:
    if not approval:
        return {"recorded": False, "approved_count": 0, "approved_case_ids": [], "rejected_case_ids": []}
    return {
        "recorded": True,
        "approved_count": len(approval.get("approved_case_ids") or []),
        "approved_case_ids": approval.get("approved_case_ids") or [],
        "rejected_case_ids": approval.get("rejected_case_ids") or [],
        "source": approval.get("source"),
        "note": approval.get("note") or "",
        "approved_at": approval.get("approved_at"),
    }


def phase(
    task: dict[str, Any],
    analysis_job: dict[str, Any] | None,
    analysis_info: dict[str, Any] | None,
    approval: dict[str, Any] | None,
) -> str:
    status = str(task.get("status") or "created")
    if status == "created":
        if analysis_job and analysis_job.get("status") in {"queued", "running"}:
            return "analyzing_requirements"
        if analysis_job and analysis_job.get("status") in {"failed", "interrupted", "cancelled"} and not analysis_info:
            return "requirement_analysis_failed"
        if analysis_info:
            return "requirements_ready"
        return "draft"
    if status == "waiting_review":
        if approval and approval.get("approved_case_ids"):
            return "approved_awaiting_run"
        return "awaiting_approval"
    return status


def next_actions(phase_name: str, task: dict[str, Any]) -> list[str]:
    if phase_name == "draft":
        return [
            "Call analyze_requirements(project_id) to extract requirements first, or call generate_test_cases(project_id) to run the full design workflow.",
            "Optional: call analyze_api_contract(project_id=...) to inspect target operations and readiness.",
        ]
    if phase_name == "analyzing_requirements":
        return ["Poll get_project_status(project_id) until requirement_analysis.job.status is completed or failed."]
    if phase_name == "requirement_analysis_failed":
        return ["Inspect requirement_analysis.job.error and retry analyze_requirements(project_id, refresh=true)."]
    if phase_name == "requirements_ready":
        return ["Call generate_test_cases(project_id)."]
    if phase_name == "running":
        return ["Poll get_project_status(project_id) until phase becomes awaiting_approval, completed or failed."]
    if phase_name == "awaiting_approval":
        return [
            "Call get_generated_cases(project_id), show the cases to the user and explain coverage/review findings.",
            "Only after explicit user approval call approve_test_cases(project_id, confirmed=true, case_keys=[...]) or approve_all=true.",
        ]
    if phase_name == "approved_awaiting_run":
        return ["Call run_api_tests(project_id)."]
    if phase_name == "completed":
        return ["Call get_test_report(project_id) to retrieve execution results, defects and the report."]
    if phase_name == "cancelled":
        return ["Task was cancelled. Call retry_project_task(project_id) to resume or restart it if needed."]
    if phase_name == "failed" or phase_name == "interrupted":
        return [
            f"Inspect task error: {str(task.get('error') or 'unknown error')[:300]}",
            "Fix requirement/target/environment and call retry_project_task(project_id) to resume or restart safely; interrupted work is never replayed automatically.",
        ]
    return []


def analysis_response(project_id: str, job: dict[str, Any], settings: Settings, *, cached: bool = False) -> dict[str, Any]:
    status = str(job.get("status") or "unknown")
    payload: dict[str, Any] = {
        "status": status,
        "project_id": project_id,
        "operation": "analyze_requirements",
        "job_id": job.get("job_id") or job.get("id"),
        "cached": cached,
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "error": job.get("error"),
        "requirements_count": job.get("requirements_count"),
        "runtime": job.get("runtime"),
        "model": job.get("model"),
    }
    if status == "completed":
        payload["requirements"] = task_service.list_requirements(project_id)
        payload["summary"] = job.get("summary") or ""
        payload["next_actions"] = ["Call generate_test_cases(project_id)."]
    elif status in {"queued", "running"}:
        payload["next_actions"] = ["Poll get_project_status(project_id) until requirement_analysis.job.status is completed or failed."]
    else:
        payload["next_actions"] = ["Inspect error, fix the requirement text or runtime configuration, then call analyze_requirements(project_id, refresh=true)."]
    return payload