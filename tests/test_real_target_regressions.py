"""Regression tests from real third-party FastAPI target validation.

Covers deterministic gate scoping, multi-step rejection coverage, Validator
false-positive fixes and model availability checks.
"""
from __future__ import annotations

from backend.agents.review import critical_scenario_gaps, deterministic_review
from backend.agents.validation import validate_cases
from backend.executor.fixtures import resolve_placeholders
from backend.llm.management import ProfileTestInput, test_profile_connection as check_profile_connection
from backend.schemas.target import EndpointSpec, TargetCreate
from backend.services.targets import create_target
from backend.targets import get_adapter
from backend.schemas.test_case import TestCase as CaseSchema


def _schema_case(
    *,
    key: str = "TC-001",
    req_ids: list[str] | None = None,
    category: str = "negative",
    method: str = "POST",
    path: str = "/v1/projects",
    headers: dict[str, str] | None = None,
    json_body: dict | None = None,
    form: dict | None = None,
    status: int = 422,
    steps: list[dict] | None = None,
):
    payload: dict = {
        "case_key": key,
        "title": f"case {key}",
        "requirement_ids": req_ids or ["REQ-001"],
        "category": category,
        "priority": "P1",
        "preconditions": ["test account ready"],
    }
    if steps is not None:
        payload["steps"] = steps
    else:
        payload["request"] = {
            "method": method,
            "path": path,
            "headers": headers if headers is not None else {"Authorization": "Bearer {{token:valid}}"},
        }
        if json_body is not None:
            payload["request"]["json"] = json_body
        if form is not None:
            payload["request"]["form"] = form
        payload["expected"] = {"status_code": status, "json_assertions": []}
    return CaseSchema.model_validate(payload)


def test_gate_skips_unmapped_and_out_of_scope_scenarios():
    requirements = [{"id": "REQ-001", "title": "当前用户"}]
    business = {
        "rules": [
            {"id": "BR-1", "statement": "受保护接口需要令牌", "provenance": "requirement"},
        ],
        "scenarios": [
            {
                "id": "SC-UNMAPPED",
                "title": "登录缺少参数返回 422",
                "kind": "boundary",
                "requirement_ids": [],
                "api_operations": ["POST /v1/auth/login"],
                "expected_outcomes": ["返回 422"],
            },
            {
                "id": "SC-OTHER-ENDPOINT",
                "title": "匿名访问项目列表",
                "kind": "authentication",
                "requirement_ids": ["REQ-001"],
                "rule_ids": ["BR-1"],
                "api_operations": ["GET /v1/projects"],
                "expected_outcomes": ["返回 401"],
            },
        ],
    }
    cases = [
        {
            "case_key": "TC-1",
            "requirement_ids": ["REQ-001"],
            "category": "auth",
            "request": {"method": "GET", "path": "/v1/auth/me", "headers": {"Authorization": "{{token:invalid}}"}},
            "expected": {"status_code": 401},
        }
    ]
    assert critical_scenario_gaps(business, cases, requirements=requirements) == []
    review = deterministic_review(
        requirements,
        {"case_count": 1, "missing_requirement_ids": [], "per_requirement_counts": {"REQ-001": 1}},
        required_min_cases=1,
        business_analysis=business,
        cases=cases,
    )
    assert review.verdict == "approve"


def test_gate_ignores_inferred_rule_scenarios():
    requirements = [{"id": "REQ-006", "title": "更新任务状态"}]
    business = {
        "rules": [
            {
                "id": "BR-INF",
                "statement": "任务状态须按顺序推进，回退不可接受",
                "provenance": "inferred",
            }
        ],
        "scenarios": [
            {
                "id": "SC-ROLLBACK",
                "title": "done 状态回退被拒绝",
                "kind": "state_transition",
                "requirement_ids": ["REQ-006"],
                "rule_ids": ["BR-INF"],
                "api_operations": ["PATCH /v1/tasks/{task_id}"],
                "expected_outcomes": ["返回 409"],
            }
        ],
    }
    cases = [
        {
            "case_key": "TC-1",
            "requirement_ids": ["REQ-006"],
            "category": "positive",
            "request": {"method": "PATCH", "path": "/v1/tasks/1", "json": {"status": "in_progress"}},
            "expected": {"status_code": 200},
        }
    ]
    assert critical_scenario_gaps(business, cases, requirements=requirements) == []


