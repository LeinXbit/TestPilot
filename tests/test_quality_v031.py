"""Regression tests for v0.3.1 quality & reliability changes."""
from __future__ import annotations

import json

import pytest

from backend.agents.failure_classifier import classify_failure, normalize_category
from backend.agents.validation import validate_cases
from backend.executor.fixtures import allowed_placeholder_keys, resolve_placeholders
from backend.executor.request_builder import RequestBuildError, render_path
from backend.executor.suite_builder import build_suite
from backend.schemas.test_case import TestCase as CaseSchema


def _case(**overrides):
    payload = {
        "case_key": "TC-Q01",
        "requirement_ids": ["REQ-003"],
        "title": "cancel shipped order should be rejected",
        "category": "permission",
        "request": {
            "method": "POST",
            "path": "/api/orders/{{order:alice_shipped}}/cancel",
            "headers": {"Authorization": "Bearer {{token:alice}}"},
        },
        "expected": {
            "status_code": 409,
            "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "ORDER_NOT_CANCELABLE"}],
        },
    }
    payload.update(overrides)
    return payload


def _execution(status="failed", http_status=200, body=None, message="", request=None):
    return {
        "status": status,
        "http_status": http_status,
        "response_excerpt": json.dumps(body if body is not None else {}, ensure_ascii=False),
        "assertion_message": message,
        "request_excerpt": json.dumps(request or {"method": "POST", "path": "/api/orders/2/cancel", "headers": {"Authorization": "Bearer token-alice"}}, ensure_ascii=False),
    }


# ------------------------------------------------------------------ deterministic request building
def test_render_path_replaces_parameters_and_rejects_unresolved():
    assert render_path("/api/orders/{order_id}", {"order_id": "42"}) == "/api/orders/42"
    assert render_path("/api/orders/{order_id}", {"order_id": "a/b"}) == "/api/orders/a%2Fb"
    with pytest.raises(RequestBuildError):
        render_path("/api/orders/{order_id}", {})
    with pytest.raises(RequestBuildError):
        render_path("/api/orders/{{order:alice_paid}}", {})


