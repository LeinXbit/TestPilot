"""Stage 3 tests: golden dataset, deterministic metrics, comparison, CLI and offline E2E."""
from __future__ import annotations
from tests.support import ADMIN_HEADERS

import copy
import json
from pathlib import Path

import pytest

from backend.evaluation.dataset import (
    DATASETS_DIR,
    DatasetError,
    get_scenario,
    list_datasets,
    load_dataset,
    load_requirement_text,
)
from backend.evaluation.metrics import (
    aggregate_metrics,
    compare_metrics,
    compute_scenario_metrics,
    evaluate_defects,
    evaluate_thresholds,
    extract_request_method_path,
    extract_statuses,
    match_expected_defect,
)
from backend.evaluation.runner import (
    compare_evaluations,
    prompt_bundle_metadata,
    run_evaluation,
)
from backend.evaluation.store import EvaluationStore


def _expected_bug_01():
    return {
        "id": "BUG-01",
        "title": "Missing ownership check",
        "category": "target_bug",
        "method": "GET",
        "path_regex": r"^/api/orders/[^/]+$",
        "expected_status": 403,
        "actual_status": 200,
    }


def _expected_bug_02():
    return {
        "id": "BUG-02",
        "title": "SHIPPED order cancel",
        "category": "target_bug",
        "method": "POST",
        "path_regex": r"^/api/orders/[^/]+/cancel$",
        "expected_status": 409,
        "actual_status": 200,
    }


def _defect(case_key: str, category: str, evidence: dict) -> dict:
    return {
        "case_key": case_key,
        "category": category,
        "severity": "high",
        "title": f"{category} on {case_key}",
        "evidence": evidence,
        "confidence": 0.9,
    }


# --------------------------------------------------------------------------- dataset
def test_golden_dataset_is_versioned_and_requirement_snapshot_is_reproducible():
    datasets = list_datasets()
    ids = {d["id"] for d in datasets}
    assert "mock_shop_v1" in ids
    descriptor = next(d for d in datasets if d["id"] == "mock_shop_v1")
    assert descriptor["version"] == "1.0.0"
    assert descriptor["scenarios"] == ["normal", "bug"]
    assert descriptor["expected_defects"] == {"normal": 0, "bug": 3}

    dataset = load_dataset("mock_shop_v1")
    assert dataset["target_key"] == "mock_shop"
    assert dataset["thresholds"]["min_valid_case_rate"] == 0.8
    assert dataset["thresholds"]["min_requirement_coverage"] == 0.9
    assert dataset["thresholds"]["min_defect_detection_rate"] == 1.0
    assert dataset["thresholds"]["max_false_positives"] == 0
    assert dataset["thresholds"]["max_dedup_rate"] == 0.5
    normal = get_scenario(dataset, "normal")
    bug = get_scenario(dataset, "bug")
    assert normal["expected_defects"] == []
    assert normal["thresholds"]["min_pass_rate"] == 1.0
    bug_ids = [d["id"] for d in bug["expected_defects"]]
    assert bug_ids == ["BUG-01", "BUG-02", "BUG-03"]

    text, digest = load_requirement_text(dataset, verify_hash=True)
    assert len(text) > 500
    assert digest == dataset["requirement_sha256"]

    tampered = copy.deepcopy(dataset)
    tampered["requirement_sha256"] = "0" * 64
    with pytest.raises(DatasetError, match="hash mismatch"):
        load_requirement_text(tampered, verify_hash=True)

    traversal = {"_dataset_dir": str(DATASETS_DIR / "mock_shop_v1"), "requirement_file": "../requirement.md"}
    with pytest.raises(DatasetError, match="inside the dataset directory"):
        load_requirement_text(traversal)

    with pytest.raises(DatasetError):
        load_dataset("does_not_exist")
    v2 = load_dataset("mock_shop_v2")
    assert v2["version"] == "2.0.0"
    assert v2["expected_requirements"] == [
        "REQ-001", "REQ-002", "REQ-003", "REQ-004", "REQ-005", "REQ-006", "REQ-007",
        "NFR-001", "NFR-002", "NFR-003",
    ]
    business = v2["expected_business"]
    assert len(business["rules"]) == 15
    assert len(business["scenarios"]) == 10
    assert len(business["transitions"]) == 4
    assert len(business["api_operations"]) == 7
    assert len(business["api_mapping"]) == 7
    v2_text, v2_digest = load_requirement_text(v2, verify_hash=True)
    assert len(v2_text) > 1500 and v2_digest == v2["requirement_sha256"]
    v2_bug = get_scenario(v2, "bug")
    assert [d["id"] for d in v2_bug["expected_defects"]] == ["BUG-01", "BUG-02", "BUG-03", "BUG-04", "BUG-05"]
    assert v2_bug["expected_results"]["expected_unique_defects"] == 5


