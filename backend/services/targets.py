"""Target Manager: CRUD for TestTarget rows, adapter resolution and Environment Inspector."""
from __future__ import annotations

import socket
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

from backend.config import Settings, get_settings
from backend.database.models import TestTarget
from backend.database.session import session_scope
from backend.schemas.target import TargetCreate, TargetUpdate
from backend.security.network import NetworkPolicyError, inspect_url, parse_http_url
from backend.security.redaction import is_sensitive_key, mask_mapping, merge_masked_mapping
from backend.security.secrets import decrypt_sensitive, encrypt_sensitive
from backend.services.target_access import (
    TargetAccessError,
    authorize_scope,
    is_target_allowed,
    validate_target_url,
    verify_configured_target,
)
from backend.targets.configurable import ConfigurableHttpAdapter, build_configured_adapter, load_openapi_document, parse_openapi_endpoints

SECRET_KEYS = {"token", "api_key", "password"}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _mask_auth(config: dict[str, Any]) -> dict[str, Any]:
    return mask_mapping(config)


def _has_credentials(auth_config: dict[str, Any]) -> bool:
    return any(bool(v) and (is_sensitive_key(k) or k in SECRET_KEYS) for k, v in (auth_config or {}).items())


def _merge_auth_config(incoming: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
    return merge_masked_mapping(incoming, existing)


def _stored_auth(row: TestTarget) -> dict[str, Any]:
    return dict(decrypt_sensitive(dict(row.auth_config_json or {})))


def _stored_headers(row: TestTarget) -> dict[str, Any]:
    return dict(decrypt_sensitive(dict(row.headers_json or {})))


def serialize_target(row: TestTarget) -> dict[str, Any]:
    auth_config = _stored_auth(row)
    headers = _stored_headers(row)
    adapter_key = f"tgt:{row.id}"
    return {
        "id": row.id,
        "adapter_key": adapter_key,
        "name": row.name,
        "adapter_type": row.adapter_type,
        "base_url": row.base_url,
        "spec_url": row.spec_url,
        "auth_type": row.auth_type,
        "auth_config": _mask_auth(auth_config),
        "has_credentials": _has_credentials(auth_config),
        "headers": mask_mapping(headers),
        "endpoints": list(row.endpoints_json or []),
        "endpoint_count": len(row.endpoints_json or []),
        "description": row.description,
        "environment": row.environment,
        "timeout_s": row.timeout_s,
        "allow_write": row.allow_write,
        "authorized": row.authorized,
        "authorized_scope": dict(row.authorized_scope_json) if getattr(row, "authorized_scope_json", None) else None,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "kind": "configured",
    }


def _validate_base_url(base_url: str, settings: Settings) -> str:
    try:
        return validate_target_url(base_url, settings)
    except TargetAccessError as exc:
        raise ValueError(str(exc)) from exc


def create_target(payload: TargetCreate, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    base_url = _validate_base_url(payload.base_url, settings)
    endpoints = [e.model_dump() for e in payload.endpoints] if payload.endpoints else []
    spec_url = (payload.spec_url or "").strip() or None
    if payload.adapter_type == "openapi":
        if not spec_url:
            raise ValueError("OpenAPI 目标必须提供 spec_url（本地 OpenAPI JSON/YAML 路径或 URL）")
        doc = load_openapi_document(spec_url, settings, timeout_s=payload.timeout_s, target_base_url=base_url)
        endpoints = parse_openapi_endpoints(doc, allow_write=payload.allow_write)
        if not endpoints:
            raise ValueError("OpenAPI 文档中没有可导入的接口")
    elif not endpoints:
        raise ValueError("HTTP 目标至少需要配置一个接口（method + path）")
    for ep in endpoints:
        method = str(ep.get("method") or "GET").upper()
        path = str(ep.get("path") or "")
        if not path.startswith("/"):
            raise ValueError(f"接口路径必须以 / 开头：{path}")
        ep["method"] = method
        ep["path"] = path
    scope: dict[str, Any] | None = None
    if payload.authorized:
        try:
            scope = authorize_scope(base_url, settings)
        except TargetAccessError as exc:
            raise ValueError(str(exc)) from exc
    with session_scope() as session:
        row = TestTarget(
            id=str(uuid.uuid4()),
            name=payload.name.strip(),
            adapter_type=payload.adapter_type,
            base_url=base_url,
            spec_url=spec_url,
            auth_type=payload.auth_type,
            auth_config_json=encrypt_sensitive(dict(payload.auth_config or {})),
            headers_json=encrypt_sensitive(dict(payload.headers or {})),
            endpoints_json=endpoints,
            description=payload.description or "",
            environment=payload.environment,
            timeout_s=payload.timeout_s,
            allow_write=payload.allow_write,
            authorized=payload.authorized,
            authorized_scope_json=scope,
        )
        session.add(row)
        session.flush()
        return serialize_target(row)


def list_targets(settings: Settings | None = None) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.scalars(select(TestTarget).order_by(TestTarget.created_at.desc())).all()
        return [serialize_target(row) for row in rows]


def get_target(target_id: str, settings: Settings | None = None, *, raw: bool = False) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.get(TestTarget, target_id)
        if row is None:
            return None
        if raw:
            data = serialize_target(row)
            # Unmasked values for adapter resolution only; never returned by HTTP handlers.
            data["auth_config"] = _stored_auth(row)
            data["headers"] = _stored_headers(row)
            data["authorized_scope"] = dict(row.authorized_scope_json) if row.authorized_scope_json else None
            return data
        return serialize_target(row)


def update_target(target_id: str, payload: TargetUpdate, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        row = session.get(TestTarget, target_id)
        if row is None:
            raise KeyError(target_id)
        data = payload.model_dump(exclude_unset=True)
        base_changed = bool("base_url" in data and data["base_url"])
        auth_requested = data.get("authorized") if "authorized" in data else None
        if base_changed:
            row.base_url = _validate_base_url(str(data["base_url"]), settings)
            # Changing the destination invalidates prior authorization unless the same update
            # explicitly re-authorizes the new destination.
            if auth_requested is None:
                row.authorized = False
                row.authorized_scope_json = None
        if "name" in data and data["name"]:
            row.name = str(data["name"]).strip()
        if "adapter_type" in data and data["adapter_type"]:
            row.adapter_type = str(data["adapter_type"])
        if "spec_url" in data:
            row.spec_url = (str(data["spec_url"]).strip() or None) if data["spec_url"] is not None else None
        if "auth_type" in data and data["auth_type"]:
            row.auth_type = str(data["auth_type"])
        if "auth_config" in data and data["auth_config"] is not None:
            merged_auth = _merge_auth_config(dict(data["auth_config"]), _stored_auth(row))
            row.auth_config_json = encrypt_sensitive(merged_auth)
        if "headers" in data and data["headers"] is not None:
            merged_headers = merge_masked_mapping(dict(data["headers"]), _stored_headers(row))
            row.headers_json = encrypt_sensitive(merged_headers)
        if "description" in data and data["description"] is not None:
            row.description = str(data["description"])
        if "environment" in data and data["environment"]:
            row.environment = str(data["environment"])
        if "timeout_s" in data and data["timeout_s"] is not None:
            row.timeout_s = float(data["timeout_s"])
        if "allow_write" in data and data["allow_write"] is not None:
            row.allow_write = bool(data["allow_write"])
        if "authorized" in data and data["authorized"] is not None:
            row.authorized = bool(data["authorized"])
        if data.get("endpoints") is not None:
            row.endpoints_json = [e.model_dump() if hasattr(e, "model_dump") else dict(e) for e in data["endpoints"]]
        if row.authorized:
            if base_changed or auth_requested is True or not row.authorized_scope_json:
                try:
                    row.authorized_scope_json = authorize_scope(row.base_url, settings)
                except TargetAccessError as exc:
                    raise ValueError(str(exc)) from exc
        else:
            row.authorized_scope_json = None
        # Re-import OpenAPI spec whenever type/spec/write scope changes.
        if row.adapter_type == "openapi" and ({"spec_url", "adapter_type", "allow_write"} & set(data.keys())):
            doc = load_openapi_document(
                str(row.spec_url or ""),
                settings,
                timeout_s=float(row.timeout_s or 10),
                target_base_url=row.base_url,
            )
            row.endpoints_json = parse_openapi_endpoints(doc, allow_write=row.allow_write)
        if row.adapter_type == "http" and not (row.endpoints_json or []):
            raise ValueError("HTTP 目标至少需要配置一个接口")
        session.flush()
        return serialize_target(row)


def delete_target(target_id: str) -> bool:
    with session_scope() as session:
        row = session.get(TestTarget, target_id)
        if row is None:
            return False
        session.delete(row)
        return True


# ------------------------------------------------------------------ adapter resolution
def resolve_configured_adapter(key: str, settings: Settings | None = None) -> ConfigurableHttpAdapter | None:
    if not key or not key.startswith("tgt:"):
        return None
    target_id = key.split(":", 1)[1]
    raw = get_target(target_id, settings, raw=True)
    if raw is None:
        return None
    raw["adapter_key"] = key
    return build_configured_adapter(raw)


def target_adapter_public(raw: dict[str, Any], settings: Settings) -> ConfigurableHttpAdapter:
    return build_configured_adapter(raw)


def is_host_allowed(target_base_url: str, settings: Settings, target_key: str | None = None) -> bool:
    """Check explicit host allowlist or a user-authorized configured target (scheme/host/port/IP)."""
    return is_target_allowed(target_base_url, settings, target_key)


# ------------------------------------------------------------------ Environment Inspector
def _check(check_id: str, label: str, status: str, detail: str = "", blocking: bool = True) -> dict[str, Any]:
    return {"id": check_id, "label": label, "status": status, "detail": detail, "blocking": blocking}


def _reachability(base_url: str, timeout_s: float, settings: Settings | None = None) -> tuple[bool, str]:
    settings = settings or get_settings()
    try:
        inspect_url(base_url, allow_special=settings.target_allow_special_ips, label="base_url")
    except NetworkPolicyError as exc:
        return False, f"网络策略拒绝：{exc}"
    try:
        # Never follow redirects: an authorized target must not bounce probes elsewhere.
        with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
            response = client.get(base_url)
        if 300 <= response.status_code < 400:
            return True, f"HTTP {response.status_code}（重定向被安全策略阻止，未跟随）"
        return True, f"HTTP {response.status_code}（服务可访问）"
    except Exception as exc:  # noqa: BLE001
        try:
            parsed = parse_http_url(base_url)
            with socket.create_connection((parsed.host, parsed.port), timeout=min(timeout_s, 3.0)):
                return True, "TCP 端口可连接（HTTP 探测失败，可能仅允许特定路径）"
        except Exception:
            return False, f"无法连接：{type(exc).__name__}: {str(exc)[:160]}"


def _redis_reachable(redis_url: str) -> tuple[bool, str]:
    try:
        parsed = urlparse(redis_url or "")
        with socket.create_connection((parsed.hostname or "127.0.0.1", int(parsed.port or 6379)), timeout=1.5) as sock:
            sock.sendall(b"*1\r\n$4\r\nPING\r\n")
            data = sock.recv(64)
            if b"PONG" in data:
                return True, "Redis PING 成功"
            return False, f"Redis 响应异常：{data[:40]!r}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Redis 不可达：{str(exc)[:120]}"


def inspect_target(target_key: str, settings: Settings | None = None) -> dict[str, Any]:
    """Run pre-flight Environment Readiness checks for a configured target or builtin adapter."""
    settings = settings or get_settings()
    checks: list[dict[str, Any]] = []
    raw = get_target(target_key, settings, raw=True) if not target_key.startswith(("tgt:", "gin_vue_admin", "mock_shop")) else None
    if target_key.startswith("tgt:"):
        raw = get_target(target_key.split(":", 1)[1], settings, raw=True)
    elif target_key not in {"gin_vue_admin", "mock_shop"}:
        raw = get_target(target_key, settings, raw=True)

    if raw is not None:
        target_id = raw["id"]
        name = raw["name"]
        base_url = str(raw["base_url"])
        adapter: Any = build_configured_adapter({**raw, "adapter_key": f"tgt:{target_id}"})
        authorized = bool(raw.get("authorized"))
        environment = str(raw.get("environment") or "development")
        allow_write = bool(raw.get("allow_write"))
        auth_type = str(raw.get("auth_type") or "none")
        timeout_s = float(raw.get("timeout_s") or 10)
        checks.append(_check("authorization", "目标授权", "pass" if authorized else "fail", "用户已确认测试目标与范围" if authorized else "目标尚未明确授权，禁止启动测试"))
        scope_ok = False
        if authorized:
            try:
                verify_configured_target(raw, base_url, settings)
                scope_ok = True
                checks.append(_check("access_scope", "目标访问范围", "pass", "Scheme / Host / Port / Resolved IP 与授权范围一致，重定向不跟随"))
            except (TargetAccessError, ValueError) as exc:
                checks.append(_check("access_scope", "目标访问范围", "fail", str(exc)[:240]))
        if authorized and scope_ok:
            reachable, detail = _reachability(base_url, timeout_s, settings)
            checks.append(_check("connectivity", "目标服务连接", "pass" if reachable else "fail", detail))
            try:
                endpoints = adapter.endpoints(settings)
                checks.append(_check("discovery", "接口发现", "pass" if endpoints else "fail", f"发现 {len(endpoints)} 个接口（{raw.get('adapter_type')}）"))
            except Exception as exc:  # noqa: BLE001
                checks.append(_check("discovery", "接口发现", "fail", str(exc)[:200]))
            if raw.get("adapter_type") == "openapi":
                try:
                    doc = load_openapi_document(str(raw.get("spec_url") or ""), settings, timeout_s=timeout_s, target_base_url=base_url)
                    ops = sum(1 for item in (doc.get("paths") or {}).values() if isinstance(item, dict) for m in item if m.lower() in {"get", "post", "put", "patch", "delete"})
                    checks.append(_check("openapi", "OpenAPI 文档解析", "pass", f"解析成功，共 {ops} 个操作"))
                except Exception as exc:  # noqa: BLE001
                    checks.append(_check("openapi", "OpenAPI 文档解析", "fail", str(exc)[:200]))
            if auth_type == "none":
                checks.append(_check("auth", "身份认证", "pass", "目标声明无需鉴权"))
            else:
                configured = any(bool(raw.get("auth_config", {}).get(k)) for k in SECRET_KEYS)
                checks.append(_check("auth", "身份认证", "pass" if configured else "fail", "鉴权凭据已配置（执行器准备夹具时使用）" if configured else f"auth_type={auth_type} 但未配置凭据"))
        checks.append(_check("safety", "测试范围与写操作", "fail" if (environment == "production" and allow_write) else ("warn" if allow_write else "pass"), "生产环境禁止写操作" if (environment == "production" and allow_write) else ("已允许写操作（请谨慎）" if allow_write else "只读/安全探测模式"), blocking=environment == "production" and allow_write))
    else:
        key = target_key or "mock_shop"
        base_url = settings.gin_vue_admin_base_url if key == "gin_vue_admin" else settings.mock_api_base_url
        name = "Gin-Vue-Admin" if key == "gin_vue_admin" else "Mock Shop"
        checks.append(_check("authorization", "目标授权", "pass", "内置本地开发目标，已由本地配置授权"))
        builtin_ok = True
        try:
            from backend.services.target_access import _verify_builtin_base
            from backend.targets import get_adapter as _get_builtin_adapter

            builtin_adapter = _get_builtin_adapter(key, settings)
            _verify_builtin_base(builtin_adapter, base_url, settings)
            checks.append(_check("access_scope", "目标访问范围", "pass", "内置目标地址与本地配置一致"))
        except Exception as exc:  # noqa: BLE001
            builtin_ok = False
            checks.append(_check("access_scope", "目标访问范围", "fail", str(exc)[:240]))
        if builtin_ok:
            reachable, detail = _reachability(base_url, 8.0, settings)
            checks.append(_check("connectivity", "目标服务连接", "pass" if reachable else "fail", detail))
            try:
                from backend.targets import get_adapter

                adapter = get_adapter(key, settings)
                endpoints = adapter.endpoints(settings)
                checks.append(_check("discovery", "接口发现", "pass" if endpoints else "fail", f"发现 {len(endpoints)} 个接口"))
                discovery = adapter.discover(settings)
                if discovery.get("available"):
                    checks.append(_check("openapi", "OpenAPI/Swagger 校验", "pass", f"已校验 {len(discovery.get('verified') or [])} 个端点，missing={len(discovery.get('missing') or [])}"))
                else:
                    checks.append(_check("openapi", "OpenAPI/Swagger 校验", "warn", str(discovery.get("error") or "使用静态接口目录"), blocking=False))
                if key == "gin_vue_admin":
                    try:
                        fixtures = adapter.prepare_fixtures(base_url, settings)
                        checks.append(_check("auth", "身份认证", "pass" if fixtures.get("token:admin") else "fail", "管理员预登录成功，验证码夹具就绪" if fixtures.get("token:admin") else "未获得管理员 token"))
                    except Exception as exc:  # noqa: BLE001
                        checks.append(_check("auth", "身份认证", "fail", str(exc)[:200]))
                    ok, redis_detail = _redis_reachable(settings.redis_url)
                    checks.append(_check("dependencies", "依赖服务（Redis 缓存）", "pass" if ok else "warn", redis_detail, blocking=False))
                else:
                    checks.append(_check("auth", "身份认证", "pass", "Mock Shop 使用内置夹具账号"))
                checks.append(_check("safety", "测试范围与写操作", "pass", "仅本地 Mock/开发目标，写操作受夹具白名单约束"))
            except Exception as exc:  # noqa: BLE001
                checks.append(_check("adapter", "适配器准备", "fail", str(exc)[:200]))

    ready = not any(c["status"] == "fail" and c.get("blocking", True) for c in checks)
    return {
        "target_key": target_key,
        "target_id": raw["id"] if raw is not None else None,
        "name": name,
        "base_url": base_url,
        "ready": ready,
        "checks": checks,
        "blocking_reasons": [f"{c['label']}：{c['detail']}" for c in checks if c["status"] == "fail" and c.get("blocking", True)],
        "checked_at": _iso(datetime.now(timezone.utc).replace(tzinfo=None)),
    }