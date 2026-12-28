"""Stage 1 reliability tests: request hygiene, generic OpenAPI contracts and JSONPath."""
from __future__ import annotations

from backend.agents.failure_classifier import classify_failure
from backend.agents.validation import validate_cases
from backend.executor.assertions import evaluate_assertion, get_json_path
from backend.schemas.test_case import TestCase as CaseSchema
from backend.targets.configurable import parse_openapi_endpoints


def _case(**overrides):
    payload = {
        "case_key": "TC-001",
        "requirement_ids": ["REQ-1"],
        "title": "list books",
        "category": "positive",
        "request": {"method": "GET", "path": "/books", "headers": {}, "params": {"q": "python"}},
        "expected": {"status_code": 200, "json_assertions": [{"path": "$[0].id", "op": "type", "value": "string"}]},
    }
    payload.update(overrides)
    return CaseSchema.model_validate(payload)


def _openapi_doc():
    return {
        "openapi": "3.0.3",
        "paths": {
            "/books": {
                "get": {
                    "summary": "List books",
                    "parameters": [
                        {"name": "q", "in": "query", "required": True, "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "required": ["id", "title"],
                                            "properties": {"id": {"type": "string"}, "title": {"type": "string"}},
                                        },
                                    }
                                }
                            },
                        }
                    },
                },
                "post": {
                    "summary": "Create book",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["title"],
                                    "properties": {"title": {"type": "string"}, "isbn": {"type": "string"}},
                                }
                            }
                        }
                    },
                    "responses": {
                        "201": {
                            "description": "Created",
                            "content": {
                                "application/json": {
                                    "schema": {"type": "object", "properties": {"id": {"type": "string"}}}
                                }
                            },
                        }
                    },
                },
            }
        },
    }


def test_jsonpath_array_contract_and_new_ops():
    payload = [{"id": "b1", "tags": ["tech"]}, {"id": "b2", "tags": []}]
    assert get_json_path(payload, "$[0].id") == (True, "b1")
    assert get_json_path(payload, "$[].id") == (True, ["b1", "b2"])
    assert get_json_path(payload, "$[0].tags[]") == (True, ["tech"])
    assert get_json_path(payload, "$.id")[0] is False
    assert evaluate_assertion(payload, {"path": "$", "op": "type", "value": "array"}) is None
    assert evaluate_assertion(payload, {"path": "$", "op": "min_length", "value": 2}) is None
    assert evaluate_assertion(payload, {"path": "$", "op": "max_length", "value": 1}) is not None
    assert evaluate_assertion(payload, {"path": "$[0].id", "op": "matches", "value": r"^b\d$"}) is None
    assert evaluate_assertion(payload, {"path": "$[0].id", "op": "type", "value": "integer"}) is not None
    assert evaluate_assertion({"id": 1}, {"path": "$.id", "op": "type", "value": "integer"}) is None


def test_openapi_parser_captures_query_body_required_and_array_schema():
    endpoints = parse_openapi_endpoints(_openapi_doc(), allow_write=True)
    by_method = {e["method"]: e for e in endpoints}
    get_ep, post_ep = by_method["GET"], by_method["POST"]
    assert [q["name"] for q in get_ep["query_params"]] == ["q"]
    assert get_ep["query_params"][0]["required"] is True
    assert get_ep["success"] == "200: OK"
    assert get_ep["response_schema"]["type"] == "array"
    assert get_ep["response_schema"]["item_fields"] == ["id", "title"]
    assert post_ep["success"].startswith("201:")
    assert post_ep["request_body_required"] == ["title"]
    assert post_ep["response_schema"]["type"] == "object"
    assert post_ep["response_schema"]["fields"] == ["id"]
    assert post_ep["response_schema"]["required"] == []
    assert post_ep["response_schema"]["properties"]["id"]["type"] == "string"


def test_validator_rejects_array_root_field_and_missing_query_param():
    doc = _openapi_doc()
    endpoints = parse_openapi_endpoints(doc, allow_write=True)
    allowed = {("GET", "/books"), ("POST", "/books")}
    bad_root = _case(
        expected={"status_code": 200, "json_assertions": [{"path": "$.id", "op": "type", "value": "string"}]}
    )
    valid, rejected = validate_cases(
        [bad_root, _case(case_key="TC-002", request={"method": "GET", "path": "/books", "headers": {}})],
        set(),
        allowed_operations=allowed,
        endpoints=endpoints,
    )
    assert not valid
    assert len(rejected) == 2
    assert any("JSON array" in reason for reason in rejected[0]["reasons"])
    assert any("q" in reason for reason in rejected[1]["reasons"])


def test_validator_accepts_generic_query_and_array_assertions():
    endpoints = parse_openapi_endpoints(_openapi_doc(), allow_write=True)
    valid, rejected = validate_cases(
        [_case()],
        set(),
        allowed_operations={("GET", "/books"), ("POST", "/books")},
        endpoints=endpoints,
    )
    assert not rejected, rejected
    assert valid[0]["request"]["params"] == {"q": "python"}