def test_evaluate_business_analysis_scores_partial_matches_and_missing():
    from backend.evaluation.metrics import evaluate_business_analysis

    expected = {
        "rules": [
            {"id": "R1", "all_keywords": ["购物车", "正整数"]},
            {"id": "R2", "all_keywords": ["管理员", "403"]},
        ],
        "scenarios": [
            {"id": "S1", "any_keywords": ["创建购物车", "Create Cart"]},
            {"id": "S2", "any_keywords": ["管理员权限"]},
        ],
        "transitions": [
            {"id": "T1", "transition_kind": "normal", "all_keywords": ["取消订单", "CANCELLED"]},
            {"id": "T2", "transition_kind": "illegal", "all_keywords": ["取消已发货订单"]},
        ],
        "api_operations": [
            {"id": "A1", "operation": "POST /api/cart"},
            {"id": "A2", "operation": "GET /api/admin/users"},
        ],
        "api_mapping": [
            {"id": "M1", "requirement_id": "REQ-002", "operation": "POST /api/cart"},
            {"id": "M2", "requirement_id": "REQ-007", "operation": "GET /api/admin/users"},
        ],
    }
    actual = {
        "rules": [{"id": "BR-1", "statement": "购物车 POST /api/cart 正整数数量成功"}, {"id": "BR-2", "statement": "管理员接口"}],
        "scenarios": [{"id": "SC-1", "title": "Create Cart 正常路径"}],
        "transitions": [
            {"id": "TR-1", "transition_kind": "normal", "action": "取消订单", "expected_outcome": "CANCELLED"},
            {"id": "TR-2", "transition_kind": "normal", "action": "取消已发货订单"},
        ],
        "actions": [{"id": "ACT-1", "api_operation": "POST /api/cart", "requirement_ids": ["REQ-002"]}],
    }
    out = evaluate_business_analysis(actual, expected)
    assert out["business_rules_matched"] == 1 and out["business_rule_recall"] == 0.5
    assert out["business_scenarios_matched"] == 1 and out["business_scenario_recall"] == 0.5
    assert out["business_transitions_matched"] == 1 and out["business_transition_recall"] == 0.5
    assert out["api_operations_matched"] == 1 and out["api_operation_coverage"] == 0.5
    assert out["api_mapping_matched"] == 1 and out["api_mapping_coverage"] == 0.5
    assert {h["id"]: h["matched"] for h in out["api_operation_hits"]} == {"A1": True, "A2": False}
    empty = evaluate_business_analysis(None, expected)
    assert empty["business_rules_matched"] == 0 and empty["business_rule_recall"] == 0.0


def test_prompt_bundle_metadata_hashes_prompt_files():
    meta = prompt_bundle_metadata()
    assert len(meta["prompt_bundle_hash"]) == 64
    names = {p["name"] for p in meta["prompts"]}
    assert {"test_design", "review", "defect"} <= names
    for item in meta["prompts"]:
        assert item["version"] == 1
        assert len(item["sha256"]) == 64


