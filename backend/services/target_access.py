"""Unified target resolution and authorization gate.

All task creation paths (REST, MCP, CLI, workflow) resolve their target through
``resolve_task_target`` and every execution path re-checks authorization through
``resolve_execution_adapter`` before any outbound HTTP request is issued.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.config import Settings, get_settings
from backend.security.network import (
    NetworkPolicyError,
    build_scope,
    host_in_allowlist,
    inspect_url,
    parse_http_url,
    scope_matches_url,
)


class TargetAccessError(ValueError):
    """Raised when a target is missing, unauthorized, conflicting or out of scope."""


@dataclass
class ResolvedTaskTarget:
    adapter_key: str
    adapter: Any
    target_id: str | None
    base_url: str
    configured: bool
    authorized: bool
    scope: dict[str, Any] | None


def effective_allowlist(settings: Settings) -> set[str]:
    try:
        from backend.services.system_config import effective_allowed_hosts

        return set(effective_allowed_hosts(settings))
    except Exception:  # noqa: BLE001
        return set(settings.allowed_hosts)


def normalize_base_url(value: str, *, label: str = "base_url") -> str:
    try:
        parsed = parse_http_url(value, label=label)
    except NetworkPolicyError as exc:
        raise TargetAccessError(str(exc)) from exc
    if parsed.path not in {"", "/"}:
        # Path prefixes are allowed (e.g. https://host/api), just normalize trailing slash.
        pass
    return parsed.normalized


def validate_target_url(value: str, settings: Settings, *, label: str = "base_url") -> str:
    """Syntax + special-address validation for a configured target base URL."""
    normalized = normalize_base_url(value, label=label)
    try:
        inspect_url(normalized, allow_special=settings.target_allow_special_ips, label=label)
    except NetworkPolicyError as exc:
        raise TargetAccessError(str(exc)) from exc
    return normalized


def authorize_scope(base_url: str, settings: Settings) -> dict[str, Any]:
    try:
        return build_scope(base_url, allow_special=settings.target_allow_special_ips)
    except NetworkPolicyError as exc:
        raise TargetAccessError(f"无法建立目标授权范围：{exc}") from exc


def _configured_raw(target_id: str, settings: Settings) -> dict[str, Any]:
    from backend.services.targets import get_target

    raw = get_target(target_id, settings, raw=True)
    if raw is None:
        raise TargetAccessError(f"configured target not found: {target_id}")
    return raw


def _scope_for_raw(raw: dict[str, Any], settings: Settings) -> dict[str, Any] | None:
    scope = raw.get("authorized_scope")
    if isinstance(scope, dict) and scope.get("resolved_ips"):
        return scope
    # Legacy rows authorized before scope pinning existed: derive a live scope.  The next
    # explicit authorization update persists it; execution still enforces special-IP rules.
    return None


def _verify_configured(raw: dict[str, Any], base_url: str, settings: Settings) -> dict[str, Any] | None:
    if not raw.get("authorized"):
        raise TargetAccessError(f"target {raw.get('id')} 尚未授权，请先在测试目标中确认授权")
    scope = _scope_for_raw(raw, settings)
    if scope is not None:
        ok, reason = scope_matches_url(scope, base_url, allow_special=settings.target_allow_special_ips)
        if not ok:
            raise TargetAccessError(reason)
    else:
        try:
            parsed, _ = inspect_url(base_url, allow_special=settings.target_allow_special_ips, label="base_url")
        except NetworkPolicyError as exc:
            raise TargetAccessError(str(exc)) from exc
        expected = parse_http_url(str(raw.get("base_url") or ""), label="base_url")
        if parsed.origin != expected.origin:
            raise TargetAccessError("目标地址与已保存的授权地址（Scheme/Host/Port）不一致")
    return scope


def verify_configured_target(raw: dict[str, Any], base_url: str, settings: Settings) -> dict[str, Any] | None:
    """Public wrapper used by the Environment Inspector."""
    return _verify_configured(raw, base_url, settings)


def _builtin_adapter(key: str, settings: Settings) -> Any:
    from backend.targets import get_adapter

    try:
        return get_adapter(key, settings)
    except ValueError as exc:
        raise TargetAccessError(str(exc)) from exc


def _verify_builtin_base(adapter: Any, base_url: str, settings: Settings) -> None:
    default = normalize_base_url(str(adapter.default_base_url or ""), label="内置目标地址")
    candidate = normalize_base_url(base_url, label="base_url")
    p_default = parse_http_url(default)
    p_candidate = parse_http_url(candidate)
    if p_default.origin != p_candidate.origin:
        raise TargetAccessError(
            f"base_url is not allowed for built-in target {adapter.key}: 只允许访问其配置地址 {default}，实际传入 {candidate}；"
            "如需访问其他主机或端口，请显式接入并授权一个配置目标（target_id / tgt:<id>）"
        )
    try:
        inspect_url(candidate, allow_special=settings.target_allow_special_ips, label="base_url")
    except NetworkPolicyError as exc:
        raise TargetAccessError(str(exc)) from exc


def resolve_task_target(
    *,
    target_key: str | None = None,
    target_id: str | None = None,
    target_base_url: str | None = None,
    settings: Settings | None = None,
) -> ResolvedTaskTarget:
    """Resolve a unique, authorized target for task creation (single gate for all entrypoints)."""
    settings = settings or get_settings()
    key = (target_key or "").strip() or None
    tid = (target_id or "").strip() or None
    supplied_base = (target_base_url or "").strip().rstrip("/") or None

    if tid and key:
        if key.startswith("tgt:"):
            if key.split(":", 1)[1] != tid:
                raise TargetAccessError("target_id 与 target_key 指向不同的测试目标，请只提供一个或保持二者一致")
        else:
            raise TargetAccessError("target_id 与内置 target_key 冲突，请只提供一个测试目标")

    configured_id: str | None = tid
    if key and key.startswith("tgt:"):
        configured_id = configured_id or key.split(":", 1)[1]

    if configured_id:
        raw = _configured_raw(configured_id, settings)
        saved_base = normalize_base_url(str(raw.get("base_url") or ""), label="base_url")
        base_url = normalize_base_url(supplied_base, label="base_url") if supplied_base else saved_base
        if parse_http_url(base_url).origin != parse_http_url(saved_base).origin:
            raise TargetAccessError("传入的 base_url 与已授权目标的 Scheme/Host/Port 不一致")
        scope = _verify_configured(raw, base_url, settings)
        from backend.targets.configurable import build_configured_adapter

        adapter_key = f"tgt:{configured_id}"
        adapter = build_configured_adapter({**raw, "adapter_key": adapter_key, "base_url": base_url})
        return ResolvedTaskTarget(
            adapter_key=adapter_key,
            adapter=adapter,
            target_id=configured_id,
            base_url=base_url,
            configured=True,
            authorized=True,
            scope=scope,
        )

    if key:
        from backend.targets.base import _adapter_registry

        if key not in _adapter_registry:
            raise TargetAccessError(f"unknown target adapter: {key}")
        adapter = _builtin_adapter(key, settings)
        base_url = normalize_base_url(supplied_base or str(adapter.default_base_url), label="base_url")
        _verify_builtin_base(adapter, base_url, settings)
        return ResolvedTaskTarget(
            adapter_key=adapter.key,
            adapter=adapter,
            target_id=None,
            base_url=base_url,
            configured=False,
            authorized=True,
            scope=None,
        )

    # No explicit adapter key/id: only an exact match to a built-in configured address is
    # accepted.  Arbitrary base_url values never silently pick an adapter.
    if not supplied_base:
        raise TargetAccessError("请显式选择测试目标（已授权的 target_id / tgt:<id>、内置示例 target_key 或匹配内置地址的 base_url）")
    from backend.targets.base import _adapter_registry

    candidate = normalize_base_url(supplied_base, label="base_url")
    for builtin_key in ("mock_shop", "gin_vue_admin"):
        adapter = _adapter_registry.get(builtin_key)
        if adapter is None:
            continue
        default = normalize_base_url(str(adapter.default_base_url), label="内置目标地址")
        if parse_http_url(candidate).origin == parse_http_url(default).origin:
            _verify_builtin_base(adapter, candidate, settings)
            return ResolvedTaskTarget(
                adapter_key=adapter.key,
                adapter=adapter,
                target_id=None,
                base_url=candidate,
                configured=False,
                authorized=True,
                scope=None,
            )
    raise TargetAccessError("使用自定义 base_url 时必须同时提供已授权的 target_id / tgt:<id>，避免绕过授权")


def resolve_execution_adapter(
    target_key: str,
    target_base_url: str,
    settings: Settings | None = None,
) -> tuple[Any, str]:
    """Re-check authorization immediately before execution; returns (adapter, base_url)."""
    settings = settings or get_settings()
    key = (target_key or "").strip()
    base_url = normalize_base_url(target_base_url, label="target_base_url")
    if key.startswith("tgt:"):
        target_id = key.split(":", 1)[1]
        raw = _configured_raw(target_id, settings)
        saved_base = normalize_base_url(str(raw.get("base_url") or ""), label="base_url")
        if parse_http_url(saved_base).origin != parse_http_url(base_url).origin:
            raise TargetAccessError("任务目标地址与已授权目标的 Scheme/Host/Port 不一致")
        _verify_configured(raw, base_url, settings)
        from backend.targets.configurable import build_configured_adapter

        return build_configured_adapter({**raw, "adapter_key": key, "base_url": base_url}), base_url
    if not key:
        raise TargetAccessError("缺少测试目标标识，禁止执行")
    adapter = _builtin_adapter(key, settings)
    _verify_builtin_base(adapter, base_url, settings)
    return adapter, base_url


def is_target_allowed(
    target_base_url: str,
    settings: Settings | None = None,
    target_key: str | None = None,
) -> bool:
    """Boolean compatibility helper used by legacy integrations."""
    settings = settings or get_settings()
    try:
        if target_key and str(target_key).startswith("tgt:"):
            target_id = str(target_key).split(":", 1)[1]
            raw = _configured_raw(target_id, settings)
            if not raw.get("authorized"):
                return False
            saved = normalize_base_url(str(raw.get("base_url") or ""), label="base_url")
            candidate = normalize_base_url(target_base_url, label="base_url")
            if parse_http_url(saved).origin != parse_http_url(candidate).origin:
                return False
            _verify_configured(raw, candidate, settings)
            return True
        parsed = parse_http_url(target_base_url, label="base_url")
        if not host_in_allowlist(parsed, effective_allowlist(settings)):
            return False
        inspect_url(target_base_url, allow_special=settings.target_allow_special_ips, label="base_url")
        return True
    except (TargetAccessError, NetworkPolicyError, ValueError):
        return False


def validate_mcp_base_url(base_url: str, settings: Settings | None = None) -> str:
    """Validate an external MCP override URL against explicit allowed hosts + IP policy."""
    settings = settings or get_settings()
    try:
        parsed, _ = inspect_url(base_url, allow_special=settings.target_allow_special_ips, label="base_url")
    except NetworkPolicyError as exc:
        raise TargetAccessError(str(exc)) from exc
    if not host_in_allowlist(parsed, effective_allowlist(settings)):
        raise TargetAccessError(
            f"base_url host is not allowed for this integration: {base_url}. "
            "Use a configured authorized target_id or an explicitly allowed host."
        )
    return parsed.normalized