def test_validator_uses_openapi_required_body_fields_only():
    endpoints = parse_openapi_endpoints(_openapi_doc(), allow_write=True)
    allowed = {("GET", "/books"), ("POST", "/books")}
    minimal = _case(
        case_key="TC-003",
        request={"method": "POST", "path": "/books", "headers": {}, "json": {"title": "Clean Code"}},
        expected={"status_code": 201, "json_assertions": [{"path": "$.id", "op": "exists"}]},
    )
    missing = _case(
        case_key="TC-004",
        request={"method": "POST", "path": "/books", "headers": {}, "json": {"isbn": "123"}},
        expected={"status_code": 201, "json_assertions": [{"path": "$.id", "op": "exists"}]},
    )
    valid, rejected = validate_cases([minimal, missing], set(), allowed_operations=allowed, endpoints=endpoints)
    assert [c["case_key"] for c in valid] == ["TC-003"]
    assert len(rejected) == 1 and any("title" in r for r in rejected[0]["reasons"])


def test_validator_rejects_request_smuggling_and_malformed_query_headers():
    endpoints = parse_openapi_endpoints(_openapi_doc(), allow_write=True)
    allowed = {("GET", "/books"), ("POST", "/books")}
    cases = [
        _case(case_key="TC-010", request={"method": "GET", "path": "/books?q=python", "headers": {}}),
        _case(case_key="TC-011", request={"method": "GET", "path": "/books", "headers": {}, "params": {"q": "x", "filter": {"nested": 1}}}),
        _case(case_key="TC-012", request={"method": "GET", "path": "/books", "headers": {"X-Trace": "ok\r\nX-Injected: 1"}, "params": {"q": "x"}}),
        _case(case_key="TC-013", request={"method": "GET", "path": "/books", "headers": {"Bad Header": "x"}, "params": {"q": "x"}}),
        _case(case_key="TC-014", request={"method": "GET", "path": "/books", "headers": {}, "params": {"q": "x"}, "json": {"stray": 1}}),
    ]
    valid, rejected = validate_cases(cases, set(), allowed_operations=allowed, endpoints=endpoints)
    assert not valid
    assert len(rejected) == 5
    joined = {entry["case_key"]: " ".join(entry["reasons"]) for entry in rejected}
    assert "query string" in joined["TC-010"]
    assert "scalar" in joined["TC-011"]
    assert "control characters" in joined["TC-012"]
    assert "invalid header name" in joined["TC-013"]
    assert "must not send a JSON body" in joined["TC-014"]


def test_generic_openapi_missing_array_item_field_is_target_bug():
    endpoint = next(e for e in parse_openapi_endpoints(_openapi_doc(), allow_write=True) if e["method"] == "GET")
    case = {
        "case_key": "TC-020",
        "requirement_ids": ["REQ-1"],
        "request": {"method": "GET", "path": "/books", "params": {"q": "python"}, "headers": {}},
        "expected": {
            "status_code": 200,
            "json_assertions": [{"path": "$[0].title", "op": "exists", "value": None}],
        },
    }
    execution = {
        "case_key": "TC-020",
        "status": "failed",
        "http_status": 200,
        "assertion_message": "assertion failed: path $[0].title not found in response",
        "request_excerpt": {"method": "GET", "path": "/books", "headers": {}},
        "response_excerpt": '[{"id": "b1", "title": "Clean Code"}]',
    }
    classified = classify_failure(case, execution, endpoint=endpoint, requirements=[{"req_key": "REQ-1", "title": "list", "description": "books"}])
    assert classified["category"] == "target_bug"
    assert classified["evidence"]["classification_basis"]


def test_validator_rejects_undocumented_success_field_exists_assertion():
    endpoints = parse_openapi_endpoints(_openapi_doc(), allow_write=True)
    allowed = {("GET", "/books"), ("POST", "/books")}
    bad = _case(
        case_key="TC-025",
        request={"method": "POST", "path": "/books", "headers": {}, "json": {"title": "Clean Code"}},
        expected={"status_code": 201, "json_assertions": [{"path": "$.title", "op": "exists"}]},
    )
    valid, rejected = validate_cases([bad], set(), allowed_operations=allowed, endpoints=endpoints)
    assert not valid
    assert any("not a documented success response field" in reason for reason in rejected[0]["reasons"])


def test_exists_failure_classification_uses_documented_success_fields():
    endpoints = parse_openapi_endpoints(_openapi_doc(), allow_write=True)
    post_endpoint = next(e for e in endpoints if e["method"] == "POST")
    base_case = {
        "case_key": "TC-026",
        "requirement_ids": ["REQ-1"],
        "request": {"method": "POST", "path": "/books", "headers": {}, "json": {"title": "Clean Code"}},
        "expected": {"status_code": 201, "json_assertions": [{"path": "$.title", "op": "exists", "value": None}]},
    }
    execution = {
        "case_key": "TC-026",
        "status": "failed",
        "http_status": 201,
        "assertion_message": "assertion failed: $.title expected to exist",
        "request_excerpt": {"method": "POST", "path": "/books", "headers": {}, "json": {"title": "Clean Code"}},
        "response_excerpt": '{"id": "b1"}',
    }
    unknown_field = classify_failure(base_case, execution, endpoint=post_endpoint)
    assert unknown_field["category"] == "test_case_issue"

    documented_case = {**base_case, "expected": {"status_code": 201, "json_assertions": [{"path": "$.id", "op": "exists", "value": None}]}}
    documented_execution = {**execution, "assertion_message": "assertion failed: $.id expected to exist", "response_excerpt": "{}"}
    documented_field = classify_failure(documented_case, documented_execution, endpoint=post_endpoint)
    assert documented_field["category"] == "target_bug"
