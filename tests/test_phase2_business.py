from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agents.validation import validate_cases
from backend.config import PROJECT_ROOT
from backend.core import ConfirmationRequired, confirm_business_items, get_business_understanding
from backend.core.errors import CoreValidationError
from backend.graph.runner import approve_task, run_task
from backend.rag.ingest import ensure_kb_indexed
from backend.schemas.task import TaskCreate
from backend.schemas.test_case import TestCase as CaseSchema
from backend.services.business import get_business_analysis
from backend.services.tasks import create_task, get_task, list_cases
from backend.targets.configurable import parse_openapi_endpoints
from tests.support import ADMIN_HEADERS

SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _case_payload(assertion: dict) -> dict:
    return {
        "case_key": "TC-TYPE-1",
        "title": "查询订单响应类型契约",
        "requirement_ids": ["REQ-201"],
        "category": "positive",
        "priority": "P0",
        "request": {"method": "GET", "path": "/api/orders/1001"},
        "expected": {"status_code": 200, "json_assertions": [assertion]},
        "rationale": "响应字段类型遵循 OpenAPI 深层 schema",
    }


def test_openapi_deep_contract_contains_typed_schema_errors_and_idempotency():
    doc = json.loads((PROJECT_ROOT / "mock_api" / "openapi.json").read_text(encoding="utf-8"))
    endpoints = parse_openapi_endpoints(doc, allow_write=True)
    order_get = next(ep for ep in endpoints if ep["method"] == "GET" and ep["path"] == "/api/orders/{order_id}")
    schema = order_get["response_schema"]
    assert schema and schema["type"] == "object"
    assert schema["properties"]["order_id"]["type"] == "integer"
    assert schema["properties"]["amount"]["type"] == "number"
    assert "PAID" in schema["properties"]["status"]["enum"]
    error_codes = {(e["http_status"], e.get("error_code")) for e in order_get["errors"]}
    assert (401, "UNAUTHORIZED") in error_codes
    assert (403, "FORBIDDEN") in error_codes
    assert (404, "ORDER_NOT_FOUND") in error_codes

    order_create = next(ep for ep in endpoints if ep["method"] == "POST" and ep["path"] == "/api/orders")
    assert order_create["idempotency_header"] == "Idempotency-Key"
    assert order_create["request_body_schema"]["properties"]["quantity"]["type"] == "integer"
    create_codes = {e.get("error_code") for e in order_create["errors"]}
    assert {"INVALID_QUANTITY", "UNAUTHORIZED", "PRODUCT_NOT_FOUND"} <= create_codes


def test_validator_rejects_response_type_and_enum_mismatch():
    doc = json.loads((PROJECT_ROOT / "mock_api" / "openapi.json").read_text(encoding="utf-8"))
    endpoints = parse_openapi_endpoints(doc, allow_write=True)
    good = CaseSchema.model_validate(_case_payload({"path": "$.order_id", "op": "eq", "value": 1001}))
    valid, rejected = validate_cases(
        [good],
        allowed_placeholders=set(),
        knowledge_keys=set(),
        requirement_ids={"REQ-201"},
        endpoints=endpoints,
    )
    assert len(valid) == 1 and not rejected

    bad_type = CaseSchema.model_validate(_case_payload({"path": "$.order_id", "op": "eq", "value": "1001"}))
    valid, rejected = validate_cases(
        [bad_type],
        allowed_placeholders=set(),
        knowledge_keys=set(),
        requirement_ids={"REQ-201"},
        endpoints=endpoints,
    )
    assert valid == [] and rejected
    assert any("type" in reason.lower() or "integer" in reason.lower() for reason in rejected[0]["reasons"]), rejected

    bad_enum = CaseSchema.model_validate(_case_payload({"path": "$.status", "op": "eq", "value": "UNKNOWN"}))
    valid, rejected = validate_cases(
        [bad_enum],
        allowed_placeholders=set(),
        knowledge_keys=set(),
        requirement_ids={"REQ-201"},
        endpoints=endpoints,
    )
    assert valid == [] and rejected
    assert any("enum" in reason.lower() or "allowed" in reason.lower() for reason in rejected[0]["reasons"]), rejected

    bad_op = CaseSchema.model_validate(_case_payload({"path": "$.amount", "op": "min_length", "value": 1}))
    valid, rejected = validate_cases(
        [bad_op],
        allowed_placeholders=set(),
        knowledge_keys=set(),
        requirement_ids={"REQ-201"},
        endpoints=endpoints,
    )
    assert valid == [] and rejected
    assert any("incompatible" in reason.lower() and "number" in reason.lower() for reason in rejected[0]["reasons"]), rejected

    from backend.executor.suite_builder import build_suite

    placeholder_case = CaseSchema.model_validate({
        **_case_payload({"path": "$.order_id", "op": "eq", "value": "{{order:alice_paid}}"}),
        "request": {
            "method": "GET",
            "path": "/api/orders/{order_id}",
            "path_params": {"order_id": "{{order:alice_paid}}"},
            "headers": {"Authorization": "Bearer {{token:alice}}"},
        },
    })
    valid, rejected = validate_cases(
        [placeholder_case],
        allowed_placeholders={"order:alice_paid", "token:alice"},
        knowledge_keys=set(),
        requirement_ids={"REQ-201"},
        endpoints=endpoints,
        auth_header="Authorization",
    )
    assert len(valid) == 1 and not rejected, rejected
    assert valid[0]["expected"]["json_assertions"][0]["coerce"] == "integer"
    suite = build_suite(valid, {"order:alice_paid": "1001", "token:alice": "tok"})
    assert suite[0]["expected"]["json_assertions"][0]["value"] == 1001
    assert "coerce" not in suite[0]["expected"]["json_assertions"][0]


