"""Writable, versioned Agent Runtime profile management and protocol testing."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from backend.agent_runtime.base import AGENT_TASK_PROTOCOL, AgentContext, AgentRuntimeError, AgentTask, RuntimeConfigurationError
from backend.agent_runtime.command import CommandRuntime, CommandRuntimeConfig
from backend.agent_runtime.registry import (
    describe_runtimes,
    load_runtime_payload,
    normalize_role,
)
from backend.config import Settings, get_settings
from backend.database.models import RuntimeTestRecord
from backend.database.session import session_scope
from backend.llm import AGENT_ROLES
from backend.llm.management import test_profile_connection
from backend.llm import ModelRegistry
from backend.services.platform_config import (
    list_config_versions,
    rollback_config_version,
    save_config_version,
    scrub_profile_secrets,
)

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_HIDDEN = "***"


class RuntimeProfileInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=40)
    kind: Literal["builtin", "command"] = "command"
    description: str = Field(default="", max_length=300)
    enabled: bool = True
    command: list[str] = Field(default_factory=list)
    args: list[str] = Field(default_factory=list)
    timeout_s: float = Field(default=180.0, ge=1.0, le=1800.0)
    env: dict[str, str] = Field(default_factory=dict)
    env_from: list[str] = Field(default_factory=list)
    max_output_bytes: int = Field(default=1_000_000, ge=4096, le=20_000_000)
    working_dir: str | None = Field(default=None, max_length=500)
    append_task_file: bool = True
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


class RuntimeConfigInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bindings: dict[str, str] = Field(default_factory=dict)
    fallback: Literal["builtin", "fail"] = "builtin"
    note: str = Field(default="", max_length=240)
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


class RuntimeTestInput(RuntimeProfileInput):
    name: str = "draft"


class RollbackInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: int = Field(ge=1)
    note: str = Field(default="", max_length=240)
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


class RuntimeProtocolProbe(BaseModel):
    ok: bool
    message: str = ""


def _masked_profile(name: str, profile: dict[str, Any]) -> dict[str, Any]:
    kind = str(profile.get("kind") or "builtin")
    data: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "description": str(profile.get("description") or ""),
        "enabled": bool(profile.get("enabled", True)),
    }
    if kind == "command":
        env = profile.get("env") or {}
        data.update(
            {
                "command": list(profile.get("command") or []),
                "args": list(profile.get("args") or []),
                "timeout_s": float(profile.get("timeout_s") or 180.0),
                "env": {str(k): _HIDDEN for k in env.keys()},
                "env_keys": sorted(str(k) for k in env.keys()),
                "env_from": list(profile.get("env_from") or []),
                "max_output_bytes": int(profile.get("max_output_bytes") or 1_000_000),
                "working_dir": profile.get("working_dir") or None,
                "append_task_file": bool(profile.get("append_task_file", True)),
            }
        )
    return data


def _validate_profile(name: str, data: dict[str, Any], existing: dict[str, Any] | None) -> dict[str, Any]:
    kind = str(data.get("kind") or "builtin")
    profile: dict[str, Any] = {
        "name": data.get("name") or name,
        "kind": kind,
        "description": str(data.get("description") or ""),
        "enabled": bool(data.get("enabled", True)),
    }
    if kind == "builtin":
        return profile
    if kind != "command":
        raise ValueError(f"不支持的 Runtime 类型：{kind}")
    old_env = dict((existing or {}).get("env") or {})
    incoming_env = data.get("env") or {}
    merged_env: dict[str, str] = {}
    for key, value in incoming_env.items():
        text = str(value)
        merged_env[str(key)] = old_env.get(str(key), "") if text == _HIDDEN else text
    raw = {
        k: v
        for k, v in data.items()
        if k in {"command", "args", "timeout_s", "working_dir", "append_task_file", "env_from", "max_output_bytes"}
    }
    raw["env"] = merged_env
    try:
        cfg = CommandRuntimeConfig.model_validate({"type": "command", **raw})
        # Enforce executable allowlist + working_dir boundary at save time, not only at run time.
        CommandRuntime({"type": "command", **cfg.model_dump(exclude={"type"})})
    except (ValidationError, RuntimeConfigurationError) as exc:
        raise ValueError(f"Runtime Profile 配置不合法：{exc}") from exc
    profile.update(
        {
            "command": cfg.command,
            "args": cfg.args,
            "timeout_s": cfg.timeout_s,
            "env": cfg.env,
            "env_from": cfg.env_from,
            "max_output_bytes": cfg.max_output_bytes,
            "working_dir": cfg.working_dir,
            "append_task_file": cfg.append_task_file,
        }
    )
    return profile


def _records(limit: int = 20) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.scalars(
            select(RuntimeTestRecord).order_by(RuntimeTestRecord.id.desc()).limit(max(1, min(limit, 100)))
        ).all()
        return [
            {
                "id": row.id,
                "profile": row.target_name,
                "kind": row.kind,
                "ok": bool(row.ok),
                "latency_ms": row.latency_ms,
                "message": row.message,
                "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
            }
            for row in rows
        ]


def describe_runtime_management(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    described = describe_runtimes(settings)
    payload = load_runtime_payload(settings)
    profiles = payload.get("profiles") or {}
    return {
        **described,
        "profiles": [_masked_profile(str(name), spec) for name, spec in profiles.items() if isinstance(spec, dict)],
        "bindings": {role: str((payload.get("bindings") or {}).get(role) or "builtin") for role in AGENT_ROLES},
        "fallback": str(payload.get("fallback") or "builtin"),
        "versions": list_config_versions("runtimes"),
        "test_records": _records(),
        "role_labels": AGENT_ROLES,
    }


def save_runtime_profile(payload: RuntimeProfileInput, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    name = payload.name.strip()
    if not _NAME_RE.match(name):
        raise ValueError("Runtime Profile 名称仅支持小写字母、数字、下划线和连字符")
    config = load_runtime_payload(settings)
    profiles = dict(config.get("profiles") or {})
    existing = dict(profiles.get(name) or {})
    data = payload.model_dump()
    if name == "builtin":
        data["kind"] = "builtin"
        data["enabled"] = True
    profile = _validate_profile(name, data, existing)
    profiles[name] = profile
    config["profiles"] = profiles
    executable = str(profile.get("command", [""])[0] if profile.get("command") else "")
    summary = (
        f"{'更新' if existing else '新增'} Runtime Profile：{name}"
        f"（可执行文件：{Path(executable).name or executable}，工作目录：{profile.get('working_dir') or '默认'}）"
    )
    meta = save_config_version(
        "runtimes",
        config,
        summary,
        expected_version=payload.expected_version,
    )
    return {"status": "ok", "profile": _masked_profile(name, profile), "version": meta["version"]}


def delete_runtime_profile(
    name: str,
    settings: Settings | None = None,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    if name == "builtin":
        raise ValueError("内置 Runtime 不可删除")
    config = load_runtime_payload(settings)
    profiles = dict(config.get("profiles") or {})
    if name not in profiles:
        raise KeyError(name)
    for role, bound in (config.get("bindings") or {}).items():
        if str(bound) == name:
            raise ValueError(f"该 Profile 仍绑定到角色 {role}，请先切换角色绑定")
    profiles.pop(name)
    config["profiles"] = profiles
    meta = save_config_version(
        "runtimes",
        config,
        f"删除 Runtime Profile：{name}",
        expected_version=expected_version,
    )
    scrubbed = scrub_profile_secrets("runtimes", name, ("env",))
    return {
        "status": "ok",
        "deleted": True,
        "name": name,
        "version": meta["version"],
        "secrets_scrubbed_versions": scrubbed,
    }


def save_runtime_config(payload: RuntimeConfigInput, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    config = load_runtime_payload(settings)
    profiles = dict(config.get("profiles") or {})
    clean_bindings: dict[str, str] = {}
    for role, profile_name in payload.bindings.items():
        if role not in AGENT_ROLES:
            raise ValueError(f"未知 Agent 角色：{role}")
        bound = str(profile_name or "builtin")
        if bound not in profiles:
            raise ValueError(f"角色 {role} 绑定的 Runtime Profile '{bound}' 不存在")
        clean_bindings[role] = bound
    config["bindings"] = clean_bindings
    config["fallback"] = payload.fallback
    summary = f"更新角色运行时绑定（降级策略：{payload.fallback}）" + (f"：{payload.note}" if payload.note else "")
    meta = save_config_version(
        "runtimes",
        config,
        summary,
        expected_version=payload.expected_version,
    )
    return {"status": "ok", "version": meta["version"], "bindings": clean_bindings, "fallback": payload.fallback}


def _persist_record(profile: str, kind: str, ok: bool, latency_ms: float, message: str) -> dict[str, Any]:
    with session_scope() as session:
        row = RuntimeTestRecord(
            target_name=profile[:120],
            kind=kind[:40],
            ok=ok,
            latency_ms=round(latency_ms, 1),
            message=message[:2000],
        )
        session.add(row)
        session.flush()
        return {
            "id": row.id,
            "profile": row.target_name,
            "kind": row.kind,
            "ok": ok,
            "latency_ms": round(latency_ms, 1),
            "message": message[:2000],
            "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
        }


def _probe_builtin(settings: Settings) -> tuple[bool, float, str, dict[str, Any]]:
    if settings.effective_llm_mode == "stub":
        return True, 0.0, "内置 Runtime 就绪（离线桩，仅用于自动化测试）", {"provider": "stub", "model": "stub"}
    registry = ModelRegistry(settings)
    default_ref = registry.default_ref()
    profile_name = default_ref.split(":", 1)[0]
    started = time.perf_counter()
    result = test_profile_connection(name=profile_name, settings=settings)
    elapsed = round((time.perf_counter() - started) * 1000, 1)
    ok = bool(result.get("ok"))
    message = str(result.get("detail") or "")
    return ok, elapsed, message, result


def test_runtime_profile(
    *,
    name: str | None = None,
    payload: RuntimeTestInput | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    config = load_runtime_payload(settings)
    profiles = config.get("profiles") or {}
    existing: dict[str, Any] = {}
    if name:
        if name not in profiles:
            return {"ok": False, "profile": name, "kind": "unknown", "latency_ms": 0.0, "detail": f"Runtime Profile {name} 不存在"}
        existing = dict(profiles[name])
    if payload is not None:
        data = payload.model_dump()
        profile_name = name or payload.name
        try:
            profile = _validate_profile(profile_name, data, existing)
        except ValueError as exc:
            return {"ok": False, "profile": profile_name, "kind": data.get("kind", "command"), "latency_ms": 0.0, "detail": str(exc)}
        if not name and profile_name == "builtin":
            profile["kind"] = "builtin"
        if profile.get("kind") == "command" and not name:
            # Defense in depth: arbitrary commands must be saved through the authenticated
            # control plane first; inline HTTP testing of unsaved command profiles is forbidden.
            raise PermissionError("外部命令 Runtime 不支持未保存的内联协议测试；请先保存 Profile，再在列表中执行协议测试")
    else:
        profile_name = name or "builtin"
        profile = existing or {"name": "builtin", "kind": "builtin"}
    kind = str(profile.get("kind") or "builtin")
    if kind == "builtin":
        ok, elapsed, message, details = _probe_builtin(settings)
        record = _persist_record(profile_name, kind, ok, elapsed, message)
        return {
            "ok": ok,
            "profile": profile_name,
            "kind": kind,
            "latency_ms": elapsed,
            "detail": message,
            "probe": "builtin_model_connection",
            "details": details,
            "record": record,
        }
    started = time.perf_counter()
    ok = False
    message = ""
    details: dict[str, Any] = {}
    try:
        runtime = CommandRuntime({"type": "command", **{k: v for k, v in profile.items() if k in {"command", "args", "timeout_s", "env", "env_from", "max_output_bytes", "working_dir", "append_task_file"}}})
        task = AgentTask(
            role="protocol_test",
            node="protocol_test",
            system_prompt='协议握手测试：请仅输出 JSON 对象 {"ok": true, "message": "pong"}。',
            context={"purpose": "protocol_handshake", "expected": {"ok": True, "message": "pong"}},
            schema_name="RuntimeProtocolProbe",
            json_schema=RuntimeProtocolProbe.model_json_schema(),
        )
        ctx = AgentContext(task_id=None, role="protocol_test", node="protocol_test", attempt=1, metadata={"purpose": "protocol_handshake"})
        result = runtime.execute(task, ctx)
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        data = result.data if isinstance(result.data, dict) else {}
        probe = RuntimeProtocolProbe.model_validate(data)
        ok = bool(probe.ok)
        message = f"协议握手成功：{probe.message or 'pong'}" if ok else "Runtime 返回 ok=false"
        details = {"runtime": runtime.name, "latency_ms": elapsed, "raw_chars": len(result.raw or "")}
    except (AgentRuntimeError, ValidationError, ValueError) as exc:
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        message = f"协议测试失败：{str(exc)[:800]}"
    except Exception as exc:  # noqa: BLE001
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        message = f"协议测试失败：{type(exc).__name__}: {str(exc)[:500]}"
    record = _persist_record(profile_name, kind, ok, elapsed, message)
    return {
        "ok": ok,
        "profile": profile_name,
        "kind": kind,
        "latency_ms": elapsed,
        "detail": message,
        "probe": "command_protocol_v1",
        "contract": AGENT_TASK_PROTOCOL,
        "details": details,
        "record": record,
    }


def rollback_runtimes(
    version: int,
    note: str = "",
    settings: Settings | None = None,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    try:
        meta = rollback_config_version(
            "runtimes", int(version), note, expected_version=expected_version
        )
    except KeyError as exc:
        raise ValueError(f"Runtime 配置 v{version} 不存在") from exc
    return {"status": "ok", **meta}


def runtime_records(limit: int = 30) -> list[dict[str, Any]]:
    return _records(limit)