# --------------------------------------------------------------------------- matching
def test_extract_request_and_status_support_new_and_legacy_evidence_shapes():
    new_ev = {
        "request_method": "GET",
        "request_url": "http://127.0.0.1:8002/api/orders/1003/?x=1",
        "expected_status": 403,
        "response_status": 200,
    }
    assert extract_request_method_path(new_ev) == ("GET", "/api/orders/1003")
    assert extract_statuses(new_ev) == (403, 200)

    legacy_ev = {
        "request": "GET /api/orders/1003/\nHeaders: {\"Authorization\": \"Bearer x\"}\nBody: {}",
        "expected": "HTTP 403 FORBIDDEN",
        "response": "HTTP 200 {\"order_id\": 1003}",
    }
    assert extract_request_method_path(legacy_ev) == ("GET", "/api/orders/1003")
    assert extract_statuses(legacy_ev) == (403, 200)

    endpoint_only = {"endpoint": "POST /api/orders/{order_id}/cancel", "expected_status": "409", "response_status": "200"}
    assert extract_request_method_path(endpoint_only) == ("POST", "/api/orders/{order_id}/cancel")
    assert extract_statuses(endpoint_only) == (409, 200)


def test_match_expected_defect_handles_new_legacy_and_rejects_mismatches():
    ok_new, detail_new = match_expected_defect(
        _defect(
            "TC-004",
            "target_bug",
            {"request_method": "GET", "request_url": "/api/orders/1003", "expected_status": 403, "response_status": 200},
        ),
        _expected_bug_01(),
    )
    assert ok_new is True and detail_new["reasons"] == []
    assert detail_new["method"] == "GET" and detail_new["path"] == "/api/orders/1003"

    ok_legacy, _ = match_expected_defect(
        _defect(
            "TC-004",
            "product_defect",
            {"request": "GET /api/orders/1003/\nHeaders: {}", "expected": "HTTP 403", "response": "HTTP 200 {}"},
        ),
        _expected_bug_01(),
    )
    assert ok_legacy is True

    ok_bug2, _ = match_expected_defect(
        _defect(
            "TC-006",
            "target_bug",
            {"request_method": "POST", "request_url": "/api/orders/1006/cancel", "expected_status": 409, "response_status": 200},
        ),
        _expected_bug_02(),
    )
    assert ok_bug2 is True

    # Wrong method/path must not match.
    ok_wrong_path, detail_wrong = match_expected_defect(
        _defect(
            "TC-003",
            "target_bug",
            {"request_method": "GET", "request_url": "/api/orders/1003/cancel", "expected_status": 403, "response_status": 200},
        ),
        _expected_bug_01(),
    )
    assert ok_wrong_path is False
    assert any("path" in r for r in detail_wrong["reasons"])

    # Incomplete evidence cannot falsely match a seeded defect.
    ok_incomplete, detail_incomplete = match_expected_defect(
        _defect("TC-x", "target_bug", {"expected": "HTTP 403", "actual": "no response"}),
        _expected_bug_01(),
    )
    assert ok_incomplete is False
    assert detail_incomplete["path"] == ""
    assert detail_incomplete["actual_status"] is None

    # Non-target-bug categories never match.
    ok_category, _ = match_expected_defect(
        _defect(
            "TC-004",
            "test_case_issue",
            {"request_method": "GET", "request_url": "/api/orders/1003", "expected_status": 403, "response_status": 200},
        ),
        _expected_bug_01(),
    )
    assert ok_category is False


