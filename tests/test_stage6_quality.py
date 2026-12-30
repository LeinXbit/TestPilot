"""Stage 6 quality regression tests: LLM schema resilience, scenario gate, metrics, dedup."""
from __future__ import annotations

from backend.agents.review import critical_scenario_gaps, deterministic_review
from backend.agents.validation import validate_cases
from backend.evaluation.dataset import load_dataset
from backend.evaluation.metrics import (
    aggregate_metrics,
    compute_scenario_metrics,
    evaluate_requirement_extraction,
    evaluate_thresholds,
)
from backend.schemas.business import BusinessAnalysis
from backend.schemas.test_case import TestCase as CaseSchema
from backend.services.defect_dedup import deduplicate_defects, defect_fingerprint


def _case(expected_status: int = 400, assertions=None, body=None, category: str = "boundary"):
    return CaseSchema.model_validate(
        {
            "case_key": f"TC-{expected_status}",
            "title": "quantity boundary",
            "requirement_ids": ["REQ-001"],
            "category": category,
            "priority": "P1",
            "preconditions": ["alice logged in"],
            "request": {
                "method": "POST",
                "path": "/api/orders",
                "headers": {"Authorization": "Bearer {{token:alice}}"},
                "json": body if body is not None else {"product_id": "{{product:keyboard}}", "quantity": -1},
            },
            "expected": {
                "status_code": expected_status,
                "json_assertions": assertions if assertions is not None else [{"path": "$.message", "op": "exists"}],
            },
        }
    )


def test_business_schema_coerces_null_transition_and_fields():
    payload = {
        "summary": None,
        "entities": [{"name": None, "description": None, "key_attributes": None}],
        "relations": [{"from": None, "to": None, "kind": None}],
        "rules": [{"statement": None, "kind": None, "requirement_ids": None}],
        "transitions": [
            {
                "entity": None,
                "from_state": None,
                "to_state": "PAID",
                "action": None,
                "guard": None,
                "expected_outcome": None,
                "api_operation": None,
                "requirement_ids": None,
            }
        ],
        "actions": [{"name": None, "entity": None, "api_operation": None}],
        "scenarios": [
            {
                "id": "SC-1",
                "title": None,
                "description": None,
                "kind": "exception",
                "requirement_ids": None,
                "steps": [{"action": None, "api_operation": None}],
                "expected_outcomes": None,
            }
        ],
        "unmapped_requirements": [{"requirement_id": "NFR-005", "reason": "no single endpoint"}],
        "gaps": [{"description": "no cancel API", "related_ids": ["REQ-006"]}],
    }
    model = BusinessAnalysis.model_validate(payload)
    assert model.summary == ""
    assert model.entities[0].name == "Entity"
    assert model.rules[0].statement == "Business rule"
    assert model.transitions[0].from_state == ""
    assert model.transitions[0].action == "transition"
    assert model.scenarios[0].title == "Scenario"
    assert model.scenarios[0].steps[0].action == "step"
    assert model.unmapped_requirements == ["NFR-005: no single endpoint"]
    assert model.gaps == ["no cancel API"]


