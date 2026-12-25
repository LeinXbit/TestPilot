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


def normalize_role(role: str) -> str:
    text = str(role or "").strip()
    short = text[:-6] if text.endswith("_agent") else text
    if short not in AGENT_ROLES:
        raise RuntimeConfigurationError(f"unknown agent role: {role}")
    return short


def parse_runtime_config(settings: Settings) -> dict[str, dict[str, Any]]:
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


def resolve_runtime(role: str, settings: Settings | None = None) -> ResolvedRuntime:
    settings = settings or get_settings()
    norm = normalize_role(role)
    overrides = parse_runtime_config(settings)
    spec = overrides.get(norm, {"type": "builtin"})
    if str(spec.get("type")) == "builtin":
        return ResolvedRuntime(role=norm, kind="builtin", name="builtin", config={})
    runtime = CommandRuntime(spec)
    return ResolvedRuntime(role=norm, kind="command", name=runtime.name, config=dict(spec))


def describe_runtimes(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    info: dict[str, Any] = {
        "override_env": "AGENT_RUNTIMES_JSON",
        "contract": "testpilot.agent.v1",
        "roles": {},
        "deterministic_components": DETERMINISTIC_COMPONENTS,
        "notes": [
            "Built-in runtime keeps existing Ollama / OpenAI-compatible / per-agent model routing.",
            "Only reasoning roles can be replaced; validator, executor, dedup and human approval stay deterministic.",
            "External command runtime is configured locally via AGENT_RUNTIMES_JSON and is never accepted from external clients.",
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
                info["roles"][role] = {"role": role, "configured": False, "source": "default", **desc}
            else:
                runtime = CommandRuntime(resolved.config)
                info["roles"][role] = {
                    "role": role,
                    "configured": True,
                    "source": "agent_runtimes",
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
    info = {"role": norm, "configured": resolved.kind != "builtin", "source": "agent_runtimes" if resolved.kind != "builtin" else "default", **runtime.describe()}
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
    return RuntimeBackedAgentClient(
        role=normalize_role(role),
        settings=settings,
        runtime=runtime,
        runtime_info=info,
        task_id=task_id,
        node=node or role,
        model_override=model_override,
    )