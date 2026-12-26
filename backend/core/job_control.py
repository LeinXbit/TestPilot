"""Persistent workflow job controls shared by REST, MCP and CLI adapters.

This module owns scheduling/state transitions (start/resume/cancel/retry/list)
while ``backend.core.workers`` owns execution loops and ``backend.core.service``
owns the high-level project use-cases.  Worker callables are injected by the
service facade so existing monkeypatch/test seams stay intact.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from backend.config import Settings, get_settings
from backend.core import state
from backend.core.errors import InvalidOperation
from backend.core.requirements import analysis_running
from backend.core.views import require_project
from backend.database.models import utcnow
from backend.database.session import init_db
from backend.graph.workflow import build_graph
from backend.services.events import log_event
from backend.services.jobs import (
    ActiveJobExists,
    create_job,
    latest_active_job,
    latest_job,
    list_jobs,
    reconcile_job_if_stale,
    request_cancel,
)
from backend.services.project_artifacts import load_approval
from backend.services.task_state import RETRYABLE_TASK_STATUSES, can_cancel, transition_task

WorkerFn = Callable[[str, str, Settings], None]


def start_workflow_job(
    project_id: str,
    *,
    resume: bool = False,
    settings: Settings | None = None,
    source: str = "web",
    design_worker: WorkerFn,
    run_worker: WorkerFn,
) -> dict[str, Any]:
    """Start (or resume) the LangGraph workflow as a persisted background job."""
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with state.LOCK:
        task = require_project(project_id, settings)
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
        if latest_job(project_id, "requirement_analysis") and analysis_running(project_id, settings):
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
        log_event(
            project_id,
            source,
            "run_requested" if resume else "generation_requested",
            {"job_id": job["id"], "resume": bool(resume)},
        )
        worker = run_worker if resume else design_worker
        thread = threading.Thread(
            target=worker,
            args=(job["id"], project_id, settings),
            daemon=True,
            name=f"testpilot-{'run' if resume else 'design'}-{project_id[:8]}",
        )
        if resume:
            state.RUN_THREADS[project_id] = thread
        else:
            state.DESIGN_THREADS[project_id] = thread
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
    task = require_project(project_id, settings)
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
        transition_task(
            project_id,
            "cancelled",
            allowed_from={"created", "waiting_review"},
            error="任务已取消",
            finished_at=utcnow(),
        )
        log_event(project_id, "api", "cancelled", {"reason": reason})
        return {"status": "cancelled", "project_id": project_id, "job": None}
    raise InvalidOperation(f"project status is {status}; nothing active to cancel")


def retry_task(
    project_id: str,
    *,
    settings: Settings | None = None,
    start_workflow: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resume from checkpoint when execution already started, otherwise restart design."""
    settings = settings or get_settings()
    init_db()
    starter = start_workflow
    if starter is None:
        raise InvalidOperation("internal orchestration error: start_workflow callback is required")
    with state.LOCK:
        task = require_project(project_id, settings)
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
        status = str(task.get("status") or "")
        if status not in RETRYABLE_TASK_STATUSES:
            raise InvalidOperation(
                f"project status is {status}; only {', '.join(sorted(RETRYABLE_TASK_STATUSES))} projects can be retried"
            )
        # Recover checkpoint state; analysis jobs can be retried via analyze_requirements first.
        if latest_job(project_id, "requirement_analysis") and analysis_running(project_id, settings):
            raise InvalidOperation("requirement analysis is still running")
        graph = build_graph(settings)
        snapshot = graph.get_state({"configurable": {"thread_id": project_id}})
        values = getattr(snapshot, "values", None) or {}
        next_nodes = set(getattr(snapshot, "next", None) or ())
        approved = list(values.get("approved_case_ids") or []) if isinstance(values, dict) else []
        if approved and next_nodes and "human_review" not in next_nodes:
            return starter(project_id, resume=True, settings=settings, source="retry")
        if "human_review" in next_nodes and values.get("test_cases"):
            approval = load_approval(settings, project_id)
            if approval and approval.get("approved_case_ids"):
                return starter(project_id, resume=True, settings=settings, source="retry")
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
        return starter(project_id, resume=False, settings=settings, source="retry")


def get_task_jobs(project_id: str, *, settings: Settings | None = None, limit: int = 30) -> dict[str, Any]:
    settings = settings or get_settings()
    require_project(project_id, settings)
    jobs: list[dict[str, Any]] = []
    for job in list_jobs(project_id, limit=limit):
        if job.get("status") in {"queued", "running"}:
            job = reconcile_job_if_stale(job, settings)
        jobs.append(job)
    active = next((j for j in jobs if j.get("status") in {"queued", "running"}), None)
    return {"project_id": project_id, "active_job": active, "jobs": jobs}