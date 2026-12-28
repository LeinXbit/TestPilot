from __future__ import annotations

import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.config import PROJECT_ROOT
from backend.core import (
    ApprovalRequired,
    ConfirmationRequired,
    CoreValidationError,
    InvalidOperation,
    ProjectCreateInput,
    ProjectNotFound,
    analyze_contract,
    analyze_requirements,
    approve_cases,
    create_project,
    generate_test_cases,
    get_generated_cases,
    get_project_status,
    get_test_report,
    run_api_tests,
)
from backend.rag.ingest import ensure_kb_indexed
from backend.services.project_artifacts import load_approval, save_analysis_job, utc_iso
from backend.services.tasks import latest_event

SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _wait_for(settings, project_id: str, predicate, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    last = get_project_status(project_id, settings=settings)
    while time.time() < deadline:
        last = get_project_status(project_id, settings=settings)
        if predicate(last):
            return last
        if last["phase"] == "failed":
            raise AssertionError(f"project failed while waiting: {last['task'].get('error')}")
        time.sleep(0.15)
    raise AssertionError(f"timeout waiting for project {project_id}; last phase={last['phase']} task={last['task']}")


def _project(settings, name: str = "Core API project", base_url: str | None = None) -> str:
    result = create_project(
        ProjectCreateInput(
            name=name,
            requirement_text=SAMPLE_REQUIREMENT,
            target_key="mock_shop",
            base_url=base_url or settings.mock_api_base_url,
        ),
        settings=settings,
        source="test",
    )
    assert result["status"] == "ok"
    assert result["task_id"] == result["project_id"]
    return result["project_id"]


def test_project_input_forbids_auto_approve_and_unsafe_urls(isolated_env):
    with pytest.raises(ValidationError):
        ProjectCreateInput(name="x", requirement_text="req", target_key="mock_shop", auto_approve=True)  # type: ignore[call-arg]
    with pytest.raises(CoreValidationError):
        create_project(
            ProjectCreateInput(name="x", requirement_text="req", target_key="mock_shop", base_url="http://example.com"),
            settings=isolated_env,
            source="test",
        )
    with pytest.raises(ProjectNotFound):
        get_project_status("missing-project", settings=isolated_env)


def test_core_full_flow_requirements_design_approval_execution_report(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    ensure_kb_indexed(settings)

    project_id = _project(settings)
    status0 = get_project_status(project_id, settings=settings)
    assert status0["phase"] == "draft"
    assert status0["approval"]["recorded"] is False
    assert status0["task"]["error"] is None
    assert any("analyze_requirements" in a for a in status0["next_actions"])

    contract = analyze_contract(project_id=project_id, include_readiness=False, settings=settings)
    assert contract["target_key"] == "mock_shop"
    assert contract["operation_count"] >= 3
    assert any(op["method"] == "GET" and op["path"] == "/api/orders/{order_id}" for op in contract["operations"])
    assert contract["fixtures"], "fixture placeholder catalogue should be exposed"
    with pytest.raises(CoreValidationError):
        analyze_contract(target_key="not_a_target", settings=settings)

    started = analyze_requirements(project_id, settings=settings)
    assert started["status"] in {"running", "completed"}
    status_ready = _wait_for(
        settings,
        project_id,
        lambda s: s["phase"] in {"requirements_ready", "requirement_analysis_failed"},
    )
    if status_ready["phase"] == "requirement_analysis_failed":
        pytest.fail(f"requirement analysis failed: {status_ready['requirement_analysis']}")
    assert status_ready["requirement_analysis"]["job"]["status"] == "completed"
    assert len(status_ready["requirements"]) == 7
    kinds = [r["kind"] for r in status_ready["requirements"]]
    assert kinds.count("functional") == 4 and kinds.count("non_functional") == 3
    assert len(status_ready["requirement_analysis"]["job"]["summary"]) > 0

    cached = analyze_requirements(project_id, settings=settings)
    assert cached["status"] == "completed" and cached["cached"] is True
    assert len(cached["requirements"]) == 7

    gen = generate_test_cases(project_id, settings=settings)
    assert gen["status"] == "running"
    status_review = _wait_for(settings, project_id, lambda s: s["phase"] in {"awaiting_approval", "failed"})
    assert status_review["phase"] == "awaiting_approval"
    assert status_review["cases_count"] == 11
    assert status_review["report_ready"] is False
    cache_event = latest_event(project_id, "requirement_cache_hit")
    assert cache_event is not None, "generate_test_cases should reuse the cached requirement analysis"

    generated = get_generated_cases(project_id, settings=settings)
    assert generated["cases_count"] == 11
    assert generated["phase"] == "awaiting_approval"
    assert len(generated["cases"]) == 11
    assert all(c["status"] == "proposed" for c in generated["cases"])
    assert all(isinstance(c.get("preconditions"), list) and c["preconditions"] for c in generated["cases"])
    assert generated["review"], "review/critic summary should be present"
    coverage = generated["review"]["coverage"]
    assert coverage["functional_total"] == 4 and coverage["functional_covered"] == 4
    assert coverage["nfr_total"] == 3 and coverage["nfr_covered"] == 3
    assert coverage["nfr_coverage_rate"] == 1.0
    assert generated["review"]["verdict"]
    assert generated["approval"]["recorded"] is False

    with pytest.raises(InvalidOperation):
        analyze_requirements(project_id, settings=settings)

    with pytest.raises(ApprovalRequired):
        run_api_tests(project_id, settings=settings)

    with pytest.raises(ConfirmationRequired):
        approve_cases(project_id, approve_all=True, confirmed=False, settings=settings)
    with pytest.raises(CoreValidationError):
        approve_cases(project_id, case_keys=["TC-999"], confirmed=True, settings=settings)
    with pytest.raises(CoreValidationError):
        approve_cases(project_id, confirmed=True, settings=settings)

    all_keys = [c["case_key"] for c in generated["cases"]]
    selected = [key for key in all_keys if key != "TC-002"]
    approved = approve_cases(project_id, case_keys=selected, confirmed=True, note="user rejected TC-002", settings=settings)
    assert approved["status"] == "approved"
    assert approved["approved_case_ids"] == selected
    assert "TC-002" in approved["rejected_case_ids"]
    assert len(approved["rejected_case_ids"]) == 1
    assert approved["phase"] == "approved_awaiting_run"
    assert load_approval(settings, project_id)["approved_case_ids"] == selected
    idempotent = approve_cases(project_id, case_keys=selected, confirmed=True, settings=settings)
    assert idempotent["status"] == "already_approved"

    started_run = run_api_tests(project_id, settings=settings)
    assert started_run["status"] == "running"
    status_done = _wait_for(settings, project_id, lambda s: s["phase"] in {"completed", "failed"})
    assert status_done["phase"] == "completed", status_done["task"].get("error")
    assert status_done["report_ready"] is True
    assert status_done["stats"]["executed"] == 10
    assert status_done["stats"]["passed"] == 10
    assert status_done["stats"]["failed"] == 0
    assert status_done["stats"]["defects"] == 0

    report = get_test_report(project_id, settings=settings)
    assert report["report_ready"] is True
    assert "TestPilot 测试报告" in report["report"]["markdown"]
    assert report["report"]["html"] is None
    assert report["defects"] == []
    assert len(report["executions"]) == 10
    assert report["approval"]["recorded"] is True
    assert report["next_actions"] and "Report complete" in report["next_actions"][0]

    again = run_api_tests(project_id, settings=settings)
    assert again["status"] == "completed" and again["already_completed"] is True


def test_core_bug_scenario_reports_defects_and_blocks_design_bypass(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    ensure_kb_indexed(settings)

    project_id = _project(settings, name="Core bug scenario")
    early_report = get_test_report(project_id, settings=settings)
    assert early_report["report_ready"] is False
    assert early_report["task_status"] == "created"

    assert generate_test_cases(project_id, settings=settings)["status"] == "running"
    status_review = _wait_for(settings, project_id, lambda s: s["phase"] in {"awaiting_approval", "failed"})
    assert status_review["phase"] == "awaiting_approval"
    assert latest_event(project_id, "requirement_cache_hit") is None

    generated = get_generated_cases(project_id, settings=settings)
    assert generated["cases_count"] >= 8
    assert generated["review"].get("verdict")

    with pytest.raises(ApprovalRequired):
        run_api_tests(project_id, settings=settings)
    approved = approve_cases(project_id, approve_all=True, confirmed=True, settings=settings)
    assert len(approved["approved_case_ids"]) == generated["cases_count"]

    assert run_api_tests(project_id, settings=settings)["status"] == "running"
    status_done = _wait_for(settings, project_id, lambda s: s["phase"] in {"completed", "failed"})
    assert status_done["phase"] == "completed"
    assert status_done["stats"], "missing stats"
    assert status_done["stats"]["defects"] >= 2, status_done["stats"]
    report = get_test_report(project_id, settings=settings)
    assert report["report_ready"] is True
    assert len(report["defects"]) == status_done["stats"]["defects"]
    assert "TestPilot 测试报告" in report["report"]["markdown"]


def test_core_stale_analysis_job_is_reported_failed(isolated_env):
    settings = isolated_env
    project_id = _project(settings, name="Stale job")
    save_analysis_job(settings, project_id, {"status": "running", "started_at": utc_iso()})
    status = get_project_status(project_id, settings=settings)
    assert status["phase"] == "requirement_analysis_failed"
    assert status["requirement_analysis"]["job"]["status"] == "failed"
    assert "no longer running" in status["requirement_analysis"]["job"]["error"]