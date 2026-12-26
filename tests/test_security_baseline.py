from __future__ import annotations

import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

from tests.support import ADMIN_HEADERS, ADMIN_TOKEN


def _main_app():
    from backend.main import app

    return app


def test_health_is_public_but_control_plane_requires_admin(isolated_env):
    app = _main_app()
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        # Unauthenticated read/write requests are rejected.
        assert client.get("/api/tasks").status_code == 401
        assert client.get("/api/targets").status_code == 401
        assert client.post("/api/system/runtimes/profiles", json={"name": "x", "kind": "builtin"}).status_code == 401
        assert client.post("/api/system/runtimes/test", json={"kind": "command", "command": [sys.executable, "-c", "print(1)"]}).status_code == 401
        assert client.post("/api/system/models/profiles", json={"name": "p", "type": "openai"}).status_code == 401
        assert client.put("/api/system/settings", json={"allowed_hosts": ["localhost"], "note": "x"}).status_code == 401
        # Wrong token is still rejected.
        bad = {"Authorization": "Bearer wrong-token"}
        assert client.get("/api/tasks", headers=bad).status_code == 401
        assert client.get("/api/tasks", headers=ADMIN_HEADERS).status_code == 200
        # Session endpoint does not leak the explicit environment token.
        session = client.get("/api/auth/session").json()
        assert session["auth_required"] is True
        assert session["authenticated"] is False
        assert "token" not in session
        authed = client.get("/api/auth/session", headers=ADMIN_HEADERS).json()
        assert authed["authenticated"] is True
        assert "token" not in authed


def test_login_cookie_is_read_only_and_login_rate_limited(isolated_env, monkeypatch):
    from backend.security import admin_auth

    admin_auth._LOGIN_FAILURES.clear()
    app = _main_app()
    with TestClient(app) as client:
        wrong = client.post("/api/auth/login", json={"token": "nope"})
        assert wrong.status_code == 401
        ok = client.post("/api/auth/login", json={"token": ADMIN_TOKEN})
        assert ok.status_code == 200
        assert ok.cookies.get(admin_auth.COOKIE_NAME) == ADMIN_TOKEN
        # Cookie can read (iframe/download) but cannot mutate the control plane.
        assert client.get("/api/tasks").status_code == 200
        assert client.post("/api/tasks", json={"title": "x"}).status_code == 401
        # Too many failures lock the client briefly.
        for _ in range(5):
            client.post("/api/auth/login", json={"token": "bad"})
        locked = client.post("/api/auth/login", json={"token": "bad"})
        assert locked.status_code in {401, 429}


def test_inline_command_runtime_test_forbidden_even_authenticated(isolated_env):
    app = _main_app()
    with TestClient(app, headers=ADMIN_HEADERS) as client:
        inline = client.post(
            "/api/system/runtimes/test",
            json={
                "name": "draft",
                "kind": "command",
                "command": [sys.executable, "-c", "print('{}')"],
            },
        )
        assert inline.status_code == 403
        assert "保存" in inline.json()["detail"]

        # Policy check must win even when the draft command would fail allowlist validation.
        invalid_inline = client.post(
            "/api/system/runtimes/test",
            json={
                "name": "draft",
                "kind": "command",
                "command": ["python3.11", "-c", "print('{}')"],
            },
        )
        assert invalid_inline.status_code == 403, invalid_inline.text
        assert "保存" in invalid_inline.json()["detail"]

        # Unsaved builtin draft probing stays safe and allowed.
        builtin = client.post(
            "/api/system/runtimes/test",
            json={"name": "builtin", "kind": "builtin"},
        )
        assert builtin.status_code == 200
        assert builtin.json()["kind"] == "builtin"


def test_command_runtime_rejects_sensitive_env_inheritance(isolated_env):
    from backend.agent_runtime.command import CommandRuntimeConfig

    with pytest.raises(Exception):
        CommandRuntimeConfig(command=[sys.executable], env_from=["OPENAI_API_KEY"])
    with pytest.raises(Exception):
        CommandRuntimeConfig(command=[sys.executable], env_from=["TESTPILOT_AGENT_TASK_FILE"])
    cfg = CommandRuntimeConfig(command=[sys.executable], env_from=["SAFE_PASSTHROUGH"])
    assert cfg.env_from == ["SAFE_PASSTHROUGH"]


