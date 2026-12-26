"""Background workflow worker loops (design / execution).

Kept separate from the core service facade so job scheduling, project use-cases
and worker execution each have a clear responsibility.  Workers claim jobs via
DB-backed leases in ``backend.services.jobs`` and never overwrite terminal task
states on failure.
"""
from __future__ import annotations

from backend.config import Settings
from backend.core import state
from backend.database.models import utcnow
from backend.graph.runner import run_task
from backend.services.events import log_event, update_task
from backend.services.jobs import finish_job, monitor_job
from backend.services.task_state import transition_task


def design_worker(job_id: str, project_id: str, settings: Settings) -> None:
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
        state.DESIGN_THREADS.pop(project_id, None)


def run_worker(job_id: str, project_id: str, settings: Settings) -> None:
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
        state.RUN_THREADS.pop(project_id, None)