def test_evaluate_defects_detection_dedup_and_false_positives():
    defects = [
        _defect("TC-004", "target_bug", {"request_method": "GET", "request_url": "/api/orders/1003", "expected_status": 403, "response_status": 200}),
        _defect("TC-007", "target_bug", {"request": "GET /api/orders/1008/\n", "expected": "HTTP 403", "response": "HTTP 200"}),
        _defect("TC-006", "target_bug", {"request_method": "POST", "request_url": "/api/orders/1006/cancel", "expected_status": 409, "response_status": 200}),
        _defect("TC-099", "target_bug", {"request_method": "GET", "request_url": "/api/orders/9999", "expected_status": 200, "response_status": 404}),
        _defect("TC-002", "test_case_issue", {"request_method": "POST", "request_url": "/api/login", "expected_status": 401, "response_status": 200}),
    ]
    out = evaluate_defects(defects, [_expected_bug_01(), _expected_bug_02()])
    assert out["expected_defects_total"] == 2
    assert out["detected_defects_total"] == 2
    assert out["defect_detection_rate"] == 1.0
    hits = {h["defect_id"]: h for h in out["defect_hits"]}
    assert hits["BUG-01"]["detected"] is True
    assert hits["BUG-01"]["matched_case_keys"] == ["TC-004", "TC-007"]
    assert hits["BUG-02"]["matched_case_keys"] == ["TC-006"]
    assert out["false_positives"] == 1
    assert out["false_positive_defects"][0]["case_key"] == "TC-099"
    assert out["target_bug_reported"] == 4
    assert out["other_defects_reported"] == 1
    assert out["total_defects_reported"] == 5


# --------------------------------------------------------------------------- metrics
def test_compute_scenario_metrics_uses_audit_requirements_and_cost_accounting():
    cases = [
        {"case_key": "TC-1", "requirement_ids": ["REQ-001", "REQ-002"]},
        {"case_key": "TC-2", "requirement_ids": ["REQ-003"]},
        {"case_key": "TC-3", "requirement_ids": ["REQ-003", "UNKNOWN"]},
    ]
    executions = [
        {"case_key": "TC-1", "status": "passed"},
        {"case_key": "TC-2", "status": "passed"},
        {"case_key": "TC-3", "status": "failed"},
    ]
    requirements = [{"req_key": "REQ-001"}, {"req_key": "REQ-002"}, {"req_key": "REQ-003"}, {"req_key": "REQ-004"}]
    defects = [
        _defect("TC-1", "target_bug", {"request_method": "GET", "request_url": "/api/orders/1", "expected_status": 403, "response_status": 200}),
    ]
    audit = {"raw_count": 12, "valid_count": 8, "rejected_count": 2, "deduplicated_count": 2}
    m = compute_scenario_metrics(
        cases=cases,
        executions=executions,
        defects=defects,
        requirements=requirements,
        audit=audit,
        expected_defects=[_expected_bug_01()],
        token_in=1500,
        token_out=500,
        duration_ms=1234.5,
        input_cost_per_1k=0.001,
        output_cost_per_1k=0.002,
        currency="usd",
    )
    assert m["cases_total"] == 3 and m["cases_executed"] == 3
    assert m["passed"] == 2 and m["failed"] == 1 and m["pass_rate"] == 0.6667
    assert m["raw_cases"] == 12 and m["valid_cases"] == 8 and m["rejected_cases"] == 2
    assert m["deduplicated_cases"] == 2
    # Valid rate measures accepted vs hard-rejected submissions; duplicates are tracked separately.
    assert m["valid_case_rate"] == 0.8
    assert m["raw_acceptance_rate"] == 0.6667
    assert m["dedup_rate"] == 0.1667
    assert m["requirements_total"] == 4 and m["requirements_covered"] == 3
    assert m["covered_requirement_ids"] == ["REQ-001", "REQ-002", "REQ-003"]
    assert m["requirement_coverage"] == 0.75
    assert m["expected_defects_total"] == 1 and m["detected_defects_total"] == 1
    assert m["defect_detection_rate"] == 1.0 and m["false_positives"] == 0
    assert m["tokens_in"] == 1500 and m["tokens_out"] == 500 and m["tokens_total"] == 2000
    assert m["estimated_cost"] == round(1500 / 1000 * 0.001 + 500 / 1000 * 0.002, 6)
    assert m["currency"] == "USD"
    assert m["duration_ms"] == 1234.5


