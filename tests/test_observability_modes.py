"""Stage 2.5 observability tests: normalized modes, local JSONL backend and graceful degradation."""
from __future__ import annotations
from tests.support import ADMIN_HEADERS

import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from backend.config import Settings, normalize_observability_mode
from backend.observability import tracing
from backend.observability.tracing import (
    LangfuseTracer,
    LocalTraceStore,
    ObservabilityTracer,
    trace_id_for_task,
)


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        runs_dir=tmp_path / "runs",
        observability_mode="auto",
        langfuse_enabled=True,
        langfuse_public_key="",
        langfuse_secret_key="",
    )
    base.update(overrides)
    return Settings(**base)


def test_observability_mode_aliases_are_normalized():
    assert normalize_observability_mode(None) == "auto"
    assert normalize_observability_mode("AUTO") == "auto"
    assert normalize_observability_mode("langfuse") == "langfuse"
    assert normalize_observability_mode("cloud") == "langfuse"
    assert normalize_observability_mode("local") == "local"
    assert normalize_observability_mode("file") == "local"
    assert normalize_observability_mode("jsonl") == "local"
    assert normalize_observability_mode("off") == "off"
    assert normalize_observability_mode("none") == "off"
    assert normalize_observability_mode("disabled") == "off"
    assert normalize_observability_mode("noop") == "off"
    assert normalize_observability_mode("unknown-value") == "auto"


def test_auto_mode_without_keys_gracefully_degrades_to_local_and_builds_span_tree(tmp_path):
    settings = _settings(tmp_path, observability_mode="auto")
    tracer = ObservabilityTracer(settings)
    info = tracer.describe()
    assert info["mode"] == "auto"
    assert info["effective_mode"] == "local"
    assert info["provider"] == "local"
    assert info["degraded"] is True
    assert info["degraded_reason"] == "langfuse_not_configured"
    assert info["local_trace_enabled"] is True
    assert info["local_fallback"] is True
    assert tracer.enabled is True
    assert tracer.provider == "local"

    task_id = "task-local-001"
    expected_trace_id = trace_id_for_task(task_id)
    with tracer.task_context(task_id, input={"requirement_chars": 10}, metadata={"title": "本地轨迹"}) as handle:
        assert handle.enabled is True
        assert handle.provider == "local"
        assert handle.trace_id == expected_trace_id
        with tracer.node_context("requirement_agent", input={"text": "req"}) as node:
            with tracer.generation_context(
                "llm.test_design_agent",
                model="codellama-test:latest",
                input={"messages": [{"role": "user", "content": "hi"}]},
                model_parameters={"temperature": 0.1},
                metadata={"prompt_name": "test_design", "prompt_version": "v1"},
                version="v1",
            ) as gen:
                gen.update(
                    output='{"ok": true}',
                    usage_details={"prompt_tokens": 12, "completion_tokens": 4},
                    level="DEFAULT",
                )
            node.update(output={"summary": "ok"})
        handle.update(output={"status": "completed"})

    events = tracer.local_trace_events(task_id)
    assert len(events) == 3
    by_name = {event["name"]: event for event in events}
    task_ev = by_name["task.run"]
    node_ev = by_name["node.requirement_agent"]
    gen_ev = by_name["llm.test_design_agent"]
    assert task_ev["type"] == "task" and task_ev["parent_span_id"] is None
    assert node_ev["type"] == "agent"
    assert gen_ev["type"] == "generation"
    assert task_ev["trace_id"] == expected_trace_id
    assert node_ev["trace_id"] == expected_trace_id and gen_ev["trace_id"] == expected_trace_id
    assert task_ev["task_id"] == task_id
    assert node_ev["parent_span_id"] == task_ev["span_id"]
    assert gen_ev["parent_span_id"] == node_ev["span_id"]
    assert gen_ev["model"] == "codellama-test:latest"
    assert gen_ev["usage"] == {"prompt_tokens": 12, "completion_tokens": 4}
    assert gen_ev["metadata"]["prompt_name"] == "test_design"
    assert gen_ev["version"] == "v1"
    assert gen_ev["input"] == {"messages": [{"role": "user", "content": "hi"}]}
    assert gen_ev["output"] == '{"ok": true}'
    assert gen_ev["status"] == "ok"
    assert gen_ev["duration_ms"] >= 0
    assert task_ev["output"] == {"status": "completed"}

    path = Path(settings.runs_dir) / task_id / "trace.jsonl"
    assert path.exists()
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 3
    assert LocalTraceStore(settings.runs_dir).read(task_id) == events


