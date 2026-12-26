"""Requirement analysis jobs: persisted background runs, cancellation and caching."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from backend.agent_runtime import get_agent_client
from backend.agents.requirement import analyze_requirements as run_requirement_agent
from backend.config import Settings, get_settings
from backend.core.errors import CoreValidationError, InvalidOperation
from backend.core import state
from backend.core.views import analysis_response, require_project
from backend.database.session import init_db
from backend.schemas.requirement import RequirementAnalysis
from backend.services import tasks as task_service
from backend.services.events import log_event
from backend.services.jobs import (
    ActiveJobExists,
    create_job,
    finish_job,
    latest_job,
    monitor_job,
    reconcile_job_if_stale,
)
from backend.services.project_artifacts import (
    load_analysis_job,
    load_cached_requirement_analysis,
    save_analysis_job,
    save_requirement_analysis,
    utc_iso,
)

logger = logging.getLogger(__name__)


def analysis_job_view(project_id: str, settings: Settings) -> dict[str, Any] | None:
    record = latest_job(project_id, "requirement_analysis")
    if record is not None:
        if record.get("status") in {"queued", "running"}:
            record = reconcile_job_if_stale(record, settings)
        return record
    # Legacy file-only job records (pre-persistent jobs or fixtures in older installs).
    job = load_analysis_job(settings, project_id)
    if not job:
        return None
    if job.get("status") == "running":
        thread = state.ANALYSIS_THREADS.get(project_id)
        if thread is None or not thread.is_alive():
            job = dict(job)
            job.update(
                status="failed",
                finished_at=utc_iso(),
                error="requirement analysis worker is no longer running (process restarted or crashed)",
            )
            save_analysis_job(settings, project_id, job)
    return job


def analysis_running(project_id: str, settings: Settings) -> bool:
    job = analysis_job_view(project_id, settings)
    return bool(job and job.get("status") in {"queued", "running"})


def _finish_analysis_mirror(
    project_id: str,
    settings: Settings,
    job_id: str,
    status: str,
    *,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    job = load_analysis_job(settings, project_id) or {}
    started = state.ANALYSIS_STARTED.get(job_id, time.perf_counter())
    job.update(
        status=status,
        finished_at=utc_iso(),
        error=error,
        job_id=job_id,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    if extra:
        job.update(extra)
    save_analysis_job(settings, project_id, job)


def _run_requirement_analysis_worker(job_id: str, project_id: str, settings: Settings) -> None:
    started = time.perf_counter()
    state.ANALYSIS_STARTED[job_id] = started
    llm = None
    try:
        settings.ensure_dirs()
        init_db()
        with monitor_job(job_id, settings=settings) as monitor:
            if not monitor.claimed:
                return
            reason = monitor.cancel_reason()
            if reason:
                status = "failed" if reason == "timeout" else "cancelled"
                message = "需求分析超时" if reason == "timeout" else "需求分析已取消"
                _finish_analysis_mirror(project_id, settings, job_id, status, error=message)
                finish_job(job_id, status, error=message)
                try:
                    log_event(project_id, "system", "analysis_cancelled", {"job_id": job_id, "reason": reason})
                except Exception:  # noqa: BLE001
                    pass
                return
            task = require_project(project_id, settings)
            llm = get_agent_client("requirement", settings, task_id=project_id, model_override=task.get("model_override"))
            result = run_requirement_agent(llm, task["requirement_text"])
            analysis: RequirementAnalysis = result.data
            if not analysis.requirements:
                raise RuntimeError("Requirement Agent 未能从需求文档中抽取到可测需求")
            reason = monitor.cancel_reason()
            if reason:
                status = "failed" if reason == "timeout" else "cancelled"
                message = "需求分析超时" if reason == "timeout" else "需求分析已取消"
                _finish_analysis_mirror(project_id, settings, job_id, status, error=message)
                finish_job(job_id, status, error=message)
                try:
                    log_event(project_id, "system", "analysis_cancelled", {"job_id": job_id, "reason": reason})
                except Exception:  # noqa: BLE001
                    pass
                return
            payload = analysis.model_dump()
            save_requirement_analysis(settings, project_id, task["requirement_text"], payload)
            task_service.replace_requirements(project_id, payload)
            runtime_info = llm.describe() if hasattr(llm, "describe") else {}
            extra = {
                "requirements_count": len(analysis.requirements),
                "summary": analysis.summary[:500],
                "runtime": runtime_info.get("type") or runtime_info.get("kind") or "",
                "model": result.model,
                "mode": result.mode,
            }
            _finish_analysis_mirror(project_id, settings, job_id, "completed", error=None, extra=extra)
            finish_job(job_id, "completed", result=extra)
            try:
                log_event(
                    project_id,
                    "mcp",
                    "analysis_completed",
                    {"requirements": len(analysis.requirements), "runtime": extra["runtime"], "model": result.model},
                    round((time.perf_counter() - started) * 1000, 1),
                )
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        message = f"{type(exc).__name__}: {exc}"[:1200]
        try:
            _finish_analysis_mirror(project_id, settings, job_id, "failed", error=message)
        except Exception:  # noqa: BLE001
            pass
        finish_job(job_id, "failed", error=message)
        try:
            log_event(project_id, "mcp", "analysis_failed", {"error": str(exc)[:600]})
        except Exception:  # noqa: BLE001
            pass
    finally:
        if llm is not None and hasattr(llm, "close"):
            try:
                llm.close()
            except Exception:  # noqa: BLE001
                pass
        state.ANALYSIS_STARTED.pop(job_id, None)
        state.ANALYSIS_THREADS.pop(project_id, None)


def analyze_requirements(project_id: str, *, refresh: bool = False, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with state.LOCK:
        task = require_project(project_id, settings)
        status = str(task.get("status") or "created")
        requirement_text = str(task.get("requirement_text") or "")
        if not requirement_text.strip():
            raise CoreValidationError("project requirement_text is empty")
        if status in {"waiting_review", "completed"}:
            raise InvalidOperation(
                f"project is already {status}; requirement analysis cannot be changed after test design. Create a new project for different requirements."
            )
        if status == "running":
            raise InvalidOperation("project workflow is running; wait until it finishes before running standalone requirement analysis")
        existing = load_cached_requirement_analysis(settings, project_id, requirement_text)
        job = analysis_job_view(project_id, settings)
        if job and job.get("status") in {"queued", "running"}:
            return analysis_response(project_id, job, settings)
        if existing and not refresh:
            requirements = task_service.list_requirements(project_id)
            if not requirements:
                requirements = task_service.replace_requirements(project_id, existing)
            cached_job = {
                "status": "completed",
                "cached": True,
                "finished_at": (job or {}).get("finished_at"),
                "started_at": (job or {}).get("started_at"),
                "requirements_count": len(requirements),
                "summary": str(existing.get("summary") or "")[:500],
                "runtime": (job or {}).get("runtime"),
                "model": (job or {}).get("model"),
            }
            return analysis_response(project_id, cached_job, settings, cached=True)
        job = {
            "status": "running",
            "started_at": utc_iso(),
            "finished_at": None,
            "error": None,
            "requirements_count": None,
            "runtime": None,
            "model": None,
        }
        try:
            job_record = create_job(
                project_id,
                "requirement_analysis",
                payload={"refresh": bool(refresh), "source": "mcp"},
                settings=settings,
            )
        except ActiveJobExists as exc:
            existing = exc.existing or latest_job(project_id, "requirement_analysis") or {"id": None, "status": "running"}
            return analysis_response(project_id, existing, settings)
        job["job_id"] = job_record["id"]
        save_analysis_job(settings, project_id, job)
        try:
            log_event(project_id, "mcp", "analysis_requested", {"refresh": bool(refresh), "source": "mcp"})
        except Exception:  # noqa: BLE001
            pass
        thread = threading.Thread(
            target=_run_requirement_analysis_worker,
            args=(job_record["id"], project_id, settings),
            daemon=True,
            name=f"testpilot-analysis-{project_id[:8]}",
        )
        state.ANALYSIS_THREADS[project_id] = thread
        thread.start()
        return analysis_response(project_id, job, settings)