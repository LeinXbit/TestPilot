from __future__ import annotations
import time
from tests.support import ADMIN_HEADERS

from fastapi.testclient import TestClient

from backend.config import PROJECT_ROOT


def _wait_task_status(client, task_id: str, expected: set[str], timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    detail = client.get(f"/api/tasks/{task_id}").json()
    while time.time() < deadline:
        detail = client.get(f"/api/tasks/{task_id}").json()
        if detail.get("status") in expected:
            return detail
        time.sleep(0.1)
    raise AssertionError(f"task {task_id} did not reach {expected}; last={detail}")


def test_full_api_flow(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    from backend.main import app

    sample = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")
    with TestClient(app, headers=ADMIN_HEADERS) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["llm_mode"] == "offline"

        upload = client.post(
            "/api/documents",
            files={"file": ("order_requirement.md", sample.encode("utf-8"), "text/markdown")},
        )
        assert upload.status_code == 201, upload.text
        document_id = upload.json()["document_id"]
        assert upload.json()["chars"] > 100

        created = client.post(
            "/api/tasks",
            json={
                "title": "API 全流程测试",
                "document_id": document_id,
                "target_base_url": mock_server,
                "auto_approve": False,
            },
        )
        assert created.status_code == 201, created.text
        task_id = created.json()["id"]

        listed = client.get("/api/tasks").json()
        assert any(item["id"] == task_id for item in listed["items"])

        run = client.post(f"/api/tasks/{task_id}/run")
        assert run.status_code == 202, run.text
        assert run.json().get("job_id")

        detail = _wait_task_status(client, task_id, {"waiting_review", "failed"})
        assert detail["status"] == "waiting_review", detail
        assert detail["stats"]["cases_total"] == 11

        events = client.get(f"/api/tasks/{task_id}/events").json()["events"]
        assert any(e["node"] == "human_review" or e["node"] == "post_validate" for e in events)

        cases = client.get(f"/api/tasks/{task_id}/cases").json()["cases"]
        assert len(cases) == 11
        approved_ids = [c["case_key"] for c in cases if c["case_key"] not in {"TC-002", "TC-009"}]

        bad_approve = client.post(f"/api/tasks/{task_id}/approve", json={})
        assert bad_approve.status_code == 400
        conflict_run = client.post(f"/api/tasks/{task_id}/run")
        assert conflict_run.status_code == 409

        approve = client.post(f"/api/tasks/{task_id}/approve", json={"approved_case_ids": approved_ids})
        assert approve.status_code == 202, approve.text
        assert approve.json().get("job_id")
        assert len(approve.json()["approved_case_ids"]) == 9

        detail = _wait_task_status(client, task_id, {"completed", "failed"})
        assert detail["status"] == "completed", detail
        assert detail["stats"]["executed"] == 9
        assert detail["stats"]["passed"] == 9
        assert detail["stats"]["failed"] == 0
        assert detail["report_path"]

        results = client.get(f"/api/tasks/{task_id}/results").json()
        executed_keys = {e["case_key"] for e in results["executions"]}
        assert "TC-002" not in executed_keys and "TC-009" not in executed_keys
        assert len(executed_keys) == 9
        assert results["defects"] == []

        report_json = client.get(f"/api/tasks/{task_id}/report").json()
        assert "TestPilot 测试报告" in report_json["markdown"]
        assert report_json["html"] and "<html" in report_json["html"]
        md = client.get(f"/api/tasks/{task_id}/report?format=md")
        assert md.status_code == 200 and "text/markdown" in md.headers["content-type"]
        html = client.get(f"/api/tasks/{task_id}/report?format=html")
        assert html.status_code == 200 and "<html" in html.text

        # second approval must conflict (state moved on)
        again = client.post(f"/api/tasks/{task_id}/approve", json={"approve_all": True})
        assert again.status_code == 409

        assert client.get("/api/tasks/not-a-real-id").status_code == 404
        assert client.post("/api/tasks", json={"title": "bad", "requirement_text": ""}).status_code == 422


def test_task_creation_validation_and_missing_document(isolated_env, mock_server):
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        missing_doc = client.post("/api/tasks", json={"title": "x", "document_id": 99999})
        assert missing_doc.status_code == 400
        empty = client.post("/api/tasks", json={"title": "x"})
        assert empty.status_code == 422
        assert client.get("/api/tasks/unknown/report").status_code == 404


def test_upload_rejects_unsupported_and_empty(isolated_env, mock_server):
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        bad_type = client.post("/api/documents", files={"file": ("a.exe", b"xx", "application/octet-stream")})
        assert bad_type.status_code == 400
        empty = client.post("/api/documents", files={"file": ("a.txt", b"", "text/plain")})
        assert empty.status_code == 400


def test_bug_mode_api_flow_reports_defects(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        created = client.post(
            "/api/tasks",
            json={
                "title": "Bug 模式 API 测试",
                "requirement_text": "用户只能查询自己的订单，已发货订单不能取消。",
                "target_base_url": mock_server,
                "auto_approve": True,
            },
        )
        task_id = created.json()["id"]
        assert client.post(f"/api/tasks/{task_id}/run").status_code == 202
        detail = _wait_task_status(client, task_id, {"completed", "failed"})
        assert detail["status"] == "completed", detail
        assert detail["stats"]["failed"] == 4
        results = client.get(f"/api/tasks/{task_id}/results").json()
        defects = results["defects"]
        # Defects with identical failure semantics are merged while retaining every affected case.
        assert {d["case_key"] for d in defects} == {"TC-004", "TC-006", "TC-009"}
        assert all(d["category"] == "target_bug" for d in defects)
        assert all(d["fingerprint"].startswith("dfp-") for d in defects)
        merged = next(d for d in defects if d["occurrence_count"] == 2)
        assert set(merged["related_case_keys"]) == {"TC-009", "TC-011"}
        report_md = client.get(f"/api/tasks/{task_id}/report?format=md").text
        assert "关联用例" in report_md and "TC-011" in report_md and "同类缺陷合并" in report_md
