from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend.agent_runtime.command import CommandRuntime
from backend.agent_runtime.base import RuntimeConfigurationError
from backend.config import PROJECT_ROOT

# Harness reads these at import time; point them at nonexistent temp paths (CASES stays empty).
os.environ.setdefault("TESTPILOT_SUITE", str(PROJECT_ROOT / "data" / "nonexistent-suite.json"))
os.environ.setdefault("TESTPILOT_RESULTS", str(PROJECT_ROOT / "data" / "nonexistent-results.jsonl"))
os.environ.setdefault("TESTPILOT_BASE_URL", "http://127.0.0.1:1")

from backend.executor.pytest_harness import _redact_response, _request_excerpt  # noqa: E402
from backend.executor.runner import run_suite
from backend.observability.tracing import LocalTraceStore, _SafeObservation
from backend.schemas.target import EndpointSpec, TargetCreate, TargetUpdate
from backend.schemas.task import TaskCreate
from backend.security.network import NetworkPolicyError, build_scope, classify_ip, parse_http_url
from backend.security.redaction import redact_payload, redact_secrets
from backend.services.target_access import TargetAccessError, resolve_task_target
from backend.services.targets import create_target, inspect_target, update_target
from backend.services.tasks import create_task
from backend.targets.configurable import load_openapi_document


def _target(settings, base_url: str, **extra):
    return create_target(
        TargetCreate(
            name="Scoped target",
            adapter_type="http",
            base_url=base_url,
            endpoints=[EndpointSpec(method="GET", path="/health")],
            authorized=True,
            **extra,
        ),
        settings,
    )


def test_configured_target_pins_scope_and_blocks_key_bypass(isolated_env, mock_server):
    settings = isolated_env
    created = _target(settings, mock_server)
    target_id = created["id"]
    scope = created["authorized_scope"]
    assert scope["scheme"] == "http" and scope["port"] == int(mock_server.rsplit(":", 1)[1])
    assert "127.0.0.1" in scope["resolved_ips"]
    assert scope["redirect_policy"] == "deny"

    task = create_task(
        TaskCreate(title="authorized tgt key", requirement_text="requirement", target_key=f"tgt:{target_id}"),
        settings,
    )
    assert task["target_key"] == f"tgt:{target_id}" and task["target_id"] == target_id

    # Conflicting target_id/target_key must not silently pick one.
    with pytest.raises(ValueError):
        resolve_task_target(target_id=target_id, target_key="mock_shop", settings=settings)

    # Same host but different port is NOT the authorized scope (legacy host-only bypass closed).
    other_port = mock_server.rsplit(":", 1)[0] + ":65533"
    with pytest.raises(ValueError):
        create_task(
            TaskCreate(
                title="port escape",
                requirement_text="requirement",
                target_key=f"tgt:{target_id}",
                target_base_url=other_port,
            ),
            settings,
        )

    # Changing base_url without explicit re-authorization revokes authorization.
    updated = update_target(target_id, TargetUpdate(base_url="http://127.0.0.1:18080"), settings)
    assert updated["authorized"] is False and updated["authorized_scope"] is None
    with pytest.raises(ValueError):
        resolve_task_target(target_key=f"tgt:{target_id}", settings=settings)

    # Re-authorize, create a task, then revoke: execution must fail closed before any request.
    reauthorized = update_target(target_id, TargetUpdate(base_url=mock_server, authorized=True), settings)
    assert reauthorized["authorized"] is True and reauthorized["authorized_scope"]["resolved_ips"]
    create_task(TaskCreate(title="runnable", requirement_text="req", target_id=target_id), settings)
    update_target(target_id, TargetUpdate(authorized=False), settings)
    results = run_suite(
        "revoked-task",
        [{"case_key": "TC-001"}],
        mock_server,
        settings,
        target_key=f"tgt:{target_id}",
    )
    assert results[0].status == "error"
    assert "ENV_TARGET_NOT_ALLOWED" in results[0].assertion_message


