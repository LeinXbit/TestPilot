from __future__ import annotations

import time

from fastapi.testclient import TestClient

from backend.config import PROJECT_ROOT
from backend.schemas.target import EndpointSpec, TargetCreate, TargetUpdate
from backend.services.targets import _reachability, create_target, update_target
from tests.support import ADMIN_HEADERS

SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _mock_http_endpoints(settings):
    from backend.targets import get_adapter

    result = []
    for ep in get_adapter("mock_shop", settings).endpoints(settings):
        errors = []
        for err in ep.get("errors") or []:
            errors.append({"http_status": err.get("status") or err.get("http_status"), "error_code": err.get("error_code", ""), "message": err.get("message", "")})
        result.append(
            EndpointSpec(
                method=ep["method"],
                path=ep["path"],
                description=ep.get("description", ""),
                auth=ep.get("auth", "none"),
                request_body=ep.get("request_body"),
                success=ep.get("success", ""),
                errors=errors,
                safe_mutating=ep["method"] != "GET",
            )
        )
    return result


def _wait(client: TestClient, task_id: str, statuses: set[str], timeout_s: float = 90.0) -> dict:
    deadline = time.time() + timeout_s
    last: dict = {}
    while time.time() < deadline:
        resp = client.get(f"/api/tasks/{task_id}")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last.get("status") in statuses:
            return last
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} did not reach {statuses}; last={last.get('status')} error={last.get('error')}")


def test_web_approval_resumes_and_rechecks_revoked_target(isolated_env, mock_server):
    settings = isolated_env
    target = create_target(
        TargetCreate(
            name="Web revocation target",
            adapter_type="http",
            base_url=mock_server,
            endpoints=[EndpointSpec(method="GET", path="/health")],
            authorized=True,
        ),
        settings,
    )
    from backend.database.models import Task
    from backend.database.session import session_scope
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        # Design against builtin fixture adapter so we reach the human approval gate.
        created = client.post(
            "/api/tasks",
            json={
                "title": "Web 授权撤销复核",
                "requirement_text": SAMPLE_REQUIREMENT,
                "target_base_url": mock_server,
                "auto_approve": False,
            },
        )
        assert created.status_code == 201, created.text
        task_id = created.json()["id"]

        run = client.post(f"/api/tasks/{task_id}/run")
        assert run.status_code == 202, run.text
        waiting = _wait(client, task_id, {"waiting_review", "failed"})
        assert waiting["status"] == "waiting_review", waiting.get("error")

        # Bind the already-created (not yet executed) task to the configured target, then revoke it.
        with session_scope() as session:
            row = session.get(Task, task_id)
            assert row is not None
            row.target_key = f"tgt:{target['id']}"
            row.target_id = target["id"]
            row.target_base_url = mock_server
        # Design ran against fixture placeholders; rebind the checkpoint to the configured target
        # (equivalent to a task that was originally designed for this configured target).
        from backend.graph.workflow import build_graph

        graph = build_graph(settings)
        graph.update_state(
            {"configurable": {"thread_id": task_id}},
            {"target_key": f"tgt:{target['id']}", "target_base_url": mock_server},
            as_node="supervisor_gate",
        )
        rebound = graph.get_state({"configurable": {"thread_id": task_id}})
        assert rebound.values.get("target_key") == f"tgt:{target['id']}", rebound.values.get("target_key")
        update_target(target["id"], TargetUpdate(authorized=False), settings)
        approve = client.post(f"/api/tasks/{task_id}/approve", json={"approve_all": True})
        assert approve.status_code == 202, approve.text
        assert approve.json().get("job_id")

        failed = _wait(client, task_id, {"completed", "failed", "waiting_review"})
        final_state = build_graph(settings).get_state({"configurable": {"thread_id": task_id}}).values
        assert failed["status"] == "failed", (failed.get("error"), final_state.get("target_key"), failed.get("stats"))
        error_text = str(failed.get("error") or "")
        assert "ENV_TARGET_NOT_ALLOWED" in error_text or "授权" in error_text or "not allowed" in error_text.lower(), error_text
        assert failed["stats"]["passed"] == 0
        results = client.get(f"/api/tasks/{task_id}/results").json()
        assert results["executions"] and all(e["status"] == "error" for e in results["executions"])
        for row in results["executions"]:
            assert "ENV_TARGET_NOT_ALLOWED" in str(row.get("assertion_message") or "")
        jobs = client.get(f"/api/tasks/{task_id}/jobs").json()
        execution_jobs = [j for j in jobs["jobs"] if j.get("kind") == "execution"]
        assert execution_jobs and execution_jobs[-1]["status"] == "failed"
        assert "ENV_TARGET_NOT_ALLOWED" in str(execution_jobs[-1].get("error") or "") or "授权" in str(execution_jobs[-1].get("error") or "")


def test_mcp_creation_rejects_revoked_configured_target_and_keeps_existing_target_scope(isolated_env, mock_server):
    """MCP shares Core target resolution: revoked configured target cannot be used to create a project."""
    settings = isolated_env
    target = create_target(
        TargetCreate(
            name="MCP revoked target",
            adapter_type="http",
            base_url=mock_server,
            endpoints=[EndpointSpec(method="GET", path="/health")],
            allow_write=True,
            authorized=True,
        ),
        settings,
    )
    update_target(target["id"], TargetUpdate(authorized=False), settings)
    from backend.core import ProjectCreateInput, create_project
    from backend.core.errors import CoreValidationError
    import pytest

    with pytest.raises(CoreValidationError, match="授权"):
        create_project(
            ProjectCreateInput(name="mcp-revoked", requirement_text="req", target_id=target["id"]),
            settings=settings,
            source="mcp",
        )


def test_reachability_probe_blocks_link_local_before_network(isolated_env):
    """Reachability probing enforces network policy and never touches link-local metadata hosts."""
    ok, detail = _reachability("http://169.254.169.254/latest/meta-data", 1.0, isolated_env)
    assert ok is False
    assert "网络策略" in detail