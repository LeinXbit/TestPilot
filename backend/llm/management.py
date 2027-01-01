"""Writable, versioned Model Provider / role-routing management.

Secrets are write-only: responses expose ``api_key_configured`` and never the key.
Connection checks talk only to the selected profile endpoint; they are independent
from the agent workflow and never mutate task state.
"""
from __future__ import annotations

import re
import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from backend.config import Settings, get_settings
from backend.llm import AGENT_ROLES, ModelRegistry
from backend.services.platform_config import (
    list_config_versions,
    load_active_payload,
    rollback_config_version,
    save_config_version,
    scrub_profile_secrets,
)

_PROFILE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_HIDDEN_KEY = "***"


class ModelProfileInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=32)
    type: Literal["openai", "ollama", "stub"] = "openai"
    label: str = Field(default="", max_length=120)
    model: str = Field(min_length=1, max_length=200)
    base_url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    timeout_s: float = Field(default=120.0, ge=1.0, le=1800.0)
    num_ctx: int = Field(default=2048, ge=256, le=131072)
    num_predict: int = Field(default=620, ge=64, le=16384)
    keep_alive: str = Field(default="30m", max_length=30)
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


class ModelRoutingInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    default_ref: str = Field(min_length=1, max_length=240)
    roles: dict[str, str] = Field(default_factory=dict)
    note: str = Field(default="", max_length=240)
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


class ProfileTestInput(ModelProfileInput):
    name: str = "test"


class RollbackInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: int = Field(ge=1)
    note: str = Field(default="", max_length=240)
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


def _seed_payload(settings: Settings) -> dict[str, Any]:
    registry = ModelRegistry(settings)
    raw_profiles = registry.profiles()
    profiles: dict[str, Any] = {}
    for name, spec in raw_profiles.items():
        if str(spec.get("type")) == "stub":
            continue
        profiles[name] = dict(spec)
    default_ref = registry.default_ref()
    # If the environment default points to stub, surface the cloud profile for configuration.
    if default_ref.startswith("stub"):
        if "cloud" in profiles:
            default_ref = f"cloud:{profiles['cloud'].get('model', settings.llm_model)}"
        elif profiles:
            first = next(iter(profiles))
            default_ref = f"{first}:{profiles[first].get('model', '')}"
    return {
        "default_ref": default_ref,
        "profiles": profiles,
        "roles": registry.agent_overrides() if isinstance(registry.agent_overrides(), dict) else {},
    }


def load_model_payload(settings: Settings) -> dict[str, Any]:
    payload, _ = load_active_payload("models")
    if isinstance(payload, dict) and isinstance(payload.get("profiles"), dict) and payload["profiles"]:
        return payload
    return _seed_payload(settings)


def _validate_profile_spec(name: str, spec: dict[str, Any]) -> None:
    provider = str(spec.get("type") or "openai")
    if provider not in {"openai", "ollama", "stub"}:
        raise ValueError(f"不支持的 Provider 类型：{provider}")
    if not str(spec.get("model") or "").strip():
        raise ValueError("模型名称不能为空")
    if provider in {"openai", "ollama"}:
        base = str(spec.get("base_url") or "").strip()
        if not base.startswith(("http://", "https://")):
            raise ValueError(f"Provider {name} 的 base_url 必须是 http/https 地址")


def _parse_ref(ref: str, profiles: dict[str, Any]) -> tuple[str, str]:
    text = str(ref or "").strip()
    if not text:
        raise ValueError("模型引用不能为空")
    if ":" in text:
        profile_name, model = text.split(":", 1)
    else:
        profile_name, model = text, ""
    if profile_name not in profiles:
        raise ValueError(f"模型 Provider '{profile_name}' 不存在")
    if not model:
        model = str(profiles[profile_name].get("model") or "")
    if not model:
        raise ValueError(f"Provider '{profile_name}' 未配置模型")
    return profile_name, model


def _public_profile(name: str, spec: dict[str, Any], default_ref: str) -> dict[str, Any]:
    provider = str(spec.get("type") or "openai")
    data = {k: v for k, v in spec.items() if k != "api_key"}
    data.update(
        {
            "name": name,
            "type": provider,
            "api_key_configured": bool(spec.get("api_key")),
            "is_default": default_ref.split(":", 1)[0] == name,
        }
    )
    return data


