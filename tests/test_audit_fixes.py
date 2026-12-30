"""Regression tests for the 2026-12-30 audit fixes (redaction, cancellation,
cookie sessions, approval consistency, API-key validation, KB scope)."""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

os.environ.setdefault("TESTPILOT_SUITE", str(Path("data/nonexistent-suite.json")))
os.environ.setdefault("TESTPILOT_RESULTS", str(Path("data/nonexistent-results.jsonl")))
os.environ.setdefault("TESTPILOT_BASE_URL", "http://127.0.0.1:1")

from backend.config import PROJECT_ROOT  # noqa: E402
from backend.core import (  # noqa: E402
    ProjectCreateInput,
    analyze_requirements,
    create_project,
    generate_test_cases,
    get_generated_cases,
    get_project_status,
)
from backend.core import views as core_views  # noqa: E402
from backend.executor.assertions import evaluate_assertion  # noqa: E402
from backend.executor.runner import run_suite  # noqa: E402
from backend.graph.runner import approve_task  # noqa: E402
from backend.rag.ingest import ensure_kb_indexed  # noqa: E402
from backend.rag.retriever import _scope_matches  # noqa: E402
from backend.schemas.target import EndpointSpec, TargetCreate, TargetUpdate  # noqa: E402
from backend.schemas.test_case import TestCase as CaseSchema  # noqa: E402
from backend.services.project_artifacts import approval_path, load_approval  # noqa: E402
from backend.services.targets import _normalize_endpoint_items, create_target, update_target  # noqa: E402
from backend.agents.validation import validate_cases  # noqa: E402

SECRET_TOKEN = "super-secret-access-token-auditfix-123456"
SECRET_KEY = "sk-test-secret-key-auditfix-abcdefghijklmnop"
SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")


