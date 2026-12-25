"""Per-role runtime resolution and configuration validation.

Only the five reasoning roles may be routed to another runtime.  Deterministic
components (validator / executor / dedup / approval / reporting template) are not
configurable and always run in-process.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from backend.agent_runtime.base import RuntimeConfigurationError
from backend.agent_runtime.command import CommandRuntime, CommandRuntimeConfig
from backend.agent_runtime.facade import RuntimeBackedAgentClient
from backend.agent_runtime.llm_runtime import LLMRuntime
from backend.config import Settings, get_settings
from backend.llm import AGENT_ROLES

_RUNTIME_ALIASES = {
    "builtin": "builtin",
    "llm": "builtin",
    "command": "command",
    "cli": "command",
}
DETERMINISTIC_COMPONENTS = ["validator", "executor", "dedup", "approval", "report_template"]


@dataclass
class ResolvedRuntime:
    role: str
    kind: str  # builtin | command
    name: str
    config: dict[str, Any]
    profile: str = "builtin"
    fallback_reason: str = ""


def normalize_role(role: str) -> str:
    text = str(role or "").strip()
    short = text[:-6] if text.endswith("_agent") else text
    if short not in AGENT_ROLES:
        raise RuntimeConfigurationError(f"unknown agent role: {role}")
    return short


def _active_runtime_payload(settings: Settings) -> tuple[dict[str, Any] | None, int]:
    """Persisted runtime configuration applies only to the active app settings."""
    if settings is not get_settings():
        return None, 0
    try:
        from backend.services.platform_config import load_active_payload

        payload, version = load_active_payload("runtimes")
    except Exception:  # noqa: BLE001
        return None, 0
    if not isinstance(payload, dict) or not isinstance(payload.get("profiles"), dict):
        return None, 0
    return payload, version


def seed_runtime_payload(settings: Settings) -> dict[str, Any]:
    """Seed a writable runtime configuration from the legacy env variable."""
    profiles: dict[str, Any] = {
        "builtin": {
            "name": "内置 Agent Runtime",
            "kind": "builtin",
            "description": "使用已配置的 Model Provider（默认云端 API，可选本地模型）",
            "enabled": True,
        }
    }
    bindings: dict[str, str] = {role: "builtin" for role in AGENT_ROLES}
    try:
        legacy = parse_runtime_config_legacy(settings)
    except RuntimeConfigurationError:
        legacy = {}
    for role, spec in legacy.items():
        if str(spec.get("type")) == "command":
            profile_name = f"env-{role}"
            profiles[profile_name] = {
                "name": f"{role} 外部命令（环境变量导入）",
                "kind": "command",
                "description": "来自 AGENT_RUNTIMES_JSON",
                "enabled": True,
                **{k: v for k, v in spec.items() if k != "type"},
            }
            bindings[role] = profile_name
    return {"profiles": profiles, "bindings": bindings, "fallback": "builtin"}


def load_runtime_payload(settings: Settings) -> dict[str, Any]:
    payload, _ = _active_runtime_payload(settings)
    return payload if payload is not None else seed_runtime_payload(settings)


def _command_config_from_profile(profile: dict[str, Any]) -> dict[str, Any]:
    raw = {
        k: v
        for k, v in profile.items()
        if k in {"command", "args", "timeout_s", "env", "env_from", "max_output_bytes", "working_dir", "append_task_file"}
    }
    cfg = CommandRuntimeConfig.model_validate({"type": "command", **raw})
    return cfg.model_dump()


def parse_runtime_config_legacy(settings: Settings) -> dict[str, dict[str, Any]]:
    raw = (settings.agent_runtimes_json or "").strip()
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeConfigurationError(f"AGENT_RUNTIMES_JSON is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise RuntimeConfigurationError("AGENT_RUNTIMES_JSON must be a JSON object keyed by agent role")
    resolved: dict[str, dict[str, Any]] = {}
    for raw_role, spec in obj.items():
        role = normalize_role(str(raw_role))
        if isinstance(spec, str):
            kind = _RUNTIME_ALIASES.get(spec.strip().lower())
            if not kind:
                raise RuntimeConfigurationError(f"unsupported runtime '{spec}' for role '{role}'")
            if kind == "command":
                raise RuntimeConfigurationError(f"role '{role}': command runtime requires a config object with 'command'")
            resolved[role] = {"type": "builtin"}
            continue
        if not isinstance(spec, dict):
            raise RuntimeConfigurationError(f"role '{role}': runtime spec must be a string or object")
        raw_type = str(spec.get("type") or "builtin").strip().lower()
        kind = _RUNTIME_ALIASES.get(raw_type)
        if not kind:
            raise RuntimeConfigurationError(f"role '{role}': unsupported runtime type '{raw_type}'")
        if kind == "builtin":
            resolved[role] = {"type": "builtin"}
            continue
        try:
            cfg = CommandRuntimeConfig.model_validate({"type": "command", **spec})
        except Exception as exc:  # noqa: BLE001 - pydantic message is informative
            raise RuntimeConfigurationError(f"role '{role}': invalid command runtime config: {exc}") from exc
        resolved[role] = cfg.model_dump()
    return resolved


def parse_runtime_config(settings: Settings) -> dict[str, dict[str, Any]]:
    payload, _ = _active_runtime_payload(settings)
    if payload is None:
        return parse_runtime_config_legacy(settings)
    profiles = payload.get("profiles") or {}
    bindings = payload.get("bindings") or {}
    resolved: dict[str, dict[str, Any]] = {}
    for role, profile_name in bindings.items():
        norm = normalize_role(str(role))
        profile = profiles.get(str(profile_name))
        if not isinstance(profile, dict) or not profile.get("enabled", True):
            continue
        kind = str(profile.get("kind") or "builtin").lower()
        if kind == "builtin":
            resolved[norm] = {"type": "builtin"}
        elif kind == "command":
            resolved[norm] = {"type": "command", **_command_config_from_profile(profile)}
        else:
            raise RuntimeConfigurationError(f"role '{norm}': unsupported runtime kind '{kind}'")
    return resolved


def resolve_runtime(role: str, settings: Settings | None = None) -> ResolvedRuntime:
    settings = settings or get_settings()
    norm = normalize_role(role)
    payload, _ = _active_runtime_payload(settings)
    if payload is None:
        overrides = parse_runtime_config_legacy(settings)
        spec = overrides.get(norm, {"type": "builtin"})
        if str(spec.get("type")) == "builtin":
            return ResolvedRuntime(role=norm, kind="builtin", name="builtin", config={})
        runtime = CommandRuntime(spec)
        return ResolvedRuntime(role=norm, kind="command", name=runtime.name, config=dict(spec), profile=norm)
    profiles = payload.get("profiles") or {}
    bindings = payload.get("bindings") or {}
    fallback = str(payload.get("fallback") or "builtin")
    profile_name = str(bindings.get(norm) or "builtin")
    profile = profiles.get(profile_name)
    if not isinstance(profile, dict) or not profile.get("enabled", True):
        reason = f"Runtime Profile '{profile_name}' 不存在或已停用"
        if fallback == "fail":
            raise RuntimeConfigurationError(f"role '{norm}': {reason}，降级策略为 fail")
        return ResolvedRuntime(role=norm, kind="builtin", name="builtin", config={}, profile="builtin", fallback_reason=reason)
    kind = str(profile.get("kind") or "builtin").lower()
    if kind == "builtin":
        return ResolvedRuntime(role=norm, kind="builtin", name="builtin", config={}, profile=profile_name)
    if kind != "command":
        raise RuntimeConfigurationError(f"role '{norm}': unsupported runtime kind '{kind}'")
    try:
        spec = {"type": "command", **_command_config_from_profile(profile)}
    except Exception as exc:  # noqa: BLE001
        raise RuntimeConfigurationError(f"role '{norm}': invalid command runtime config: {exc}") from exc
    runtime = CommandRuntime(spec)
    return ResolvedRuntime(role=norm, kind="command", name=runtime.name, config=dict(spec), profile=profile_name)


def describe_runtimes(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    payload, payload_version = _active_runtime_payload(settings)
    info: dict[str, Any] = {
        "override_env": "AGENT_RUNTIMES_JSON",
        "contract": "testpilot.agent.v1",
        "persisted": payload is not None,
        "config_version": payload_version,
        "roles": {},
        "deterministic_components": DETERMINISTIC_COMPONENTS,
        "notes": [
            "Built-in runtime uses Model Providers and per-agent model routing.",
            "Only reasoning roles can be replaced; validator, executor, dedup and human approval stay deterministic.",
            "External command runtime is configured locally in the control plane and is never accepted from external MCP clients.",
        ],
    }
    try:
        overrides = parse_runtime_config(settings)
    except RuntimeConfigurationError as exc:
        overrides = {}
        info["config_error"] = str(exc)
    for role in AGENT_ROLES:
        try:
            resolved = resolve_runtime(role, settings)
            if resolved.kind == "builtin":
                llm = LLMRuntime(settings, role=role, node=role)
                desc = llm.describe()
                llm.close()
                info["roles"][role] = {
                    "role": role,
                    "configured": False,
                    "source": "fallback" if resolved.fallback_reason else "default",
                    "profile": resolved.profile,
                    "fallback_reason": resolved.fallback_reason or None,
                    **desc,
                }
            else:
                runtime = CommandRuntime(resolved.config)
                info["roles"][role] = {
                    "role": role,
                    "configured": True,
                    "source": "control_plane" if payload is not None else "agent_runtimes",
                    "profile": resolved.profile,
                    **runtime.describe(),
                }
        except Exception as exc:  # noqa: BLE001
            info["roles"][role] = {"role": role, "error": str(exc)[:400]}
    return info


def create_runtime(
    role: str,
    settings: Settings,
    *,
    task_id: str | None = None,
    node: str | None = None,
    model_override: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    norm = normalize_role(role)
    resolved = resolve_runtime(norm, settings)
    if resolved.kind == "command":
        runtime: Any = CommandRuntime(resolved.config)
    else:
        runtime = LLMRuntime(
            settings,
            role=norm,
            node=node or norm,
            task_id=task_id,
            model_override=model_override,
        )
    info = {
        "role": norm,
        "configured": resolved.kind != "builtin",
        "source": "fallback" if resolved.fallback_reason else ("control_plane" if resolved.kind != "builtin" else "default"),
        "profile": resolved.profile,
        "fallback_reason": resolved.fallback_reason or None,
        **runtime.describe(),
    }
    return runtime, info


def get_agent_client(
    role: str,
    settings: Settings | None = None,
    *,
    task_id: str | None = None,
    node: str | None = None,
    model_override: str | None = None,
) -> RuntimeBackedAgentClient:
    """Resolve the per-role runtime and wrap it as an LLMClient-compatible facade."""
    settings = settings or get_settings()
    runtime, info = create_runtime(role, settings, task_id=task_id, node=node, model_override=model_override)
    fallback_runtime = None
    persisted_payload, _ = _active_runtime_payload(settings)
    if (
        str(getattr(runtime, "kind", "llm")) != "llm"
        and persisted_payload is not None
        and str(persisted_payload.get("fallback") or "builtin") == "builtin"
    ):
        fallback_runtime = LLMRuntime(
            settings,
            role=normalize_role(role),
            node=node or role,
            task_id=task_id,
            model_override=model_override,
        )
        info["fallback_runtime"] = "builtin"
    return RuntimeBackedAgentClient(
        role=normalize_role(role),
        settings=settings,
        runtime=runtime,
        runtime_info=info,
        task_id=task_id,
        node=node or role,
        model_override=model_override,
        fallback_runtime=fallback_runtime,
    )