def test_build_suite_resolves_tokens_and_path_params_deterministically():
    mapping = {"token:alice": "token-alice", "order:alice_paid": "101"}
    case = {
        "case_key": "TC-Q02",
        "title": "get paid order",
        "request": {
            "method": "GET",
            "path": "/api/orders/{order_id}",
            "path_params": {"order_id": "{{order:alice_paid}}"},
            "headers": {"Authorization": "Bearer {{token:alice}}"},
        },
        "expected": {"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "PAID"}]},
    }
    suite = build_suite([case], mapping)
    assert suite[0]["request"]["path"] == "/api/orders/101"
    assert suite[0]["request"]["path_template"] == "/api/orders/{order_id}"
    assert suite[0]["request"]["headers"]["Authorization"] == "Bearer token-alice"


def test_build_suite_records_build_errors_and_skips_unresolved_path():
    case = {
        "case_key": "TC-Q03",
        "title": "unresolved param",
        "request": {"method": "GET", "path": "/api/orders/{order_id}", "headers": {}},
        "expected": {"status_code": 200, "json_assertions": []},
    }
    errors: list[dict] = []
    suite = build_suite([case], {}, errors=errors)
    assert suite == []
    assert errors and errors[0]["case_key"] == "TC-Q03"


def test_resolve_placeholders_encodes_bearer_only_once():
    assert resolve_placeholders("Bearer {{token:alice}}", {"token:alice": "token-alice"}) == "Bearer token-alice"


# ------------------------------------------------------------------ validation & dedup semantics
def test_validator_rejects_unresolved_template_path():
    case = CaseSchema.model_validate(_case(request={"method": "GET", "path": "/api/orders/{order_id}", "headers": {"Authorization": "Bearer {{token:alice}}"}}))
    valid, rejected = validate_cases([case], allowed_placeholder_keys())
    assert not valid
    assert any("path" in " ".join(r["reasons"]).lower() for r in rejected)


def test_validator_does_not_dedup_different_identity_orders():
    c1 = CaseSchema.model_validate(_case(
        case_key="TC-Q10",
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "PAID"}]},
    ))
    c2 = CaseSchema.model_validate(_case(
        case_key="TC-Q11",
        title="bob accesses alice order",
        request={"method": "GET", "path": "/api/orders/{{order:alice_paid}}", "headers": {"Authorization": "Bearer {{token:bob}}"}},
        expected={"status_code": 403, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"}]},
    ))
    valid, rejected = validate_cases([c1, c2], allowed_placeholder_keys())
    assert not rejected, rejected
    assert len(valid) == 2


def test_validator_does_not_dedup_different_order_state_fixtures():
    c1 = CaseSchema.model_validate(_case(
        case_key="TC-Q20",
        request={"method": "POST", "path": "/api/orders/{{order:alice_paid}}/cancel", "headers": {"Authorization": "Bearer {{token:alice}}"}},
        expected={"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "CANCELLED"}]},
    ))
    c2 = CaseSchema.model_validate(_case(
        case_key="TC-Q21",
        request={"method": "POST", "path": "/api/orders/{{order:alice_shipped}}/cancel", "headers": {"Authorization": "Bearer {{token:alice}}"}},
    ))
    valid, _ = validate_cases([c1, c2], allowed_placeholder_keys())
    assert len(valid) == 2


# ------------------------------------------------------------------ deterministic failure classification
def test_classifier_marks_state_bypass_as_target_bug_with_evidence():
    case = _case()
    execution = _execution(http_status=200, body={"order_id": 2, "status": "CANCELLED"}, message="")
    result = classify_failure(case, execution)
    assert result["category"] == "target_bug"
    assert result["severity"] in {"high", "critical"}
    assert result["evidence"]["request_method"] == "POST"
    assert "actual" in result["evidence"] and "expected" in result["evidence"]
    assert result["evidence"]["requirement_id"] == "REQ-003"


def test_classifier_marks_authz_bypass_as_target_bug():
    case = _case(expected={"status_code": 403, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"}]})
    execution = _execution(http_status=200, body={"order_id": 1, "user_id": "alice"}, message="")
    result = classify_failure(case, execution)
    assert result["category"] == "target_bug"
    assert result["severity"] == "critical"


def test_classifier_keeps_bad_test_case_as_test_case_issue():
    case = _case(expected={"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "CANCELLED"}]})
    execution = _execution(http_status=409, body={"error_code": "ORDER_ALREADY_CANCELLED"}, message="")
    result = classify_failure(case, execution)
    assert result["category"] == "test_case_issue"
    assert result["severity"] == "low"


def test_classifier_distinguishes_executor_and_environment_errors():
    case = _case()
    executor = classify_failure(case, {"status": "error", "assertion_message": "EXECUTOR_REQUEST_BUILD: unresolved path parameter", "http_status": None})
    env = classify_failure(case, {"status": "error", "assertion_message": "ENV_TIMEOUT: request timed out", "http_status": None})
    assert executor["category"] == "executor_issue"
    assert env["category"] == "environment_issue"
    assert normalize_category("product_defect") == "target_bug"


def test_validator_normalizes_legacy_error_code_field():
    case = CaseSchema.model_validate(_case(
        case_key="TC-Q30",
        request={"method": "POST", "path": "/api/login", "headers": {}, "json": {"username": "{{username:alice}}", "password": "{{password:wrong}}"}},
        expected={"status_code": 401, "json_assertions": [{"path": "code", "op": "eq", "value": "INVALID_CREDENTIALS"}]},
    ))
    valid, rejected = validate_cases([case], allowed_placeholder_keys())
    assert not rejected, rejected
    assert valid[0]["expected"]["json_assertions"][0]["path"] == "$.error_code"