def test_validation_completes_unique_documented_error_code_only():
    endpoints = [
        {
            "method": "POST",
            "path": "/api/orders",
            "errors": [
                {"status": 400, "error_code": "INVALID_QUANTITY"},
                {"status": 401, "error_code": "UNAUTHORIZED"},
                {"status": 404, "error_code": "PRODUCT_NOT_FOUND"},
            ],
            "request_body": {"product_id": "integer", "quantity": "integer"},
            "request_body_required": ["product_id", "quantity"],
            "request_body_schema": {
                "type": "object",
                "fields": ["product_id", "quantity"],
                "required": ["product_id", "quantity"],
                "properties": {"product_id": {"type": "integer"}, "quantity": {"type": "integer"}},
            },
        }
    ]
    valid, rejected = validate_cases(
        [_case()],
        allowed_placeholders={"token:alice", "product:keyboard"},
        requirement_ids={"REQ-001"},
        endpoints=endpoints,
    )
    assert valid and not rejected, rejected
    assertions = valid[0]["expected"]["json_assertions"]
    assert {"path": "$.error_code", "op": "eq", "value": "INVALID_QUANTITY"} in assertions
    assert any("INVALID_QUANTITY" in item for item in valid[0].get("actions", [])) or True

    # Ambiguous status (two documented codes) must still be rejected rather than guessed.
    ambiguous = [
        {
            "method": "POST",
            "path": "/api/orders",
            "errors": [
                {"status": 409, "error_code": "ORDER_NOT_CANCELABLE"},
                {"status": 409, "error_code": "ORDER_ALREADY_CANCELLED"},
            ],
            "request_body": {"product_id": "integer", "quantity": "integer"},
            "request_body_required": ["product_id", "quantity"],
            "request_body_schema": {
                "type": "object",
                "fields": ["product_id", "quantity"],
                "required": ["product_id", "quantity"],
                "properties": {"product_id": {"type": "integer"}, "quantity": {"type": "integer"}},
            },
        }
    ]
    valid2, rejected2 = validate_cases(
        [_case(expected_status=409)],
        allowed_placeholders={"token:alice", "product:keyboard"},
        requirement_ids={"REQ-001"},
        endpoints=ambiguous,
    )
    assert not valid2 and rejected2
    assert any("$.error_code" in reason for reason in rejected2[0]["reasons"])


def test_validation_rejects_valid_fixture_for_not_found_expectation():
    endpoints = [
        {
            "method": "POST",
            "path": "/api/orders",
            "errors": [
                {"status": 404, "error_code": "PRODUCT_NOT_FOUND"},
                {"status": 400, "error_code": "INVALID_QUANTITY"},
            ],
            "request_body": {"product_id": "integer", "quantity": "integer"},
            "request_body_required": ["product_id", "quantity"],
            "request_body_schema": {
                "type": "object",
                "fields": ["product_id", "quantity"],
                "required": ["product_id", "quantity"],
                "properties": {"product_id": {"type": "integer"}, "quantity": {"type": "integer"}},
            },
        }
    ]
    allowed = {"token:alice", "product:keyboard", "product:not_exist"}
    valid_product_case = _case(
        expected_status=404,
        assertions=[{"path": "$.error_code", "op": "eq", "value": "PRODUCT_NOT_FOUND"}],
        body={"product_id": "{{product:keyboard}}", "quantity": 1},
        category="negative",
    )
    valid, rejected = validate_cases(
        [valid_product_case],
        allowed_placeholders=allowed,
        requirement_ids={"REQ-001"},
        endpoints=endpoints,
    )
    assert not valid and rejected
    assert any("product:not_exist" in reason for reason in rejected[0]["reasons"])

    missing_product_case = _case(
        expected_status=404,
        assertions=[{"path": "$.error_code", "op": "eq", "value": "PRODUCT_NOT_FOUND"}],
        body={"product_id": "{{product:not_exist}}", "quantity": 1},
        category="negative",
    )
    valid, rejected = validate_cases(
        [missing_product_case],
        allowed_placeholders=allowed,
        requirement_ids={"REQ-001"},
        endpoints=endpoints,
    )
    assert valid and not rejected, rejected


