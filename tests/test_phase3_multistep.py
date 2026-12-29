"""Phase 3: multi-step cases, scoped extraction, dependency propagation and unfamiliar OpenAPI adaptation."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.agents.validation import validate_cases
from backend.schemas.test_case import TestCase as CaseSchema


def _step(step_id: str, method: str, path: str, *, headers=None, params=None, path_params=None, json_body=None,
          expected_status=200, assertions=None, extract=None, depends_on="__default__", title=None):
    step = {
        "step_id": step_id,
        "title": title or step_id,
        "request": {
            "method": method,
            "path": path,
            "path_params": path_params or {},
            "headers": headers or {},
            "params": params or {},
            "json": json_body,
        },
        "extract": extract or [],
        "expected": {
            "status_code": expected_status,
            "json_assertions": assertions or [],
        },
    }
    if depends_on != "__default__":
        step["depends_on"] = depends_on
    return step


def _multi_case(case_key: str, steps: list[dict], *, title="多步骤链路") -> dict:
    return CaseSchema.model_validate(
        {
            "case_key": case_key,
            "title": title,
            "requirement_ids": ["REQ-001"],
            "category": "positive",
            "priority": "P1",
            "preconditions": ["目标已授权且可用"],
            "steps": steps,
            "rationale": "验证多 API 链路",
            "knowledge_refs": [],
        }
    ).model_dump(by_alias=True)


def _mock_endpoints() -> list[dict]:
    return [
        {
            "method": "POST",
            "path": "/api/login",
            "summary": "login",
            "request_body": {"username": "x", "password": "x"},
            "success": {"status_code": 200},
            "response_schema": {"type": "object", "properties": {"token": {"type": "string"}, "user_id": {"type": "integer"}}},
            "errors": [],
        },
        {
            "method": "GET",
            "path": "/api/orders/{order_id}",
            "summary": "get order",
            "success": {"status_code": 200},
            "response_schema": {"type": "object", "properties": {"order_id": {"type": "integer"}, "status": {"type": "string", "enum": ["PAID", "SHIPPED", "CANCELLED"]}}},
            "errors": [],
        },
        {
            "method": "POST",
            "path": "/api/orders/{order_id}/cancel",
            "summary": "cancel order",
            "success": {"status_code": 200},
            "response_schema": {"type": "object", "properties": {"order_id": {"type": "integer"}, "status": {"type": "string", "enum": ["CANCELLED"]}}},
            "errors": [],
        },
        {
            "method": "GET",
            "path": "/api/admin/users",
            "summary": "admin users",
            "success": {"status_code": 200},
            "response_schema": {"type": "object", "properties": {"users": {"type": "array"}}},
            "errors": [],
        },
    ]


def _mock_case() -> dict:
    return _multi_case(
        "TC-MS-001",
        [
            _step(
                "login",
                "POST",
                "/api/login",
                json_body={"username": "{{username:alice}}", "password": "{{password:alice}}"},
                assertions=[{"path": "$.token", "op": "min_length", "value": 1}],
                extract=[{"name": "token", "path": "$.token"}, {"name": "user_id", "path": "$.user_id"}],
            ),
            _step(
                "get_order",
                "GET",
                "/api/orders/{{steps.login.user_id}}",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                assertions=[
                    {"path": "$.order_id", "op": "type", "value": "integer"},
                    {"path": "$.status", "op": "eq", "value": "PAID"},
                ],
                extract=[{"name": "order_id", "path": "$.order_id"}],
            ),
            _step(
                "cancel_order",
                "POST",
                "/api/orders/{order_id}/cancel",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                path_params={"order_id": "{{steps.get_order.order_id}}"},
                assertions=[
                    {"path": "$.order_id", "op": "eq", "value": "{{steps.get_order.order_id}}"},
                    {"path": "$.status", "op": "eq", "value": "CANCELLED"},
                ],
                depends_on=["login", "get_order"],
            ),
        ],
    )


def _placeholders() -> set[str]:
    return {"username:alice", "password:alice", "token:alice", "token:bob", "order:alice_paid", "product:keyboard"}


def test_validator_accepts_scoped_multistep_chain_and_default_dependencies():
    case = _mock_case()
    case["rationale"] = "全链路自建数据，不使用 {{order:*}} 预置夹具"
    case["preconditions"] = ["目标已授权且可用", "说明文字提到 {{order:unknown}} 但不参与执行"]
    valid, rejected = validate_cases(
        [CaseSchema.model_validate(case)],
        allowed_placeholders=_placeholders(),
        requirement_ids={"REQ-001"},
        endpoints=_mock_endpoints(),
        auth_header="Authorization",
    )
    assert rejected == [], rejected
    assert len(valid) == 1
    steps = valid[0]["steps"]
    assert [s["step_id"] for s in steps] == ["login", "get_order", "cancel_order"]
    assert steps[0]["depends_on"] == []
    assert steps[1]["depends_on"] == ["login"]
    assert steps[2]["depends_on"] == ["login", "get_order"]
    # Inline step-scoped path variable is normalized to path_params and stays unresolved until execution.
    assert steps[1]["request"]["path"] == "/api/orders/{order_id}"
    assert steps[1]["request"]["path_params"]["order_id"] == "{{steps.login.user_id}}"

    duplicate = _mock_case()
    duplicate["case_key"] = "TC-MS-002"
    valid_dup, rejected_dup = validate_cases(
        [CaseSchema.model_validate(case), CaseSchema.model_validate(duplicate)],
        allowed_placeholders=_placeholders(),
        requirement_ids={"REQ-001"},
        endpoints=_mock_endpoints(),
    )
    assert rejected_dup == []
    assert len(valid_dup) == 1 and valid_dup[0]["case_key"] == "TC-MS-001"


def test_validator_rejects_illegal_dependency_undefined_variable_out_of_scope_cycle_and_bad_extract_path():
    base_headers = {"Authorization": "Bearer {{steps.login.token}}"}

    def run(steps):
        case = _multi_case("TC-BAD", steps)
        return validate_cases(
            [CaseSchema.model_validate(case)],
            allowed_placeholders=_placeholders(),
            requirement_ids={"REQ-001"},
            endpoints=_mock_endpoints(),
        )

    # Illegal dependency on unknown step.
    _, rejected = run(
        [
            _step("login", "POST", "/api/login", json_body={}, assertions=[{"path": "$.token", "op": "exists"}], extract=[{"name": "token", "path": "$.token"}]),
            _step("query", "GET", "/api/orders/{order_id}", headers=base_headers, path_params={"order_id": 1}, assertions=[{"path": "$.status", "op": "exists"}], depends_on=["ghost"]),
        ]
    )
    assert rejected and any("illegal dependency" in r for r in rejected[0]["reasons"]), rejected

    # Undefined variable on an existing upstream step.
    _, rejected = run(
        [
            _step("login", "POST", "/api/login", json_body={}, assertions=[{"path": "$.token", "op": "exists"}], extract=[{"name": "token", "path": "$.token"}]),
            _step("query", "GET", "/api/orders/{order_id}", headers={"Authorization": "Bearer {{steps.login.missing}}"}, path_params={"order_id": 1}, assertions=[{"path": "$.status", "op": "exists"}]),
        ]
    )
    assert rejected and any("undefined step variable" in r for r in rejected[0]["reasons"]), rejected

    # Out-of-scope reference: query is independent, so login is not an upstream dependency.
    _, rejected = run(
        [
            _step("login", "POST", "/api/login", json_body={}, assertions=[{"path": "$.token", "op": "exists"}], extract=[{"name": "token", "path": "$.token"}]),
            _step("query", "GET", "/api/orders/{order_id}", headers=base_headers, path_params={"order_id": 1}, assertions=[{"path": "$.status", "op": "exists"}], depends_on=[]),
        ]
    )
    assert rejected and any("out of scope" in r for r in rejected[0]["reasons"]), rejected

    # Circular dependency.
    _, rejected = run(
        [
            _step("a", "GET", "/api/orders/{order_id}", headers=base_headers, path_params={"order_id": 1}, assertions=[{"path": "$.status", "op": "exists"}], depends_on=["b"]),
            _step("b", "GET", "/api/orders/{order_id}", headers=base_headers, path_params={"order_id": 2}, assertions=[{"path": "$.status", "op": "exists"}], depends_on=["a"]),
        ]
    )
    assert rejected and any("circular dependency" in r for r in rejected[0]["reasons"]), rejected

    # Extraction path outside whitelist.
    _, rejected = run(
        [
            _step("login", "POST", "/api/login", json_body={}, assertions=[{"path": "$.token", "op": "exists"}], extract=[{"name": "token", "path": "$..token"}]),
        ]
    )
    assert rejected and any("outside the whitelist" in r for r in rejected[0]["reasons"]), rejected

    # Self reference and mixing single-request fields with steps.
    _, rejected = run(
        [
            _step("query", "GET", "/api/orders/{order_id}", headers={"Authorization": "Bearer {{steps.query.token}}"}, path_params={"order_id": 1}, assertions=[{"path": "$.status", "op": "exists"}]),
        ]
    )
    assert rejected and any("current step" in r for r in rejected[0]["reasons"]), rejected

    mixed = _mock_case()
    mixed["request"] = {"method": "GET", "path": "/api/admin/users", "headers": {}, "params": {}, "path_params": {}, "json": None}
    _, rejected = validate_cases([CaseSchema.model_validate(mixed)], allowed_placeholders=_placeholders(), requirement_ids={"REQ-001"}, endpoints=_mock_endpoints())
    assert rejected and any("steps only" in r for r in rejected[0]["reasons"]), rejected


def test_validator_understands_step_token_actor_and_rejects_valid_credential_on_401():
    endpoints = _mock_endpoints()
    for ep in endpoints:
        if ep["path"] == "/api/orders/{order_id}":
            ep["errors"] = [
                {"http_status": 401, "error_code": "UNAUTHORIZED"},
                {"http_status": 403, "error_code": "FORBIDDEN"},
            ]
        if ep["path"] == "/api/orders/{order_id}/cancel":
            ep["errors"] = [{"http_status": 401, "error_code": "UNAUTHORIZED"}]

    login_headers = {"Authorization": "Bearer {{steps.login.token}}"}
    login_step = _step(
        "login", "POST", "/api/login",
        json_body={"username": "{{username:alice}}", "password": "{{password:alice}}"},
        assertions=[{"path": "$.token", "op": "exists"}],
        extract=[{"name": "token", "path": "$.token"}],
    )
    login_bob = _step(
        "login", "POST", "/api/login",
        json_body={"username": "{{username:bob}}", "password": "{{password:bob}}"},
        assertions=[{"path": "$.token", "op": "exists"}],
        extract=[{"name": "token", "path": "$.token"}],
    )
    # Step token derived from alice login is a valid owner credential for alice's order fixture.
    valid, rejected = validate_cases(
        [CaseSchema.model_validate(_multi_case("TC-STEP-TOKEN-200", [
            login_step,
            _step("cancel", "POST", "/api/orders/{order_id}/cancel", headers=login_headers,
                  path_params={"order_id": "{{order:alice_paid}}"},
                  assertions=[{"path": "$.status", "op": "eq", "value": "CANCELLED"}]),
        ]))],
        allowed_placeholders=_placeholders() | {"username:bob", "password:bob"},
        requirement_ids={"REQ-001"}, endpoints=endpoints,
    )
    assert len(valid) == 1 and not rejected, rejected

    # Bob's step token on alice's order is a valid 403 cross-user case.
    valid, rejected = validate_cases(
        [CaseSchema.model_validate(_multi_case("TC-STEP-TOKEN-403", [
            login_bob,
            _step("query", "GET", "/api/orders/{order_id}", headers=login_headers,
                  path_params={"order_id": "{{order:alice_paid}}"}, expected_status=403,
                  assertions=[{"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"}]),
        ]))],
        allowed_placeholders=_placeholders() | {"username:bob", "password:bob"},
        requirement_ids={"REQ-001"}, endpoints=endpoints,
    )
    assert len(valid) == 1 and not rejected, rejected

    # Single positive case with valid token cannot expect 401.
    bad = _mock_case()
    single = {"case_key": "TC-BAD-401", "title": "bad", "requirement_ids": ["REQ-001"],
              "category": "positive", "priority": "P1", "preconditions": ["ok"],
              "request": {"method": "GET", "path": "/api/orders/{order_id}",
                          "path_params": {"order_id": "{{order:alice_paid}}"},
                          "headers": {"Authorization": "Bearer {{token:alice}}"}, "params": {}, "json": None},
              "expected": {"status_code": 401, "json_assertions": [{"path": "$.error_code", "op": "eq", "value": "UNAUTHORIZED"}]}}
    _, rejected = validate_cases([CaseSchema.model_validate(single)], allowed_placeholders=_placeholders(), requirement_ids={"REQ-001"}, endpoints=endpoints)
    assert rejected and any("valid token" in r for r in rejected[0]["reasons"]), rejected


# --------------------------------------------------------------------------- execution chains
def _run_mock_chain(settings, raw_cases, task_id="phase3-chain"):
    from backend.executor.runner import run_suite

    valid, rejected = validate_cases(
        [CaseSchema.model_validate(case) for case in raw_cases],
        allowed_placeholders={"username:alice", "username:bob", "password:alice", "password:bob", "token:alice", "token:bob", "order:alice_paid", "product:keyboard"},
        requirement_ids={"REQ-001"},
    )
    assert rejected == [], rejected
    return run_suite(task_id, valid, settings.mock_api_base_url, settings=settings, target_key="mock_shop")


def test_real_mock_shop_chain_login_cart_order_query_cancel(isolated_env):
    settings = isolated_env
    chain = _multi_case(
        "TC-CHAIN-001",
        [
            _step(
                "login",
                "POST",
                "/api/login",
                json_body={"username": "{{username:alice}}", "password": "{{password:alice}}"},
                assertions=[{"path": "$.token", "op": "min_length", "value": 1}],
                extract=[{"name": "token", "path": "$.token"}],
            ),
            _step(
                "create_cart",
                "POST",
                "/api/cart",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                json_body={"product_id": "{{product:keyboard}}", "quantity": 1},
                expected_status=201,
                assertions=[{"path": "$.status", "op": "eq", "value": "OPEN"}],
                extract=[{"name": "cart_id", "path": "$.cart_id"}],
            ),
            _step(
                "create_order",
                "POST",
                "/api/orders",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                json_body={"product_id": "{{product:keyboard}}", "quantity": 2},
                expected_status=201,
                assertions=[{"path": "$.status", "op": "eq", "value": "PAID"}],
                extract=[{"name": "order_id", "path": "$.order_id"}],
                depends_on=["login"],
            ),
            _step(
                "query_order",
                "GET",
                "/api/orders/{order_id}",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                path_params={"order_id": "{{steps.create_order.order_id}}"},
                assertions=[
                    {"path": "$.order_id", "op": "eq", "value": "{{steps.create_order.order_id}}"},
                    {"path": "$.status", "op": "eq", "value": "PAID"},
                ],
                depends_on=["login", "create_order"],
            ),
            _step(
                "cancel_order",
                "POST",
                "/api/orders/{order_id}/cancel",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                path_params={"order_id": "{{steps.create_order.order_id}}"},
                assertions=[
                    {"path": "$.order_id", "op": "eq", "value": "{{steps.create_order.order_id}}"},
                    {"path": "$.status", "op": "eq", "value": "CANCELLED"},
                ],
                depends_on=["query_order"],
            ),
            _step(
                "verify_cancelled",
                "GET",
                "/api/orders/{{steps.create_order.order_id}}",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                assertions=[{"path": "$.status", "op": "eq", "value": "CANCELLED"}],
                depends_on=["cancel_order"],
            ),
        ],
    )
    results = _run_mock_chain(settings, [chain], task_id="phase3-chain-ok")
    assert len(results) == 1
    result = results[0]
    assert result.status == "passed", result.assertion_message
    assert [step.step_id for step in result.steps] == [
        "login", "create_cart", "create_order", "query_order", "cancel_order", "verify_cancelled",
    ]
    assert all(step.status == "passed" for step in result.steps)
    assert [step.http_status for step in result.steps] == [200, 201, 201, 200, 200, 200]
    assert result.steps[0].extracted_variables == ["token"]
    assert result.steps[1].extracted_variables == ["cart_id"]
    assert result.steps[2].extracted_variables == ["order_id"]
    assert result.steps[4].request_state == "response_received"
    # Extracted secrets stay out of persisted evidence values; only variable names are recorded.
    assert "token" not in (result.request_excerpt or "")
    # Unique idempotency keys are assigned per write step in the same case.
    write_keys = [step.idempotency_key for step, method in zip(result.steps, ["POST", "POST", "POST", "GET", "POST", "GET"]) if method == "POST"]
    assert len(set(write_keys)) == 4 and all(write_keys)
    # The actual chain ran against the isolated mock; report evidence must not leak raw tokens.
    for step in result.steps:
        assert "Bearer " not in (step.request_excerpt or "") or "***" in step.request_excerpt


def test_multistep_failure_propagates_skip_without_sending_dependent_requests(isolated_env):
    settings = isolated_env
    chain = _multi_case(
        "TC-CHAIN-FAIL",
        [
            _step(
                "login",
                "POST",
                "/api/login",
                json_body={"username": "{{username:alice}}", "password": "{{password:alice}}"},
                assertions=[{"path": "$.token", "op": "min_length", "value": 1}],
                extract=[{"name": "token", "path": "$.token"}],
            ),
            _step(
                "bad_order",
                "POST",
                "/api/orders",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                json_body={"product_id": "{{product:keyboard}}", "quantity": 1},
                expected_status=201,
                assertions=[{"path": "$.status", "op": "eq", "value": "SHIPPED"}],
                extract=[{"name": "order_id", "path": "$.order_id"}],
                depends_on=["login"],
            ),
            _step(
                "query_order",
                "GET",
                "/api/orders/{{steps.bad_order.order_id}}",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                assertions=[{"path": "$.status", "op": "exists"}],
                depends_on=["bad_order"],
            ),
            _step(
                "cancel_order",
                "POST",
                "/api/orders/{{steps.bad_order.order_id}}/cancel",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                assertions=[{"path": "$.status", "op": "exists"}],
                depends_on=["query_order"],
            ),
        ],
    )
    results = _run_mock_chain(settings, [chain], task_id="phase3-chain-fail")
    assert len(results) == 1
    result = results[0]
    assert result.status == "failed"
    by_id = {step.step_id: step for step in result.steps}
    assert [by_id[sid].status for sid in ["login", "bad_order", "query_order", "cancel_order"]] == [
        "passed", "failed", "skipped", "skipped",
    ]
    assert by_id["query_order"].request_state == "not_sent"
    assert by_id["cancel_order"].request_state == "not_sent"
    assert by_id["query_order"].http_status is None
    assert "STEP_DEPENDENCY_FAILED" in (by_id["query_order"].assertion_message or "")
    assert "STEP_DEPENDENCY_FAILED" in (by_id["cancel_order"].assertion_message or "")
    assert result.http_status == 201
    assert result.assertion_message and result.assertion_message.startswith("STEP bad_order:")


def test_extraction_failure_marks_step_error_and_skips_dependents(isolated_env):
    settings = isolated_env
    chain = _multi_case(
        "TC-CHAIN-EXTRACT",
        [
            _step(
                "login",
                "POST",
                "/api/login",
                json_body={"username": "{{username:alice}}", "password": "{{password:alice}}"},
                assertions=[{"path": "$.token", "op": "exists"}],
                extract=[{"name": "token", "path": "$.token"}],
            ),
            _step(
                "missing_extract",
                "GET",
                "/api/admin/users",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                expected_status=403,
                assertions=[{"path": "$.error_code", "op": "eq", "value": "FORBIDDEN"}],
                extract=[{"name": "ghost", "path": "$.not_present"}],
                depends_on=["login"],
            ),
            _step(
                "dependent",
                "GET",
                "/api/orders/{{steps.missing_extract.ghost}}",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                assertions=[{"path": "$.status", "op": "exists"}],
                depends_on=["missing_extract"],
            ),
        ],
    )
    results = _run_mock_chain(settings, [chain], task_id="phase3-chain-extract")
    result = results[0]
    by_id = {step.step_id: step for step in result.steps}
    assert result.status == "error"
    assert by_id["missing_extract"].status == "error"
    assert "STEP_EXTRACT_FAILED" in (by_id["missing_extract"].assertion_message or "")
    assert by_id["dependent"].status == "skipped"
    assert by_id["dependent"].request_state == "not_sent"


def test_step_evidence_is_persisted_exposed_by_results_and_rendered_in_report(isolated_env):
    from backend.database.models import Execution, Task, TestCaseRecord
    from backend.database.session import session_scope
    from backend.reporting.generator import generate_report
    from backend.services.tasks import list_cases, list_results, list_tasks

    settings = isolated_env
    chain = _multi_case(
        "TC-CHAIN-PERSIST",
        [
            _step(
                "login",
                "POST",
                "/api/login",
                json_body={"username": "{{username:alice}}", "password": "{{password:alice}}"},
                assertions=[{"path": "$.token", "op": "exists"}],
                extract=[{"name": "token", "path": "$.token"}],
            ),
            _step(
                "bad_order",
                "POST",
                "/api/orders",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                json_body={"product_id": "{{product:keyboard}}", "quantity": 1},
                expected_status=201,
                assertions=[{"path": "$.status", "op": "eq", "value": "SHIPPED"}],
                extract=[{"name": "order_id", "path": "$.order_id"}],
                depends_on=["login"],
            ),
            _step(
                "query_order",
                "GET",
                "/api/orders/{{steps.bad_order.order_id}}",
                headers={"Authorization": "Bearer {{steps.login.token}}"},
                assertions=[{"path": "$.status", "op": "exists"}],
                depends_on=["bad_order"],
            ),
        ],
    )
    results = _run_mock_chain(settings, [chain], task_id="phase3-chain-persist")
    result = results[0]
    assert result.status == "failed"

    task_id = "33333333-3333-4333-8333-333333333333"
    with session_scope() as session:
        session.add(
            Task(
                id=task_id,
                title="多步骤持久化测试",
                requirement_text="登录后查询订单",
                target_key="mock_shop",
                target_base_url=settings.mock_api_base_url,
                status="completed",
            )
        )
        session.flush()
        session.add(
            TestCaseRecord(
                task_id=task_id,
                case_key=chain["case_key"],
                requirement_ids_json=chain["requirement_ids"],
                title=chain["title"],
                category=chain["category"],
                priority=chain["priority"],
                request_json=chain,
                expected_json={},
                steps_json=chain.get("steps") or [],
                preconditions_json=chain["preconditions"],
                status="approved",
            )
        )
        session.add(
            Execution(
                task_id=task_id,
                case_key=result.case_key,
                status=result.status,
                http_status=result.http_status,
                duration_ms=result.duration_ms,
                attempt=result.attempt,
                request_state=result.request_state,
                result_unknown=result.result_unknown,
                idempotency_key=result.idempotency_key,
                request_excerpt=result.request_excerpt,
                response_excerpt=result.response_excerpt,
                assertion_message=result.assertion_message,
                steps_json=[step.model_dump() for step in result.steps],
            )
        )

    payload = list_results(task_id)
    assert len(payload["executions"]) == 1
    steps = payload["executions"][0]["steps"]
    assert [s["step_id"] for s in steps] == ["login", "bad_order", "query_order"]
    assert [s["status"] for s in steps] == ["passed", "failed", "skipped"]
    assert steps[2]["request_state"] == "not_sent"

    persisted_cases = list_cases(task_id)
    assert [step["step_id"] for step in persisted_cases[0]["steps"]] == ["login", "bad_order", "query_order"]

    task_page = list_tasks(limit=10, with_stats=True)
    persisted = next(item for item in task_page["items"] if item["id"] == task_id)
    assert persisted["stats"]["multi_step_cases"] == 1
    assert persisted["stats"]["steps_total"] == 3
    assert persisted["stats"]["steps_skipped"] == 1

    from pathlib import Path

    generated = generate_report(task_id, settings)
    report_text = Path(generated["md_path"]).read_text(encoding="utf-8")
    assert "多步骤链路证据" in report_text
    assert "query_order" in report_text
    assert "skipped" in report_text


# --------------------------------------------------------------------------- unfamiliar OpenAPI target
class _CustomApiHandler(BaseHTTPRequestHandler):
    state = {"items": {}, "next_id": 500}

    def log_message(self, format, *args):  # noqa: A002
        return

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def _send(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/auth":
            data = self._read_json()
            if data.get("username") == "ada" and data.get("password") == "pw":
                return self._send(200, {"data": {"token": "local-token-xyz", "user": {"id": 7}}})
            return self._send(401, {"error_code": "UNAUTHORIZED"})
        if self.path == "/items":
            if self.headers.get("Authorization") != "Bearer local-token-xyz":
                return self._send(401, {"error_code": "UNAUTHORIZED"})
            data = self._read_json()
            _CustomApiHandler.state["next_id"] += 1
            item_id = _CustomApiHandler.state["next_id"]
            item = {"id": item_id, "name": data.get("name"), "state": "new"}
            _CustomApiHandler.state["items"][str(item_id)] = item
            return self._send(201, {"item": item})
        parts = self.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "items" and parts[2] == "archive":
            if self.headers.get("Authorization") != "Bearer local-token-xyz":
                return self._send(401, {"error_code": "UNAUTHORIZED"})
            item = _CustomApiHandler.state["items"].get(parts[1])
            if not item:
                return self._send(404, {"error_code": "NOT_FOUND"})
            item["state"] = "archived"
            return self._send(200, {"item": item})
        return self._send(404, {"error_code": "NOT_FOUND"})

    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if len(parts) == 2 and parts[0] == "items":
            if self.headers.get("Authorization") != "Bearer local-token-xyz":
                return self._send(401, {"error_code": "UNAUTHORIZED"})
            item = _CustomApiHandler.state["items"].get(parts[1])
            if not item:
                return self._send(404, {"error_code": "NOT_FOUND"})
            return self._send(200, {"item": item})
        return self._send(404, {"error_code": "NOT_FOUND"})


@pytest.fixture
def custom_api_server():
    _CustomApiHandler.state = {"items": {}, "next_id": 500}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CustomApiHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_unfamiliar_openapi_target_adaptation_and_multistep_chain(isolated_env, custom_api_server, tmp_path):
    from backend.executor.runner import run_suite
    from backend.schemas.target import TargetCreate
    from backend.services.targets import create_target
    from backend.targets import get_adapter

    settings = isolated_env
    settings.openapi_allowed_dirs = str(tmp_path)
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "Item Archive API", "version": "1.0"},
        "paths": {
            "/auth": {
                "post": {
                    "summary": "Login",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"username": {"type": "string"}, "password": {"type": "string"}}}}}},
                    "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"type": "object", "properties": {"data": {"type": "object", "properties": {"token": {"type": "string"}, "user": {"type": "object", "properties": {"id": {"type": "integer"}}}}}}}}}}},
                }
            },
            "/items": {
                "post": {
                    "summary": "Create item",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"name": {"type": "string"}}}}}},
                    "responses": {"201": {"description": "created", "content": {"application/json": {"schema": {"type": "object", "properties": {"item": {"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}, "state": {"type": "string", "enum": ["new", "archived"]}}}}}}}}},
                }
            },
            "/items/{item_id}": {
                "get": {
                    "summary": "Get item",
                    "parameters": [{"name": "item_id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                    "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"type": "object", "properties": {"item": {"type": "object", "properties": {"id": {"type": "integer"}, "state": {"type": "string"}}}}}}}}},
                }
            },
            "/items/{item_id}/archive": {
                "post": {
                    "summary": "Archive item",
                    "parameters": [{"name": "item_id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                    "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"type": "object", "properties": {"item": {"type": "object", "properties": {"id": {"type": "integer"}, "state": {"type": "string"}}}}}}}}},
                }
            },
        },
    }
    spec_path = tmp_path / "item_archive_openapi.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    target = create_target(
        TargetCreate(
            name="Item Archive API",
            adapter_type="openapi",
            base_url=custom_api_server,
            spec_url=str(spec_path),
            auth_type="none",
            allow_write=True,
            authorized=True,
        ),
        settings,
    )
    adapter = get_adapter(target["adapter_key"], settings)
    endpoints = adapter.endpoints(settings)
    assert any(e["path"] == "/items/{item_id}/archive" for e in endpoints)

    chain = CaseSchema.model_validate(
        {
            "case_key": "TC-CUSTOM-001",
            "title": "登录后创建并归档 item",
            "requirement_ids": ["REQ-001"],
            "category": "positive",
            "priority": "P0",
            "preconditions": ["本地授权目标"],
            "steps": [
                _step(
                    "login",
                    "POST",
                    "/auth",
                    json_body={"username": "ada", "password": "pw"},
                    assertions=[{"path": "$.data.token", "op": "min_length", "value": 1}],
                    extract=[{"name": "token", "path": "$.data.token"}, {"name": "user_id", "path": "$.data.user.id"}],
                ),
                _step(
                    "create_item",
                    "POST",
                    "/items",
                    headers={"Authorization": "Bearer {{steps.login.token}}"},
                    json_body={"name": "widget"},
                    expected_status=201,
                    assertions=[{"path": "$.item.state", "op": "eq", "value": "new"}],
                    extract=[{"name": "item_id", "path": "$.item.id"}],
                ),
                _step(
                    "get_item",
                    "GET",
                    "/items/{{steps.create_item.item_id}}",
                    headers={"Authorization": "Bearer {{steps.login.token}}"},
                    assertions=[{"path": "$.item.id", "op": "eq", "value": "{{steps.create_item.item_id}}"}],
                ),
                _step(
                    "archive_item",
                    "POST",
                    "/items/{item_id}/archive",
                    headers={"Authorization": "Bearer {{steps.login.token}}"},
                    path_params={"item_id": "{{steps.create_item.item_id}}"},
                    assertions=[{"path": "$.item.state", "op": "eq", "value": "archived"}],
                    depends_on=["get_item"],
                ),
            ],
        }
    ).model_dump(by_alias=True)
    valid, rejected = validate_cases(
        [CaseSchema.model_validate(chain)],
        allowed_placeholders=set(adapter.prepare_fixtures(custom_api_server, settings).keys()),
        requirement_ids={"REQ-001"},
        endpoints=endpoints,
        auth_header="Authorization",
    )
    assert rejected == [], rejected
    results = run_suite("phase3-custom", valid, custom_api_server, settings=settings, target_key=target["adapter_key"])
    assert len(results) == 1
    result = results[0]
    assert result.status == "passed", result.assertion_message
    assert [step.status for step in result.steps] == ["passed", "passed", "passed", "passed"]
    assert result.steps[0].extracted_variables == ["token", "user_id"]
    assert result.steps[1].extracted_variables == ["item_id"]
    assert result.steps[3].http_status == 200
    assert "local-token-xyz" not in json.dumps(result.model_dump(), ensure_ascii=False)