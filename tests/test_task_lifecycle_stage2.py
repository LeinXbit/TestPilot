"""Stage 2 tests: task state machine, DB concurrency, leases and recovery."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from backend.core import ProjectCreateInput, create_project, retry_task
from backend.core.errors import InvalidOperation
from backend.database.models import BackgroundJob, utcnow
from backend.database.session import session_scope
from backend.services.events import update_task
from backend.services.jobs import (
    ActiveJobExists,
    JobLeaseError,
    WORKER_ID,
    create_job,
    finish_job,
    get_job,
    heartbeat_job,
    list_jobs,
    mark_running,
    reconcile_interrupted_jobs,
    reconcile_job_if_stale,
    request_cancel,
)
from backend.services.task_state import (
    can_retry,
    ensure_transition,
    transition_task,
)

SAMPLE = "用户只能查询自己的订单，已发货订单不能取消。"


def _project(settings, name: str = "生命周期测试") -> str:
    project = create_project(
        ProjectCreateInput(name=name, requirement_text=SAMPLE, target_key="mock_shop"),
        settings=settings,
        source="test",
    )
    return project["project_id"]


def test_task_state_machine_and_conditional_transition(isolated_env):
    settings = isolated_env
    task_id = _project(settings)
    assert can_retry("failed") and can_retry("cancelled") and can_retry("interrupted")
    assert not can_retry("running") and not can_retry("completed")
    with pytest.raises(ValueError):
        ensure_transition("completed", "running")
    assert not transition_task(task_id, "completed")  # created -> completed is illegal
    assert transition_task(task_id, "running", allowed_from={"created"})
    # A second concurrent/duplicate transition loses the conditional UPDATE.
    assert not transition_task(task_id, "running", allowed_from={"created"})
    assert transition_task(task_id, "waiting_review", allowed_from={"running"})
    assert transition_task(task_id, "completed", allowed_from={"waiting_review"})
    assert not transition_task(task_id, "failed", allowed_from={"running"})
    # Completed is immutable, including retry/cancel entrypoints.
    with pytest.raises(InvalidOperation):
        retry_task(task_id, settings=settings)


def test_active_job_unique_and_terminal_immutable(isolated_env):
    settings = isolated_env
    task_id = _project(settings)
    job = create_job(task_id, "design", settings=settings)
    assert job["status"] == "queued"
    with pytest.raises(ActiveJobExists) as exc:
        create_job(task_id, "design", settings=settings)
    assert exc.value.existing and exc.value.existing["id"] == job["id"]

    claimed = mark_running(job["id"], settings=settings)
    assert claimed["status"] == "running"
    assert claimed["lease_owner"] == WORKER_ID
    with pytest.raises(JobLeaseError):
        mark_running(job["id"], worker_id="other-host:123:xyz", settings=settings)

    done = finish_job(job["id"], "completed", result={"ok": True})
    assert done and done["status"] == "completed"
    # A late failure cannot overwrite completed.
    late = finish_job(job["id"], "failed", error="late failure")
    assert late and late["status"] == "completed"
    assert get_job(job["id"])["status"] == "completed"

    # Terminal job released the unique active slot; next attempt increments.
    second = create_job(task_id, "design", settings=settings)
    assert second["attempt"] == 2
    assert second["status"] == "queued"


def test_atomic_claim_allows_only_one_worker(isolated_env):
    settings = isolated_env
    task_id = _project(settings)
    job = create_job(task_id, "design", settings=settings)

    def _claim(worker: str):
        try:
            return ("ok", mark_running(job["id"], worker_id=worker, settings=settings)["status"])
        except JobLeaseError:
            return ("rejected", None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_claim, ["host-a:111:one", "host-b:222:two"]))
    assert sorted(r[0] for r in results) == ["ok", "rejected"]
    stored = get_job(job["id"])
    assert stored["status"] == "running"
    assert stored["lease_owner"] in {"host-a:111:one", "host-b:222:two"}


def test_lease_heartbeat_ownership_and_cancel_idempotency(isolated_env):
    settings = isolated_env
    task_id = _project(settings)
    job = create_job(task_id, "execution", settings=settings)

    # Cancelling a queued job is immediate, idempotent and releases active_key.
    first_cancel = request_cancel(job_id=job["id"], reason="user")
    second_cancel = request_cancel(job_id=job["id"], reason="timeout")
    assert first_cancel["status"] == second_cancel["status"] == "cancelled"
    assert first_cancel["cancel_reason"] == second_cancel["cancel_reason"] == "user"
    with pytest.raises(JobLeaseError):
        mark_running(job["id"], settings=settings)

    job2 = create_job(task_id, "execution", settings=settings)
    mark_running(job2["id"], worker_id="worker-a", settings=settings)
    assert heartbeat_job(job2["id"], worker_id="worker-b", settings=settings) is False
    assert finish_job(job2["id"], "failed", error="hijack", worker_id="worker-b")["status"] == "running"
    assert heartbeat_job(job2["id"], worker_id="worker-a", settings=settings) is True
    fresh = get_job(job2["id"])
    assert fresh["lease_expires_at"] and fresh["heartbeat_at"]
    # Running cancellation is cooperative: status remains running with flag set.
    requested = request_cancel(job_id=job2["id"], reason="user")
    assert requested["status"] == "running" and requested["cancel_requested"] is True
    assert finish_job(job2["id"], "cancelled", error="任务已取消", worker_id="worker-a")["status"] == "cancelled"


def test_startup_reconcile_preserves_other_live_worker_and_recovers_after_lease(isolated_env):
    settings = isolated_env
    task_id = _project(settings)
    job = create_job(task_id, "design", settings=settings)
    mark_running(job["id"], worker_id="remote-worker:4242:live", settings=settings)
    update_task(task_id, status="running", current_node="design_cases")

    assert reconcile_interrupted_jobs(settings) == []
    still = get_job(job["id"])
    assert still["status"] == "running"
    assert still["lease_owner"] == "remote-worker:4242:live"

    # A fresh API process must not treat the job as stale until its lease ends.
    assert reconcile_job_if_stale(still, settings)["status"] == "running"

    with session_scope() as session:
        row = session.get(BackgroundJob, job["id"])
        assert row is not None
        row.lease_expires_at = utcnow() - timedelta(seconds=5)
        row.heartbeat_at = utcnow() - timedelta(seconds=settings.job_heartbeat_timeout_s + 60)
    recovered = reconcile_interrupted_jobs(settings)
    assert [item["id"] for item in recovered] == [job["id"]]
    assert get_job(job["id"])["status"] == "interrupted"
    # No automatic replay was created.
    assert len(list_jobs(task_id)) == 1


def test_current_worker_job_not_interrupted_by_startup_and_stale_read_marks_interrupted(isolated_env):
    settings = isolated_env
    task_id = _project(settings)
    job = create_job(task_id, "design", settings=settings)
    mark_running(job["id"], settings=settings)
    update_task(task_id, status="running")
    assert reconcile_interrupted_jobs(settings) == []
    assert get_job(job["id"])["status"] == "running"

    # If the watchdog dies and the lease is allowed to expire, reads surface it as interrupted.
    with session_scope() as session:
        row = session.get(BackgroundJob, job["id"])
        assert row is not None
        row.lease_expires_at = utcnow() - timedelta(seconds=5)
    stale = reconcile_job_if_stale(get_job(job["id"]), settings)
    assert stale["status"] == "interrupted"
    assert can_retry("interrupted")