def test_aggregate_metrics_rederives_weighted_rates_and_threshold_checks():
    a = compute_scenario_metrics(
        cases=[{"case_key": "a1", "requirement_ids": ["R1"]}, {"case_key": "a2", "requirement_ids": ["R1"]}],
        executions=[{"status": "passed"}, {"status": "failed"}],
        defects=[],
        requirements=[{"req_key": "R1"}],
        audit={"raw_count": 10, "valid_count": 5, "rejected_count": 5},
        expected_defects=[],
        token_in=100,
        token_out=50,
        duration_ms=100,
        input_cost_per_1k=1.0,
        output_cost_per_1k=2.0,
    )
    b = compute_scenario_metrics(
        cases=[{"case_key": f"b{i}", "requirement_ids": ["R1"]} for i in range(8)],
        executions=[{"status": "passed"} for _ in range(8)],
        defects=[],
        requirements=[{"req_key": "R1"}],
        audit={"raw_count": 8, "valid_count": 8, "rejected_count": 0},
        expected_defects=[],
        token_in=900,
        token_out=450,
        duration_ms=900,
        input_cost_per_1k=1.0,
        output_cost_per_1k=2.0,
    )
    agg = aggregate_metrics([a, b])
    # Weighted: 9 / 10 = 0.9, NOT the simple average of 0.5 and 1.0.
    assert agg["pass_rate"] == 0.9
    assert agg["cases_total"] == 10 and agg["cases_executed"] == 10 and agg["passed"] == 9
    assert agg["raw_cases"] == 18 and agg["valid_cases"] == 13 and agg["deduplicated_cases"] == 0
    assert agg["valid_case_rate"] == round(13 / 18, 4)
    assert agg["raw_acceptance_rate"] == round(13 / 18, 4)
    assert agg["dedup_rate"] == 0.0
    assert agg["requirement_coverage"] == 1.0
    assert agg["defect_detection_rate"] == 1.0
    assert agg["tokens_total"] == 1500
    assert agg["estimated_cost"] == round(1000 / 1000 * 1.0 + 500 / 1000 * 2.0, 6)
    assert agg["duration_ms"] == 1000.0

    checks = evaluate_thresholds(
        agg,
        {
            "min_valid_case_rate": 0.8,
            "min_requirement_coverage": 0.9,
            "min_defect_detection_rate": 1.0,
            "max_false_positives": 0,
            "max_dedup_rate": 0.5,
            "min_pass_rate": 0.7,
        },
        scope="aggregate",
    )
    by_metric = {c["metric"]: c for c in checks}
    # 13/18 = 0.7222 is below 0.8.
    assert by_metric["valid_case_rate"]["actual"] == 0.7222
    assert by_metric["valid_case_rate"]["passed"] is False
    assert by_metric["requirement_coverage"]["passed"] is True
    assert by_metric["defect_detection_rate"]["passed"] is True
    assert by_metric["false_positives"]["passed"] is True
    assert by_metric["pass_rate"]["passed"] is True


def test_compare_metrics_allows_different_case_counts_and_reports_direction():
    old = {"cases_total": 10, "pass_rate": 0.8, "valid_case_rate": 0.8, "defect_detection_rate": 1.0, "false_positives": 1, "estimated_cost": 0.02, "duration_ms": 2000}
    new = {"cases_total": 12, "pass_rate": 1.0, "valid_case_rate": 1.0, "defect_detection_rate": 1.0, "false_positives": 0, "estimated_cost": 0.01, "duration_ms": 2500}
    cmp = compare_metrics(old, new)
    assert cmp["metrics"]["cases_total"]["delta"] == 2
    improved = {i["metric"] for i in cmp["improved"]}
    regressions = {r["metric"] for r in cmp["regressions"]}
    assert {"pass_rate", "valid_case_rate", "false_positives", "estimated_cost"} <= improved
    assert "duration_ms" in regressions
    assert "defect_detection_rate" not in improved and "defect_detection_rate" not in regressions
    assert "cases_total" not in improved and "cases_total" not in regressions

    worse = {"cases_total": 12, "pass_rate": 1.0, "valid_case_rate": 0.9, "defect_detection_rate": 0.5, "false_positives": 2, "estimated_cost": 0.01, "duration_ms": 1000}
    cmp2 = compare_metrics(old, worse)
    reg = {r["metric"] for r in cmp2["regressions"]}
    assert {"defect_detection_rate", "false_positives"} <= reg


