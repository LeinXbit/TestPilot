from __future__ import annotations

import os
import time
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.config import PROJECT_ROOT
from backend.core import ProjectCreateInput, create_project, get_project_status, retry_task
from backend.database.models import BackgroundJob, Task, utcnow
from backend.database.session import session_scope
from backend.graph.runner import run_task
from backend.services.events import update_task
from backend.services.jobs import (
    WORKER_HOSTNAME,
    create_job,
    finish_job,
    get_job,
    list_jobs,
    mark_running,
    monitor_job,
    reconcile_interrupted_jobs,
    reconcile_job_if_stale,
    request_cancel,
)
from tests.support import ADMIN_HEADERS

SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _wait(predicate, timeout: float = 15.0, message: str = "condition not met"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(0.05)
    raise AssertionError(f"{message}; last={last}")


def test_api_job_is_persisted_cancelled_and_retried(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    import backend.core.service as svc

    def _slow_design(job_id: str, project_id: str, worker_settings):
        try:
            with svc.monitor_job(job_id) as monitor:
                current = get_job(job_id) or {}
                while (
                    current.get("attempt", 1) <= 1
                    and not monitor.cancel_reason()
                    and time.monotonic() - monitor._started < 20
                ):
                    time.sleep(0.05)
                reason = monitor.cancel_reason()
                if reason:
                    status = "failed" if reason == "timeout" else "cancelled"
                    update_task(project_id, status=status, error="测试取消", finished_at=utcnow())
                    finish_job(job_id, status, error="测试取消", result={"task_status": status})
                    return
                update_task(project_id, status="completed", current_node="done", finished_at=utcnow())
                finish_job(job_id, "completed", result={"task_status": "completed", "task_id": project_id})
        finally:
            svc._DESIGN_THREADS.pop(project_id, None)

    monkeypatch.setattr(svc, "_design_worker", _slow_design)
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        created = client.post(
            "/api/tasks",
            json={
                "title": "P2 持久化任务",
                "requirement_text": "用户只能查询自己的订单，已发货订单不能取消。",
                "target_key": "mock_shop",
                "target_base_url": mock_server,
                "auto_approve": True,
            },
        )
        assert created.status_code == 201, created.text
        task_id = created.json()["id"]

        run = client.post(f"/api/tasks/{task_id}/run")
        assert run.status_code == 202, run.text
        job_id = run.json()["job_id"]
        assert job_id

        jobs_payload = _wait(
            lambda: (
                p
                if (p := client.get(f"/api/tasks/{task_id}/jobs").json()).get("active_job")
                and p["active_job"]["id"] == job_id
                and p["active_job"]["status"] == "running"
                else None
            ),
            message=f"job did not become active; jobs={client.get(f'/api/tasks/{task_id}/jobs').json()}",
        )
        assert any(j["id"] == job_id and j["kind"] == "design" for j in jobs_payload["jobs"])

        cancel = client.post(f"/api/tasks/{task_id}/cancel")
        assert cancel.status_code == 200, cancel.text
        assert cancel.json()["status"] in {"cancelling", "cancelled"}
        cancelled = _wait(
            lambda: client.get(f"/api/tasks/{task_id}").json()
            if client.get(f"/api/tasks/{task_id}").json().get("status") == "cancelled"
            else None,
            message="task was not cancelled",
        )
        assert cancelled["status"] == "cancelled"

        jobs_after_cancel = client.get(f"/api/tasks/{task_id}/jobs").json()
        latest = jobs_after_cancel["jobs"][0]
        assert latest["id"] == job_id
        assert latest["status"] == "cancelled"
        assert latest["cancel_reason"] == "user"
        assert jobs_after_cancel["active_job"] is None

        # Retry (attempt 2) uses the same durable job ledger and starts a fresh design run.
        retry = client.post(f"/api/tasks/{task_id}/retry")
        assert retry.status_code == 202, retry.text
        assert retry.json()["status"] == "running"
        assert retry.json()["job_id"] != job_id
        completed = _wait(
            lambda: client.get(f"/api/tasks/{task_id}").json()
            if client.get(f"/api/tasks/{task_id}").json().get("status") == "completed"
            else None,
            message="retry did not complete",
        )
        assert completed["status"] == "completed"
        jobs_final = client.get(f"/api/tasks/{task_id}/jobs").json()
        assert len(jobs_final["jobs"]) == 2
        assert jobs_final["jobs"][0]["attempt"] == 2
        assert jobs_final["jobs"][0]["status"] == "completed"


def test_job_timeout_sets_cancel_reason(isolated_env):
    settings = isolated_env
    project = create_project(
        ProjectCreateInput(name="超时任务", requirement_text=SAMPLE_REQUIREMENT, target_key="mock_shop"),
        settings=settings,
        source="test",
    )
    project_id = project["project_id"]
    job = create_job(project_id, "design", timeout_s=1, settings=settings)
    with monitor_job(job["id"]) as monitor:
        _wait(lambda: monitor.cancel_reason() == "timeout", timeout=5.0, message="watchdog did not request timeout")
        assert monitor.timed_out() is True
        finish_job(job["id"], "failed", error="任务已超时")
    stored = get_job(job["id"])
    assert stored is not None
    assert stored["status"] == "failed"
    assert stored["cancel_requested"] is True
    assert stored["cancel_reason"] == "timeout"


def test_restart_reconciliation_and_stale_heartbeat(isolated_env):
    settings = isolated_env
    project = create_project(
        ProjectCreateInput(name="重启恢复", requirement_text=SAMPLE_REQUIREMENT, target_key="mock_shop"),
        settings=settings,
        source="test",
    )
    project_id = project["project_id"]

    running_job = create_job(project_id, "design", settings=settings)
    mark_running(running_job["id"])
    update_task(project_id, status="running", current_node="design_cases")

    # Stale heartbeat detection for a worker that claims to be the current PID but stopped heartbeating.
    with session_scope() as session:
        row = session.get(BackgroundJob, running_job["id"])
        assert row is not None
        row.heartbeat_at = utcnow() - timedelta(seconds=settings.job_heartbeat_timeout_s + 60)
    stale = reconcile_job_if_stale(get_job(running_job["id"]), settings)
    assert stale["status"] == "interrupted"
    assert "心跳超时" in stale["error"] or "已退出" in stale["error"]
    assert "心跳超时" in get_project_status(project_id, settings=settings)["task"]["error"]
    assert get_project_status(project_id, settings=settings)["task"]["status"] == "interrupted"

    # Startup reconciliation: an active job owned by a dead previous worker is
    # interrupted and becomes retryable; no new job is replayed automatically.
    project2 = create_project(
        ProjectCreateInput(name="重启恢复2", requirement_text=SAMPLE_REQUIREMENT, target_key="mock_shop"),
        settings=settings,
        source="test",
    )
    project2_id = project2["project_id"]
    job2 = create_job(project2_id, "execution", settings=settings)
    mark_running(job2["id"], worker_id=f"{WORKER_HOSTNAME}:999999:old", settings=settings)
    update_task(project2_id, status="running", current_node="execute_tests")
    with session_scope() as session:
        row2 = session.get(BackgroundJob, job2["id"])
        assert row2 is not None
        row2.lease_expires_at = utcnow() - timedelta(seconds=5)
        row2.heartbeat_at = utcnow() - timedelta(seconds=settings.job_heartbeat_timeout_s + 60)
    recovered = reconcile_interrupted_jobs(settings)
    assert any(item["id"] == job2["id"] for item in recovered)
    stored2 = get_job(job2["id"])
    assert stored2["status"] == "interrupted"
    assert "服务重启" in stored2["error"]
    status2 = get_project_status(project2_id, settings=settings)
    assert status2["task"]["status"] == "interrupted"
    assert "后台任务中断" in status2["task"]["error"]
    assert audit_events_include(project2_id, "job_interrupted")
    # No automatic replay: still exactly one job record for the task.
    assert len(list_jobs(project2_id)) == 1


def audit_events_include(task_id: str, event_type: str) -> bool:
    from backend.services.tasks import list_events

    return any(event.get("event_type") == event_type for event in list_events(task_id))


def test_runner_observes_requested_cancel_before_running(isolated_env):
    settings = isolated_env
    project = create_project(
        ProjectCreateInput(name="取消运行", requirement_text=SAMPLE_REQUIREMENT, target_key="mock_shop"),
        settings=settings,
        source="test",
    )
    project_id = project["project_id"]
    job = create_job(project_id, "design", settings=settings)
    cancelled = request_cancel(job_id=job["id"], reason="user")
    assert cancelled is not None and cancelled["status"] == "cancelled"

    result = run_task(project_id, resume=False, settings=settings, job_id=job["id"])
    assert result["status"] == "cancelled"
    assert result["cancelled"] is True
    assert get_project_status(project_id, settings=settings)["task"]["status"] == "cancelled"
    finish_job(job["id"], "cancelled")
    assert list_jobs(project_id)[0]["status"] == "cancelled"

    # Retry on a cancelled project with no design checkpoint restarts design from scratch.
    retried = retry_task(project_id, settings=settings)
    assert retried["status"] == "running"
    _wait(
        lambda: get_project_status(project_id, settings=settings)["phase"] in {"awaiting_approval", "failed"},
        timeout=60.0,
        message="retried design did not reach approval",
    )
    status = get_project_status(project_id, settings=settings)
    assert status["phase"] == "awaiting_approval"
    assert status["cases_count"] >= 8
    latest = list_jobs(project_id)[0]
    assert latest["attempt"] == 2
    assert latest["status"] == "completed"
    assert latest["task_status"] == "waiting_review"