def test_off_mode_is_noop_and_writes_no_files(tmp_path):
    settings = _settings(tmp_path, observability_mode="off")
    tracer = ObservabilityTracer(settings)
    info = tracer.describe()
    assert info["mode"] == "off" and info["effective_mode"] == "off"
    assert info["provider"] == "none" and info["local_trace_enabled"] is False
    assert tracer.enabled is False
    with tracer.task_context("task-off-1", input={"x": 1}) as handle:
        assert handle.enabled is False
        handle.update(output={"ignored": True})
        with tracer.node_context("test_design_agent") as node:
            node.update(output={"ignored": True})
        with tracer.generation_context("llm.x", model="m") as gen:
            gen.update(output="ignored")
    assert tracer.local_trace_events("task-off-1") == []
    assert not (Path(settings.runs_dir) / "task-off-1").exists()


def test_langfuse_mode_without_keys_degrades_to_local(tmp_path):
    settings = _settings(tmp_path, observability_mode="langfuse")
    tracer = ObservabilityTracer(settings)
    info = tracer.describe()
    assert info["mode"] == "langfuse"
    assert info["effective_mode"] == "local"
    assert info["provider"] == "local"
    assert info["degraded"] is True
    assert info["degraded_reason"] == "langfuse_not_configured"
    assert info["local_fallback"] is True
    with tracer.task_context("task-degraded-1") as handle:
        assert handle.provider == "local"
    assert len(tracer.local_trace_events("task-degraded-1")) == 1


def test_local_mode_ignores_langfuse_configuration(tmp_path):
    settings = _settings(
        tmp_path,
        observability_mode="local",
        langfuse_public_key="pk-lf-mode-test-public",
        langfuse_secret_key="sk-lf-mode-test-secret",
        langfuse_host="http://127.0.0.1:9",
    )
    tracer = ObservabilityTracer(settings)
    info = tracer.describe()
    assert info["mode"] == "local" and info["effective_mode"] == "local"
    assert info["provider"] == "local" and info["degraded"] is False
    assert info["local_fallback"] is False
    assert tracer._langfuse is None
    with tracer.task_context("task-local-2") as handle:
        assert handle.provider == "local"
        assert handle.url is None
    assert len(tracer.local_trace_events("task-local-2")) == 1
    dumped = json.dumps(info, ensure_ascii=False)
    assert "pk-lf-mode-test-public" not in dumped
    assert "sk-lf-mode-test-secret" not in dumped


def test_auto_with_keys_uses_langfuse_and_keeps_local_mirror(tmp_path):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    from langfuse import Langfuse

    sdk_client = Langfuse(
        public_key="pk-lf-mode-mirror-test",
        secret_key="sk-lf-mode-mirror-test",
        host="http://127.0.0.1:9",
        timeout=1,
        tracer_provider=provider,
        tracing_enabled=True,
    )
    settings = _settings(
        tmp_path,
        observability_mode="auto",
        langfuse_public_key="pk-lf-mode-mirror-test",
        langfuse_secret_key="sk-lf-mode-mirror-test",
        langfuse_host="http://127.0.0.1:9",
    )
    tracer = ObservabilityTracer(settings, langfuse_client=sdk_client)
    info = tracer.describe()
    assert info["mode"] == "auto"
    assert info["effective_mode"] == "langfuse"
    assert info["provider"] == "langfuse"
    assert info["degraded"] is False
    assert info["local_mirror_enabled"] is True
    assert info["local_trace_enabled"] is True
    assert isinstance(tracer._langfuse, LangfuseTracer)

    task_id = "task-mirror-1"
    with tracer.task_context(task_id, input={"x": 1}) as handle:
        assert handle.provider == "langfuse"
        with tracer.node_context("test_design_agent"):
            pass

    spans = exporter.get_finished_spans()
    names = {span.name for span in spans}
    assert {"task.run", "node.test_design_agent"} <= names
    expected_trace_int = int(trace_id_for_task(task_id), 16)
    assert all(span.context.trace_id == expected_trace_int for span in spans)
    local_events = tracer.local_trace_events(task_id)
    assert {event["name"] for event in local_events} == {"task.run", "node.test_design_agent"}