def describe_models_management(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    registry = ModelRegistry(settings)
    described = registry.describe()
    payload = load_model_payload(settings)
    raw_profiles = payload.get("profiles") or {}
    default_ref = str(payload.get("default_ref") or registry.default_ref())
    profile_rows = []
    for name, spec in raw_profiles.items():
        if not isinstance(spec, dict) or str(spec.get("type")) == "stub":
            continue
        profile_rows.append(_public_profile(str(name), spec, default_ref))
    return {
        **described,
        "profiles": profile_rows,
        "roles": described.get("roles") or {},
        "routing": {
            "default_ref": default_ref,
            "roles": dict(payload.get("roles") or {}),
        },
        "agent_role_labels": AGENT_ROLES,
        "versions": list_config_versions("models"),
    }


def save_profile(payload: ModelProfileInput, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    if not _PROFILE_NAME.match(payload.name):
        raise ValueError("Provider 名称仅支持小写字母、数字、下划线和连字符，且以字母或数字开头")
    config = load_model_payload(settings)
    profiles = dict(config.get("profiles") or {})
    existing = dict(profiles.get(payload.name) or {})
    incoming = payload.model_dump()
    name = incoming.pop("name")
    key_incoming = incoming.get("api_key")
    if key_incoming in (None, _HIDDEN_KEY):
        incoming["api_key"] = existing.get("api_key", "")
    elif key_incoming == "":
        incoming["api_key"] = ""
    if not incoming.get("label"):
        incoming["label"] = existing.get("label") or name
    _validate_profile_spec(name, incoming)
    profiles[name] = incoming
    config["profiles"] = profiles
    # First profile or explicit default profile without routing set becomes default.
    if not config.get("default_ref"):
        config["default_ref"] = f"{name}:{incoming['model']}"
    else:
        default_profile, _, default_model = str(config["default_ref"]).partition(":")
        if default_profile not in profiles:
            config["default_ref"] = f"{name}:{incoming['model']}"
        elif default_profile == name and existing and default_model == str(existing.get("model") or ""):
            config["default_ref"] = f"{name}:{incoming['model']}"
    meta = save_config_version(
        "models",
        config,
        f"{'更新' if existing else '新增'}模型 Provider：{name}",
        expected_version=payload.expected_version,
    )
    return {"status": "ok", "profile": _public_profile(name, incoming, str(config["default_ref"])), "version": meta["version"]}


def delete_profile(
    name: str,
    settings: Settings | None = None,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    config = load_model_payload(settings)
    profiles = dict(config.get("profiles") or {})
    if name not in profiles:
        raise KeyError(name)
    if len(profiles) <= 1:
        raise ValueError("至少需要保留一个模型 Provider")
    default_profile = str(config.get("default_ref") or "").split(":", 1)[0]
    if default_profile == name:
        raise ValueError("该 Provider 正被默认模型使用，请先切换默认模型")
    for role, ref in (config.get("roles") or {}).items():
        profile_name = str(ref).split(":", 1)[0] if isinstance(ref, str) else str((ref or {}).get("provider") or "")
        if profile_name == name:
            raise ValueError(f"该 Provider 正被角色 {role} 使用，请先调整角色路由")
    profiles.pop(name)
    config["profiles"] = profiles
    meta = save_config_version(
        "models",
        config,
        f"删除模型 Provider：{name}",
        expected_version=expected_version,
    )
    scrubbed = scrub_profile_secrets("models", name, ("api_key",))
    return {
        "status": "ok",
        "deleted": True,
        "name": name,
        "version": meta["version"],
        "secrets_scrubbed_versions": scrubbed,
    }


def save_routing(payload: ModelRoutingInput, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    config = load_model_payload(settings)
    profiles = dict(config.get("profiles") or {})
    _parse_ref(payload.default_ref, profiles)
    clean_roles: dict[str, str] = {}
    for role, ref in payload.roles.items():
        if role not in AGENT_ROLES:
            raise ValueError(f"未知 Agent 角色：{role}")
        text = str(ref or "").strip()
        if not text:
            continue
        _parse_ref(text, profiles)
        clean_roles[role] = text
    config["default_ref"] = payload.default_ref.strip()
    config["roles"] = clean_roles
    summary = "更新默认模型与角色路由" + (f"：{payload.note}" if payload.note else "")
    meta = save_config_version(
        "models",
        config,
        summary,
        expected_version=payload.expected_version,
    )
    return {"status": "ok", "version": meta["version"], "routing": {"default_ref": config["default_ref"], "roles": clean_roles}}


def _resolve_profile_for_test(payload: ProfileTestInput | None, name: str | None, settings: Settings) -> dict[str, Any]:
    config = load_model_payload(settings)
    profiles = config.get("profiles") or {}
    existing: dict[str, Any] = {}
    lookup = name or (payload.name if payload is not None else None)
    if lookup and lookup in profiles:
        existing = dict(profiles[lookup])
    if name and name not in profiles:
        raise KeyError(name)
    if payload is not None:
        spec = payload.model_dump()
        spec.pop("name", None)
        key = spec.get("api_key")
        if key in (None, _HIDDEN_KEY):
            spec["api_key"] = existing.get("api_key", "")
        spec["label"] = spec.get("label") or existing.get("label") or (name or "test")
        spec["name"] = name or payload.name or "test"
        return spec
    return {**existing, "name": name or "profile"}


def test_profile_connection(
    *,
    payload: ProfileTestInput | None = None,
    name: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    try:
        spec = _resolve_profile_for_test(payload, name, settings)
    except KeyError as exc:
        return {"ok": False, "latency_ms": 0.0, "detail": f"Provider {name} 不存在"}
    profile_name = str(spec.get("name") or name or "test")
    provider = str(spec.get("type") or "openai")
    model = str(spec.get("model") or "")
    base_url = str(spec.get("base_url") or "").rstrip("/")
    api_key = str(spec.get("api_key") or "")
    timeout_s = min(float(spec.get("timeout_s") or 30.0), 30.0)
    result: dict[str, Any] = {
        "ok": False,
        "profile": profile_name,
        "provider": provider,
        "model": model,
        "latency_ms": 0.0,
        "detail": "",
        "model_found": None,
        "available_models": [],
    }
    if provider == "stub":
        result.update(ok=True, detail="离线桩 Provider 仅用于自动化测试")
        return result
    if not base_url:
        result["detail"] = "缺少 base_url"
        return result
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout_s) as client:
            if provider == "openai":
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                resp = client.get(f"{base_url}/models", headers=headers)
                if resp.status_code >= 400:
                    result["detail"] = f"连接失败：HTTP {resp.status_code}"
                else:
                    data = resp.json() if resp.content else {}
                    models = [str(item.get("id")) for item in (data.get("data") or []) if isinstance(item, dict) and item.get("id")]
                    found = model in models if models else None
                    result.update(
                        # Connectivity alone is not a passing test when /models explicitly
                        # proves the configured model is unavailable.
                        ok=found is not False,
                        model_found=found,
                        available_models=models[:20],
                        detail=(
                            f"连接成功，已发现模型 {model}"
                            if found
                            else ("连接成功，但未在 /models 列表中找到指定模型" if models else "连接成功（服务未返回模型列表）")
                        ),
                    )
            elif provider == "ollama":
                resp = client.get(f"{base_url}/api/tags")
                if resp.status_code >= 400:
                    result["detail"] = f"连接失败：HTTP {resp.status_code}"
                else:
                    data = resp.json() if resp.content else {}
                    models = [str(item.get("name")) for item in (data.get("models") or []) if isinstance(item, dict) and item.get("name")]
                    short = model.removesuffix(":latest")
                    found = any(m == model or m == f"{model}:latest" or m.removesuffix(":latest") == short for m in models)
                    result.update(
                        ok=found,
                        model_found=found,
                        available_models=models[:30],
                        detail=f"Ollama 已连接，模型 {model} 可用" if found else f"Ollama 已连接，但未找到模型 {model}",
                    )
            else:
                result["detail"] = f"不支持的 Provider 类型：{provider}"
    except Exception as exc:  # noqa: BLE001
        result["detail"] = f"连接失败：{type(exc).__name__}: {str(exc)[:160]}"
    result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return result


def rollback_models(
    version: int,
    note: str = "",
    settings: Settings | None = None,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    try:
        meta = rollback_config_version(
            "models", int(version), note, expected_version=expected_version
        )
    except KeyError as exc:
        raise ValueError(f"模型配置 v{version} 不存在") from exc
    return {"status": "ok", **meta}