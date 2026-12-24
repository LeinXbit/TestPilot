"""Regression tests for quality-gate fixes found during cloud-model verification."""
from __future__ import annotations

from backend.agents.defect_analysis import merge_preliminary
from backend.agents.review import deterministic_review
from backend.agents.validation import validate_cases
from backend.executor.fixtures import allowed_placeholder_keys
from backend.schemas.defect import Defect
from backend.schemas.test_case import TestCase as CaseSchema


def _case(**overrides):
    payload = {
        "case_key": "TC-001",
        "requirement_ids": ["REQ-002"],
        "title": "base case",
        "category": "permission",
        "request": {
            "method": "GET",
            "path": "/api/orders/{{order:bob_paid}}",
            "headers": {"Authorization": "Bearer {{token:alice}}"},
        },
        "expected": {
            "status_code": 403,
            "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"}],
        },
    }
    payload.update(overrides)
    return CaseSchema.model_validate(payload)


def test_cross_requirement_duplicate_merges_links_and_assertions():
    c1 = _case(case_key="TC-001", requirement_ids=["REQ-002"], title="alice cannot read bob order")
    c2 = _case(
        case_key="TC-002",
        requirement_ids=["REQ-007"],
        title="unauthorized access to another order",
        expected={
            "status_code": 403,
            "json_assertions": [
                {"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"},
                {"path": "$.message", "op": "exists", "value": None},
            ],
        },
    )
    audit: dict = {}
    valid, rejected = validate_cases([c1, c2], allowed_placeholder_keys(), audit=audit)
    assert not rejected, rejected
    assert len(valid) == 1
    assert valid[0]["requirement_ids"] == ["REQ-002", "REQ-007"]
    assertion_ids = {(a["path"], a["op"]) for a in valid[0]["expected"]["json_assertions"]}
    assert ("$.error_code", "eq") in assertion_ids and ("$.message", "exists") in assertion_ids
    assert audit["deduplicated_count"] == 1
    assert audit["duplicates"][0]["duplicate_of"] == valid[0]["case_key"]


def test_case_keys_unique_when_raw_keys_collide_across_batches():
    cases = [
        _case(case_key="TC-001", request={"method": "POST", "path": "/api/login", "headers": {}, "json": {"username": "{{username:alice}}", "password": "{{password:alice}}"}}, expected={"status_code": 200, "json_assertions": [{"path": "$.token", "op": "exists", "value": None}]}),
        _case(case_key="TC-001-2", requirement_ids=["REQ-001"], title="bob login", request={"method": "POST", "path": "/api/login", "headers": {}, "json": {"username": "{{username:bob}}", "password": "{{password:bob}}"}}, expected={"status_code": 200, "json_assertions": [{"path": "$.username", "op": "eq", "value": "bob"}]}),
        _case(case_key="TC-001", requirement_ids=["REQ-001"], title="alice wrong password", request={"method": "POST", "path": "/api/login", "headers": {}, "json": {"username": "{{username:alice}}", "password": "{{password:wrong}}"}}, expected={"status_code": 401, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "INVALID_CREDENTIALS"}]}),
    ]
    valid, rejected = validate_cases(cases, allowed_placeholder_keys())
    assert not rejected, rejected
    keys = [c["case_key"] for c in valid]
    assert len(keys) == len(set(keys)) == 3


def test_order_ownership_semantics_reject_self_forbidden_and_allow_cross_user():
    self_403 = _case(
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 403, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"}]},
    )
    valid, rejected = validate_cases([self_403], allowed_placeholder_keys())
    assert not valid and "own" in " ".join(rejected[0]["reasons"]).lower()

    cross_403 = _case(
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:bob}}"}},
        expected={"status_code": 403, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"}]},
    )
    valid, rejected = validate_cases([cross_403], allowed_placeholder_keys())
    assert not rejected and len(valid) == 1


def test_order_state_semantics_reject_mismatched_cancel_fixture():
    paid_with_shipped_error = _case(
        request={"method": "POST", "path": "/api/orders/{{order:alice_paid}}/cancel", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 409, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "ORDER_NOT_CANCELABLE"}]},
    )
    valid, rejected = validate_cases([paid_with_shipped_error], allowed_placeholder_keys())
    assert not valid and rejected and "ORDER_NOT_CANCELABLE" in " ".join(rejected[0]["reasons"])

    shipped = _case(
        request={"method": "POST", "path": "/api/orders/{{order:alice_shipped}}/cancel", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 409, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "ORDER_NOT_CANCELABLE"}]},
    )
    valid, rejected = validate_cases([shipped], allowed_placeholder_keys())
    assert not rejected and len(valid) == 1


def test_401_with_valid_token_rejected_but_invalid_token_allowed():
    bad = _case(
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 401, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "UNAUTHORIZED"}]},
    )
    valid, rejected = validate_cases([bad], allowed_placeholder_keys())
    assert not valid and "401" in " ".join(rejected[0]["reasons"])

    good = _case(
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:invalid}}"}},
        expected={"status_code": 401, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "UNAUTHORIZED"}]},
    )
    valid, rejected = validate_cases([good], allowed_placeholder_keys())
    assert not rejected and len(valid) == 1


def test_conflicting_duplicate_assertions_are_rejected():
    c1 = _case(
        requirement_ids=["REQ-002"],
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "PAID"}]},
    )
    c2 = _case(
        case_key="TC-002",
        requirement_ids=["REQ-003"],
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "SHIPPED"}]},
    )
    # Both use alice's PAID fixture: SHIPPED expectation is a fixture/expectation conflict.
    valid, rejected = validate_cases([c1, c2], allowed_placeholder_keys())
    assert len(valid) == 1
    assert rejected and "conflicting duplicate" in " ".join(rejected[0]["reasons"])


def test_merge_preliminary_keeps_deterministic_defect_authoritative():
    llm_defect = Defect(
        case_key="TC-004",
        category="test_case_issue",
        severity="low",
        title="LLM says maybe test case",
        evidence={"expected": "", "actual": ""},
        root_cause="llm guess",
        suggestion="llm suggestion",
        confidence=0.6,
    )
    prelim = {
        "case_key": "TC-004",
        "category": "target_bug",
        "severity": "critical",
        "title": "接口未拒绝越权访问（应返回 403 FORBIDDEN）",
        "root_cause": "deterministic root cause",
        "suggestion": "deterministic suggestion",
        "confidence": 0.95,
        "evidence": {"expected": "HTTP 403", "actual": "HTTP 200", "rule_ref": "REQ-004", "classification_basis": "rule"},
    }
    merged = merge_preliminary(llm_defect, prelim)
    assert merged.category == "target_bug"
    assert merged.severity == "critical"
    assert "越权" in merged.title and "deterministic" in merged.root_cause
    assert merged.confidence >= 0.95


def test_deterministic_review_remains_authoritative_contract():
    review = deterministic_review(
        requirements=[{"req_key": "REQ-001"}],
        coverage={"case_count": 2, "missing_requirement_ids": [], "per_requirement_counts": {"REQ-001": 2}, "covered": 1, "total": 1},
        required_min_cases=2,
    )
    assert review.verdict == "approve"
    assert all(not issue.advisory for issue in review.issues)