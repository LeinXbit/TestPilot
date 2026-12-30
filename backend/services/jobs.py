"""Durable background job records, leases, cancellation and recovery.

Concurrency model (single-process Uvicorn today, database-safe for future
multi-worker/standalone worker deployments):

* At most one active (queued/running) job may exist per task, enforced by the
  unique ``background_jobs.active_key`` index.
* A queued job is atomically claimed with ``UPDATE ... WHERE status='queued'``.
* A running job is owned by a worker identity and holds a renewable lease.
  Heartbeats extend the lease; a worker that crashes stops renewing it.
* Reconciliation never overwrites another live worker's unexpired lease.  Once
  the lease expires (or the same-host owner process is gone), the job becomes
  ``interrupted`` and the task becomes retryable.  Interrupted work is *never*
  replayed automatically because an HTTP request may already have produced
  side effects; the user must explicitly retry.
"""
from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any, Iterator

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from backend.config import Settings, get_settings
from backend.database.models import BackgroundJob, utcnow
from backend.database.session import session_scope
from backend.services.events import log_event
from backend.services.task_state import transition_task

ACTIVE_STATUSES = {"queued", "running"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "interrupted"}
WORKER_HOSTNAME = socket.gethostname() or "unknown-host"
WORKER_ID = f"{WORKER_HOSTNAME}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
_PROTECTED_FIELDS = {
    "id",
    "job_id",
    "active_key",
    "task_id",
    "kind",
    "status",
    "payload",
    "result",
    "error",
    "worker_pid",
    "lease_owner",
    "lease_expires_at",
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


class ActiveJobExists(RuntimeError):
    """Raised when the database already has an active job for the task."""

    def __init__(self, existing: dict[str, Any] | None) -> None:
        self.existing = existing
        super().__init__("task already has an active background job")


class JobLeaseError(RuntimeError):
    """Raised when a worker cannot claim or renew a job it does not own."""


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(value).replace("Z", ""))
    except ValueError:
        return None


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
        "lease_owner": row.lease_owner,
        "lease_expires_at": _iso(row.lease_expires_at),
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


def _lease_ttl_s(settings: Settings) -> int:
    return max(1, int(settings.job_heartbeat_timeout_s))


