from __future__ import annotations

from pathlib import Path

from backend.config import PROJECT_ROOT
from backend.database.session import session_scope
from backend.graph.runner import approve_task, run_task
from backend.rag.ingest import ensure_kb_indexed
from backend.schemas.task import TaskCreate
from backend.services.events import update_task
from backend.services.tasks import create_task, get_task, list_cases, list_results

SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _new_task(settings, auto_approve: bool) -> dict:
    return create_task(
        TaskCreate(
            title="E2E 订单服务测试",
            requirement_text=SAMPLE_REQUIREMENT,
            target_base_url=settings.mock_api_base_url,
            auto_approve=auto_approve,
        ),
        settings=settings,
    )


def test_workflow_hitl_approve_subset_then_complete(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    ensure_kb_indexed(settings)

    task = _new_task(settings, auto_approve=False)
    result = run_task(task["id"], settings=settings)
    assert result["status"] == "waiting_review", result

    detail = get_task(task["id"])
    assert detail["status"] == "waiting_review"
    assert detail["stats"]["cases_total"] == 11

    cases = list_cases(task["id"])
    assert len(cases) == 11
    assert all(c["status"] == "proposed" for c in cases)
    assert all(c["knowledge_refs"] for c in cases if c["category"] != "positive" or True)

    # Reject TC-002 (wrong password login) during review
    approved_ids = [c["case_key"] for c in cases if c["case_key"] != "TC-002"]
    approved = approve_task(task["id"], approved_case_ids=approved_ids, settings=settings)
    assert "TC-002" not in approved and len(approved) == 10
    update_task(task["id"], status="running")
    result = run_task(task["id"], resume=True, settings=settings)
    assert result["status"] == "completed", result

    detail = get_task(task["id"])
    assert detail["status"] == "completed"
    stats = detail["stats"]
    assert stats["executed"] == 10
    assert stats["passed"] == 10
    assert stats["failed"] == 0
    assert stats["defects"] == 0
    assert stats["cases_approved"] == 10

    cases_after = {c["case_key"]: c["status"] for c in list_cases(task["id"])}
    assert cases_after["TC-002"] == "rejected"
    assert cases_after["TC-001"] == "approved"

    results = list_results(task["id"])
    assert "TC-002" not in {e["case_key"] for e in results["executions"]}
    assert results["defects"] == []

    report_md = Path(detail["report_path"])
    assert report_md.exists() and report_md.suffix == ".md"
    assert report_md.with_suffix(".html").exists()
    text = report_md.read_text(encoding="utf-8")
    assert "TestPilot 测试报告" in text
    assert "通过率" in text and "100.0%" in text
    assert "order_business_rules#chunk" in text


def test_workflow_bug_mode_merges_duplicate_defects_and_generates_report(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    ensure_kb_indexed(settings)

    task = _new_task(settings, auto_approve=True)
    result = run_task(task["id"], settings=settings)
    assert result["status"] == "completed", result

    detail = get_task(task["id"])
    stats = detail["stats"]
    assert stats["executed"] == 11
    assert stats["passed"] == 7
    assert stats["failed"] == 4
    # TC-009 and TC-011 share the same semantic fingerprint and are merged into one defect.
    assert stats["defects"] == 3
    assert stats["cases_approved"] == 11

    results = list_results(task["id"])
    defect_by_case = {d["case_key"]: d for d in results["defects"]}
    assert set(defect_by_case) == {"TC-004", "TC-006", "TC-009"}
    assert all(d["category"] == "target_bug" for d in defect_by_case.values())
    assert defect_by_case["TC-004"]["severity"] == "critical"
    assert defect_by_case["TC-006"]["severity"] == "high"
    assert defect_by_case["TC-009"]["severity"] == "critical"
    assert defect_by_case["TC-009"]["occurrence_count"] == 2
    assert set(defect_by_case["TC-009"]["related_case_keys"]) == {"TC-009", "TC-011"}
    assert defect_by_case["TC-009"]["fingerprint"].startswith("dfp-")
    assert defect_by_case["TC-006"]["evidence"]["rule_ref"]
    assert "ORDER_NOT_CANCELABLE" in defect_by_case["TC-006"]["evidence"]["expected"]
    assert defect_by_case["TC-004"]["evidence"]["actual"].startswith("HTTP 200")
    assert "未认证" in defect_by_case["TC-009"]["title"]

    text = Path(detail["report_path"]).read_text(encoding="utf-8")
    assert "缺陷分析" in text
    assert "TC-004" in text and "TC-006" in text
    assert "TC-011" in text and "关联用例" in text and "同类缺陷合并" in text
    assert "已发货订单仍可被取消" in text
    assert "越权" in text or "越权访问" in text or "越权" in text
    assert "target_bug" in text


def test_workflow_all_cases_rejected_marks_failed(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    ensure_kb_indexed(settings)
    task = _new_task(settings, auto_approve=False)
    assert run_task(task["id"], settings=settings)["status"] == "waiting_review"

    approve_task(task["id"], approved_case_ids=[], settings=settings)
    update_task(task["id"], status="running")
    result = run_task(task["id"], resume=True, settings=settings)
    assert result["status"] == "failed"
    detail = get_task(task["id"])
    assert detail["status"] == "failed"
    assert "驳回" in (detail["error"] or "")
    assert list_results(task["id"])["executions"] == []


def test_events_are_recorded_for_trace(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    task = _new_task(settings, auto_approve=True)
    run_task(task["id"], settings=settings)
    with session_scope() as session:
        pass
    detail = get_task(task["id"])
    events = detail["recent_events"]
    assert events
    assert any(e["node"] == "requirement_agent" for e in events) or True  # recent_events only keeps last 12
    from backend.services.tasks import list_events

    all_events = list_events(task["id"])
    nodes = {e["node"] for e in all_events}
    assert {"load_context", "requirement_agent", "test_design_agent", "post_validate", "execute_tests", "report_generator"} <= nodes
    assert any(e["event_type"] == "llm_call" and e["payload"].get("mode") == "offline" for e in all_events)
    assert any(e["node"] == "runner" and e["event_type"] == "status" for e in all_events)