def test_compare_evaluations_handles_scenario_sets_and_different_counts():
    old = {
        "evaluation_id": "old",
        "generated_at": "2026-01-01T00:00:00Z",
        "passed": False,
        "model": {"name": "m1"},
        "dataset": {"id": "mock_shop_v1", "version": "1.0.0"},
        "metrics": {"cases_total": 10, "pass_rate": 0.8, "defect_detection_rate": 1.0, "false_positives": 1},
        "scenarios": [
            {"id": "normal", "task_id": "t-old-n", "passed": True, "metrics": {"cases_total": 10, "pass_rate": 0.8}},
            {"id": "legacy", "task_id": "t-old-l", "passed": False, "metrics": {"cases_total": 2, "pass_rate": 0.0}},
        ],
    }
    new = {
        "evaluation_id": "new",
        "generated_at": "2026-02-01T00:00:00Z",
        "passed": True,
        "model": {"name": "m2"},
        "dataset": {"id": "mock_shop_v1", "version": "1.0.0"},
        "metrics": {"cases_total": 14, "pass_rate": 1.0, "defect_detection_rate": 1.0, "false_positives": 0},
        "scenarios": [
            {"id": "normal", "task_id": "t-new-n", "passed": True, "metrics": {"cases_total": 14, "pass_rate": 1.0}},
            {"id": "bug", "task_id": "t-new-b", "passed": True, "metrics": {"cases_total": 6, "pass_rate": 1.0}},
        ],
    }
    cmp = compare_evaluations(old, new)
    assert cmp["metrics"]["pass_rate"]["delta"] == 0.2
    assert {i["metric"] for i in cmp["improved"]} >= {"pass_rate", "false_positives"}
    assert cmp["scenarios"]["normal"]["metrics"]["pass_rate"]["delta"] == 0.2
    assert cmp["scenarios"]["legacy"]["only_in"] == "old"
    assert cmp["scenarios"]["bug"]["only_in"] == "new"