def test_workflow_business_understanding_persists_coverage_confirmation_and_report(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    ensure_kb_indexed(settings)

    task = create_task(
        TaskCreate(
            title="阶段 2 业务理解闭环",
            requirement_text=SAMPLE_REQUIREMENT,
            target_base_url=mock_server,
            auto_approve=False,
        ),
        settings=settings,
    )
    result = run_task(task["id"], settings=settings)
    assert result["status"] == "waiting_review", result

    waiting = get_business_analysis(task["id"], settings)
    assert waiting["available"] is True
    assert waiting["source"] in {"llm", "deterministic_fallback"}
    assert waiting["rules"] and waiting["transitions"] and waiting["scenarios"] and waiting["actions"]
    dims = waiting["coverage"]["dimensions"]
    assert dims["scenarios"]["generated"] > 0
    assert dims["scenarios"]["approved"] == 0
    assert dims["scenarios"]["executed"] == 0
    assert dims["scenarios"]["verified"] == 0
    assert all(item["status"] == "generated" for item in dims["scenarios"]["items"] if item["generated"])
    assert all(item["provenance"] in {"requirement", "api_contract", "inferred", "human_confirmed"} for item in waiting["rules"])

    cases = list_cases(task["id"])
    assert any(c["business_scenario_ids"] for c in cases)

    approved_keys = [c["case_key"] for c in cases]
    approve_task(task["id"], approved_case_ids=approved_keys, settings=settings)
    from backend.services.events import update_task

    update_task(task["id"], status="running")
    resumed = run_task(task["id"], resume=True, settings=settings)
    assert resumed["status"] == "completed", resumed

    completed = get_business_analysis(task["id"], settings)
    dims = completed["coverage"]["dimensions"]
    assert dims["scenarios"]["approved"] > 0
    assert dims["scenarios"]["executed"] > 0
    assert dims["scenarios"]["verified"] > 0
    verified_item = next(item for item in dims["scenarios"]["items"] if item["verified"])
    assert verified_item["case_keys"]
    assert get_task(task["id"])["stats"]["business_analysis_available"] is True
    assert get_task(task["id"])["stats"]["business_scenarios_verified"] > 0

    report = Path(get_task(task["id"])["report_path"]).read_text(encoding="utf-8")
    assert "业务理解与场景覆盖" in report
    assert completed["rules"][0]["id"] in report
    assert "状态机与非法转换" in report

    rule_id = completed["rules"][0]["id"]
    with pytest.raises(ConfirmationRequired):
        confirm_business_items(task["id"], rule_ids=[rule_id], confirmed=False, settings=settings)
    with pytest.raises(CoreValidationError):
        confirm_business_items(task["id"], rule_ids=["BRULE-DOES-NOT-EXIST"], confirmed=True, settings=settings)
    confirmed = confirm_business_items(task["id"], rule_ids=[rule_id], confirmed=True, note="人工核对", settings=settings)
    assert any(r["id"] == rule_id and r["confirmed"] and r["provenance"] == "human_confirmed" for r in confirmed["rules"])

    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        response = client.get(f"/api/tasks/{task['id']}/business-analysis")
        assert response.status_code == 200
        payload = response.json()
        assert payload["available"] is True
        assert payload["confirmation_summary"]["rules_confirmed"] >= 1
        assert payload["coverage"]["dimensions"]["scenarios"]["verified"] > 0

        bad = client.post(f"/api/tasks/{task['id']}/business-analysis/confirm", json={"rule_ids": ["NOPE"]})
        assert bad.status_code == 400
        all_confirm = client.post(f"/api/tasks/{task['id']}/business-analysis/confirm", json={"confirm_all": True})
        assert all_confirm.status_code == 200
        assert all_confirm.json()["confirmation_summary"]["all_confirmed"] is True
        assert all_confirm.json()["confirmation"]["updated"] > 0

        cases_api = client.get(f"/api/tasks/{task['id']}/cases")
        assert cases_api.status_code == 200
        assert any(c.get("business_scenario_ids") for c in cases_api.json()["cases"])

    # Core/MCP reads the same persisted artifact and updated confirmation state.
    via_core = get_business_understanding(task["id"], settings=settings)
    assert via_core["available"] is True
    assert via_core["confirmation_summary"]["all_confirmed"] is True