def test_dns_outside_pinned_scope_is_rejected_and_special_ips_blocked():
    scope = build_scope("http://127.0.0.1:8080")
    from backend.security.network import scope_matches_url

    ok, reason = scope_matches_url(scope, "http://127.0.0.1:8080")
    assert ok, reason
    # Same origin but DNS pin no longer contains the destination.
    tampered = {**scope, "resolved_ips": ["192.0.2.10"]}
    ok2, reason2 = scope_matches_url(tampered, "http://127.0.0.1:8080")
    assert ok2 is False and "DNS" in reason2
    ok3, _ = scope_matches_url(scope, "http://127.0.0.1:8081")
    assert ok3 is False

    assert classify_ip("127.0.0.1")[1] == "loopback"
    assert classify_ip("::1")[1] == "loopback"
    assert classify_ip("10.1.2.3")[1] == "private"
    assert classify_ip("169.254.169.254")[1] == "link_local"
    assert classify_ip("0.0.0.0")[1] == "unspecified"
    with pytest.raises(NetworkPolicyError):
        build_scope("http://169.254.169.254/latest/meta-data")
    with pytest.raises(NetworkPolicyError):
        build_scope("http://[fe80::1]:8080")
    # Credentials in URLs and non-http schemes are invalid target addresses.
    with pytest.raises(NetworkPolicyError):
        parse_http_url("http://user:pass@127.0.0.1:8080")
    with pytest.raises(NetworkPolicyError):
        parse_http_url("file:///etc/passwd")


def test_unauthorized_inspect_does_not_probe_network(isolated_env, mock_server, monkeypatch):
    settings = isolated_env
    created = _target(settings, mock_server)
    update_target(created["id"], TargetUpdate(authorized=False), settings)
    called = {"n": 0}

    class _Boom:
        def __init__(self, *a, **k):
            called["n"] += 1

    monkeypatch.setattr("backend.services.targets.httpx.Client", _Boom)
    monkeypatch.setattr("backend.services.targets.socket.create_connection", lambda *a, **k: called.__setitem__("n", called["n"] + 1))
    report = inspect_target(created["adapter_key"], settings)
    assert report["ready"] is False
    assert called["n"] == 0
    assert all(c["id"] != "connectivity" for c in report["checks"])