# --------------------------------------------------------------------------- offline E2E
def test_golden_dataset_offline_e2e_scores_real_workflow_artifacts(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    normal = run_evaluation(
        "mock_shop_v1",
        settings=isolated_env,
        scenario_ids=["normal"],
        base_url_overrides={"normal": mock_server},
        label="offline normal",
        save=True,
    )
    assert normal["evaluation_id"].startswith("eval-")
    assert normal["system_version"]
    assert normal["dataset"]["requirement_sha256"] == normal["dataset"]["requirement_sha256"].lower()
    nm = normal["metrics"]
    assert nm["cases_total"] == 11 and nm["cases_executed"] == 11
    assert nm["valid_case_rate"] >= 0.8
    assert nm["requirements_total"] == 7 and nm["requirements_covered"] == 7 and nm["requirement_coverage"] == 1.0
    assert nm["expected_defects_total"] == 0
    assert nm["false_positives"] == 0
    assert nm["expected_defects_total"] == 0 and normal["scenarios"][0]["reported_defects"] == []
    assert nm["tokens_total"] >= 0 and nm["duration_ms"] >= 0
    assert normal["scenarios"][0]["task_status"] == "completed"
    assert normal["scenarios"][0]["passed"] is True, normal["failed_checks"]
    assert normal["passed"] is True, normal["failed_checks"]

    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    bug = run_evaluation(
        "mock_shop_v1",
        settings=isolated_env,
        scenario_ids=["bug"],
        base_url_overrides={"bug": mock_server},
        label="offline bug",
        save=True,
    )
    bm = bug["metrics"]
    assert bm["cases_total"] == 11
    assert bm["expected_defects_total"] == 3 and bm["detected_defects_total"] == 3
    assert bm["defect_detection_rate"] == 1.0
    assert bm["false_positives"] == 0
    hits = {h["defect_id"]: h for h in bug["scenarios"][0]["metrics"]["defect_hits"]}
    assert hits["BUG-01"]["detected"] is True and hits["BUG-01"]["matched_case_keys"] == ["TC-004"]
    assert hits["BUG-02"]["detected"] is True and hits["BUG-02"]["matched_case_keys"] == ["TC-006"]
    assert hits["BUG-03"]["detected"] is True and hits["BUG-03"]["matched_case_keys"] == ["TC-009", "TC-011"]
    assert bug["scenarios"][0]["passed"] is True, bug["failed_checks"]
    assert bug["passed"] is True, bug["failed_checks"]

    store = EvaluationStore(isolated_env)
    items = store.list(limit=10)
    assert len(items) == 2
    assert {item["evaluation_id"] for item in items} == {normal["evaluation_id"], bug["evaluation_id"]}
    loaded = store.load(normal["evaluation_id"])
    assert loaded["label"] == "offline normal"

    cmp = compare_evaluations(normal, bug)
    assert cmp["old"]["evaluation_id"] == normal["evaluation_id"]
    assert cmp["new"]["evaluation_id"] == bug["evaluation_id"]
    assert cmp["cases_total"]["old"] == 11 and cmp["cases_total"]["new"] == 11
    assert cmp["scenarios"]["bug"]["only_in"] == "new"

    from fastapi.testclient import TestClient
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        datasets_resp = client.get("/api/evaluations/datasets")
        assert datasets_resp.status_code == 200
        assert any(d["id"] == "mock_shop_v1" for d in datasets_resp.json()["items"])

        list_resp = client.get("/api/evaluations")
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 2

        detail_resp = client.get(f"/api/evaluations/{bug['evaluation_id']}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["metrics"]["defect_detection_rate"] == 1.0

        compare_resp = client.get(
            "/api/evaluations/compare",
            params={"old": normal["evaluation_id"], "new": bug["evaluation_id"]},
        )
        assert compare_resp.status_code == 200
        assert compare_resp.json()["cases_total"]["new"] == 11

        missing = client.get("/api/evaluations/not-a-real-evaluation")
        assert missing.status_code == 404


def test_golden_dataset_v2_offline_e2e_covers_business_and_five_defects(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    normal = run_evaluation(
        "mock_shop_v2",
        settings=isolated_env,
        scenario_ids=["normal"],
        base_url_overrides={"normal": mock_server},
        label="offline v2 normal",
        save=False,
    )
    nm = normal["metrics"]
    assert nm["cases_total"] == 18 and nm["cases_executed"] == 18
    assert nm["pass_rate"] == 1.0
    assert nm["requirements_total"] == 10 and nm["requirements_covered"] == 10
    assert nm["requirement_coverage"] == 1.0
    assert nm["business_rules_expected"] == 15 and nm["business_rules_matched"] == 15
    assert nm["business_scenarios_expected"] == 10 and nm["business_scenarios_matched"] == 10
    assert nm["business_transitions_expected"] == 4 and nm["business_transitions_matched"] == 4
    assert nm["api_operations_expected"] == 7 and nm["api_operations_matched"] == 7
    assert nm["api_mapping_expected"] == 7 and nm["api_mapping_matched"] == 7
    assert nm["defect_detection_rate"] == 1.0 and nm["false_positives"] == 0
    assert normal["scenarios"][0]["passed"] is True, normal["failed_checks"]
    assert normal["passed"] is True, normal["failed_checks"]

    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    bug = run_evaluation(
        "mock_shop_v2",
        settings=isolated_env,
        scenario_ids=["bug"],
        base_url_overrides={"bug": mock_server},
        label="offline v2 bug",
        save=False,
    )
    bm = bug["metrics"]
    assert bm["cases_total"] == 18 and bm["cases_executed"] == 18
    assert bm["failed"] == 6 and bm["passed"] == 12
    assert bm["expected_defects_total"] == 5
    assert bm["detected_defects_total"] == 5 and bm["defect_detection_rate"] == 1.0
    assert bm["false_positives"] == 0 and bm["total_defects_reported"] == 5
    hits = {h["defect_id"]: h for h in bug["scenarios"][0]["metrics"]["defect_hits"]}
    assert set(hits) == {"BUG-01", "BUG-02", "BUG-03", "BUG-04", "BUG-05"}
    assert all(hit["detected"] for hit in hits.values())
    assert hits["BUG-03"]["matched_case_keys"] == ["TC-A08", "TC-A09"]
    assert hits["BUG-04"]["matched_case_keys"] == ["TC-A05"]
    assert hits["BUG-05"]["matched_case_keys"] == ["TC-A16"]
    assert bug["scenarios"][0]["passed"] is True, bug["failed_checks"]
    assert bug["passed"] is True, bug["failed_checks"]


def test_evaluation_cli_run_compare_and_list(isolated_env, mock_server, monkeypatch, capsys):
    from backend.evaluation.cli import main

    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    code = main(
        [
            "run",
            "--dataset",
            "mock_shop_v1",
            "--scenarios",
            "normal",
            "--normal-url",
            mock_server,
            "--label",
            "cli normal",
            "--input-cost-per-1k",
            "0.001",
            "--output-cost-per-1k",
            "0.002",
            "--json",
        ]
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    normal_id = out["evaluation_id"]
    assert out["cost_pricing"]["currency"] == "USD"
    assert out["scenarios"][0]["base_url"] == mock_server

    code = main(["list", "--json"])
    assert code == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 1 and listed[0]["evaluation_id"] == normal_id

    code = main(["compare", "--old", normal_id, "--json"])
    assert code == 0
    compared = json.loads(capsys.readouterr().out)
    assert compared["old"]["evaluation_id"] == normal_id

    code = main(["list-datasets", "--json"])
    assert code == 0
    assert any(d["id"] == "mock_shop_v1" for d in json.loads(capsys.readouterr().out))

    # A threshold failure can gate CI with --fail-on-threshold.
    code = main(["run", "--dataset", "does_not_exist", "--fail-on-threshold"])
    assert code == 2


def test_standalone_cli_initializes_schema_before_running_evaluation(tmp_path, mock_server, monkeypatch, capsys):
    """CLI callers do not pass through FastAPI lifespan; the runner must still create the DB schema."""
    from backend.config import reset_settings_cache
    from backend.database.session import reset_engine
    from backend.evaluation.cli import main

    monkeypatch.setenv("LLM_MODE", "offline")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'cli_standalone.db').as_posix()}")
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("MOCK_API_BASE_URL", mock_server)
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    monkeypatch.setenv("EMBEDDING_API_KEY", "")
    reset_settings_cache()
    reset_engine()
    assert not (tmp_path / "cli_standalone.db").exists()
    try:
        code = main(
            [
                "run",
                "--dataset",
                "mock_shop_v1",
                "--scenarios",
                "normal",
                "--normal-url",
                mock_server,
                "--no-save",
                "--json",
            ]
        )
        assert code == 0, capsys.readouterr().out[-1000:]
        result = json.loads(capsys.readouterr().out)
        assert result["metrics"]["cases_total"] == 11
        assert result["scenarios"][0]["task_status"] == "completed"
        assert result["scenarios"][0]["task_error"] is None
    finally:
        reset_engine()
        reset_settings_cache()
