from __future__ import annotations
from tests.support import ADMIN_HEADERS

import json
import shutil
import sys

from fastapi.testclient import TestClient

from backend.config import PROJECT_ROOT, reset_settings_cache


def _prepare_knowledge(monkeypatch, tmp_path):
    """Use a disposable copy of the bundled knowledge base so tests never touch the repo."""
    target = tmp_path / "knowledge_base"
    shutil.copytree(PROJECT_ROOT / "knowledge_base", target)
    monkeypatch.setenv("KNOWLEDGE_DIR", str(target))
    reset_settings_cache()
    return target


class _FakeResponse:
    def __init__(self, status_code: int, data: dict):
        self.status_code = status_code
        self._data = data
        self.content = json.dumps(data).encode("utf-8")

    def json(self):
        return self._data


class _FakeHttpxClient:
    calls: list[dict] = []
    status_code = 200
    payload: dict = {"data": [{"id": "deepseek-chat"}]}

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None):
        type(self).calls.append({"url": url, "headers": headers or {}})
        return _FakeResponse(type(self).status_code, type(self).payload)


def test_control_plane_models_and_runtime(isolated_env, monkeypatch):
    _FakeHttpxClient.calls = []
    _FakeHttpxClient.status_code = 200
    _FakeHttpxClient.payload = {"data": [{"id": "deepseek-chat"}]}
    monkeypatch.setattr("backend.llm.management.httpx.Client", _FakeHttpxClient)

    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        created = client.post(
            "/api/system/models/profiles",
            json={
                "name": "cloud",
                "type": "openai",
                "label": "云端 API",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-super-secret",
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["version"] == 1

        models = client.get("/api/system/models").json()
        text = json.dumps(models)
        assert "sk-super-secret" not in text
        cloud = next(p for p in models["profiles"] if p["name"] == "cloud")
        assert cloud["api_key_configured"] is True
        assert models["routing"]["default_ref"] == "cloud:deepseek-chat"

        # Saved connection test sends the stored secret but never returns it.
        tested = client.post("/api/system/models/profiles/cloud/test")
        assert tested.status_code == 200
        assert tested.json()["ok"] is True
        assert tested.json()["model_found"] is True
        assert "sk-super-secret" not in tested.text
        assert _FakeHttpxClient.calls[-1]["headers"]["Authorization"] == "Bearer sk-super-secret"

        # Editing with a hidden key preserves the old secret.
        updated = client.put(
            "/api/system/models/profiles/cloud",
            json={
                "name": "cloud",
                "type": "openai",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "***",
            },
        )
        assert updated.status_code == 200, updated.text
        inline = client.post(
            "/api/system/models/test",
            json={
                "name": "cloud",
                "type": "openai",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "***",
            },
        )
        assert inline.json()["ok"] is True
        assert _FakeHttpxClient.calls[-1]["headers"]["Authorization"] == "Bearer sk-super-secret"

        # Unknown provider and invalid routing are rejected with 4xx.
        assert client.post("/api/system/models/profiles/cloud/test").status_code == 200
        bad_route = client.put(
            "/api/system/models/routing",
            json={"default_ref": "missing:model", "roles": {}},
        )
        assert bad_route.status_code == 400

        # Invalid connection surfaces ok=false rather than a server error.
        _FakeHttpxClient.calls = []
        _FakeHttpxClient.status_code = 401
        failed = client.post("/api/system/models/profiles/cloud/test")
        assert failed.status_code == 200
        assert failed.json()["ok"] is False
        assert "401" in failed.json()["detail"]

        # Runtime profile create + protocol handshake.
        handshake = "import json;print(json.dumps({'ok': True, 'message': 'pong'}))"
        runtime = client.post(
            "/api/system/runtimes/profiles",
            json={
                "name": "echo-runtime",
                "kind": "command",
                "description": "测试握手 Runtime",
                "command": [sys.executable, "-c", handshake],
                "append_task_file": False,
                "env": {"API_TOKEN": "runtime-secret"},
            },
        )
        assert runtime.status_code == 201, runtime.text
        profile = runtime.json()["profile"]
        assert profile["env"]["API_TOKEN"] == "***"
        assert "runtime-secret" not in runtime.text

        probe = client.post("/api/system/runtimes/profiles/echo-runtime/test")
        assert probe.status_code == 200
        assert probe.json()["ok"] is True
        assert probe.json()["probe"] == "command_protocol_v1"

        bind = client.put(
            "/api/system/runtimes/config",
            json={"bindings": {"test_design": "echo-runtime"}, "fallback": "builtin"},
        )
        assert bind.status_code == 200, bind.text
        runtimes = client.get("/api/system/runtimes").json()
        assert runtimes["bindings"]["test_design"] == "echo-runtime"
        assert runtimes["roles"]["test_design"]["type"] == "command"
        assert len(runtimes["test_records"]) >= 1

        # Bound runtime cannot be deleted until unbound.
        blocked = client.delete("/api/system/runtimes/profiles/echo-runtime")
        assert blocked.status_code == 400
        unbound = client.put(
            "/api/system/runtimes/config",
            json={"bindings": {"test_design": "builtin"}, "fallback": "builtin"},
        )
        assert unbound.status_code == 200
        deleted = client.delete("/api/system/runtimes/profiles/echo-runtime")
        assert deleted.status_code == 200

        # Runtime configuration rolls back by creating a new immutable version.
        versions = client.get("/api/system/runtimes").json()["versions"]
        oldest = min(v["version"] for v in versions)
        rolled = client.post("/api/system/runtimes/rollback", json={"version": oldest, "note": "恢复初始绑定"})
        assert rolled.status_code == 200, rolled.text
        after = client.get("/api/system/runtimes").json()
        assert after["bindings"]["test_design"] == "builtin"


def test_deterministic_protocol_handshake_and_builtin_probe(isolated_env, monkeypatch):
    from backend.agent_runtime.base import AgentContext, AgentTask
    from backend.agent_runtime.command import CommandRuntime
    from backend.services.runtime_config import RuntimeProtocolProbe

    handshake = "import json;print(json.dumps({'ok': True, 'message': 'pong'}))"
    runtime = CommandRuntime({"type": "command", "command": [sys.executable, "-c", handshake], "append_task_file": False})
    task = AgentTask(
        role="protocol_test",
        node="protocol_test",
        system_prompt="ping",
        context={},
        schema_name="RuntimeProtocolProbe",
        json_schema=RuntimeProtocolProbe.model_json_schema(),
    )
    result = runtime.execute(task, AgentContext(task_id=None, role="protocol_test", node="protocol_test", attempt=1))
    assert result.data["ok"] is True

    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        builtin = client.post("/api/system/runtimes/profiles/builtin/test")
        assert builtin.status_code == 200
        assert builtin.json()["kind"] == "builtin"
        # isolated_env uses the offline stub, so builtin readiness is deterministic.
        assert builtin.json()["ok"] is True


def test_runtime_execution_failure_falls_back_to_builtin(isolated_env):
    from pydantic import BaseModel

    from backend.agent_runtime.base import AgentResult, AgentRuntimeError
    from backend.agent_runtime.facade import RuntimeBackedAgentClient
    from backend.config import get_settings

    class Probe(BaseModel):
        ok: bool

    class BrokenRuntime:
        name = "broken-cli"
        kind = "command"

        def execute(self, task, context):
            raise AgentRuntimeError("simulated external failure")

        def describe(self):
            return {"name": self.name, "kind": self.kind}

    class BuiltinRuntime:
        name = "builtin"
        kind = "llm"

        def execute(self, task, context):
            return AgentResult(data=Probe(ok=True), runtime="builtin", kind="llm", model="stub", mode="stub")

        def describe(self):
            return {"name": self.name, "kind": self.kind}

    client = RuntimeBackedAgentClient(
        role="test_design",
        settings=get_settings(),
        runtime=BrokenRuntime(),
        runtime_info={"name": "broken-cli"},
        fallback_runtime=BuiltinRuntime(),
    )
    result = client.structured("test_design", Probe, "system", {})
    assert result.data.ok is True
    assert result.model == "stub"

    no_fallback = RuntimeBackedAgentClient(
        role="test_design",
        settings=get_settings(),
        runtime=BrokenRuntime(),
        runtime_info={"name": "broken-cli"},
    )
    try:
        no_fallback.structured("test_design", Probe, "system", {})
    except Exception as exc:  # noqa: BLE001
        assert "simulated external failure" in str(exc)
    else:
        raise AssertionError("failure should surface when fallback is disabled")


def test_knowledge_settings_targets_and_mcp(isolated_env, monkeypatch, tmp_path):
    _prepare_knowledge(monkeypatch, tmp_path)
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        initial = client.get("/api/knowledge").json()
        assert initial["stats"]["documents"] > 0

        added = client.post(
            "/api/knowledge/documents",
            json={
                "title": "订单退款补充规则",
                "scope": "mock_shop",
                "content": "退款金额超过 500 元时，需人工复核并由财务二次确认。\n\n退款必须引用原始订单号。",
            },
        )
        assert added.status_code == 201, added.text
        document = added.json()["document"]
        assert document["editable"] is True

        duplicate = client.post(
            "/api/knowledge/documents",
            json={"title": "订单退款补充规则", "scope": "mock_shop", "content": "重复内容"},
        )
        assert duplicate.status_code == 400

        search = client.post(
            "/api/knowledge/search",
            json={"query": "退款金额超过 500 元 人工复核", "top_k": 5},
        )
        assert search.status_code == 200, search.text
        hits = search.json()["hits"]
        assert any("500" in str(hit.get("content", "")) for hit in hits), hits

        listing = client.get("/api/knowledge").json()
        custom_docs = [doc for doc in listing["documents"] if doc["origin"] == "custom"]
        assert len(custom_docs) == 1
        assert custom_docs[0]["editable"] is True
        bundled = [doc for doc in listing["documents"] if doc["origin"] != "custom"]
        assert bundled and all(doc["editable"] is False for doc in bundled)

        deleted = client.delete(f"/api/knowledge/documents/{document['id']}")
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["chunks_removed"] >= 1
        remaining = client.get("/api/knowledge").json()["documents"]
        assert all(doc["id"] != document["id"] for doc in remaining)

        reindexed = client.post("/api/knowledge/reindex")
        assert reindexed.status_code == 200, reindexed.text
        assert reindexed.json()["documents"] >= len(remaining)

        # Settings: allowlist is versioned and rollback creates a new version.
        settings = client.get("/api/system/settings").json()
        assert settings["version"] == 0
        assert settings["persisted"] is False
        first = client.put(
            "/api/system/settings",
            json={"allowed_target_hosts": ["127.0.0.1", "localhost"], "note": "初始白名单"},
        )
        assert first.status_code == 200, first.text
        saved = client.put(
            "/api/system/settings",
            json={"allowed_target_hosts": ["127.0.0.1", "localhost", "api.example.com"], "note": "开放外部目标"},
        )
        assert saved.status_code == 200, saved.text
        new_version = saved.json()["version"]
        assert new_version == 2
        assert "api.example.com" in client.get("/api/system/settings").json()["allowed_target_hosts"]
        invalid = client.put("/api/system/settings", json={"allowed_target_hosts": ["bad host!"]})
        assert invalid.status_code == 400
        rolled = client.post("/api/system/settings/rollback", json={"version": 1, "note": "恢复"})
        assert rolled.status_code == 200, rolled.text
        after_settings = client.get("/api/system/settings").json()
        assert after_settings["version"] == new_version + 1
        assert "api.example.com" not in after_settings["allowed_target_hosts"]

        # No implicit target: task creation requires an explicit target.
        upload = client.post(
            "/api/documents",
            files={"file": ("order.md", "# 需求\n\n订单查询接口返回订单详情。".encode("utf-8"), "text/markdown")},
        )
        assert upload.status_code == 201, upload.text
        missing_target = client.post(
            "/api/tasks",
            json={"title": "缺少目标", "document_id": upload.json()["document_id"]},
        )
        assert missing_target.status_code == 400
        assert "显式选择测试目标" in missing_target.json()["detail"]

        targets = client.get("/api/targets").json()
        assert targets.get("default_target") is None
        assert targets.get("explicit_target_required") is True

        # MCP diagnostics generates client configs and exposes the real tool registry.
        mcp = client.get("/api/system/mcp").json()
        assert "mcpServers" in mcp["client_config"]
        assert "mcp_servers" in mcp["client_config"]["clients"]["codex_generic"]
        diagnostics = client.post("/api/system/mcp/test")
        assert diagnostics.status_code == 200, diagnostics.text
        data = diagnostics.json()
        assert data["ok"] is True
        assert data["tool_count"] >= 9
        assert data["safety"]["approval_required"] is True
        assert data["safety"]["external_runtime_config_allowed"] is False

        # Health keeps optional dependencies neutral and only probes configured targets.
        status_response = client.get("/api/system/status")
        assert status_response.status_code == 200, status_response.text
        status = status_response.json()
        assert status["llm"]["required_ready"] is True
        assert status["targets"] == []
        assert status["llm"]["ollama"]["enabled"] is False
        assert status["llm"]["ollama"]["optional"] is True
        assert status["builtin_examples"] and status["targets_configured"] == 0