class _SpecHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return None

    def do_GET(self):  # noqa: N802
        if self.path == "/spec.json":
            body = json.dumps({"openapi": "3.0.0", "paths": {"/ping": {"get": {}}}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data")
            self.end_headers()
        elif self.path == "/big":
            body = b'{"openapi":"3.0.0","paths":{}}' + b" " * 5000
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


def test_openapi_import_path_url_size_and_yaml_safety(isolated_env, tmp_path):
    settings = isolated_env
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    settings.openapi_allowed_dirs = str(allowed)
    good = allowed / "openapi.json"
    good.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/pets": {"get": {}}}}), encoding="utf-8")
    assert load_openapi_document(str(good), settings)["paths"]["/pets"]

    bad = outside / "secret.json"
    bad.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/x": {"get": {}}}}), encoding="utf-8")
    with pytest.raises(ValueError, match="允许目录"):
        load_openapi_document(str(bad), settings)
    with pytest.raises(ValueError, match="允许目录"):
        load_openapi_document(str(allowed / ".." / "outside" / "secret.json"), settings)

    if hasattr(os, "symlink"):
        link = allowed / "link.json"
        inside_link = allowed / "inside-link.json"
        if os.name == "posix":
            # Linux CI must exercise the real symlink escape/in-dir rejection path.
            os.symlink(bad, link)
            os.symlink(good, inside_link)
        else:
            try:
                os.symlink(bad, link)
                os.symlink(good, inside_link)
            except (OSError, NotImplementedError):
                link = None
                inside_link = None
        if link is not None:
            with pytest.raises(ValueError, match="符号链接"):
                load_openapi_document(str(link), settings)
        if inside_link is not None:
            with pytest.raises(ValueError, match="符号链接"):
                load_openapi_document(str(inside_link), settings)

    # YAML aliases / anchor bombs are rejected; plain YAML still works.
    alias = allowed / "alias.yaml"
    alias.write_text("openapi: 3.0.0\nx: &a [1,2]\ny: *a\npaths: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="别名"):
        load_openapi_document(str(alias), settings)
    plain = allowed / "plain.yaml"
    plain.write_text("openapi: 3.0.0\npaths:\n  /ping:\n    get: {}\n", encoding="utf-8")
    assert "/ping" in load_openapi_document(str(plain), settings)["paths"]

    # URL: same-origin loopback target allowed, redirects rejected, size capped.
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SpecHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert load_openapi_document(f"{base}/spec.json", settings, target_base_url=base)["openapi"] == "3.0.0"
        # Without same-origin target or explicit host allowlist, loopback spec URLs are blocked.
        settings.allowed_target_hosts = ""
        with pytest.raises(ValueError, match="内网|回环"):
            load_openapi_document(f"{base}/spec.json", settings)
        settings.allowed_target_hosts = "127.0.0.1,localhost"
        with pytest.raises(ValueError, match="重定向"):
            load_openapi_document(f"{base}/redirect", settings, target_base_url=base)
        small = settings.model_copy(update={"openapi_max_bytes": 1024})
        with pytest.raises(ValueError, match="大小"):
            load_openapi_document(f"{base}/big", small, target_base_url=base)
    finally:
        server.shutdown()
        server.server_close()


def test_runtime_executable_and_workdir_boundaries(isolated_env, tmp_path, monkeypatch):
    settings = isolated_env
    allowed = CommandRuntime({"type": "command", "command": [sys.executable, "-c", "print('{}')"], "append_task_file": False})
    described = allowed.describe()
    assert described["os_sandbox"] is False and described["executable_policy"] == "allowlist"

    fake = tmp_path / "python.exe"
    fake.write_bytes(b"not really python")
    with pytest.raises(RuntimeConfigurationError, match="不受信任"):
        CommandRuntime({"type": "command", "command": [str(fake), "-c", "pass"], "append_task_file": False})
    evil = tmp_path / "evil.exe"
    evil.write_bytes(b"MZ")
    with pytest.raises(RuntimeConfigurationError, match="允许列表"):
        CommandRuntime({"type": "command", "command": [str(evil)], "append_task_file": False})
    with pytest.raises(RuntimeConfigurationError, match="working_dir"):
        CommandRuntime(
            {
                "type": "command",
                "command": [sys.executable, "-c", "pass"],
                "working_dir": str(tmp_path),
                "append_task_file": False,
            }
        )

    # Saving an invalid runtime profile via the API is rejected (configuration audit + validation).
    from fastapi.testclient import TestClient

    from backend.main import app
    from tests.support import ADMIN_HEADERS

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        resp = client.post(
            "/api/system/runtimes/profiles",
            json={"name": "evil-runtime", "kind": "command", "command": [str(evil)]},
        )
        assert resp.status_code in {400, 422}, resp.text
        assert "允许列表" in resp.text or "不合法" in resp.text


def test_secret_redaction_for_trace_excerpts_and_raw_outputs(tmp_path, isolated_env):
    secret = "sk-live-SUPERSECRET123456"
    bearer = "Bearer abcdefghijklmnop123456"
    text = f"Authorization: {bearer} api_key={secret} https://user:pass@example.com/x"
    redacted = redact_secrets(text)
    assert secret not in redacted and "abcdefghijklmnop" not in redacted and "user:pass" not in redacted
    payload = redact_payload(
        {
            "headers": {"Authorization": bearer},
            "password": "plain-password",
            "nested": {"api_key": secret, "note": f"echo {secret}"},
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        }
    )
    assert payload["headers"]["Authorization"] == "***"
    assert payload["password"] == "***"
    assert payload["nested"]["api_key"] == "***" and secret not in payload["nested"]["note"]
    assert payload["usage"] == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}

    store = LocalTraceStore(tmp_path / "traces")
    store.append(
        "task-1",
        {
            "name": "generation.llm",
            "input": {"messages": [{"content": f"please use {secret} and {bearer}"}]},
            "output": {"text": f"token {secret}"},
            "metadata": {"cookie": "session=abc", "safe": "ok"},
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        },
    )
    raw = store.path_for("task-1").read_text(encoding="utf-8")
    assert secret not in raw and "abcdefghijklmnop" not in raw and "session=abc" not in raw
    assert '"prompt_tokens": 3' in raw

    captured: dict = {}

    class _Obs:
        def update(self, **kwargs):
            captured.update(kwargs)

    _SafeObservation(_Obs()).update(output=f"echo {secret}", metadata={"token": "abc", "safe": "yes"})
    assert secret not in json.dumps(captured) and captured["metadata"]["token"] == "***"
    assert captured["metadata"]["safe"] == "yes"

    excerpt = _request_excerpt(
        {
            "method": "POST",
            "path": "/api/login?token=querysecret",
            "headers": {"Authorization": bearer, "Content-Type": "application/json"},
            "params": {"api_key": secret},
            "json": {"username": "alice", "password": "login-password"},
        }
    )
    assert "abcdefghijklmnop" not in excerpt and "login-password" not in excerpt and "querysecret" not in excerpt and secret not in excerpt
    response = _redact_response(json.dumps({"token": "issued-token-value", "data": {"refresh_token": "refresh-value"}}))
    assert "issued-token-value" not in response and "refresh-value" not in response

    from backend.agents.llm import LLMClient

    client = LLMClient(isolated_env, task_id="raw-task")
    client._save_raw("test_design_agent", 1, f"model echoed {secret} and {bearer}")
    raw_file = isolated_env.runs_dir / "raw-task" / "raw" / "test_design_agent.attempt1.txt"
    saved = raw_file.read_text(encoding="utf-8")
    assert secret not in saved and "abcdefghijklmnop" not in saved


def test_invalid_runtime_environment_cannot_be_saved_or_executed(isolated_env, tmp_path):
    from fastapi.testclient import TestClient
    from pydantic import ValidationError

    from backend.main import app
    from tests.support import ADMIN_HEADERS

    settings = isolated_env
    base = {"type": "command", "command": [sys.executable, "-c", "pass"], "append_task_file": False}
    bad_configs = [
        {**base, "env": {"BAD-NAME": "x"}},
        {**base, "env": {"TESTPILOT_AGENT_ROLE": "spoof"}},
        {**base, "env": {"LD_PRELOAD": "/tmp/evil.so"}},
        {**base, "env": {"PYTHONPATH": "ok\x00evil"}},
        {**base, "env": {"PYTHONPATH": "line1\nline2"}},
        {**base, "env_from": ["OPENAI_API_KEY"]},
        {**base, "env_from": ["TESTPILOT_AGENT_TASK_FILE"]},
        {**base, "env_from": ["LD_PRELOAD"]},
        {**base, "env_from": ["BAD-NAME"]},
    ]
    for cfg in bad_configs:
        with pytest.raises((RuntimeConfigurationError, ValidationError)):
            CommandRuntime(cfg)

    # Legitimate sensitive literal values stay allowed (encrypted at rest), custom vars and PYTHONPATH too.
    ok = CommandRuntime({**base, "env": {"API_TOKEN": "literal-secret", "PYTHONPATH": str(PROJECT_ROOT)}, "env_from": ["LLM_MODE"]})
    assert ok.describe()["env_from"] == ["LLM_MODE"]

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        for env, env_from in [
            ({"TESTPILOT_AGENT_ROLE": "spoof"}, []),
            ({"LD_PRELOAD": "/tmp/evil.so"}, []),
            ({}, ["OPENAI_API_KEY"]),
            ({}, ["LD_PRELOAD"]),
        ]:
            resp = client.post(
                "/api/system/runtimes/profiles",
                json={"name": "bad-env-runtime", "kind": "command", "command": [sys.executable, "-c", "pass"], "env": env, "env_from": env_from},
            )
            assert resp.status_code in {400, 422}, resp.text
        profiles = client.get("/api/system/runtimes").json()
        assert all(p.get("name") != "bad-env-runtime" for p in profiles.get("profiles") or [])