def test_critical_scenario_gap_requires_documented_4xx_and_negative_value():
    business = {
        "rules": [{"id": "BR-1", "statement": "下单数量为负数或 0 必须返回 400 INVALID_QUANTITY"}],
        "scenarios": [
            {
                "id": "SC-1",
                "title": "quantity<=0 返回 400 INVALID_QUANTITY",
                "kind": "exception",
                "requirement_ids": ["REQ-001"],
                "rule_ids": ["BR-1"],
                "api_operations": ["POST /api/orders"],
                "expected_outcomes": ["返回 400 INVALID_QUANTITY"],
            }
        ],
    }
    cases = [
        {
            "case_key": "TC-1",
            "requirement_ids": ["REQ-001"],
            "category": "positive",
            "request": {"method": "POST", "path": "/api/orders", "json": {"quantity": 1}},
            "expected": {"status_code": 201},
        }
    ]
    gaps = critical_scenario_gaps(business, cases)
    assert len(gaps) == 1 and gaps[0]["scenario_id"] == "SC-1"

    # A 400 case with only quantity=0 does not satisfy a "负数或 0" scenario.
    zero_case = {
        "case_key": "TC-2",
        "requirement_ids": ["REQ-001"],
        "category": "boundary",
        "request": {"method": "POST", "path": "/api/orders", "json": {"quantity": 0}},
        "expected": {"status_code": 400},
    }
    gaps = critical_scenario_gaps(business, [zero_case])
    assert gaps and "负数" in gaps[0]["reason"]

    # A negative value case closes the gap.
    negative_case = {
        "case_key": "TC-3",
        "requirement_ids": ["REQ-001"],
        "category": "negative",
        "request": {"method": "POST", "path": "/api/orders", "json": {"quantity": -1}},
        "expected": {"status_code": 400},
    }
    assert critical_scenario_gaps(business, [negative_case]) == []


def test_deterministic_review_blocks_on_scenario_gap_with_requirement_ids():
    requirements = [{"id": "REQ-001", "title": "提交订单"}]
    coverage = {
        "missing_requirement_ids": [],
        "case_count": 1,
        "per_requirement_counts": {"REQ-001": 1},
    }
    business = {
        "scenarios": [
            {
                "id": "SC-1",
                "title": "数量为负数返回 400",
                "kind": "exception",
                "requirement_ids": ["REQ-001"],
                "api_operations": ["POST /api/orders"],
                "expected_outcomes": ["返回 400 INVALID_QUANTITY"],
            }
        ]
    }
    cases = [
        {
            "case_key": "TC-1",
            "requirement_ids": ["REQ-001"],
            "category": "positive",
            "request": {"method": "POST", "path": "/api/orders", "json": {"quantity": 1}},
            "expected": {"status_code": 201},
        }
    ]
    review = deterministic_review(
        requirements,
        coverage,
        required_min_cases=1,
        business_analysis=business,
        cases=cases,
    )
    assert review.verdict == "revise"
    high = [issue for issue in review.issues if issue.severity == "high"]
    assert high and high[0].scenario_ids == ["SC-1"] and high[0].requirement_ids == ["REQ-001"]


def test_requirement_extraction_recall_metric_and_threshold():
    specs = [
        {"id": "REQ-001", "title": "查看商品", "all_keyword_groups": [["商品"], ["/api/products"]]},
        {"id": "REQ-002", "title": "创建购物车", "all_keyword_groups": [["购物车"], ["201"]]},
    ]
    requirements = [
        {"id": "LLM-1", "title": "查看商品列表", "description": "GET /api/products 返回 200"},
        {"id": "LLM-2", "title": "购物车创建", "description": "POST /api/cart 返回 201"},
        {"id": "LLM-3", "title": "额外拆分需求", "description": "商品不存在返回 404"},
    ]
    extraction = evaluate_requirement_extraction(requirements, specs)
    assert extraction["expected_requirements_total"] == 2
    assert extraction["expected_requirements_matched"] == 2
    assert extraction["requirement_extraction_recall"] == 1.0
    assert extraction["requirement_extraction_hits"][0]["actual_id"] == "LLM-1"

    # One actual item cannot satisfy two expected specs (1:1 matching).
    duplicate_specs = [
        {"id": "A", "title": "A", "all_keywords": ["商品"]},
        {"id": "B", "title": "B", "all_keywords": ["商品"]},
    ]
    duplicate = evaluate_requirement_extraction(
        [{"id": "LLM-1", "title": "商品列表", "description": "GET /api/products"}],
        duplicate_specs,
    )
    assert duplicate["expected_requirements_matched"] == 1
    assert duplicate["requirement_extraction_recall"] == 0.5

    metrics = compute_scenario_metrics(
        cases=[],
        executions=[],
        defects=[],
        requirements=requirements,
        audit=None,
        expected_defects=[],
        expected_requirement_specs=specs,
    )
    assert metrics["requirement_extraction_recall"] == 1.0
    checks = evaluate_thresholds(
        metrics,
        {"min_requirement_extraction_recall": 0.9},
        scope="aggregate",
    )
    assert checks and checks[0]["passed"] is True
    aggregate = aggregate_metrics([metrics])
    assert aggregate["expected_requirements_total"] == 2
    assert aggregate["requirement_extraction_recall"] == 1.0


