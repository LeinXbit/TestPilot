"""Unified model provider layer.

Agent code never talks to a vendor SDK directly: it asks :func:`resolve_model`
for a provider-neutral ``ResolvedModel``.  Providers are configured globally
(local Ollama / OpenAI-compatible cloud), overridden per agent through
``LLM_AGENT_MODELS_JSON``, and optionally overridden per task with
``model_override`` (``"cloud:gpt-4o-mini"`` or ``"local:qwen2.5:3b"``).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from backend.config import Settings, get_settings

ProviderType = Literal["ollama", "openai", "stub"]

AGENT_ROLES: dict[str, str] = {
    "requirement": "需求分析",
    "knowledge": "Agentic RAG 知识检索",
    "test_design": "测试用例设计",
    "review": "用例评审",
    "defect": "缺陷归因",
}


@dataclass
class ResolvedModel:
    role: str
    provider: ProviderType
    model: str
    base_url: str = ""
    api_key: str = ""
    temperature: float = 0.1
    num_predict: int = 620
    num_ctx: int = 2048
    keep_alive: str = "30m"
    timeout_s: float = 180.0
    profile: str = "default"
    source: str = "global"  # global | agent | task
    capabilities: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data["api_key"] = "***" if self.api_key else ""
        data["configured"] = bool(self.model) if self.provider == "stub" else bool(self.base_url and self.model) and (
            self.provider == "ollama" or bool(self.api_key)
        )
        return data


def _provider_capabilities(provider: ProviderType, model: str) -> list[str]:
    if provider == "ollama":
        caps = ["structured_output", "json_mode", "local", "low_cost"]
        if any(tag in model.lower() for tag in ("qwen", "llama3.1", "llama3.2", "mistral", "deepseek")):
            caps.append("tool_calling")
        return caps
    if provider == "openai":
        return ["structured_output", "json_mode", "tool_calling", "streaming", "cloud"]
    return ["structured_output", "test_double"]


def _parse_json_object(raw: str | None, name: str) -> dict[str, Any]:
    if not raw or not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name} 不是合法 JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{name} 必须是 JSON 对象")
    return value


class ModelRegistry:
    """Discovers provider profiles and resolves the effective model for an agent role."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    # ------------------------------------------------------------------ profiles
    def profiles(self) -> dict[str, dict[str, Any]]:
        s = self.settings
        profiles: dict[str, dict[str, Any]] = {
            "local": {
                "type": "ollama",
                "model": s.ollama_model,
                "base_url": s.ollama_base_url,
                "num_ctx": s.ollama_num_ctx,
                "num_predict": s.ollama_num_predict,
                "keep_alive": s.ollama_keep_alive,
                "temperature": s.llm_temperature,
                "timeout_s": s.ollama_timeout_s,
            },
            "cloud": {
                "type": "openai",
                "model": s.llm_model,
                "base_url": s.llm_base_url,
                "api_key": s.llm_api_key,
                "temperature": s.llm_temperature,
                "timeout_s": 120.0,
            },
        }
        custom = _parse_json_object(s.llm_providers_json, "LLM_PROVIDERS_JSON")
        for name, raw in custom.items():
            if not isinstance(raw, dict):
                continue
            merged = dict(profiles.get(name, {}))
            merged.update(raw)
            if "api_key_env" in merged and not merged.get("api_key"):
                import os

                merged["api_key"] = os.getenv(str(merged["api_key_env"]), "")
                merged.pop("api_key_env", None)
            profiles[str(name)] = merged
        if s.effective_llm_mode == "stub":
            profiles["stub"] = {"type": "stub", "model": "stub"}
        return profiles

    def default_profile_name(self) -> str:
        mode = self.settings.effective_llm_mode
        if mode == "stub":
            return "stub"
        if mode == "ollama":
            return "local"
        return "cloud"

    def agent_overrides(self) -> dict[str, Any]:
        return _parse_json_object(self.settings.llm_agent_models_json, "LLM_AGENT_MODELS_JSON")

    # ------------------------------------------------------------------ resolve
    def _apply_profile(self, role: str, spec: str | dict[str, Any], source: str, temperature: float | None = None) -> ResolvedModel:
        profiles = self.profiles()
        provider_name = self.default_profile_name()
        model_override = ""
        extra: dict[str, Any] = {}
        if isinstance(spec, dict):
            provider_name = str(spec.get("provider") or provider_name)
            model_override = str(spec.get("model") or "")
            extra = dict(spec)
        else:
            text = str(spec).strip()
            if ":" in text:
                provider_name, model_override = text.split(":", 1)
            elif text in profiles:
                provider_name = text
            else:
                model_override = text
        profile = dict(profiles.get(provider_name) or profiles.get(self.default_profile_name()) or {"type": "stub", "model": "stub"})
        provider = str(profile.get("type") or "ollama")
        if provider not in {"ollama", "openai", "stub"}:
            raise ValueError(f"不支持的模型 Provider 类型：{provider}")
        model = model_override or str(profile.get("model") or "")
        if provider == "stub":
            model = "stub"
        resolved = ResolvedModel(
            role=role,
            provider=provider,  # type: ignore[arg-type]
            model=str(extra.get("model") or model),
            base_url=str(profile.get("base_url") or ""),
            api_key=str(profile.get("api_key") or ""),
            temperature=float(extra.get("temperature", profile.get("temperature", self.settings.llm_temperature))),
            num_predict=int(extra.get("num_predict", profile.get("num_predict", self.settings.ollama_num_predict))),
            num_ctx=int(extra.get("num_ctx", profile.get("num_ctx", self.settings.ollama_num_ctx))),
            keep_alive=str(profile.get("keep_alive") or self.settings.ollama_keep_alive),
            timeout_s=float(profile.get("timeout_s") or (self.settings.ollama_timeout_s if provider == "ollama" else 120.0)),
            profile=provider_name,
            source=source,
            capabilities=_provider_capabilities(provider, str(extra.get("model") or model)),  # type: ignore[arg-type]
        )
        if temperature is not None:
            resolved.temperature = temperature
        return resolved

    def resolve(self, role: str | None = None, override: str | None = None) -> ResolvedModel:
        role_name = (role or "default").strip()
        if role_name == "default":
            return self._apply_profile(role_name, self.default_profile_name(), "global")
        if override and override.strip():
            return self._apply_profile(role_name, override.strip(), "task")
        agent_specs = self.agent_overrides()
        # Accept either the short role ("test_design") or node name ("test_design_agent").
        short = role_name[:-6] if role_name.endswith("_agent") else role_name
        for key in (role_name, short):
            if key in agent_specs:
                return self._apply_profile(role_name, agent_specs[key], "agent")
        return self._apply_profile(role_name, self.default_profile_name(), "global")

    def describe(self) -> dict[str, Any]:
        profiles = self.profiles()
        public_profiles: dict[str, Any] = {}
        for name, spec in profiles.items():
            item = {k: v for k, v in spec.items() if k != "api_key"}
            item["api_key_configured"] = bool(spec.get("api_key"))
            item["capabilities"] = _provider_capabilities(str(spec.get("type") or "ollama"), str(spec.get("model") or ""))  # type: ignore[arg-type]
            public_profiles[name] = item
        roles: dict[str, Any] = {}
        for role in [*AGENT_ROLES.keys(), "default"]:
            try:
                roles[role] = self.resolve(role).public()
            except Exception as exc:  # noqa: BLE001
                roles[role] = {"role": role, "error": str(exc)}
        return {
            "default_profile": self.default_profile_name(),
            "profiles": public_profiles,
            "roles": roles,
            "agent_overrides": self.agent_overrides(),
            "override_format": "provider:model，例如 local:qwen2.5:3b 或 cloud:gpt-4o-mini",
        }


def resolve_model(role: str | None = None, settings: Settings | None = None, override: str | None = None) -> ResolvedModel:
    return ModelRegistry(settings).resolve(role, override)


def describe_models(settings: Settings | None = None) -> dict[str, Any]:
    return ModelRegistry(settings).describe()