def test_command_runtime_isolates_environment(isolated_env, monkeypatch):
    from backend.agent_runtime.base import AgentContext, AgentTask
    from backend.agent_runtime.command import CommandRuntime

    monkeypatch.setenv("LLM_API_KEY", "sk-host-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-host-openai")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///host.db")
    monkeypatch.setenv("SAFE_PASSTHROUGH", "visible-value")
    script = (
        "import json, os\n"
        "print(json.dumps({'ok': True, "
        "'llm': 'LLM_API_KEY' in os.environ, "
        "'openai': 'OPENAI_API_KEY' in os.environ, "
        "'db': 'DATABASE_URL' in os.environ, "
        "'passed': os.environ.get('SAFE_PASSTHROUGH', '') == 'visible-value', "
        "'literal': os.environ.get('PROFILE_LITERAL') == 'from-profile', "
        "'task_meta': os.environ.get('TESTPILOT_AGENT_ROLE') == 'protocol_test'}))"
    )
    runtime = CommandRuntime(
        {
            "type": "command",
            "command": [sys.executable, "-c", script],
            "append_task_file": False,
            "env_from": ["SAFE_PASSTHROUGH"],
            "env": {"PROFILE_LITERAL": "from-profile"},
        }
    )
    task = AgentTask(
        role="protocol_test",
        node="protocol_test",
        system_prompt="env probe",
        context={},
        schema_name="Probe",
        json_schema={"type": "object"},
    )
    result = runtime.execute(task, AgentContext(task_id=None, role="protocol_test", node="protocol_test", attempt=1))
    assert result.data == {
        "ok": True,
        "llm": False,
        "openai": False,
        "db": False,
        "passed": True,
        "literal": True,
        "task_meta": True,
    }


def test_command_runtime_output_cap_and_timeout(isolated_env):
    from backend.agent_runtime.base import AgentContext, AgentRuntimeError, AgentTask
    from backend.agent_runtime.command import CommandRuntime

    task = AgentTask(
        role="protocol_test",
        node="protocol_test",
        system_prompt="probe",
        context={},
        schema_name="Probe",
        json_schema={"type": "object"},
    )
    ctx = AgentContext(task_id=None, role="protocol_test", node="protocol_test", attempt=1)

    noisy = CommandRuntime(
        {
            "type": "command",
            "command": [sys.executable, "-c", "print('x' * 100000, flush=True)"],
            "append_task_file": False,
            "max_output_bytes": 4096,
        }
    )
    started = time.perf_counter()
    with pytest.raises(AgentRuntimeError, match="exceeded limit"):
        noisy.execute(task, ctx)
    assert time.perf_counter() - started < 10

    slow = CommandRuntime(
        {
            "type": "command",
            "command": [
                sys.executable,
                "-c",
                "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)",
            ],
            "append_task_file": False,
            "timeout_s": 1.0,
        }
    )
    started = time.perf_counter()
    with pytest.raises(AgentRuntimeError, match="timed out"):
        slow.execute(task, ctx)
    elapsed = time.perf_counter() - started
    assert elapsed < 15