def test_gate_accepts_auth_category_4xx_for_auth_state_transition_scenario():
    requirements = [{"id": "REQ-005", "title": "当前用户"}]
    business = {
        "rules": [
            {
                "id": "BR-1",
                "statement": "有效令牌返回200，无效令牌返回401",
                "provenance": "requirement",
            }
        ],
        "scenarios": [
            {
                "id": "SC-023",
                "title": "当前用户响应",
                "kind": "state_transition",
                "requirement_ids": ["REQ-005"],
                "rule_ids": ["BR-1"],
                "api_operations": ["GET /v1/auth/me"],
                "expected_outcomes": ["有效令牌请求返回200及用户信息。", "无效令牌请求返回401。"],
            }
        ],
    }
    cases = [
        {
            "case_key": "TC-AUTH-401",
            "requirement_ids": ["REQ-005"],
            "category": "auth",
            "request": {"method": "GET", "path": "/v1/auth/me"},
            "expected": {"status_code": 401},
        }
    ]
    assert critical_scenario_gaps(business, cases, requirements=requirements) == []


def test_positive_step_and_fixture_constraints_are_not_exception_scenarios():
    from backend.agents.business import _classify_rule, _scenario_kind_for_rule
    from backend.schemas.business import BusinessRule

    statements = [
        "必须使用上一步响应提取的ID，引用格式 {{steps.<step_id>.<变量名>}}",
        "不得使用未配置的 {{var:project_id}} 或 {{var:task_id}}",
        "不得使用未配置的var:project_id或var:task_id",
        "成功响应JSON包含非空access_token和token_type=bearer字段",
    ]
    for statement in statements:
        rule = BusinessRule(
            statement=statement,
            kind=_classify_rule(statement),
            requirement_ids=["REQ-011"],
            provenance="requirement",
        )
        assert _scenario_kind_for_rule(rule) == "normal", statement
    auth_rule = BusinessRule(
        statement="系统应返回 HTTP 401 状态码。",
        kind=_classify_rule("系统应返回 HTTP 401 状态码。"),
        requirement_ids=["REQ-004"],
        provenance="requirement",
    )
    assert _scenario_kind_for_rule(auth_rule) == "authentication"


def test_gate_does_not_require_4xx_for_mislabeled_success_scenario():
    requirements = [{"id": "NFR-001", "title": "登录成功响应"}]
    business = {
        "rules": [{"id": "BR-1", "statement": "成功响应JSON包含非空access_token和token_type=bearer字段", "provenance": "requirement"}],
        "scenarios": [
            {
                "id": "SC-023",
                "title": "成功响应JSON包含非空access_token和token_type=bearer字段",
                "kind": "exception",
                "requirement_ids": ["NFR-001"],
                "rule_ids": ["BR-1"],
                "api_operations": ["POST /v1/auth/login"],
                "expected_outcomes": ["使用有效凭据登录，返回HTTP 200及正确令牌格式"],
            }
        ],
    }
    cases = [
        {
            "case_key": "TC-LOGIN-OK",
            "requirement_ids": ["NFR-001"],
            "category": "positive",
            "request": {"method": "POST", "path": "/v1/auth/login", "form": {"username": "u", "password": "p"}},
            "expected": {"status_code": 200},
        }
    ]
    assert critical_scenario_gaps(business, cases, requirements=requirements) == []


def test_gate_counts_4xx_inside_multistep_case():
    requirements = [{"id": "REQ-005", "title": "非法状态"}]
    business = {
        "rules": [{"id": "BR-1", "statement": "非法状态返回 422", "provenance": "api_contract"}],
        "scenarios": [
            {
                "id": "SC-ILLEGAL",
                "title": "更新非法任务状态返回 422",
                "kind": "boundary",
                "requirement_ids": ["REQ-005"],
                "rule_ids": ["BR-1"],
                "api_operations": ["PATCH /v1/tasks/{task_id}"],
                "expected_outcomes": ["返回 422"],
            }
        ],
    }
    multistep = {
        "case_key": "TC-MULTI",
        "requirement_ids": ["REQ-005"],
        "category": "negative",
        "steps": [
            {
                "step_id": "create",
                "request": {"method": "POST", "path": "/v1/projects/1/tasks", "json": {"title": "t"}},
                "expected": {"status_code": 201},
            },
            {
                "step_id": "bad_update",
                "request": {"method": "PATCH", "path": "/v1/tasks/{{steps.create.id}}", "json": {"status": "bogus"}},
                "expected": {"status_code": 422},
            },
        ],
    }
    assert critical_scenario_gaps(business, [multistep], requirements=requirements) == []


