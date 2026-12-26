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
from backend.core import state
from backend.core.contract import analyze_contract
from backend.core.errors import (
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
    next_actions,
    phase,
    require_project,
)
from backend.database.models import utcnow
from backend.database.session import init_db
from backend.graph.runner import approve_task, run_task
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
    approval = load_approval(settings, project_id)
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
        "report_ready": bool(report_path and Path(report_path).exists()),
        "next_actions": _next_actions(phase, task),
    }


# ---------------------------------------------------------- contract analysis
# ------------------------------------------------------- requirement analysis
# ----------------------------------------------------------- test case design
def _design_worker(job_id: str, project_id: str, settings: Settings) -> None:
    try:
        with monitor_job(job_id, settings=settings) as monitor:
            if not monitor.claimed:
                return
            if monitor.cancel_reason():
                reason = monitor.cancel_reason()
                status = "failed" if reason == "timeout" else "cancelled"
                message = "任务已超时" if reason == "timeout" else "任务已取消"
                update_task(project_id, status=status, error=message, finished_at=utcnow())
                finish_job(job_id, status, error=message)
                log_event(project_id, "system", "cancelled", {"job_id": job_id, "reason": reason})
                return
            result = run_task(project_id, resume=False, settings=settings, job_id=job_id)
            task_status = str(result.get("status") or "failed")
            error = str(result.get("error") or "")
            if task_status == "cancelled":
                finish_job(job_id, "cancelled", error=error or "任务已取消", result={"task_status": task_status})
            elif task_status == "failed":
                finish_job(job_id, "failed", error=error or "workflow failed", result={"task_status": task_status})
            else:
                finish_job(job_id, "completed", result={"task_status": task_status, "task_id": project_id})
            try:
                log_event(
                    project_id,
                    "mcp",
                    "generation_finished",
                    {"status": task_status, "error": error[:500], "job_id": job_id},
                )
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        message = f"{type(exc).__name__}: {exc}"[:2000]
        try:
            transition_task(project_id, "failed", allowed_from={"running"}, error=message, finished_at=utcnow())
        except Exception:  # noqa: BLE001
            pass
        finish_job(job_id, "failed", error=message)
    finally:
        _DESIGN_THREADS.pop(project_id, None)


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
                "next_actions": _next_actions(_phase(task, load_analysis_job(settings, project_id), requirement_analysis_info(settings, project_id), load_approval(settings, project_id)), task),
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
    approval = load_approval(settings, project_id)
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
        existing = load_approval(settings, project_id)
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
            )
        except ValueError as exc:
            raise CoreValidationError(str(exc)) from exc
        if not approved:
            raise CoreValidationError("at least one case must be approved")
        approved_set = set(approved)
        rejected = [key for key in all_keys if key not in approved_set]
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
def _run_worker(job_id: str, project_id: str, settings: Settings) -> None:
    try:
        with monitor_job(job_id, settings=settings) as monitor:
            if not monitor.claimed:
                return
            reason = monitor.cancel_reason()
            if reason:
                status = "failed" if reason == "timeout" else "cancelled"
                message = "任务已超时" if reason == "timeout" else "任务已取消"
                update_task(project_id, status=status, error=message, finished_at=utcnow())
                finish_job(job_id, status, error=message)
                log_event(project_id, "system", "cancelled", {"job_id": job_id, "reason": reason})
                return
            result = run_task(project_id, resume=True, settings=settings, job_id=job_id)
            task_status = str(result.get("status") or "failed")
            error = str(result.get("error") or "")
            if task_status == "cancelled":
                finish_job(job_id, "cancelled", error=error or "任务已取消", result={"task_status": task_status})
            elif task_status == "failed":
                finish_job(job_id, "failed", error=error or "execution failed", result={"task_status": task_status})
            else:
                finish_job(job_id, "completed", result={"task_status": task_status, "task_id": project_id})
            try:
                log_event(
                    project_id,
                    "mcp",
                    "execution_finished",
                    {"status": task_status, "error": error[:500], "job_id": job_id},
                )
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        message = f"{type(exc).__name__}: {exc}"[:2000]
        try:
            transition_task(project_id, "failed", allowed_from={"running"}, error=message, finished_at=utcnow())
        except Exception:  # noqa: BLE001
            pass
        finish_job(job_id, "failed", error=message)
    finally:
        _RUN_THREADS.pop(project_id, None)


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
        approval = load_approval(settings, project_id)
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
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        current_status = str(task.get("status") or "created")
        active = latest_active_job(project_id)
        if active is not None:
            active = reconcile_job_if_stale(active, settings)
            if active.get("status") in {"queued", "running"}:
                return {
                    "status": "running",
                    "project_id": project_id,
                    "job_id": active["id"],
                    "message": "workflow is already running",
                }
        if latest_job(project_id, "requirement_analysis") and _analysis_running(project_id, settings):
            raise InvalidOperation("requirement analysis is still running; wait before starting the workflow")
        if resume:
            if current_status not in {"waiting_review", "running", "failed", "cancelled", "interrupted"}:
                raise InvalidOperation(f"project status is {current_status}; workflow cannot be resumed")
        elif current_status not in {"created", "failed", "cancelled", "interrupted"}:
            raise InvalidOperation(f"project status is {current_status}; workflow cannot be started")
        kind = "execution" if resume else "design"
        allowed_from = (
            {"waiting_review", "running", "failed", "cancelled", "interrupted"}
            if resume
            else {"created", "failed", "cancelled", "interrupted"}
        )
        moved = transition_task(
            project_id,
            "running",
            allowed_from=allowed_from,
            error=None,
            current_node="execute_tests" if resume else "load_context",
            finished_at=None,
        )
        if not moved:
            raced = latest_active_job(project_id)
            if raced is not None and raced.get("status") in {"queued", "running"}:
                return {
                    "status": "running",
                    "project_id": project_id,
                    "job_id": raced["id"],
                    "message": "workflow is already running",
                }
            raise InvalidOperation("project status changed concurrently; refresh and retry")
        try:
            job = create_job(project_id, kind, payload={"resume": bool(resume), "source": source}, settings=settings)
        except ActiveJobExists as exc:
            existing = exc.existing or {}
            return {
                "status": "running",
                "project_id": project_id,
                "job_id": existing.get("id"),
                "message": "workflow is already running",
            }
        log_event(project_id, source, "run_requested" if resume else "generation_requested", {"job_id": job["id"], "resume": bool(resume)})
        worker = _run_worker if resume else _design_worker
        thread = threading.Thread(
            target=worker,
            args=(job["id"], project_id, settings),
            daemon=True,
            name=f"testpilot-{'run' if resume else 'design'}-{project_id[:8]}",
        )
        if resume:
            _RUN_THREADS[project_id] = thread
        else:
            _DESIGN_THREADS[project_id] = thread
        thread.start()
        return {
            "status": "running",
            "project_id": project_id,
            "job_id": job["id"],
            "message": "workflow resumed" if resume else "design workflow started",
        }