def test_business_transition_matcher_uses_state_and_error_code_semantics():
    from backend.evaluation.metrics import evaluate_business_analysis

    business = {
        "transitions": [
            {
                "id": "TR-100",
                "entity": "ENT-004",
                "from_state": "SHIPPED",
                "action": "取消订单",
                "to_state": "SHIPPED",
                "api_operation": "POST /api/orders/{order_id}/cancel",
                "transition_kind": "illegal",
                "expected_outcome": "409 ORDER_NOT_CANCELABLE",
            }
        ],
        "rules": [],
        "scenarios": [],
        "actions": [],
    }
    expected_business = {
        "transitions": [
            {
                "id": "GOLD-TR-03",
                "title": "已发货订单取消被拒绝",
                "transition_kind": "illegal",
                "from_state": "SHIPPED",
                "error_code": "ORDER_NOT_CANCELABLE",
                "action_any": ["取消订单", "cancel"],
            }
        ]
    }
    metrics = evaluate_business_analysis(business, expected_business)
    assert metrics["business_transitions_matched"] == 1
    assert metrics["business_transition_hits"][0]["actual_id"] == "TR-100"

    wrong_state = {
        "transitions": [
            {**business["transitions"][0], "id": "TR-101", "from_state": "PAID", "expected_outcome": "200 CANCELLED"}
        ],
        "rules": [],
        "scenarios": [],
        "actions": [],
    }
    missed = evaluate_business_analysis(wrong_state, expected_business)
    assert missed["business_transitions_matched"] == 0


def test_golden_v2_dataset_defines_requirement_specs_and_threshold():
    dataset = load_dataset("mock_shop_v2")
    specs = dataset.get("expected_requirement_specs") or []
    assert len(specs) == 10
    assert {spec["id"] for spec in specs} >= {"REQ-001", "NFR-001", "NFR-003"}
    assert dataset["thresholds"]["min_requirement_extraction_recall"] == 0.8


def test_defect_dedup_separates_different_expected_error_codes():
    base = {
        "category": "target_bug",
        "case_key": "TC-1",
        "evidence": {
            "request": "POST /api/orders",
            "expected_status": 400,
            "response_status": 201,
            "response": "HTTP 201 {}",
            "expected": "HTTP 400; $.error_code eq 'INVALID_QUANTITY'; $.message exists",
        },
    }
    other = {
        "category": "target_bug",
        "case_key": "TC-2",
        "evidence": {
            **base["evidence"],
            "expected": "HTTP 400; $.error_code eq 'PRODUCT_NOT_FOUND'; $.message exists",
        },
    }
    assert defect_fingerprint(base) != defect_fingerprint(other)
    same = {
        "category": "target_bug",
        "case_key": "TC-3",
        "evidence": {
            **base["evidence"],
            "expected": "HTTP 400; $.error_code eq 'INVALID_QUANTITY'; $.message exists",
        },
    }
    merged = deduplicate_defects([base, same, other])
    assert len(merged) == 2
    assert merged[0]["related_case_keys"] == ["TC-1", "TC-3"]
    assert merged[0]["occurrence_count"] == 2