def test_validator_allows_missing_required_field_cases_for_422():
    endpoint = {
        "method": "POST",
        "path": "/v1/projects",
        "auth": "required",
        "request_content_type": "application/json",
        "request_body": {"name": "string", "description": "string"},
        "request_body_required": ["name"],
        "success": "201 {id, name}",
        "errors": [{"status": 422, "description": "Validation Error"}],
    }
    case = _schema_case(
        method="POST",
        path="/v1/projects",
        headers={"Authorization": "Bearer {{token:valid}}"},
        json_body={"description": "missing name"},
        status=422,
    )
    valid, rejected = validate_cases(
        [case],
        allowed_placeholders={"token:valid"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
        auth_scheme="bearer",
    )
    assert valid and not rejected, rejected


def test_validator_allows_missing_login_password_case_for_422():
    endpoint = {
        "method": "POST",
        "path": "/v1/auth/login",
        "auth": "none",
        "request_content_type": "application/x-www-form-urlencoded",
        "request_form_schema": {
            "type": "object",
            "properties": {"username": {"type": "string"}, "password": {"type": "string"}},
            "required": ["username", "password"],
        },
        "success": "200 {access_token, token_type}",
        "errors": [{"status": 422, "description": "Validation Error"}],
    }
    case = _schema_case(
        method="POST",
        path="/v1/auth/login",
        headers={},
        form={"username": "{{username:valid}}"},
        status=422,
    )
    valid, rejected = validate_cases(
        [case],
        allowed_placeholders={"username:valid", "password:valid", "password:wrong"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
    )
    assert valid and not rejected, rejected


def test_validator_accepts_form_login_fixture_placeholders():
    endpoint = {
        "method": "POST",
        "path": "/v1/auth/login",
        "auth": "none",
        "request_content_type": "application/x-www-form-urlencoded",
        "request_form_schema": {
            "type": "object",
            "properties": {"username": {"type": "string"}, "password": {"type": "string"}},
            "required": ["username", "password"],
        },
        "success": "200 {access_token, token_type}",
        "errors": [{"status": 401, "description": "Unauthorized"}],
    }
    positive = _schema_case(
        key="TC-LOGIN-OK",
        method="POST",
        path="/v1/auth/login",
        headers={},
        form={"username": "{{username:valid}}", "password": "{{password:valid}}"},
        status=200,
        category="positive",
    )
    # 2xx JSON responses need a deterministic assertion.
    positive.expected.json_assertions = []
    payload = positive.model_dump(by_alias=True)
    payload["expected"]["json_assertions"] = [{"path": "$.access_token", "op": "exists"}]
    negative = _schema_case(
        key="TC-LOGIN-401",
        method="POST",
        path="/v1/auth/login",
        headers={},
        form={"username": "{{username:valid}}", "password": "{{password:wrong}}"},
        status=401,
        category="auth",
    )
    valid, rejected = validate_cases(
        [CaseSchema.model_validate(payload), negative],
        allowed_placeholders={"username:valid", "password:valid", "password:wrong"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
    )
    assert len(valid) == 2 and not rejected, rejected


def test_validator_accepts_malformed_auth_scheme_for_401_but_rejects_valid_token():
    endpoint = {
        "method": "GET",
        "path": "/v1/auth/me",
        "auth": "required",
        "success": "200 {id, email, full_name, created_at}",
        "errors": [{"status": 401, "description": "Unauthorized"}],
    }
    malformed = _schema_case(
        key="TC-BASIC",
        method="GET",
        path="/v1/auth/me",
        headers={"Authorization": "Basic {{token:valid}}"},
        status=401,
        category="auth",
    )
    scheme_only = _schema_case(
        key="TC-SCHEME-ONLY",
        method="GET",
        path="/v1/auth/me",
        headers={"Authorization": "Bearer"},
        status=401,
        category="auth",
    )
    valid, rejected = validate_cases(
        [malformed, scheme_only],
        allowed_placeholders={"token:valid", "token:invalid"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
        auth_scheme="bearer",
    )
    assert len(valid) == 2 and not rejected, rejected

    valid_token = _schema_case(
        key="TC-VALID-401",
        method="GET",
        path="/v1/auth/me",
        headers={"Authorization": "Bearer {{token:valid}}"},
        status=401,
        category="auth",
    )
    valid2, rejected2 = validate_cases(
        [valid_token],
        allowed_placeholders={"token:valid", "token:invalid"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
        auth_scheme="bearer",
    )
    assert not valid2 and rejected2
    assert any("valid token" in " ".join(item["reasons"]) for item in rejected2)


def test_validator_allows_standard_4xx_on_negative_cases_when_spec_omits_them():
    endpoint = {
        "method": "GET",
        "path": "/v1/projects",
        "auth": "required",
        "success": "200 {items, total, limit, offset}",
        "errors": [{"status": 422, "description": "Validation Error"}],
    }
    auth_case = _schema_case(
        key="TC-401",
        method="GET",
        path="/v1/projects",
        headers={},
        status=401,
        category="auth",
    )
    conflict_case = _schema_case(
        key="TC-409",
        method="GET",
        path="/v1/projects",
        headers={"Authorization": "Bearer {{token:valid}}"},
        status=409,
        category="negative",
    )
    valid, rejected = validate_cases(
        [auth_case, conflict_case],
        allowed_placeholders={"token:valid"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
        auth_scheme="bearer",
    )
    assert len(valid) == 2 and not rejected, rejected

    teapot = _schema_case(
        key="TC-418",
        method="GET",
        path="/v1/projects",
        headers={"Authorization": "Bearer {{token:valid}}"},
        status=418,
        category="negative",
    )
    valid2, rejected2 = validate_cases(
        [teapot],
        allowed_placeholders={"token:valid"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
        auth_scheme="bearer",
    )
    assert not valid2 and rejected2
    assert any("not documented" in " ".join(item["reasons"]) for item in rejected2)


def test_bearer_target_advertises_configured_login_account_fixtures(isolated_env):
    settings = isolated_env
    created = create_target(
        TargetCreate(
            name="GitHub FastAPI target",
            adapter_type="http",
            base_url="http://127.0.0.1:8123",
            auth_type="bearer",
            auth_config={"token": "token-value", "username": "user@example.com", "password": "password-value"},
            endpoints=[EndpointSpec(method="POST", path="/v1/auth/login")],
            authorized=True,
        ),
        settings,
    )
    adapter = get_adapter(created["adapter_key"], settings)
    allowed = adapter.allowed_placeholder_keys(settings)
    assert {"username:valid", "password:valid", "password:wrong", "token:valid"} <= allowed
    catalog = {item["placeholder"]: item["meaning"] for item in adapter.placeholder_catalog(settings)}
    assert "{{username:valid}}" in catalog and "{{password:wrong}}" in catalog


def test_model_profile_test_fails_when_model_not_in_provider_list(monkeypatch):
    class _Resp:
        status_code = 200
        content = b"{}"

        def json(self):
            return {"data": [{"id": "deepseek-ai/DeepSeek-V4.1-Flash"}]}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            return _Resp()

    monkeypatch.setattr("backend.llm.management.httpx.Client", _Client)
    result = check_profile_connection(
        payload=ProfileTestInput(
            name="cloud",
            type="openai",
            model="deepseek-ai/DeepSeek-V4.1-Flash-1214",
            base_url="https://api.example.com/v1",
            api_key="sk-test",
        )
    )
    assert result["model_found"] is False
    assert result["ok"] is False


def test_model_profile_test_passes_when_model_found(monkeypatch):
    class _Resp:
        status_code = 200
        content = b"{}"

        def json(self):
            return {"data": [{"id": "deepseek-ai/DeepSeek-V4.1-Flash"}]}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            return _Resp()

    monkeypatch.setattr("backend.llm.management.httpx.Client", _Client)
    result = check_profile_connection(
        payload=ProfileTestInput(
            name="cloud",
            type="openai",
            model="deepseek-ai/DeepSeek-V4.1-Flash",
            base_url="https://api.example.com/v1",
            api_key="sk-test",
        )
    )
    assert result["model_found"] is True
    assert result["ok"] is True


def test_resolve_placeholders_collapses_duplicate_bearer_prefix():
    mapping = {
        "token:valid": "Bearer eyJ.valid.token",
        "token:invalid": "invalid.token.value",
        "var:second_token": "Bearer eyJ.second.token",
    }
    assert resolve_placeholders("Bearer {{token:valid}}", mapping) == "Bearer eyJ.valid.token"
    assert resolve_placeholders("{{token:valid}}", mapping) == "Bearer eyJ.valid.token"
    assert resolve_placeholders("Bearer {{var:second_token}}", mapping) == "Bearer eyJ.second.token"
    assert resolve_placeholders("Bearer {{token:invalid}}", mapping) == "Bearer invalid.token.value"


def test_validator_strips_undocumented_error_body_assertions():
    endpoint = {
        "method": "POST",
        "path": "/v1/auth/login",
        "auth": "none",
        "request_content_type": "application/x-www-form-urlencoded",
        "request_form_schema": {
            "type": "object",
            "properties": {"username": {"type": "string"}, "password": {"type": "string"}},
            "required": ["username", "password"],
        },
        "success": "200 {access_token, token_type}",
        "errors": [{"status": 401, "description": "Unauthorized"}],
    }
    case = CaseSchema.model_validate(
        {
            "case_key": "TC-LOGIN-401",
            "title": "wrong password returns 401",
            "requirement_ids": ["REQ-001"],
            "category": "auth",
            "priority": "P1",
            "preconditions": ["test account ready"],
            "request": {
                "method": "POST",
                "path": "/v1/auth/login",
                "headers": {},
                "form": {"username": "{{username:valid}}", "password": "{{password:wrong}}"},
            },
            "expected": {
                "status_code": 401,
                "json_assertions": [
                    {"path": "$.error_code", "op": "exists"},
                    {"path": "$.detail", "op": "exists"},
                ],
            },
        }
    )
    valid, rejected = validate_cases(
        [case],
        allowed_placeholders={"username:valid", "password:wrong"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
    )
    assert valid and not rejected, rejected
    assert valid[0]["expected"]["json_assertions"] == []


def test_validator_normalizes_json_body_to_form_for_form_endpoints():
    endpoint = {
        "method": "POST",
        "path": "/v1/auth/login",
        "auth": "none",
        "request_content_type": "application/x-www-form-urlencoded",
        "request_form_schema": {
            "type": "object",
            "properties": {"username": {"type": "string"}, "password": {"type": "string"}},
            "required": ["username", "password"],
        },
        "success": "200 {access_token, token_type}",
        "errors": [{"status": 401, "description": "Unauthorized"}],
    }
    case = _schema_case(
        key="TC-LOGIN-JSON-IN-FORM",
        method="POST",
        path="/v1/auth/login",
        headers={},
        json_body={"username": "{{username:valid}}", "password": "{{password:valid}}", "scope": None},
        status=200,
        category="positive",
    )
    case.expected.json_assertions = [{"path": "$.access_token", "op": "exists"}]
    valid, rejected = validate_cases(
        [case],
        allowed_placeholders={"username:valid", "password:valid"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
    )
    assert valid and not rejected, rejected
    assert valid[0]["request"]["form"] == {"username": "{{username:valid}}", "password": "{{password:valid}}"}
    assert not valid[0]["request"].get("json")


def test_validator_rejects_root_type_conflicting_with_documented_schema():
    endpoint = {
        "method": "GET",
        "path": "/v1/projects",
        "auth": "required",
        "success": "200 {items, total, limit, offset}",
        "response_schema": {"type": "object", "fields": ["items", "total", "limit", "offset"]},
        "errors": [{"status": 422, "description": "Validation Error"}],
    }
    case = CaseSchema.model_validate(
        {
            "case_key": "TC-LIST-TYPE",
            "title": "list projects root must not be asserted as array",
            "requirement_ids": ["REQ-001"],
            "category": "positive",
            "priority": "P1",
            "preconditions": ["test account ready"],
            "request": {
                "method": "GET",
                "path": "/v1/projects",
                "headers": {"Authorization": "Bearer {{token:valid}}"},
            },
            "expected": {
                "status_code": 200,
                "json_assertions": [{"path": "$", "op": "type", "value": "array"}],
            },
        }
    )
    valid, rejected = validate_cases(
        [case],
        allowed_placeholders={"token:valid"},
        requirement_ids={"REQ-001"},
        endpoints=[endpoint],
        auth_scheme="bearer",
    )
    assert not valid and rejected
    assert any("documented response type is 'object'" in " ".join(item["reasons"]) for item in rejected)
