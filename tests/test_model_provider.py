from __future__ import annotations

import json

from backend.config import Settings
from backend.llm import ModelRegistry, resolve_model


def _settings(**kwargs) -> Settings:
    base = {"llm_mode": "ollama", "ollama_model": "codellama-test:latest", "llm_api_key": ""}
    base.update(kwargs)
    return Settings(**base)


def test_default_local_ollama_resolution():
    model = resolve_model("test_design", _settings())
    assert model.provider == "ollama"
    assert model.model == "codellama-test:latest"
    assert "local" in model.capabilities and "structured_output" in model.capabilities


def test_cloud_profile_and_task_override():
    settings = _settings(llm_mode="api", llm_api_key="sk-real", llm_model="gpt-4o-mini")
    default = resolve_model("test_design", settings)
    assert default.provider == "openai"
    assert default.model == "gpt-4o-mini"

    override = resolve_model("test_design", settings, "local:qwen2.5:3b")
    assert override.provider == "ollama"
    assert override.model == "qwen2.5:3b"
    assert override.source == "task"


def test_agent_level_routing_from_json():
    settings = _settings(
        llm_providers_json=json.dumps({
            "cloud": {"type": "openai", "base_url": "https://example.invalid/v1", "model": "deepseek-chat", "api_key": "sk-test"}
        }),
        llm_agent_models_json=json.dumps({
            "requirement": "cloud:deepseek-chat",
            "defect": {"provider": "local", "model": "qwen2.5:3b", "temperature": 0.0},
        }),
    )
    registry = ModelRegistry(settings)
    req = registry.resolve("requirement")
    assert req.provider == "openai" and req.source == "agent" and req.model == "deepseek-chat"
    defect = registry.resolve("defect_agent")
    assert defect.provider == "ollama" and defect.model == "qwen2.5:3b" and defect.temperature == 0.0
    knowledge = registry.resolve("knowledge")
    assert knowledge.provider == "ollama" and knowledge.source == "global"


def test_describe_masks_secrets():
    settings = _settings(llm_mode="api", llm_api_key="sk-secret-value")
    data = ModelRegistry(settings).describe()
    text = json.dumps(data)
    assert "sk-secret-value" not in text
    assert data["profiles"]["cloud"]["api_key_configured"] is True
    assert data["roles"]["test_design"]["provider"] == "openai"