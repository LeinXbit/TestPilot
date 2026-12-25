"""Durable background job records, heartbeats, cancellation and restart reconciliation."""
from __future__ import annotations

import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Iterator

from sqlalchemy import func, select

from backend.config import Settings, get_settings
from backend.database.models import BackgroundJob, Task, utcnow
from backend.database.session import session_scope
from backend.services.events import log_event, update_task

ACTIVE_STATUSES = {"queued", "running"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "interrupted"}
_PROTECTED_FIELDS = {
    "id",
    "task_id",
    "kind",
    "status",
    "payload",
    "result",
    "error",
    "worker_pid",
    "cancel_requested",
    "cancel_reason",
    "timeout_s",
    "attempt",
    "created_at",
    "started_at",
    "finished_at",
    "heartbeat_at",
    "updated_at",
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _view(row: BackgroundJob) -> dict[str, Any]:
    result = dict(row.result_json or {})
    payload = dict(row.payload_json or {})
    data: dict[str, Any] = {
        "id": row.id,
        "job_id": row.id,
        "task_id": row.task_id,
        "kind": row.kind,
        "status": row.status,
        "error": row.error or "",
        "worker_pid": row.worker_pid,
        "cancel_requested": bool(row.cancel_requested),
        "cancel_reason": row.cancel_reason or "",
        "timeout_s": int(row.timeout_s or 0),
        "attempt": int(row.attempt or 1),
        "created_at": _iso(row.created_at),
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "heartbeat_at": _iso(row.heartbeat_at),
        "updated_at": _iso(row.updated_at),
        "payload": payload,
        "result": result,
    }
    # Convenience flattening keeps the MCP/project-status job shape compatible.
    for key, value in result.items():
        if key not in _PROTECTED_FIELDS:
            data[key] = value
    return data


def create_job(
    task_id: str,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout_s: int | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    job_id = str(uuid.uuid4())
    with session_scope() as session:
        previous = session.scalar(
            select(func.max(BackgroundJob.attempt)).where(
                BackgroundJob.task_id == task_id, BackgroundJob.kind == kind
            )
        ) or 0
        row = BackgroundJob(
            id=job_id,
            task_id=task_id,
            kind=kind,
            status="queued",
            payload_json=dict(payload or {}),
            result_json={},
            error="",
            worker_pid=None,
            cancel_requested=False,
            cancel_reason="",
            timeout_s=int(timeout_s or settings.job_timeout_s),
            attempt=int(previous) + 1,
        )
        session.add(row)
        session.flush()
        return _view(row)


def get_job(job_id: str) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        return _view(row) if row is not None else None


def latest_job(task_id: str, kind: str | None = None) -> dict[str, Any] | None:
    with session_scope() as session:
        query = select(BackgroundJob).where(BackgroundJob.task_id == task_id)
        if kind:
            query = query.where(BackgroundJob.kind == kind)
        row = session.scalars(query.order_by(BackgroundJob.created_at.desc(), BackgroundJob.attempt.desc()).limit(1)).first()
        return _view(row) if row is not None else None


def latest_active_job(task_id: str, kind: str | None = None) -> dict[str, Any] | None:
    with session_scope() as session:
        query = select(BackgroundJob).where(
            BackgroundJob.task_id == task_id, BackgroundJob.status.in_(list(ACTIVE_STATUSES))
        )
        if kind:
            query = query.where(BackgroundJob.kind == kind)
        row = session.scalars(query.order_by(BackgroundJob.created_at.desc()).limit(1)).first()
        return _view(row) if row is not None else None


def list_jobs(task_id: str | None = None, *, kind: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    with session_scope() as session:
        query = select(BackgroundJob)
        if task_id:
            query = query.where(BackgroundJob.task_id == task_id)
        if kind:
            query = query.where(BackgroundJob.kind == kind)
        rows = session.scalars(
            query.order_by(BackgroundJob.created_at.desc(), BackgroundJob.attempt.desc()).limit(max(1, min(limit, 100)))
        ).all()
        return [_view(row) for row in rows]


def mark_running(job_id: str) -> dict[str, Any]:
    now = utcnow()
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        if row is None:
            raise KeyError(job_id)
        if row.status == "queued":
            row.status = "running"
            row.started_at = row.started_at or now
            row.worker_pid = os.getpid()
            row.heartbeat_at = now
        return _view(row)


def heartbeat_job(job_id: str) -> None:
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        if row is not None and row.status in ACTIVE_STATUSES:
            row.heartbeat_at = utcnow()


def update_job(
    job_id: str,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    status: str | None = None,
) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        if row is None:
            return None
        if result is not None:
            merged = dict(row.result_json or {})
            merged.update(result)
            row.result_json = merged
        if error is not None:
            row.error = str(error)[:4000]
        if status is not None:
            row.status = status
            if status in TERMINAL_STATUSES and row.finished_at is None:
                row.finished_at = utcnow()
        return _view(row)


def finish_job(
    job_id: str,
    status: str,
    *,
    result: dict[str, Any] | None = None,
    error: str = "",
) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        if row is None:
            return None
        # Never let a late worker overwrite an already terminal state (e.g. cancellation).
        if row.status in TERMINAL_STATUSES and row.status in {"cancelled", "interrupted"}:
            return _view(row)
        row.status = status
        if result:
            merged = dict(row.result_json or {})
            merged.update(result)
            row.result_json = merged
        row.error = str(error or "")[:4000]
        row.finished_at = row.finished_at or utcnow()
        row.heartbeat_at = utcnow()
        return _view(row)


def request_cancel(
    *,
    job_id: str | None = None,
    task_id: str | None = None,
    kind: str | None = None,
    reason: str = "user",
) -> dict[str, Any] | None:
    with session_scope() as session:
        row: BackgroundJob | None = None
        if job_id:
            row = session.get(BackgroundJob, job_id)
        elif task_id:
            query = select(BackgroundJob).where(
                BackgroundJob.task_id == task_id, BackgroundJob.status.in_(list(ACTIVE_STATUSES))
            )
            if kind:
                query = query.where(BackgroundJob.kind == kind)
            row = session.scalars(query.order_by(BackgroundJob.created_at.desc()).limit(1)).first()
        if row is None:
            return None
        if row.status not in ACTIVE_STATUSES:
            return _view(row)
        if not row.cancel_reason:
            row.cancel_reason = reason
        row.cancel_requested = True
        if row.status == "queued":
            row.status = "cancelled"
            row.finished_at = utcnow()
            row.error = "任务已超时" if reason == "timeout" else "任务已取消"
        return _view(row)


def cancel_reason(job_id: str) -> str:
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        if row is None:
            return "user"
        if row.cancel_requested:
            return str(row.cancel_reason or "user")
        return ""


def is_cancel_requested(job_id: str) -> bool:
    return bool(cancel_reason(job_id))


class JobMonitor:
    """Handle passed to workers inside :func:`monitor_job`."""

    def __init__(self, job_id: str, timeout_s: int) -> None:
        self.job_id = job_id
        self.timeout_s = int(timeout_s)
        self._started = time.monotonic()

    def cancel_reason(self) -> str:
        return cancel_reason(self.job_id)

    def timed_out(self) -> bool:
        return self.cancel_reason() == "timeout"


@contextmanager
def monitor_job(job_id: str) -> Iterator[JobMonitor]:
    """Mark a job running, heartbeat it and enforce its timeout in a watchdog thread."""
    initial = mark_running(job_id)
    monitor = JobMonitor(job_id, int(initial.get("timeout_s") or 1800))
    stop = threading.Event()

    def _watch() -> None:
        interval = max(0.1, min(5.0, monitor.timeout_s / 4.0))
        while not stop.wait(interval):
            try:
                if time.monotonic() - monitor._started > monitor.timeout_s:
                    request_cancel(job_id=job_id, reason="timeout")
                heartbeat_job(job_id)
            except Exception:  # noqa: BLE001 - watchdog must never kill the worker
                pass

    watcher = threading.Thread(target=_watch, daemon=True, name=f"testpilot-job-watch-{job_id[:8]}")
    watcher.start()
    try:
        yield monitor
    finally:
        stop.set()
        watcher.join(timeout=1.0)


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if int(pid) == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok) and code.value == 259  # STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _sync_analysis_mirror(settings: Settings, job: dict[str, Any]) -> None:
    try:
        from backend.services.project_artifacts import load_analysis_job, save_analysis_job

        mirror = load_analysis_job(settings, job["task_id"]) or {}
        for key in (
            "status",
            "started_at",
            "finished_at",
            "error",
            "requirements_count",
            "summary",
            "runtime",
            "model",
            "mode",
            "duration_ms",
        ):
            if key in job:
                mirror[key] = job.get(key)
        mirror["job_id"] = job["id"]
        save_analysis_job(settings, job["task_id"], mirror)
    except Exception:  # noqa: BLE001 - mirror is best-effort compatibility artifact
        pass


def _mark_job_interrupted(row: BackgroundJob, settings: Settings, error_message: str) -> dict[str, Any]:
    row.status = "interrupted"
    row.error = error_message[:4000]
    row.finished_at = utcnow()
    row.heartbeat_at = utcnow()
    return _view(row)


def reconcile_interrupted_jobs(settings: Settings | None = None) -> list[dict[str, Any]]:
    """Called once at service startup: active jobs have no live worker in this process."""
    settings = settings or get_settings()
    recovered: list[dict[str, Any]] = []
    with session_scope() as session:
        rows = session.scalars(
            select(BackgroundJob).where(BackgroundJob.status.in_(list(ACTIVE_STATUSES)))
        ).all()
        for row in rows:
            message = (
                f"服务重启导致后台任务中断（{row.kind}，job {row.id[:8]}）；"
                "任务状态已恢复为可重试，请重新发起或点击重试"
            )
            view = _mark_job_interrupted(row, settings, message)
            view["task_id"] = row.task_id
            view["kind"] = row.kind
            recovered.append(view)

    for job in recovered:
        task_id = job["task_id"]
        kind = job["kind"]
        try:
            if kind in {"design", "execution"}:
                with session_scope() as session:
                    task = session.get(Task, task_id)
                    if task is not None and task.status == "running":
                        task.status = "failed"
                        task.error = str(job["error"])[:2000]
                        task.finished_at = utcnow()
                try:
                    log_event(task_id, "system", "job_interrupted", {"job_id": job["id"], "kind": kind})
                except Exception:  # noqa: BLE001
                    pass
            if kind == "requirement_analysis":
                _sync_analysis_mirror(settings, job)
                try:
                    log_event(task_id, "system", "analysis_interrupted", {"job_id": job["id"]})
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            continue
    return recovered


def reconcile_job_if_stale(job: dict[str, Any], settings: Settings | None = None) -> dict[str, Any]:
    """Detect dead workers / stale heartbeats for a running job when it is read."""
    settings = settings or get_settings()
    if job.get("status") not in ACTIVE_STATUSES:
        return job
    stale = False
    if job.get("status") == "queued":
        created_text = job.get("created_at")
        if created_text:
            try:
                created = datetime.fromisoformat(created_text.replace("Z", ""))
                if utcnow() - created > timedelta(seconds=max(300, settings.job_heartbeat_timeout_s)):
                    stale = True
            except ValueError:
                pass
    else:
        pid = job.get("worker_pid")
        heartbeat = job.get("heartbeat_at") or job.get("started_at")
        if not _pid_alive(pid):
            stale = True
        elif heartbeat:
            try:
                beat = datetime.fromisoformat(str(heartbeat).replace("Z", ""))
                if utcnow() - beat > timedelta(seconds=settings.job_heartbeat_timeout_s):
                    stale = True
            except ValueError:
                pass
    if not stale:
        return job
    message = f"后台任务 worker 已退出或心跳超时（{job.get('kind')}，job {str(job.get('id'))[:8]}），已标记为中断"
    with session_scope() as session:
        row = session.get(BackgroundJob, str(job.get("id")))
        if row is None or row.status not in ACTIVE_STATUSES:
            return get_job(str(job.get("id"))) or job
        view = _mark_job_interrupted(row, settings, message)
        task_id = row.task_id
        kind = row.kind
    if kind in {"design", "execution"}:
        try:
            with session_scope() as session:
                task = session.get(Task, task_id)
                if task is not None and task.status == "running":
                    task.status = "failed"
                    task.error = message
                    task.finished_at = utcnow()
            log_event(task_id, "system", "job_interrupted", {"job_id": job.get("id"), "kind": kind})
        except Exception:  # noqa: BLE001
            pass
    if kind == "requirement_analysis":
        _sync_analysis_mirror(settings, view)
    return view