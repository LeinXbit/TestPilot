from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from backend.agents.llm import LLMClient, StructuredOutputError, _extract_json
from backend.config import Settings


class Answer(BaseModel):
    value: int


class FakeCompletions:
    def __init__(self, contents: list[str]):
        self.contents = list(contents)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        recorded = dict(kwargs)
        recorded["messages"] = list(kwargs["messages"])
        self.calls.append(recorded)
        content = self.contents.pop(0)
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        choice = SimpleNamespace(message=SimpleNamespace(content=content))
        return SimpleNamespace(choices=[choice], usage=usage)


class FakeClient:
    def __init__(self, contents: list[str]):
        self.chat = SimpleNamespace(completions=FakeCompletions(contents))


def _client_with(contents: list[str]) -> tuple[LLMClient, FakeClient]:
    settings = Settings(
        llm_mode="api",
        llm_api_key="sk-test",
        max_repair=2,
        llm_temperature=0.1,
    )
    client = LLMClient(settings, task_id=None)
    fake = FakeClient(contents)
    client._client = fake
    return client, fake


def test_extract_json_strips_markdown_fences_and_wraps_text():
    assert _extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert _extract_json('前缀说明 {"a": 2} 后缀') == {"a": 2}
    with pytest.raises(json.JSONDecodeError):
        _extract_json("not json at all")


def test_structured_repairs_invalid_output():
    client, fake = _client_with(
        [
            '```json\n{"value": "not-an-int"}\n```',  # validation error -> repair
            '{"value": 42}',  # valid on second attempt
        ]
    )
    result = client.structured(
        node="unit_test",
        schema_cls=Answer,
        system_prompt="return json",
        context={"x": 1},
    )
    assert result.data.value == 42
    assert result.attempts == 2
    assert result.prompt_tokens == 20 and result.completion_tokens == 10

    calls = fake.chat.completions.calls
    assert len(calls) == 2
    first_messages = calls[0]["messages"]
    second_messages = calls[1]["messages"]
    assert len(second_messages) == len(first_messages) + 2
    assert second_messages[-2]["role"] == "assistant"
    assert "未通过" in second_messages[-1]["content"]
    assert calls[0]["response_format"] == {"type": "json_object"}


def test_structured_raises_after_repair_budget_exhausted():
    client, fake = _client_with(["not json", "still not json", "nope"])
    with pytest.raises(StructuredOutputError):
        client.structured(
            node="unit_test",
            schema_cls=Answer,
            system_prompt="return json",
            context={},
        )
    assert len(fake.chat.completions.calls) == 3  # initial + max_repair(2)


def test_missing_api_key_raises_clear_error():
    settings = Settings(llm_mode="api", llm_api_key="")
    client = LLMClient(settings, task_id=None)
    with pytest.raises(Exception) as exc_info:
        client.structured(node="unit_test", schema_cls=Answer, system_prompt="x", context={})
    assert "LLM_API_KEY" in str(exc_info.value)


def test_ollama_generate_disables_thinking_for_structured_output(monkeypatch):
    from backend.llm import ResolvedModel

    captured: dict = {}

    class _Response:
        status_code = 200
        text = "{}"

        def json(self):
            return {"response": '{"value": 1}', "prompt_eval_count": 3, "eval_count": 2}

    class _HTTP:
        def post(self, path, json=None):
            captured["path"] = path
            captured["payload"] = json
            return _Response()

    settings = Settings(llm_mode="api", llm_api_key="sk-test")
    client = LLMClient(settings, task_id=None)
    client.resolved = ResolvedModel(
        role="default",
        provider="ollama",
        model="qwen3.5:4b",
        base_url="http://127.0.0.1:11434",
        api_key="",
        temperature=0.1,
        num_predict=128,
        num_ctx=2048,
        keep_alive="5m",
        timeout_s=30.0,
        profile="local",
        source="test",
    )
    client._http = _HTTP()
    client._ollama_generate("return json")
    assert captured["path"] == "/api/generate"
    assert captured["payload"]["think"] is False
    assert captured["payload"]["format"] == "json"