def test_target_defaults_unauthorized_and_redacts_headers_and_auth(isolated_env, mock_server):
    app = _main_app()
    payload = {
        "name": "secret-target",
        "adapter_type": "http",
        "base_url": mock_server,
        "auth_type": "bearer",
        "auth_config": {"token": "auth-secret-value", "username": "alice"},
        "headers": {"Authorization": "Bearer header-secret-value", "X-Api-Key": "header-key", "X-Trace-Id": "visible"},
        "endpoints": [{"method": "GET", "path": "/health"}],
    }
    with TestClient(app, headers=ADMIN_HEADERS) as client:
        created = client.post("/api/targets", json=payload)
        assert created.status_code == 201, created.text
        body = created.json()
        # Saving a target must not imply authorization.
        assert body["authorized"] is False
        text = json.dumps(body)
        for secret in ("auth-secret-value", "header-secret-value", "header-key"):
            assert secret not in text
        assert body["headers"]["Authorization"] == "***"
        assert body["headers"]["X-Api-Key"] == "***"
        assert body["headers"]["X-Trace-Id"] == "visible"
        assert body["auth_config"]["token"] == "***"
        assert body["has_credentials"] is True

        target_id = body["id"]
        fetched = client.get(f"/api/targets/{target_id}")
        assert fetched.status_code == 200
        assert "header-secret-value" not in fetched.text
        assert fetched.json()["authorized"] is False

        listing = client.get("/api/targets")
        assert "header-secret-value" not in listing.text
        assert "auth-secret-value" not in listing.text

        # Updating with masked headers preserves stored secrets.
        updated = client.put(f"/api/targets/{target_id}", json={"headers": {"Authorization": "***", "X-Trace-Id": "updated"}})
        assert updated.status_code == 200
        assert updated.json()["headers"]["Authorization"] == "***"
        assert updated.json()["headers"]["X-Trace-Id"] == "updated"

        inspector = client.post(f"/api/targets/{target_id}/check")
        assert inspector.status_code == 200
        assert inspector.json()["ready"] is False
        assert any(c["id"] == "authorization" and c["status"] == "fail" for c in inspector.json()["checks"])

    from backend.services.targets import get_target

    raw = get_target(target_id, isolated_env, raw=True)
    assert raw is not None
    assert raw["headers"]["Authorization"] == "Bearer header-secret-value"
    assert raw["auth_config"]["token"] == "auth-secret-value"
    assert raw["authorized"] is False


def test_cors_is_not_wildcard(isolated_env):
    app = _main_app()
    with TestClient(app) as client:
        preflight = client.options(
            "/api/tasks",
            headers={
                "Origin": "http://evil.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        assert preflight.headers.get("access-control-allow-origin") is None
        allowed = client.options(
            "/api/tasks",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        assert allowed.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
        unauthorized = client.get("/api/tasks", headers={"Origin": "http://evil.example"})
        assert unauthorized.status_code == 401
        assert unauthorized.headers.get("access-control-allow-origin") is None


def test_local_token_file_bootstrap_only_for_loopback(isolated_env, tmp_path, monkeypatch):
    from backend.config import reset_settings_cache
    from backend.security.admin_auth import resolve_admin_token

    token_file = tmp_path / "admin_token"
    monkeypatch.setenv("ADMIN_API_TOKEN", "")
    monkeypatch.setenv("ADMIN_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("ADMIN_ALLOW_LOCAL_BOOTSTRAP", "true")
    reset_settings_cache()
    try:
        from backend.config import get_settings

        settings = get_settings()
        first, source = resolve_admin_token(settings)
        assert source == "file" and len(first) >= 32
        second, _ = resolve_admin_token(settings)
        assert second == first
        assert token_file.exists()

        app = _main_app()
        # Default TestClient host is not loopback; token must not be handed out.
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            remote = client.get("/api/auth/session")
            assert "token" not in remote.json()
            assert remote.json()["bootstrap"] is False
            # Requests still require the generated token.
            assert client.get("/api/tasks").status_code == 401
            assert client.get("/api/tasks", headers={"Authorization": f"Bearer {first}"}).status_code == 200
        # A real loopback browser gets the local token and an HttpOnly read cookie.
        with TestClient(
            app,
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 54321),
        ) as browser:
            boot = browser.get("/api/auth/session")
            body = boot.json()
            assert body["bootstrap"] is True
            assert body["token"] == first
            assert "httponly" in boot.headers.get("set-cookie", "").lower()
            assert browser.get("/api/tasks").status_code == 200
    finally:
        monkeypatch.setenv("ADMIN_API_TOKEN", "test-admin-token")
        reset_settings_cache()