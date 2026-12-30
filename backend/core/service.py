"""Application core service facade shared by MCP tools (and available to REST/UI adapters).

The existing FastAPI routes remain thin adapters over the same services, LangGraph
workflow, database and executor.  This module adds the higher-level orchestration
needed by the plugin/MCP product surface without changing workflow semantics:
projects are task-backed test workspaces, generation and execution run in bounded
background workers, human approval is persisted and required before execution.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings
from backend.core import job_control, state
from backend.core.workers import design_worker as _design_worker
from backend.core.workers import run_worker as _run_worker
from backend.core.business import business_brief, confirm_business_items, get_business_understanding
from backend.core.contract import analyze_contract
from backend.core.errors import (
    ApprovalConflict,
    ApprovalRequired,
    ConfirmationRequired,
    CoreError,
    CoreValidationError,
    InvalidOperation,
    ProjectNotFound,
)
from backend.core.reporting import get_test_report
from backend.core.requirements import analyze_requirements, analysis_job_view, analysis_running
from backend.core.views import (
    ProjectCreateInput,
    analysis_response,
    approval_view,
    compact_task,
    effective_approval,
    next_actions,
    phase,
    require_project,
)
from backend.database.models import utcnow
from backend.database.session import init_db
from backend.graph.runner import ApprovalConflictError, approve_task, run_task
from backend.graph.workflow import build_graph
from backend.rag.ingest import ensure_kb_indexed
from backend.schemas.task import TaskCreate
from backend.services import tasks as task_service
from backend.services.events import log_event, update_task
from backend.services.jobs import (
    ActiveJobExists,
    create_job,
    finish_job,
    latest_active_job,
    latest_job,
    list_jobs,
    monitor_job,
    reconcile_job_if_stale,
    request_cancel,
)
from backend.services.task_state import (
    APPROVABLE_TASK_STATUSES,
    RETRYABLE_TASK_STATUSES,
    can_cancel,
    transition_task,
)
from backend.services.project_artifacts import (
    load_analysis_job,
    load_approval,
    requirement_analysis_info,
    save_approval,
)

logger = logging.getLogger(__name__)

# Backwards-compatible aliases so internal workers/tests keep one shared registry.
_LOCK = state.LOCK
_ANALYSIS_THREADS = state.ANALYSIS_THREADS
_DESIGN_THREADS = state.DESIGN_THREADS
_RUN_THREADS = state.RUN_THREADS
_require_project = require_project
_analysis_job_view = analysis_job_view
_analysis_running = analysis_running
_compact_task = compact_task
_approval_view = approval_view
_phase = phase
_next_actions = next_actions
_analysis_response = analysis_response

# -------------------------------------------------------------- project CRUD
def create_task(payload: TaskCreate, settings: Settings | None = None, *, source: str = "core") -> dict[str, Any]:
    """Shared project/task creation used by the MCP and REST entrypoints."""
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    try:
        task = task_service.create_task(payload, settings)
    except ValueError as exc:
        raise CoreValidationError(str(exc)) from exc
    try:
        log_event(
            task["id"],
            "core",
            "task_created",
            {"source": source, "target_key": task.get("target_key"), "auto_approve": bool(payload.auto_approve)},
        )
    except Exception:  # noqa: BLE001 - event logging is best-effort
        logger.debug("task_created event failed", exc_info=True)
    return {**task, "source": source}


def create_project(payload: ProjectCreateInput, settings: Settings | None = None, *, source: str = "mcp") -> dict[str, Any]:
    settings = settings or get_settings()
    task_payload = TaskCreate(
        title=payload.name.strip(),
        requirement_text=payload.requirement_text,
        target_key=(payload.target_key or "").strip() or None,
        target_id=(payload.target_id or "").strip() or None,
        target_base_url=(payload.base_url or "").strip() or None,
        model_override=(payload.model_override or "").strip() or None,
        auto_approve=False,
    )
    task = create_task(task_payload, settings, source=source)
    return {
        "status": "ok",
        "project_id": task["id"],
        "task_id": task["id"],
        "project": _compact_task(task),
        "approval_policy": "human approval is required before any execution; MCP tools never auto-approve",
        "next_actions": [
            "Optional: call analyze_api_contract(project_id=...) to inspect the target contract.",
            "Call analyze_requirements(project_id) or generate_test_cases(project_id).",
        ],
    }


def get_project_status(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    task = _require_project(project_id, settings)
    active_job = latest_active_job(project_id)
    if active_job is not None:
        active_job = reconcile_job_if_stale(active_job, settings)
        if active_job.get("status") not in {"queued", "running"}:
            task = _require_project(project_id, settings)
    analysis_job = _analysis_job_view(project_id, settings)
    analysis_info = requirement_analysis_info(settings, project_id)
    approval = effective_approval(settings, project_id, task)
    phase = _phase(task, analysis_job, analysis_info, approval)
    requirements = task_service.list_requirements(project_id)
    report_path = task.get("report_path")
    return {
        "status": "ok",
        "project_id": project_id,
        "phase": phase,
        "task": _compact_task(task),
        "active_job": active_job,
        "stats": task.get("stats") or {},
        "requirement_analysis": {
            "available": bool(analysis_info),
            **(analysis_info or {}),
            "job": analysis_job,
        },
        "requirements": requirements,
        "approval": _approval_view(approval),
        "cases_count": int((task.get("stats") or {}).get("cases_total") or 0),
        "business_understanding": business_brief(project_id, settings),
        "report_ready": bool(report_path and Path(report_path).exists()),
        "next_actions": _next_actions(phase, task),
    }


# ---------------------------------------------------------- contract analysis
# ------------------------------------------------------- requirement analysis
# ----------------------------------------------------------- test case design
def generate_test_cases(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        status = str(task.get("status") or "created")
        if _analysis_running(project_id, settings):
            raise InvalidOperation("requirement analysis is still running; poll get_project_status before generate_test_cases")
        active = latest_active_job(project_id)
        if active is not None:
            active = reconcile_job_if_stale(active, settings)
            if active.get("status") in {"queued", "running"}:
                return {
                    "status": "running",
                    "project_id": project_id,
                    "operation": "generate_test_cases",
                    "job_id": active["id"],
                    "message": "generation is already running",
                    "next_actions": ["Poll get_project_status(project_id) until waiting_review, completed or failed."],
                }
            task = _require_project(project_id, settings)
            status = str(task.get("status") or "created")
        if status == "running":
            return {
                "status": "running",
                "project_id": project_id,
                "operation": "generate_test_cases",
                "message": "generation is already running",
                "next_actions": ["Poll get_project_status(project_id) until waiting_review, completed or failed."],
            }
        if status in {"waiting_review", "completed"}:
            return {
                "status": status,
                "project_id": project_id,
                "operation": "generate_test_cases",
                "message": "test cases are already generated for this project",
                "next_actions": _next_actions(_phase(task, load_analysis_job(settings, project_id), requirement_analysis_info(settings, project_id), effective_approval(settings, project_id, task)), task),
            }
        try:
            ensure_kb_indexed(settings)
        except Exception:  # noqa: BLE001 - knowledge indexing failure should not block generation
            logger.debug("KB indexing warning", exc_info=True)
        moved = transition_task(
            project_id,
            "running",
            allowed_from={"created", "failed", "cancelled", "interrupted"},
            error=None,
            current_node="load_context",
            finished_at=None,
        )
        if not moved:
            raced = latest_active_job(project_id)
            if raced is not None and raced.get("status") in {"queued", "running"}:
                return {
                    "status": "running",
                    "project_id": project_id,
                    "operation": "generate_test_cases",
                    "job_id": raced["id"],
                    "message": "generation is already running",
                    "next_actions": ["Poll get_project_status(project_id) until waiting_review, completed or failed."],
                }
            raise InvalidOperation("project status changed concurrently; refresh and retry")
        try:
            job_record = create_job(project_id, "design", payload={"source": "mcp"}, settings=settings)
        except ActiveJobExists as exc:
            existing = exc.existing or {}
            return {
                "status": "running",
                "project_id": project_id,
                "operation": "generate_test_cases",
                "job_id": existing.get("id"),
                "message": "generation is already running",
                "next_actions": ["Poll get_project_status(project_id) until waiting_review, completed or failed."],
            }
        try:
            log_event(project_id, "mcp", "generation_requested", {"source": "mcp", "job_id": job_record["id"]})
        except Exception:  # noqa: BLE001
            pass
        thread = threading.Thread(
            target=_design_worker,
            args=(job_record["id"], project_id, settings),
            daemon=True,
            name=f"testpilot-design-{project_id[:8]}",
        )
        _DESIGN_THREADS[project_id] = thread
        thread.start()
        return {
            "status": "running",
            "project_id": project_id,
            "operation": "generate_test_cases",
            "job_id": job_record["id"],
            "message": "design workflow started; it will pause at the human approval gate",
            "next_actions": [
                "Poll get_project_status(project_id) until phase=awaiting_approval (or failed).",
                "Then call get_generated_cases(project_id) and ask the user to approve before execution.",
            ],
        }


def get_generated_cases(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    task = _require_project(project_id, settings)
    cases = task_service.list_cases(project_id)
    review_event = task_service.latest_event(project_id, "review_result")
    review: dict[str, Any] = {}
    if review_event and isinstance(review_event.get("payload"), dict):
        payload = review_event["payload"]
        issues = payload.get("issues") or []
        review = {
            "verdict": payload.get("verdict"),
            "score": payload.get("score"),
            "summary": str(payload.get("summary") or "")[:600],
            "source": payload.get("source"),
            "missing_requirement_ids": payload.get("missing_requirement_ids") or [],
            "blocking_issues": [
                {"case_key": i.get("case_key"), "severity": i.get("severity"), "issue": str(i.get("issue") or "")[:240]}
                for i in issues
                if isinstance(i, dict) and not i.get("advisory")
            ][:10],
            "advisory_issue_count": sum(1 for i in issues if isinstance(i, dict) and i.get("advisory")),
            "coverage": payload.get("coverage") or {},
            "validation": payload.get("validation") or {},
        }
    approval = effective_approval(settings, project_id, task)
    analysis_job = _analysis_job_view(project_id, settings)
    analysis_info = requirement_analysis_info(settings, project_id)
    phase = _phase(task, analysis_job, analysis_info, approval)
    return {
        "status": "ok",
        "project_id": project_id,
        "phase": phase,
        "task_status": task.get("status"),
        "current_node": task.get("current_node"),
        "error": task.get("error"),
        "cases_count": len(cases),
        "cases": cases,
        "stats": task.get("stats") or {},
        "business_understanding": business_brief(project_id, settings),
        "review": review,
        "approval": _approval_view(approval),
        "next_actions": _next_actions(phase, task),
    }


# --------------------------------------------------------------- human approval
def approve_cases(
    project_id: str,
    *,
    case_keys: list[str] | None = None,
    approve_all: bool = False,
    confirmed: bool = False,
    note: str = "",
    source: str = "mcp",
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    if not confirmed:
        raise ConfirmationRequired(
            "confirmed=true is required. Present the generated cases to the user and only approve after the user explicitly confirms."
        )
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        if task.get("status") != "waiting_review":
            raise InvalidOperation(
                f"project status is {task.get('status')}; only a project waiting_review can be approved"
            )
        existing = effective_approval(settings, project_id, task)
        if existing and existing.get("approved_case_ids"):
            return {
                "status": "already_approved",
                "project_id": project_id,
                "phase": "approved_awaiting_run",
                "approved_case_ids": existing.get("approved_case_ids") or [],
                "rejected_case_ids": existing.get("rejected_case_ids") or [],
                "approval": _approval_view(existing),
                "next_actions": ["Call run_api_tests(project_id)."],
            }
        all_keys = [c["case_key"] for c in task_service.list_cases(project_id)]
        if not all_keys:
            raise InvalidOperation("project has no generated cases to approve")
        if approve_all:
            selected = list(all_keys)
        else:
            requested = list(dict.fromkeys(case_keys or []))
            if not requested:
                raise CoreValidationError("provide case_keys to approve, or set approve_all=true")
            unknown = [key for key in requested if key not in set(all_keys)]
            if unknown:
                raise CoreValidationError(f"unknown case keys: {', '.join(unknown)}")
            selected = requested
        try:
            approved = approve_task(
                project_id,
                approved_case_ids=selected,
                approve_all=bool(approve_all),
                settings=settings,
                source=source,
                note=note,
            )
        except ApprovalConflictError as exc:
            raise ApprovalConflict(str(exc)) from exc
        except ValueError as exc:
            raise CoreValidationError(str(exc)) from exc
        if not approved:
            raise CoreValidationError("at least one case must be approved")
        approved_set = set(approved)
        rejected = [key for key in all_keys if key not in approved_set]
        approval = effective_approval(settings, project_id)
        if not approval or approval.get("approved_case_ids") != approved:
            approval = save_approval(
                settings,
                project_id,
                approved_case_ids=approved,
                rejected_case_ids=rejected,
                source=source,
                note=note,
            )
        try:
            log_event(
                project_id,
                "mcp",
                "approval_recorded",
                {
                    "approved_count": len(approved),
                    "rejected_count": len(rejected),
                    "source": source,
                    "note": (note or "")[:200],
                },
            )
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": "approved",
            "project_id": project_id,
            "phase": "approved_awaiting_run",
            "task_status": task.get("status"),
            "approved_case_ids": approved,
            "rejected_case_ids": rejected,
            "approval": _approval_view(approval),
            "next_actions": ["Call run_api_tests(project_id) to execute the approved cases."],
        }


# -------------------------------------------------------------------- execution
def run_api_tests(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        status = str(task.get("status") or "")
        active = latest_active_job(project_id)
        if active is not None:
            active = reconcile_job_if_stale(active, settings)
            if active.get("status") in {"queued", "running"}:
                return {
                    "status": "running",
                    "project_id": project_id,
                    "operation": "run_api_tests",
                    "job_id": active["id"],
                    "message": "execution is already running",
                    "next_actions": ["Poll get_project_status(project_id) until completed or failed."],
                }
            task = _require_project(project_id, settings)
            status = str(task.get("status") or "")
        if status == "completed":
            return {
                "status": "completed",
                "project_id": project_id,
                "already_completed": True,
                "next_actions": ["Call get_test_report(project_id)."],
            }
        if status == "running":
            return {
                "status": "running",
                "project_id": project_id,
                "operation": "run_api_tests",
                "message": "execution is already running",
                "next_actions": ["Poll get_project_status(project_id) until completed or failed."],
            }
        if status != "waiting_review":
            raise InvalidOperation(
                f"project status is {status}; generate_test_cases and wait for waiting_review before execution"
            )
        approval = effective_approval(settings, project_id, task)
        if not approval or not approval.get("approved_case_ids"):
            raise ApprovalRequired(
                "no approved cases recorded for this project. Call get_generated_cases, obtain explicit user confirmation, then call approve_test_cases(confirmed=true)."
            )
        # Ensure approval is bound to the LangGraph checkpoint (prevents sidecar-only bypass).
        try:
            graph = build_graph(settings)
            snapshot = graph.get_state({"configurable": {"thread_id": project_id}})
            state_values = getattr(snapshot, "values", None) or {}
            state_approved = state_values.get("approved_case_ids")
        except Exception as exc:  # noqa: BLE001
            raise InvalidOperation(f"cannot read workflow approval checkpoint: {exc}") from exc
        if not state_approved:
            raise ApprovalRequired(
                "workflow checkpoint has no approved cases; re-run approve_test_cases(confirmed=true) after human confirmation."
            )
        moved = transition_task(
            project_id,
            "running",
            allowed_from={"waiting_review"},
            error=None,
            current_node="execute_tests",
            finished_at=None,
        )
        if not moved:
            raced = latest_active_job(project_id)
            if raced is not None and raced.get("status") in {"queued", "running"}:
                return {
                    "status": "running",
                    "project_id": project_id,
                    "operation": "run_api_tests",
                    "job_id": raced["id"],
                    "message": "execution is already running",
                    "next_actions": ["Poll get_project_status(project_id) until completed or failed."],
                }
            raise InvalidOperation("project status changed concurrently; refresh and retry")
        try:
            job_record = create_job(
                project_id,
                "execution",
                payload={"approved_count": len(approval.get("approved_case_ids") or []), "source": "mcp"},
                settings=settings,
            )
        except ActiveJobExists as exc:
            existing = exc.existing or {}
            return {
                "status": "running",
                "project_id": project_id,
                "operation": "run_api_tests",
                "job_id": existing.get("id"),
                "message": "execution is already running",
                "next_actions": ["Poll get_project_status(project_id) until completed or failed."],
            }
        try:
            log_event(project_id, "mcp", "run_requested", {"approved_count": len(approval.get("approved_case_ids") or []), "job_id": job_record["id"]})
        except Exception:  # noqa: BLE001
            pass
        thread = threading.Thread(
            target=_run_worker,
            args=(job_record["id"], project_id, settings),
            daemon=True,
            name=f"testpilot-run-{project_id[:8]}",
        )
        _RUN_THREADS[project_id] = thread
        thread.start()
        return {
            "status": "running",
            "project_id": project_id,
            "operation": "run_api_tests",
            "job_id": job_record["id"],
            "message": "execution started for approved cases",
            "next_actions": ["Poll get_project_status(project_id) until completed or failed, then call get_test_report(project_id)."],
        }


# ----------------------------------------------------- persistent job controls
def start_workflow_job(
    project_id: str,
    *,
    resume: bool = False,
    settings: Settings | None = None,
    source: str = "web",
) -> dict[str, Any]:
    """Start (or resume) the LangGraph workflow as a persisted background job."""
    return job_control.start_workflow_job(
        project_id,
        resume=resume,
        settings=settings,
        source=source,
        design_worker=_design_worker,
        run_worker=_run_worker,
    )


def cancel_task(project_id: str, *, reason: str = "user", settings: Settings | None = None) -> dict[str, Any]:
    return job_control.cancel_task(project_id, reason=reason, settings=settings)


def retry_task(project_id: str, *, settings: Settings | None = None) -> dict[str, Any]:
    return job_control.retry_task(
        project_id,
        settings=settings,
        start_workflow=lambda *args, **kwargs: start_workflow_job(*args, **kwargs),
    )


def get_task_jobs(project_id: str, *, settings: Settings | None = None, limit: int = 30) -> dict[str, Any]:
    return job_control.get_task_jobs(project_id, settings=settings, limit=limit)


# ----------------------------------------------------------------------- report
__all__ = [
    "ProjectCreateInput",
    "CoreError",
    "ProjectNotFound",
    "InvalidOperation",
    "CoreValidationError",
    "ApprovalRequired",
    "ConfirmationRequired",
    "create_task",
    "create_project",
    "get_project_status",
    "analyze_contract",
    "analyze_requirements",
    "generate_test_cases",
    "get_generated_cases",
    "approve_cases",
    "run_api_tests",
    "get_test_report",
]