def cancel_task(project_id: str, *, reason: str = "user", settings: Settings | None = None) -> dict[str, Any]:
    """Request cancellation of the active background job (or mark an idle task cancelled)."""
    settings = settings or get_settings()
    init_db()
    task = _require_project(project_id, settings)
    active = latest_active_job(project_id)
    if active is not None:
        active = reconcile_job_if_stale(active, settings)
        if active.get("status") in {"queued", "running"}:
            job = request_cancel(job_id=active["id"], reason=reason)
            assert job is not None
            if job.get("status") == "cancelled":
                task_status = "failed" if reason == "timeout" else "cancelled"
                message = "任务执行超时" if reason == "timeout" else "任务已取消"
                if job.get("kind") in {"design", "execution"}:
                    transition_task(
                        project_id,
                        task_status,
                        allowed_from={"created", "running", "waiting_review"},
                        error=message,
                        finished_at=utcnow(),
                    )
                log_event(project_id, "api", "cancelled", {"job_id": job["id"], "reason": reason})
                return {"status": task_status, "project_id": project_id, "job": job}
            log_event(project_id, "api", "cancel_requested", {"job_id": job["id"], "reason": reason})
            return {"status": "cancelling", "project_id": project_id, "job": job}
    status = str(task.get("status") or "")
    if status == "cancelled":
        return {"status": "cancelled", "project_id": project_id, "job": None}
    if can_cancel(status):
        transition_task(project_id, "cancelled", allowed_from={"created", "waiting_review"}, error="任务已取消", finished_at=utcnow())
        log_event(project_id, "api", "cancelled", {"reason": reason})
        return {"status": "cancelled", "project_id": project_id, "job": None}
    raise InvalidOperation(f"project status is {status}; nothing active to cancel")


def retry_task(project_id: str, *, settings: Settings | None = None) -> dict[str, Any]:
    """Resume from checkpoint when execution already started, otherwise restart design."""
    settings = settings or get_settings()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        active = latest_active_job(project_id)
        if active is not None:
            active = reconcile_job_if_stale(active, settings)
            if active.get("status") in {"queued", "running"}:
                return {"status": "running", "project_id": project_id, "job_id": active["id"], "message": "workflow is already running"}
        status = str(task.get("status") or "")
        if status not in RETRYABLE_TASK_STATUSES:
            raise InvalidOperation(
                f"project status is {status}; only {', '.join(sorted(RETRYABLE_TASK_STATUSES))} projects can be retried"
            )
        # Recover checkpoint state; analysis jobs can be retried via analyze_requirements first.
        if latest_job(project_id, "requirement_analysis") and _analysis_running(project_id, settings):
            raise InvalidOperation("requirement analysis is still running")
        graph = build_graph(settings)
        snapshot = graph.get_state({"configurable": {"thread_id": project_id}})
        values = getattr(snapshot, "values", None) or {}
        next_nodes = set(getattr(snapshot, "next", None) or ())
        approved = list(values.get("approved_case_ids") or []) if isinstance(values, dict) else []
        if approved and next_nodes and "human_review" not in next_nodes:
            return start_workflow_job(project_id, resume=True, settings=settings, source="retry")
        if "human_review" in next_nodes and values.get("test_cases"):
            approval = load_approval(settings, project_id)
            if approval and approval.get("approved_case_ids"):
                return start_workflow_job(project_id, resume=True, settings=settings, source="retry")
            if not transition_task(
                project_id,
                "waiting_review",
                allowed_from=set(RETRYABLE_TASK_STATUSES),
                current_node="human_review",
                error=None,
                finished_at=None,
            ):
                raise InvalidOperation("project status changed concurrently; refresh and retry")
            log_event(project_id, "api", "retry", {"resumed_at": "human_review"})
            return {"status": "waiting_review", "project_id": project_id}
        return start_workflow_job(project_id, resume=False, settings=settings, source="retry")


def get_task_jobs(project_id: str, *, settings: Settings | None = None, limit: int = 30) -> dict[str, Any]:
    settings = settings or get_settings()
    _require_project(project_id, settings)
    jobs: list[dict[str, Any]] = []
    for job in list_jobs(project_id, limit=limit):
        if job.get("status") in {"queued", "running"}:
            job = reconcile_job_if_stale(job, settings)
        jobs.append(job)
    active = next((j for j in jobs if j.get("status") in {"queued", "running"}), None)
    return {"project_id": project_id, "active_job": active, "jobs": jobs}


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