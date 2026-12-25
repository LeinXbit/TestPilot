"""Writable system settings such as the host allowlist used by MCP base_url overrides."""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.config import Settings, get_settings
from backend.services.platform_config import (
    list_config_versions,
    load_active_payload,
    rollback_config_version,
    save_config_version,
)

_HOST_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,252}$")


class SystemSettingsInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    allowed_target_hosts: list[str] = Field(min_length=1, max_length=50)
    note: str = Field(default="", max_length=240)
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


class SystemRollbackInput(BaseModel):
    version: int = Field(ge=1)
    note: str = Field(default="", max_length=240)
    expected_version: int | None = Field(default=None, ge=0, exclude=True)


def _clean_hosts(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in values:
        host = str(raw or "").strip().lower()
        if not host:
            continue
        if not _HOST_RE.match(host):
            raise ValueError(f"非法主机名：{raw}")
        if host not in cleaned:
            cleaned.append(host)
    if not cleaned:
        raise ValueError("至少需要保留一个允许的主机名")
    return cleaned


def load_system_payload(settings: Settings) -> dict[str, Any]:
    payload, _ = load_active_payload("system")
    if isinstance(payload, dict) and isinstance(payload.get("allowed_target_hosts"), list):
        return payload
    return {"allowed_target_hosts": sorted(settings.allowed_hosts)}


def effective_allowed_hosts(settings: Settings) -> set[str]:
    if settings is not get_settings():
        return set(settings.allowed_hosts)
    try:
        payload, _ = load_active_payload("system")
    except Exception:  # noqa: BLE001
        payload = None
    if isinstance(payload, dict) and isinstance(payload.get("allowed_target_hosts"), list):
        return {str(h).strip().lower() for h in payload["allowed_target_hosts"] if str(h).strip()}
    return set(settings.allowed_hosts)


def describe_system_settings(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    payload = load_system_payload(settings)
    _, version = load_active_payload("system")
    return {
        "allowed_target_hosts": list(payload.get("allowed_target_hosts") or []),
        "env_default_hosts": sorted(settings.allowed_hosts),
        "persisted": bool(version),
        "version": version,
        "versions": list_config_versions("system"),
        "note": "该白名单仅约束外部 MCP 调用方通过 base_url 覆盖访问的主机；本地控制台接入测试目标不受此限制。",
    }


def save_system_settings(payload: SystemSettingsInput, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    hosts = _clean_hosts(payload.allowed_target_hosts)
    data = {"allowed_target_hosts": hosts}
    summary = "更新 MCP 允许目标主机" + (f"：{payload.note}" if payload.note else "")
    meta = save_config_version(
        "system",
        data,
        summary,
        expected_version=payload.expected_version,
    )
    return {"status": "ok", "allowed_target_hosts": hosts, "version": meta["version"]}


def rollback_system_settings(
    version: int,
    note: str = "",
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    try:
        meta = rollback_config_version(
            "system", int(version), note, expected_version=expected_version
        )
    except KeyError as exc:
        raise ValueError(f"系统配置 v{version} 不存在") from exc
    return {"status": "ok", **meta}