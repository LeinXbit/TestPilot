"""Stage 2 observability tests: Langfuse Trace / Span / Generation mapping."""
from __future__ import annotations
from tests.support import ADMIN_HEADERS

import json
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from backend.agents.llm import LLMClient
from backend.config import PROJECT_ROOT, Settings
from backend.observability import tracing
from backend.observability.tracing import LangfuseTracer, trace_id_for_task
from backend.schemas.task import TaskCreate
from backend.services.tasks import create_task, get_task


# --------------------------------------------------------------------------- fakes
class _FakeGeneration:
    def __init__(self, kwargs: dict):
        self.kwargs = kwargs
        self.updates: list[dict] = []

    def update(self, **kwargs):
        self.updates.append(kwargs)


class _FakeLLMTracer:
    def __init__(self):
        self.generations: list[_FakeGeneration] = []

    @contextmanager
    def generation_context(self, name: str, **kwargs):
        gen = _FakeGeneration({"name": name, **kwargs})
        self.generations.append(gen)
        yield gen


# --------------------------------------------------------------------------- tests
def test_usage_details_are_normalized_for_langfuse_standard_keys():
    assert tracing.normalize_langfuse_usage({"prompt_tokens": 12, "completion_tokens": 4}) == {
        "input": 12,
        "output": 4,
        "total": 16,
    }
    assert tracing.normalize_langfuse_usage({"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}) == {
        "input": 7,
        "output": 3,
        "total": 10,
    }
    assert tracing.normalize_langfuse_usage({"input": 2, "output": 1, "custom": 5}) == {
        "input": 2,
        "output": 1,
        "total": 3,
        "custom": 5,
    }


def test_trace_id_is_deterministic_and_matches_langfuse_seed():
    from langfuse import Langfuse

    tid = trace_id_for_task("task-abc-123")
    assert len(tid) == 32 and all(ch in "0123456789abcdef" for ch in tid)
    assert tid == trace_id_for_task("task-abc-123")
    assert tid == Langfuse.create_trace_id(seed="task-abc-123")
    assert tid != trace_id_for_task("task-abc-124")


def test_tracing_disabled_without_keys_is_noop_and_describe_hides_secrets():
    settings = Settings(langfuse_enabled=True, langfuse_public_key="", langfuse_secret_key="")
    tracer = LangfuseTracer(settings)
    assert tracer.enabled is False
    assert tracer.describe()["configured"] is False
    with tracer.task_context("task-noop", input={"x": 1}) as handle:
        assert handle.enabled is False
        handle.update(output={"ok": True})
        with tracer.node_context("requirement_agent") as span:
            span.update(output={"summary": "noop"})
        with tracer.generation_context("llm.test", model="m") as gen:
            gen.update(output="{}")

    secured = Settings(
        langfuse_public_key="pk-lf-test-public",
        langfuse_secret_key="sk-lf-super-secret",
        langfuse_host="http://127.0.0.1:3000",
    )
    info = LangfuseTracer(secured).describe()
    dumped = json.dumps(info, ensure_ascii=False)
    assert info["configured"] is True
    assert "pk-lf-test-public" not in dumped
    assert "sk-lf-super-secret" not in dumped
    assert info["mapping"]["task"].startswith("trace")


def test_langfuse_sdk_exports_task_node_generation_spans_with_task_correlation():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    from langfuse import Langfuse

    sdk_client = Langfuse(
        public_key="pk-lf-test",
        secret_key="sk-lf-test",
        host="http://127.0.0.1:9",
        timeout=1,
        tracer_provider=provider,
        tracing_enabled=True,
    )
    settings = Settings(
        langfuse_public_key="pk-lf-test",
        langfuse_secret_key="sk-lf-test",
        langfuse_host="http://127.0.0.1:9",
        langfuse_environment="test",
        langfuse_release="testpilot@test",
        app_version="0.5.0",
    )
    tracer = LangfuseTracer(settings, client=sdk_client)
    task_id = "task-obs-001"
    expected_trace_id = trace_id_for_task(task_id)

    with tracer.task_context(
        task_id,
        name="task.run",
        input={"task_id": task_id},
        metadata={"task_id": task_id, "title": "中文任务标题"},
    ) as task_handle:
        with tracer.node_context("requirement_agent", input={"x": 1}, metadata={"task_id": task_id}) as node:
            with tracer.generation_context(
                "llm.requirement_agent",
                model="test-model",
                input={"messages": [{"role": "system", "content": "hi"}]},
                model_parameters={"temperature": 0.1},
                metadata={"task_id": task_id, "prompt_name": "requirement", "prompt_version": "v1"},
                version="v1",
            ) as gen:
                gen.update(
                    output='{"ok": true}',
                    usage_details={"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
                )
            node.update(output={"summary": "ok"})
        task_handle.update(output={"status": "completed", "trace_id": expected_trace_id})

    spans = exporter.get_finished_spans()
    by_name = {span.name: span for span in spans}
    assert {"task.run", "node.requirement_agent", "llm.requirement_agent"} <= set(by_name)
    assert len(spans) == 3
    expected_trace_int = int(expected_trace_id, 16)
    assert all(span.context.trace_id == expected_trace_int for span in spans)

    task_span = by_name["task.run"]
    node_span = by_name["node.requirement_agent"]
    gen_span = by_name["llm.requirement_agent"]
    assert node_span.parent is not None and node_span.parent.span_id == task_span.context.span_id
    assert gen_span.parent is not None and gen_span.parent.span_id == node_span.context.span_id

    task_attrs = dict(task_span.attributes)
    assert task_attrs.get("langfuse.trace.name") == "task.run"
    assert json.loads(task_attrs.get("langfuse.trace.metadata.task_id")) == task_id
    assert json.loads(task_attrs.get("langfuse.observation.metadata.task_id")) == task_id

    gen_attrs = dict(gen_span.attributes)
    assert gen_attrs.get("langfuse.observation.model.name") == "test-model"
    assert gen_attrs.get("langfuse.version") == "v1"
    assert json.loads(gen_attrs.get("langfuse.observation.metadata.prompt_name")) == "requirement"
    assert json.loads(gen_attrs.get("langfuse.observation.metadata.prompt_version")) == "v1"
    usage = gen_attrs.get("langfuse.observation.usage_details")
    assert usage is not None and "12" in str(usage) and "4" in str(usage)


def test_llm_client_records_generation_attempts_prompt_version_and_tokens(monkeypatch):
    class _FakeCompletions:
        def __init__(self, contents):
            self.contents = list(contents)
            self.calls = 0

        def create(self, **kwargs):
            content = self.contents.pop(0)
            self.calls += 1
            usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
            choice = SimpleNamespace(message=SimpleNamespace(content=content))
            return SimpleNamespace(choices=[choice], usage=usage)

    class _FakeClient:
        def __init__(self, contents):
            self.chat = SimpleNamespace(completions=_FakeCompletions(contents))

    fake_tracer = _FakeLLMTracer()
    monkeypatch.setattr("backend.agents.llm.tracing.get_tracer", lambda settings: fake_tracer)
    settings = Settings(llm_mode="api", llm_api_key="sk-test", max_repair=2, llm_temperature=0.1)
    client = LLMClient(settings, task_id="task-llm-1")
    client._client = _FakeClient(['{"value": "bad"}', '{"value": 42}'])

    from pydantic import BaseModel

    class Answer(BaseModel):
        value: int

    result = client.structured(
        node="review_agent",
        schema_cls=Answer,
        system_prompt="return json",
        context={"x": 1},
        prompt_name="review_v1.md",
    )
    assert result.data.value == 42 and result.attempts == 2
    assert len(fake_tracer.generations) == 2
    first, second = fake_tracer.generations
    assert first.kwargs["name"] == "llm.review_agent"
    assert first.kwargs["model"] == "deepseek-chat"
    assert first.kwargs["version"] == "v1"
    assert first.kwargs["metadata"]["prompt_name"] == "review"
    assert first.kwargs["metadata"]["prompt_version"] == "v1"
    assert first.kwargs["metadata"]["attempt"] == 1
    assert any(u.get("level") == "WARNING" for u in first.updates)
    assert any(u.get("output") == '{"value": "bad"}' for u in first.updates)
    assert second.kwargs["metadata"]["attempt"] == 2
    assert any(u.get("usage_details") == {"prompt_tokens": 10, "completion_tokens": 5} for u in second.updates)
    assert any(u.get("level") == "DEFAULT" for u in second.updates)


def test_workflow_records_trace_id_and_node_spans(isolated_env, monkeypatch):
    from backend.graph.runner import run_task
    from langfuse import Langfuse

    settings = isolated_env
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    # Use a unique public key so the SDK resource manager does not reuse an
    # earlier test's TracerProvider (Langfuse caches resource managers by key).
    sdk_client = Langfuse(
        public_key="pk-lf-workflow-test",
        secret_key="sk-lf-workflow-test",
        host="http://127.0.0.1:9",
        timeout=1,
        tracer_provider=provider,
        tracing_enabled=True,
    )

    class _MemoryTracer(LangfuseTracer):
        # SimpleSpanProcessor exports synchronously; avoid background network flush in tests.
        def flush_async(self):
            return None

        def shutdown(self):
            return None

    memory_tracer = _MemoryTracer(settings, client=sdk_client)
    monkeypatch.setattr(tracing, "get_tracer", lambda settings=None: memory_tracer)

    requirement = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")
    task = create_task(
        TaskCreate(
            title="Langfuse 轨迹任务",
            requirement_text=requirement,
            target_base_url=settings.mock_api_base_url,
            auto_approve=True,
        ),
        settings=settings,
    )
    result = run_task(task["id"], settings=settings)
    assert result["status"] == "completed", result
    detail = get_task(task["id"])
    expected_trace = trace_id_for_task(task["id"])
    assert detail["trace_id"] == expected_trace
    assert detail["trace_provider"] == "langfuse"

    spans = exporter.get_finished_spans()
    by_name = {span.name: span for span in spans}
    assert "task.run" in by_name, [s.name for s in spans]
    task_span = by_name["task.run"]
    assert task_span.context.trace_id == int(expected_trace, 16)
    assert all(span.context.trace_id == int(expected_trace, 16) for span in spans)
    for expected_node in (
        "node.api_discovery_agent",
        "node.requirement_agent",
        "node.knowledge_agent",
        "node.test_design_agent",
        "node.post_validate",
        "node.review_agent",
        "node.supervisor_gate",
        "node.execute_tests",
        "node.report_generator",
    ):
        assert expected_node in by_name
        node_span = by_name[expected_node]
        assert node_span.parent is not None and node_span.parent.span_id == task_span.context.span_id
    task_attrs = dict(task_span.attributes)
    assert task_attrs.get("langfuse.trace.name") == "task.run"
    assert json.loads(task_attrs.get("langfuse.trace.metadata.task_id")) == task["id"]



def test_observability_and_task_trace_api_endpoints(isolated_env, monkeypatch):
    from backend.main import app

    settings = isolated_env
    task = create_task(
        TaskCreate(
            title="Trace API 任务",
            requirement_text="创建订单并查询订单",
            target_base_url=settings.mock_api_base_url,
            auto_approve=True,
        ),
        settings=settings,
    )

    class _ApiTracer:
        enabled = True

        def trace_id_for(self, task_id):
            return trace_id_for_task(task_id)

        def trace_url(self, trace_id):
            return f"http://langfuse.local/trace/{trace_id}"

        def describe(self):
            return {"provider": "langfuse", "enabled": True, "configured": True, "mapping": {"task": "trace"}}

    monkeypatch.setattr("backend.api.tasks.get_tracer", lambda settings: _ApiTracer())
    monkeypatch.setattr("backend.api.system.get_tracer", lambda settings: _ApiTracer())

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        info = client.get("/api/system/observability")
        assert info.status_code == 200
        assert info.json()["mapping"]["task"] == "trace"

        trace = client.get(f"/api/tasks/{task['id']}/trace")
        assert trace.status_code == 200
        payload = trace.json()
        expected = trace_id_for_task(task["id"])
        assert payload["task_id"] == task["id"]
        assert payload["enabled"] is True
        assert payload["trace_id"] == expected
        assert payload["trace_url"] == f"http://langfuse.local/trace/{expected}"

        detail = client.get(f"/api/tasks/{task['id']}").json()
        assert detail["trace_id"] == expected
        assert detail["trace_url"] == payload["trace_url"]
        assert detail["trace_provider"] == "langfuse"