def test_langfuse_auth_probe_failure_degrades_to_local_without_leaking_keys(tmp_path, monkeypatch):
    secret = "sk-lf-super-secret-value"
    public = "pk-lf-public-value"

    class _RejectingClient:
        def auth_check(self):
            return False

    class _UnreachableClient:
        def auth_check(self):
            raise ConnectionError(f"cannot reach host with key {secret} / {public}")

    settings = _settings(
        tmp_path,
        observability_mode="langfuse",
        langfuse_public_key=public,
        langfuse_secret_key=secret,
        langfuse_host="https://langfuse.invalid",
    )

    rejected = LangfuseTracer(settings, client=_RejectingClient())
    assert rejected.verify_connection() is False
    assert rejected.enabled is False
    assert rejected.degraded_reason == "langfuse_auth_failed"
    assert rejected.auth_checked is False

    unreachable = LangfuseTracer(settings, client=_UnreachableClient())
    assert unreachable.verify_connection() is False
    assert unreachable.enabled is False
    assert unreachable.degraded_reason == "langfuse_unreachable"
    assert secret not in unreachable.auth_error and public not in unreachable.auth_error
    assert "***" in unreachable.auth_error

    # The facade must select the local fallback and surface the precise degradation reason.
    monkeypatch.setattr(LangfuseTracer, "client", property(lambda self: _RejectingClient()))
    tracer = ObservabilityTracer(settings)
    info = tracer.describe()
    assert info["mode"] == "langfuse"
    assert info["effective_mode"] == "local"
    assert info["provider"] == "local"
    assert info["degraded"] is True
    assert info["degraded_reason"] == "langfuse_auth_failed"
    assert info["auth_checked"] is False
    assert info["local_fallback"] is True
    with tracer.task_context("task-auth-degraded") as handle:
        assert handle.provider == "local"
    assert len(tracer.local_trace_events("task-auth-degraded")) == 1


def test_langfuse_task_handle_exposes_trace_url_when_client_provides_it(tmp_path, monkeypatch):
    class _ObsCM:
        def __enter__(self):
            return SimpleNamespace(update=lambda **kwargs: None)

        def __exit__(self, *exc):
            return False

    class _UrlClient:
        def get_trace_url(self, trace_id=None):
            return f"https://langfuse.example/project/p1/traces/{trace_id}"

        def start_as_current_observation(self, **kwargs):
            return _ObsCM()

    monkeypatch.setattr("langfuse.propagate_attributes", lambda **kwargs: nullcontext())
    settings = _settings(tmp_path, observability_mode="langfuse")
    tracer = LangfuseTracer(settings, client=_UrlClient())
    task_id = "task-url-001"
    expected = f"https://langfuse.example/project/p1/traces/{trace_id_for_task(task_id)}"
    with tracer.task_context(task_id) as handle:
        assert handle.provider == "langfuse"
        assert handle.url == expected


def test_auto_with_langfuse_disabled_is_off_legacy_compatible(tmp_path):
    settings = _settings(tmp_path, observability_mode="auto", langfuse_enabled=False)
    tracer = ObservabilityTracer(settings)
    info = tracer.describe()
    assert info["mode"] == "off"
    assert info["effective_mode"] == "off"
    assert info["provider"] == "none"
    assert tracer.enabled is False