def _queued_ttl_s(settings: Settings) -> int:
    return max(300, int(settings.job_heartbeat_timeout_s))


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
    now = utcnow()
    try:
        with session_scope() as session:
            previous = session.scalar(
                select(func.max(BackgroundJob.attempt)).where(
                    BackgroundJob.task_id == task_id, BackgroundJob.kind == kind
                )
            ) or 0
            row = BackgroundJob(
                id=job_id,
                active_key=task_id,
                task_id=task_id,
                kind=kind,
                status="queued",
                payload_json=dict(payload or {}),
                result_json={},
                error="",
                worker_pid=None,
                lease_owner=None,
                lease_expires_at=now + timedelta(seconds=_queued_ttl_s(settings)),
                cancel_requested=False,
                cancel_reason="",
                timeout_s=int(timeout_s or settings.job_timeout_s),
                attempt=int(previous) + 1,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return _view(row)
    except IntegrityError as exc:
        existing = latest_active_job(task_id)
        raise ActiveJobExists(existing) from exc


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
        row = session.scalars(query.order_by(BackgroundJob.created_at.desc(), BackgroundJob.attempt.desc()).limit(1)).first()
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


def mark_running(
    job_id: str,
    *,
    worker_id: str = WORKER_ID,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Atomically claim a queued job (UPDATE ... WHERE status='queued')."""
    settings = settings or get_settings()
    now = utcnow()
    lease_expires = now + timedelta(seconds=_lease_ttl_s(settings))
    with session_scope() as session:
        result = session.execute(
            update(BackgroundJob)
            .where(BackgroundJob.id == job_id, BackgroundJob.status == "queued")
            .values(
                status="running",
                started_at=func.coalesce(BackgroundJob.started_at, now),
                worker_pid=os.getpid(),
                lease_owner=worker_id,
                lease_expires_at=lease_expires,
                heartbeat_at=now,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        row = session.get(BackgroundJob, job_id)
        if row is None:
            raise KeyError(job_id)
        if result.rowcount:
            session.refresh(row)
            return _view(row)
        # Idempotent retry by the same owner is allowed; another worker or a
        # cancelled/terminal job must never execute.
        if row.status == "running" and row.lease_owner == worker_id:
            return _view(row)
        raise JobLeaseError(
            f"job {job_id} cannot be claimed by {worker_id}: status={row.status}, owner={row.lease_owner}"
        )


def heartbeat_job(
    job_id: str,
    *,
    worker_id: str = WORKER_ID,
    settings: Settings | None = None,
) -> bool:
    """Renew the lease only while this worker still owns the running job."""
    settings = settings or get_settings()
    now = utcnow()
    with session_scope() as session:
        result = session.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == job_id,
                BackgroundJob.status == "running",
                BackgroundJob.lease_owner == worker_id,
            )
            .values(
                heartbeat_at=now,
                lease_expires_at=now + timedelta(seconds=_lease_ttl_s(settings)),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)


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
        if row.status in TERMINAL_STATUSES:
            return _view(row)
        if result is not None:
            merged = dict(row.result_json or {})
            merged.update(result)
            row.result_json = merged
        if error is not None:
            row.error = str(error)[:4000]
        if status is not None:
            if status in TERMINAL_STATUSES:
                row.status = status
                row.active_key = None
                row.lease_expires_at = None
                if row.finished_at is None:
                    row.finished_at = utcnow()
                row.heartbeat_at = utcnow()
            else:
                row.status = status
        row.updated_at = utcnow()
        return _view(row)


def finish_job(
    job_id: str,
    status: str,
    *,
    result: dict[str, Any] | None = None,
    error: str = "",
    worker_id: str | None = None,
) -> dict[str, Any] | None:
    """Finish a job at most once; terminal states are never overwritten.

    A job that has been claimed by another live worker (different lease owner)
    cannot be finished by this caller, preventing stale worker threads from
    clobbering recovered state.
    """
    owner = worker_id or WORKER_ID
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"finish_job requires a terminal status, got {status!r}")
    now = utcnow()
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        if row is None:
            return None
        if row.status in TERMINAL_STATUSES:
            return _view(row)
        if row.lease_owner and row.lease_owner != owner:
            return _view(row)
        row.status = status
        row.active_key = None
        row.lease_expires_at = None
        if result:
            merged = dict(row.result_json or {})
            merged.update(result)
            row.result_json = merged
        row.error = str(error or "")[:4000]
        row.finished_at = row.finished_at or now
        row.heartbeat_at = now
        row.updated_at = now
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
        now = utcnow()
        if row.status == "queued":
            row.status = "cancelled"
            row.active_key = None
            row.lease_expires_at = None
            row.finished_at = now
            row.heartbeat_at = now
            row.error = "任务已超时" if reason == "timeout" else "任务已取消"
        row.updated_at = now
        return _view(row)


_CURRENT_JOB_ID: ContextVar[str | None] = ContextVar("testpilot_current_job_id", default=None)


def bind_current_job(job_id: str | None):
    return _CURRENT_JOB_ID.set(job_id)


def reset_current_job(token) -> None:
    _CURRENT_JOB_ID.reset(token)


def get_current_job_id() -> str | None:
    return _CURRENT_JOB_ID.get()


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

    def __init__(self, job_id: str, timeout_s: int, *, claimed: bool = True, claim_error: str = "") -> None:
        self.job_id = job_id
        self.timeout_s = int(timeout_s)
        self.claimed = claimed
        self.claim_error = claim_error
        self._started = time.monotonic()

    def cancel_reason(self) -> str:
        return cancel_reason(self.job_id)

    def timed_out(self) -> bool:
        return self.cancel_reason() == "timeout"


@contextmanager
def monitor_job(job_id: str, *, settings: Settings | None = None) -> Iterator[JobMonitor]:
    """Claim a job, heartbeat its lease and enforce its timeout in a watchdog.

    If the job can no longer be claimed (already cancelled or owned by another
    worker), a monitor with ``claimed=False`` is yielded so the worker can exit
    without touching task state.
    """
    try:
        initial = mark_running(job_id, worker_id=WORKER_ID, settings=settings)
    except JobLeaseError as exc:
        yield JobMonitor(job_id, 0, claimed=False, claim_error=str(exc))
        return
    monitor = JobMonitor(job_id, int(initial.get("timeout_s") or 1800))
    stop = threading.Event()

    def _watch() -> None:
        interval = max(0.1, min(5.0, monitor.timeout_s / 4.0, max(0.5, _lease_ttl_s(settings or get_settings()) / 3.0)))
        while not stop.wait(interval):
            try:
                alive = heartbeat_job(job_id, worker_id=WORKER_ID, settings=settings)
                if not alive:
                    # Lease was lost (e.g. recovered as interrupted). Ask the
                    # worker loop to stop and do not keep renewing another owner.
                    stop.set()
                    return
                if time.monotonic() - monitor._started > monitor.timeout_s:
                    request_cancel(job_id=job_id, reason="timeout")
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


def _owner_parts(owner: str | None) -> tuple[str | None, int | None]:
    if not owner:
        return None, None
    parts = str(owner).split(":")
    if len(parts) < 2:
        return None, None
    try:
        return parts[0], int(parts[1])
    except ValueError:
        return None, None


def _stale_reason(row: BackgroundJob, settings: Settings) -> str:
    """Return why an active job is stale, or '' when its lease is still valid."""
    now = utcnow()
    timeout = timedelta(seconds=_lease_ttl_s(settings))
    if row.status == "queued":
        created = _parse_dt(row.created_at)
        ttl_s = max(300, _lease_ttl_s(settings))
        if created and now - created > timedelta(seconds=ttl_s):
            return "queued 超时未被领取"
        lease = _parse_dt(row.lease_expires_at)
        if lease and now > lease:
            return "队列租约已过期"
        return ""
    heartbeat = _parse_dt(row.heartbeat_at) or _parse_dt(row.started_at) or _parse_dt(row.created_at)
    if heartbeat and now - heartbeat > timeout:
        return "心跳超时"
    lease = _parse_dt(row.lease_expires_at)
    if lease and now > lease:
        return "租约已过期"
    owner_host, owner_pid = _owner_parts(row.lease_owner)
    # Same-host PID liveness lets a restarted service recover immediately.  A
    # remote host is authoritative only through its lease; a local PID check
    # would mistakenly declare another machine's live worker dead.
    if owner_host == WORKER_HOSTNAME and owner_pid and owner_pid != os.getpid() and not _pid_alive(owner_pid):
        return "worker 进程已退出"
    if row.lease_owner is None and row.worker_pid and not _pid_alive(row.worker_pid):
        return "worker 进程已退出"
    return ""


def _startup_interrupt_reason(row: BackgroundJob, settings: Settings) -> str:
    """Decide whether a job active at API startup belongs to a dead worker.

    Jobs owned by the current worker process are left alone; jobs owned by
    another worker with a valid lease and live/unknown host are also left alone
    so restarting the API server never cancels a healthy external worker.
    """
    if row.lease_owner == WORKER_ID:
        return ""
    if row.lease_owner:
        owner_host, owner_pid = _owner_parts(row.lease_owner)
        if owner_host == WORKER_HOSTNAME and owner_pid and owner_pid != os.getpid():
            if not _pid_alive(owner_pid):
                return "worker 进程已退出"
    return _stale_reason(row, settings)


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
    now = utcnow()
    row.status = "interrupted"
    row.active_key = None
    row.lease_expires_at = None
    row.error = error_message[:4000]
    row.finished_at = now
    row.heartbeat_at = now
    row.updated_at = now
    return _view(row)


def _mark_task_interrupted(task_id: str, message: str) -> None:
    transition_task(
        task_id,
        "interrupted",
        allowed_from={"running"},
        error=str(message)[:2000],
        finished_at=utcnow(),
    )


def reconcile_interrupted_jobs(settings: Settings | None = None) -> list[dict[str, Any]]:
    """Startup reconciliation: interrupt only jobs whose worker lease is gone."""
    settings = settings or get_settings()
    recovered: list[dict[str, Any]] = []
    with session_scope() as session:
        rows = session.scalars(
            select(BackgroundJob).where(BackgroundJob.status.in_(list(ACTIVE_STATUSES)))
        ).all()
        for row in rows:
            reason = _startup_interrupt_reason(row, settings)
            if not reason:
                continue
            message = (
                f"服务重启或 worker 异常退出导致后台任务中断（{row.kind}，job {row.id[:8]}，{reason}）；"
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
                _mark_task_interrupted(task_id, str(job["error"]))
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
    """Detect dead workers / expired leases for an active job when it is read."""
    settings = settings or get_settings()
    job_id = str(job.get("id"))
    if job.get("status") not in ACTIVE_STATUSES:
        return job
    task_id = ""
    kind = ""
    message = ""
    with session_scope() as session:
        row = session.get(BackgroundJob, job_id)
        if row is None:
            return job
        if row.status not in ACTIVE_STATUSES:
            return _view(row)
        reason = _stale_reason(row, settings)
        if not reason:
            return _view(row)
        message = f"后台任务 worker 已退出或{reason}（{row.kind}，job {row.id[:8]}），已标记为中断"
        view = _mark_job_interrupted(row, settings, message)
        task_id = row.task_id
        kind = row.kind
    if kind in {"design", "execution"}:
        try:
            _mark_task_interrupted(task_id, message)
            log_event(task_id, "system", "job_interrupted", {"job_id": job_id, "kind": kind})
        except Exception:  # noqa: BLE001
            pass
    if kind == "requirement_analysis":
        _sync_analysis_mirror(settings, view)
        try:
            log_event(task_id, "system", "analysis_interrupted", {"job_id": job_id})
        except Exception:  # noqa: BLE001
            pass
    return view