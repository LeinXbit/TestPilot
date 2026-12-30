"""Environment Inspector: pre-flight readiness checks for configured/builtin targets."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from backend.config import Settings, get_settings
from backend.services.target_access import TargetAccessError, verify_configured_target
from backend.targets.configurable import build_configured_adapter, load_openapi_document, load_postman_document, parse_postman_endpoints

SECRET_KEYS = {"token", "api_key", "password"}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _check(check_id: str, label: str, status: str, detail: str = "", blocking: bool = True) -> dict[str, Any]:
    return {"id": check_id, "label": label, "status": status, "detail": detail, "blocking": blocking}


def inspect_target(
    target_key: str,
    settings: Settings | None = None,
    *,
    get_target: Callable[..., dict[str, Any] | None],
    adapter_public: Callable[[dict[str, Any], Settings], Any],
    reachability: Callable[[str, float, Settings], tuple[bool, str]],
    redis_reachable: Callable[[str], tuple[bool, str]],
) -> dict[str, Any]:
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
        adapter: Any = adapter_public({**raw, "adapter_key": f"tgt:{target_id}"}, settings)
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
            reachable, detail = reachability(base_url, timeout_s, settings)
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
            elif raw.get("adapter_type") == "postman":
                try:
                    doc = load_postman_document(str(raw.get("spec_url") or ""), settings, timeout_s=timeout_s, target_base_url=base_url)
                    ops = len(parse_postman_endpoints(doc, allow_write=allow_write))
                    checks.append(_check("postman", "Postman Collection 解析", "pass", f"解析成功，共 {ops} 个操作"))
                except Exception as exc:  # noqa: BLE001
                    checks.append(_check("postman", "Postman Collection 解析", "fail", str(exc)[:200]))
            if auth_type == "none":
                checks.append(_check("auth", "身份认证", "pass", "目标声明无需鉴权"))
            else:
                configured = any(bool(raw.get("auth_config", {}).get(k)) for k in SECRET_KEYS)
                auth_detail = str(raw.get("auth_config", {}).get("location") or "header")
                checks.append(_check("auth", "身份认证", "pass" if configured else "fail", f"鉴权凭据已配置（位置 {auth_detail}，执行器准备夹具时使用）" if configured else f"auth_type={auth_type} 但未配置凭据"))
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
            reachable, detail = reachability(base_url, 8.0, settings)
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
                    ok, redis_detail = redis_reachable(settings.redis_url)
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


__all__ = ["inspect_target"]