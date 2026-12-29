"""Stage 4 reliability tests: concurrent approval, defect dedup, worker recovery, duplicate submission."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from backend.config import PROJECT_ROOT
from backend.database.models import BackgroundJob, Execution, Task, TestCaseRecord as CaseRow, utcnow
from backend.database.session import session_scope
from backend.graph.runner import ApprovalConflictError, approve_task, run_task
from backend.graph.workflow import build_graph
from backend.schemas.task import TaskCreate
from backend.services.defect_dedup import deduplicate_defects, defect_fingerprint
from backend.services.events import update_task
from backend.services.jobs import (
    create_job,
    get_job,
    list_jobs,
    mark_running,
    monitor_job,
    reconcile_interrupted_jobs,
    request_cancel,
)
from backend.services.task_state import can_retry
from backend.services.tasks import create_task, list_cases, list_results

REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _waiting_task(settings) -> tuple[str, list[str]]:
    task = create_task(
        TaskCreate(title="stage4 approval concurrency", requirement_text=REQUIREMENT, target_base_url=settings.mock_api_base_url, auto_approve=False),
        settings=settings,
    )
    result = run_task(task["id"], settings=settings)
    assert result["status"] == "waiting_review", result
    keys = [c["case_key"] for c in list_cases(task["id"])]
    assert keys
    return task["id"], keys


def test_concurrent_approval_has_single_winner_and_persisted_audit(isolated_env):
    settings = isolated_env
    task_id, keys = _waiting_task(settings)
    subset_a = [keys[0]]
    subset_b = [keys[1]] if len(keys) > 1 else [keys[0]]
    import threading

    barrier = threading.Barrier(2)

    def attempt(keys_subset: list[str]):
        barrier.wait(timeout=5)
        try:
            return ("ok", approve_task(task_id, approved_case_ids=keys_subset, settings=settings))
        except ApprovalConflictError as exc:
            return ("conflict", str(exc))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, [subset_a, subset_b]))

    assert sorted(status for status, _ in results) == ["conflict", "ok"], results
    winner = next(payload for status, payload in results if status == "ok")
    assert len(winner) == 1
    with session_scope() as session:
        task = session.get(Task, task_id)
        assert task is not None
        assert task.approval_status == "approved" and task.approved_at is not None
        records = session.query(CaseRow).filter(CaseRow.task_id == task_id).all()
        approved_keys = [r.case_key for r in records if r.status == "approved"]
        rejected_keys = [r.case_key for r in records if r.status == "rejected"]
        assert approved_keys == winner
        assert len(approved_keys) + len(rejected_keys) == len(keys)
    state = build_graph(settings).get_state({"configurable": {"thread_id": task_id}}).values
    assert state.get("approved_case_ids") == winner
    # A third request cannot overwrite the recorded decision.
    with pytest.raises(ApprovalConflictError):
        approve_task(task_id, approved_case_ids=[keys[-1]], settings=settings)


def test_approval_claim_and_case_statuses_rollback_when_checkpoint_update_fails(isolated_env, monkeypatch):
    settings = isolated_env
    task_id, keys = _waiting_task(settings)
    import backend.graph.runner as runner_module

    def _boom(*args, **kwargs):
        raise RuntimeError("checkpoint unavailable")

    monkeypatch.setattr(runner_module, "build_graph", _boom)
    with pytest.raises(RuntimeError, match="checkpoint unavailable"):
        approve_task(task_id, approved_case_ids=[keys[0]], settings=settings)
    with session_scope() as session:
        task = session.get(Task, task_id)
        assert task is not None and task.approval_status == "" and task.approved_at is None
        assert all(r.status == "proposed" for r in session.query(CaseRow).filter(CaseRow.task_id == task_id).all())


def test_worker_lease_expiry_recovers_interrupted_without_auto_replay(isolated_env):
    settings = isolated_env
    task = create_task(
        TaskCreate(title="stage4 recovery", requirement_text=REQUIREMENT, target_base_url=settings.mock_api_base_url, auto_approve=True),
        settings=settings,
    )
    task_id = task["id"]
    update_task(task_id, status="running", current_node="execute_tests")
    job = create_job(task_id, "execution", settings=settings)
    mark_running(job["id"], worker_id="remote-worker:4242:dead", settings=settings)
    with session_scope() as session:
        row = session.get(BackgroundJob, job["id"])
        assert row is not None
        row.lease_expires_at = utcnow() - timedelta(seconds=5)
        row.heartbeat_at = utcnow() - timedelta(seconds=settings.job_heartbeat_timeout_s + 30)
    recovered = reconcile_interrupted_jobs(settings)
    assert [j["id"] for j in recovered] == [job["id"]]
    stored = get_job(job["id"])
    assert stored["status"] == "interrupted"
    with session_scope() as session:
        task_row = session.get(Task, task_id)
        assert task_row is not None and task_row.status == "interrupted"
        job_row = session.get(BackgroundJob, job["id"])
        assert job_row is not None and job_row.active_key is None
        assert session.query(Execution).filter(Execution.task_id == task_id).count() == 0
    assert len(list_jobs(task_id)) == 1, "recovery must never auto-create a replay job"
    assert can_retry("interrupted")


def test_duplicate_submission_returns_existing_active_job_and_monitor_timeout_cancels(isolated_env):
    settings = isolated_env
    task = create_task(
        TaskCreate(title="stage4 duplicate submit", requirement_text=REQUIREMENT, target_base_url=settings.mock_api_base_url, auto_approve=True),
        settings=settings,
    )
    task_id = task["id"]
    # Active design-like job blocks start_workflow_job and returns the same job id.
    job = create_job(task_id, "design", settings=settings)
    from backend.core import job_control
    from backend.core.workers import design_worker, run_worker

    first = job_control.start_workflow_job(
        task_id, resume=False, settings=settings, source="test", design_worker=design_worker, run_worker=run_worker
    )
    assert first["status"] == "running" and first["job_id"] == job["id"]
    assert len(list_jobs(task_id)) == 1
    # Cancel the queued job; duplicate submit must not create a second job for a terminal status.
    cancelled = request_cancel(job_id=job["id"], reason="user")
    assert cancelled["status"] == "cancelled"
    assert len(list_jobs(task_id)) == 1
    # Timeout watchdog marks a long-running job with cancel_requested + reason=timeout.
    job2 = create_job(task_id, "execution", timeout_s=1, settings=settings)
    with monitor_job(job2["id"], settings=settings) as monitor:
        assert monitor.claimed is True
        deadline = time.time() + 5
        while time.time() < deadline and not monitor.timed_out():
            time.sleep(0.15)
        assert monitor.timed_out() is True
    stored = get_job(job2["id"])
    assert stored["cancel_reason"] == "timeout" and stored["cancel_requested"] is True


def test_defect_dedup_merges_same_semantics_but_keeps_distinct_bugs():
    def _defect(key: str, expected: int, actual: int, severity: str = "high", path: str = "/api/orders/101"):
        return {
            "case_key": key,
            "category": "target_bug",
            "severity": severity,
            "title": "broken authz",
            "confidence": 0.8,
            "evidence": {
                "request": f"GET {path}\nHeaders: {{}}",
                "expected_status": expected,
                "response_status": actual,
                "expected": f"HTTP {expected}",
                "actual": f"HTTP {actual}",
            },
        }

    same_a = _defect("TC-A", 403, 200, "high", "/api/orders/101")
    same_b = _defect("TC-B", 403, 200, "critical", "/api/orders/202")
    other = _defect("TC-C", 401, 200, "high", "/api/orders/101")
    assert defect_fingerprint(same_a) == defect_fingerprint(same_b)
    assert defect_fingerprint(same_a) != defect_fingerprint(other)
    merged = deduplicate_defects([same_a, same_b, other])
    assert len(merged) == 2
    first = merged[0]
    assert first["case_key"] == "TC-A"
    assert set(first["related_case_keys"]) == {"TC-A", "TC-B"}
    assert first["occurrence_count"] == 2
    assert first["severity"] == "critical"
    assert merged[1]["case_key"] == "TC-C" and merged[1]["occurrence_count"] == 1