def _serve(handler_cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _authorized_target(settings, base_url, endpoints, *, allow_write=False):
    target = create_target(
        TargetCreate(
            name="Audit local target",
            adapter_type="http",
            base_url=base_url,
            endpoints=endpoints,
            allow_write=allow_write,
            authorized=True,
        ),
        settings,
    )
    return target["adapter_key"]


def test_secret_response_is_redacted_in_runner_artifacts(isolated_env):
    secret_body = json.dumps(
        {
            "message": "leaked credential in response body",
            "access_token": SECRET_TOKEN,
            "api_key": SECRET_KEY,
        }
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = secret_body.encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server, base_url = _serve(Handler)
    try:
        target_key = _authorized_target(isolated_env, base_url, [EndpointSpec(method="GET", path="/leak")])
        cases = [
            {
                "case_key": "TC-LEAK",
                "title": "status mismatch echoes secrets",
                "request": {"method": "GET", "path": "/leak", "headers": {}, "params": {}},
                "expected": {"status_code": 200, "json_assertions": []},
            }
        ]
        task_id = "audit-redact-runner"
        results = run_suite(task_id, cases, base_url, settings=isolated_env, target_key=target_key)
        assert len(results) == 1
        result = results[0]
        assert result.assertion_message and "***" in result.assertion_message
        dumped = json.dumps(result.model_dump(), ensure_ascii=False)
        assert SECRET_TOKEN not in dumped and SECRET_KEY not in dumped
        run_dir = Path(isolated_env.runs_dir) / task_id
        assert not (run_dir / "suite.json").exists(), "resolved suite must not be persisted under runs/"
        for path in run_dir.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                assert SECRET_TOKEN not in text and SECRET_KEY not in text, path
    finally:
        server.shutdown()


def test_sensitive_assertion_output_is_redacted():
    message = evaluate_assertion(
        {"access_token": "super-secret-access-token-xyz", "api_key": "sk-live-secret-1234567890"},
        {"path": "$.access_token", "op": "eq", "value": "different"},
    )
    assert message
    assert "super-secret-access-token-xyz" not in message
    assert "sk-live-secret-1234567890" not in message
    assert "***" in message


def test_cancel_check_terminates_inflight_suite(isolated_env):
    seen = threading.Event()
    lock = threading.Lock()
    hits = {"count": 0}

    class SlowHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            with lock:
                hits["count"] += 1
            seen.set()
            time.sleep(1.2)
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    server, base_url = _serve(SlowHandler)
    try:
        target_key = _authorized_target(isolated_env, base_url, [EndpointSpec(method="GET", path="/slow")])
        cases = [
            {
                "case_key": f"TC-SLOW-{i}",
                "title": f"slow request {i}",
                "request": {"method": "GET", "path": f"/slow/{i}", "headers": {}, "params": {}},
                "expected": {"status_code": 200, "json_assertions": [{"path": "$.ok", "op": "eq", "value": True}]},
            }
            for i in range(4)
        ]
        started = time.monotonic()
        results = run_suite(
            "audit-cancel-runner",
            cases,
            base_url,
            settings=isolated_env,
            target_key=target_key,
            cancel_check=seen.is_set,
        )
        elapsed = time.monotonic() - started
        assert elapsed < 15, f"cancelled suite took too long: {elapsed:.1f}s"
        assert hits["count"] == 1, f"suite kept sending requests after cancellation: {hits['count']}"
        assert len(results) == 4
        assert any("EXECUTOR_CANCELLED" in (r.assertion_message or "") for r in results)
        assert all(r.status == "error" for r in results)
    finally:
        server.shutdown()


def test_multistep_cookie_session_is_preserved_within_case(isolated_env):
    seen_cookie = {"value": ""}

    class CookieHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path == "/login":
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Set-Cookie", "sid=case-session-123; Path=/; HttpOnly")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def do_GET(self):
            if self.path == "/me":
                cookie = self.headers.get("Cookie", "")
                seen_cookie["value"] = cookie
                authenticated = "sid=case-session-123" in cookie
                body = json.dumps({"authenticated": authenticated}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def log_message(self, *args):
            pass

    server, base_url = _serve(CookieHandler)
    try:
        target_key = _authorized_target(
            isolated_env,
            base_url,
            [
                EndpointSpec(method="POST", path="/login"),
                EndpointSpec(method="GET", path="/me"),
            ],
            allow_write=True,
        )
        case = {
            "case_key": "TC-COOKIE-CHAIN",
            "title": "cookie session chain",
            "steps": [
                {
                    "step_id": "login",
                    "title": "login sets cookie",
                    "request": {"method": "POST", "path": "/login", "headers": {}, "params": {}, "json": {}},
                    "expected": {"status_code": 200, "json_assertions": [{"path": "$.ok", "op": "eq", "value": True}]},
                },
                {
                    "step_id": "me",
                    "title": "me uses cookie",
                    "depends_on": ["login"],
                    "request": {"method": "GET", "path": "/me", "headers": {}, "params": {}},
                    "expected": {
                        "status_code": 200,
                        "json_assertions": [{"path": "$.authenticated", "op": "eq", "value": True}],
                    },
                },
            ],
        }
        results = run_suite("audit-cookie-runner", [case], base_url, settings=isolated_env, target_key=target_key)
        assert len(results) == 1
        assert results[0].status == "passed", results[0].assertion_message
        assert "sid=case-session-123" in seen_cookie["value"]
    finally:
        server.shutdown()


def test_effective_approval_falls_back_to_database_state(isolated_env, monkeypatch):
    monkeypatch.setattr(core_views, "load_approval", lambda settings, task_id: None)
    monkeypatch.setattr(
        core_views.task_service,
        "get_task",
        lambda task_id: {"id": task_id, "approval_status": "approved", "approved_at": "2026-12-30T00:00:00Z"},
    )
    monkeypatch.setattr(
        core_views.task_service,
        "list_cases",
        lambda task_id: [
            {"case_key": "TC-001", "status": "approved"},
            {"case_key": "TC-002", "status": "rejected"},
        ],
    )
    approval = core_views.effective_approval(isolated_env, "task-123")
    assert approval is not None
    assert approval["approved_case_ids"] == ["TC-001"]
    assert approval["rejected_case_ids"] == ["TC-002"]
    assert approval["source"] == "database"


def test_web_approval_writes_sidecar_and_mcp_reads_it(isolated_env, monkeypatch):
    settings = isolated_env
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    ensure_kb_indexed(settings)
    created = create_project(
        ProjectCreateInput(
            name="Approval consistency",
            requirement_text=SAMPLE_REQUIREMENT,
            target_key="mock_shop",
            base_url=settings.mock_api_base_url,
        ),
        settings=settings,
        source="test",
    )
    project_id = created["project_id"]
    analyze_requirements(project_id, settings=settings)
    deadline = time.time() + 45
    while time.time() < deadline:
        status = get_project_status(project_id, settings=settings)
        if status["phase"] in {"requirements_ready", "requirement_analysis_failed"}:
            assert status["phase"] == "requirements_ready", status
            break
        time.sleep(0.1)
    else:
        pytest.fail("requirement analysis timeout")
    generate_test_cases(project_id, settings=settings)
    deadline = time.time() + 60
    while time.time() < deadline:
        status = get_project_status(project_id, settings=settings)
        if status["phase"] in {"awaiting_approval", "failed"}:
            assert status["phase"] == "awaiting_approval", status
            break
        time.sleep(0.15)
    else:
        pytest.fail("test design timeout")
    cases = get_generated_cases(project_id, settings=settings)["cases"]
    chosen = [case["case_key"] for case in cases[:2]]
    approved = approve_task(project_id, approved_case_ids=chosen, settings=settings, source="web", note="web ok")
    assert approved == chosen
    sidecar = load_approval(settings, project_id)
    assert sidecar and sidecar["approved_case_ids"] == chosen
    assert sidecar["source"] == "web" and sidecar["note"] == "web ok"
    # Legacy/failed-sidecar path: DB approval state must remain visible to MCP/views.
    approval_path(settings, project_id).unlink()
    detail = get_generated_cases(project_id, settings=settings)
    assert detail["approval"]["recorded"] is True
    assert sorted(detail["approval"]["approved_case_ids"]) == sorted(chosen)


def test_validator_enforces_query_cookie_api_key_and_rejects_missing_or_invalid():
    endpoints = [{"method": "GET", "path": "/secure", "auth": "required", "success": "200: ok"}]
    assertions = [{"path": "$.ok", "op": "eq", "value": True}]
    placeholders = {"api_key:valid", "api_key:invalid"}

    def make_case(params=None, cookies=None, status=200):
        request = {"method": "GET", "path": "/secure", "path_params": {}, "headers": {}}
        if params is not None:
            request["params"] = params
        if cookies is not None:
            request["cookies"] = cookies
        return CaseSchema.model_validate(
            {
                "case_key": "TC-APIKEY",
                "title": "api key auth",
                "requirement_ids": ["REQ-001"],
                "request": request,
                "expected": {"status_code": status, "json_assertions": assertions if status < 400 else []},
            }
        )

    for location, field in (("query", "params"), ("cookie", "cookies")):
        kwargs = {
            "allowed_placeholders": placeholders,
            "requirement_ids": {"REQ-001"},
            "allowed_operations": {("GET", "/secure")},
            "endpoints": endpoints,
            "auth_scheme": "api_key",
            "auth_location": location,
            "auth_name": "api_key",
        }
        # Missing credential on a success case must be rejected.
        missing = make_case(**({field: {}}))
        valid, rejected = validate_cases([missing], **kwargs)
        assert valid == [] and any("requires API key" in " ".join(r["reasons"]) for r in rejected), rejected
        # Invalid placeholder on a success case must be rejected.
        invalid = make_case(**({field: {"api_key": "{{api_key:invalid}}"}}))
        valid_inv, rejected_inv = validate_cases([invalid], **kwargs)
        assert valid_inv == [] and rejected_inv, rejected_inv
        # Valid placeholder must be accepted.
        good = make_case(**({field: {"api_key": "{{api_key:valid}}"}}))
        valid_good, rejected_good = validate_cases([good], **kwargs)
        assert rejected_good == [] and len(valid_good) == 1, rejected_good
        # Valid key paired with 401 must be rejected.
        bad_401 = make_case(status=401, **({field: {"api_key": "{{api_key:valid}}"}}))
        valid_401, rejected_401 = validate_cases([bad_401], **kwargs)
        assert valid_401 == [] and rejected_401, rejected_401


def test_knowledge_scope_matches_custom_target_slug():
    assert _scope_matches("custom/tgt-target-123-订单规则.md", "tgt:target-123")
    assert _scope_matches("custom/tgt-target-123-订单规则.md", "tgt:target-123".upper())
    assert not _scope_matches("custom/tgt-other-999-订单规则.md", "tgt:target-123")
    assert not _scope_matches("order_rules.md", "tgt:target-123")


def test_evaluation_store_rejects_external_paths(isolated_env):
    from backend.evaluation.store import EvaluationStore

    store = EvaluationStore(isolated_env)
    for bad in ("../secret.json", "C:\\Windows\\win.ini", "/etc/passwd", "foo/bar"):
        with pytest.raises(ValueError, match="evaluation id"):
            store.load(bad)


def test_update_target_rejects_invalid_endpoint_method_and_path(isolated_env, mock_server):
    target = create_target(
        TargetCreate(
            name="Endpoint validation",
            adapter_type="http",
            base_url=mock_server,
            endpoints=[EndpointSpec(method="GET", path="/health")],
            authorized=False,
        ),
        isolated_env,
    )
    with pytest.raises(ValueError, match="HTTP 方法不合法"):
        _normalize_endpoint_items([{"method": "TRACE", "path": "/x"}])
    with pytest.raises(ValueError, match="必须以 / 开头"):
        update_target(target["id"], TargetUpdate(endpoints=[{"method": "GET", "path": "no-slash"}]), isolated_env)