def test_trace_endpoint_does_not_overwrite_recorded_langfuse_backend(isolated_env, monkeypatch):
    from backend.api import tasks as tasks_api
    from backend.schemas.task import TaskCreate
    from backend.services.events import update_task
    from backend.services.tasks import create_task

    settings = isolated_env
    task = create_task(
        TaskCreate(
            title="Langfuse backend regression",
            requirement_text="用户只能查询自己的订单，已发货订单不能取消。",
            target_base_url=settings.mock_api_base_url,
        ),
        settings=settings,
    )
    trace_dir = Path(settings.runs_dir) / task["id"]
    trace_dir.mkdir(parents=True, exist_ok=True)
    (trace_dir / "trace.jsonl").write_text(json.dumps({"name": "task.run"}) + "\n", encoding="utf-8")
    trace_id = trace_id_for_task(task["id"])
    update_task(task["id"], trace_id=trace_id, trace_backend="langfuse", trace_url="https://langfuse.example/trace/x")

    class _FakeLangfuseTracer:
        enabled = True

        def describe(self):
            return {
                "provider": "langfuse",
                "mode": "langfuse",
                "effective_mode": "langfuse",
                "degraded": False,
                "degraded_reason": None,
                "auth_checked": True,
            }

        def trace_id_for(self, value):
            return trace_id_for_task(value)

        def trace_url(self, value):
            return f"https://langfuse.example/trace/{value}"

    monkeypatch.setattr(tasks_api, "get_tracer", lambda _settings: _FakeLangfuseTracer())
    payload = tasks_api.task_trace_endpoint(task["id"])
    assert payload["provider"] == "langfuse"
    assert payload["trace_url"] == "https://langfuse.example/trace/x"
    assert payload["local_trace_available"] is True

    from backend.services.tasks import get_task

    assert get_task(task["id"])["trace_provider"] == "langfuse"


def test_workflow_api_exposes_local_trace_and_health_when_degraded(isolated_env, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.config import get_settings, reset_settings_cache
    from backend.schemas.task import TaskCreate
    from backend.services.tasks import create_task
    from backend.graph.runner import run_task

    monkeypatch.setenv("OBSERVABILITY_MODE", "auto")
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    reset_settings_cache()
    tracing.reset_tracers()
    settings = get_settings()

    requirement = (Path(__file__).resolve().parents[1] / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")
    task = create_task(
        TaskCreate(
            title="本地可观测性任务",
            requirement_text=requirement,
            target_base_url=settings.mock_api_base_url,
            auto_approve=True,
        ),
        settings=settings,
    )
    result = run_task(task["id"], settings=settings)
    assert result["status"] == "completed", result
    tracer = tracing.get_tracer(settings)
    events = tracer.local_trace_events(task["id"]) if hasattr(tracer, "local_trace_events") else []
    if not events:
        path = Path(settings.runs_dir) / task["id"] / "trace.jsonl"
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []
    names = {e.get("name") for e in events}
    assert {"task.run", "node.requirement_agent", "node.test_design_agent", "node.execute_tests"} <= names
    # The deterministic offline LLM test double intentionally emits no Generation spans;
    # generation capture is covered by the direct LocalTracer test above.

    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        health = client.get("/health").json()
        assert health["observability_mode"] == "auto"
        assert health["observability_effective_mode"] == "local"
        assert health["observability_provider"] == "local"
        assert health["observability_degraded"] is True
        assert health["local_trace_enabled"] is True
        assert health["langfuse_enabled"] is False

        trace = client.get(f"/api/tasks/{task['id']}/trace").json()
        assert trace["provider"] == "local"
        assert trace["trace_id"] == trace_id_for_task(task["id"])
        assert trace["trace_url"] is None
        assert trace["local_trace_available"] is True
        assert trace["local_trace_url"] == f"/api/tasks/{task['id']}/trace/local"
        assert trace["degraded"] is True

        local = client.get(f"/api/tasks/{task['id']}/trace/local")
        assert local.status_code == 200, local.text
        payload = local.json()
        assert payload["provider"] == "local"
        assert len(payload["events"]) == len(events)
        assert {e["name"] for e in payload["events"]} == names

        detail = client.get(f"/api/tasks/{task['id']}").json()
        assert detail["trace_provider"] == "local"
        assert detail["trace_id"] == trace_id_for_task(task["id"])

        system = client.get("/api/system/observability").json()
        assert system["mode"] == "auto" and system["effective_mode"] == "local"
        assert system["local_trace_enabled"] is True

    tracing.reset_tracers()

    # Keep pyflakes-friendly imports used conditionally above.
    assert tracing.trace_id_for_task(task["id"]) == trace_id_for_task(task["id"])
