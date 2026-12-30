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
from backend.schemas.target import TargetCreate, TargetUpdate, normalize_variables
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
from backend.services import target_inspector, target_probes
from backend.targets.configurable import (
    ConfigurableHttpAdapter,
    build_configured_adapter,
    load_openapi_document,
    load_postman_document,
    parse_openapi_endpoints,
    parse_postman_endpoints,
)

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


def _stored_variables(row: TestTarget) -> dict[str, Any]:
    return dict(decrypt_sensitive(dict(getattr(row, "variables_json", None) or {})))


def _import_endpoints(adapter_type: str, spec_url: str, settings: Settings, timeout_s: float, base_url: str, allow_write: bool) -> list[dict[str, Any]]:
    if adapter_type == "postman":
        doc = load_postman_document(spec_url, settings, timeout_s=timeout_s, target_base_url=base_url)
        endpoints = parse_postman_endpoints(doc, allow_write=allow_write)
        if not endpoints:
            raise ValueError("Postman Collection 中没有可导入的接口")
        return endpoints
    doc = load_openapi_document(spec_url, settings, timeout_s=timeout_s, target_base_url=base_url)
    endpoints = parse_openapi_endpoints(doc, allow_write=allow_write)
    if not endpoints:
        raise ValueError("OpenAPI 文档中没有可导入的接口")
    return endpoints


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
        "variables": mask_mapping(_stored_variables(row)),
        "variable_count": len(_stored_variables(row)),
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


_ALLOWED_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def _normalize_endpoint_items(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        raise ValueError("endpoints 必须是接口对象数组")
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 个接口必须是对象")
        endpoint = dict(item)
        method = str(endpoint.get("method") or "GET").strip().upper()
        if method not in _ALLOWED_HTTP_METHODS:
            raise ValueError(f"第 {index} 个接口的 HTTP 方法不合法：{method or '(empty)'}")
        path = str(endpoint.get("path") or "").strip()
        if not path.startswith("/"):
            raise ValueError(f"接口路径必须以 / 开头：{path}")
        endpoint["method"] = method
        endpoint["path"] = path
        normalized.append(endpoint)
    return normalized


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
    endpoints_validate = endpoints
    if payload.adapter_type in {"openapi", "postman"}:
        if not spec_url:
            label = "Postman Collection" if payload.adapter_type == "postman" else "OpenAPI"
            raise ValueError(f"{label} 目标必须提供 spec_url（本地 JSON 路径或 URL）")
        endpoints = _import_endpoints(payload.adapter_type, spec_url, settings, payload.timeout_s, base_url, payload.allow_write)
        endpoints_validate = endpoints
    elif not endpoints:
        raise ValueError("HTTP 目标至少需要配置一个接口（method + path）")
    endpoints = _normalize_endpoint_items(endpoints_validate)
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
            variables_json=encrypt_sensitive(normalize_variables(payload.variables or {})),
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
            data["variables"] = _stored_variables(row)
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
        if "variables" in data and data["variables"] is not None:
            incoming_variables = dict(data["variables"])
            merged_variables = merge_masked_mapping(incoming_variables, _stored_variables(row)) if incoming_variables else {}
            row.variables_json = encrypt_sensitive(normalize_variables(merged_variables))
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
            row.endpoints_json = _normalize_endpoint_items(data["endpoints"])
        if row.authorized:
            if base_changed or auth_requested is True or not row.authorized_scope_json:
                try:
                    row.authorized_scope_json = authorize_scope(row.base_url, settings)
                except TargetAccessError as exc:
                    raise ValueError(str(exc)) from exc
        else:
            row.authorized_scope_json = None
        # Re-import OpenAPI/Postman spec whenever type/spec/write scope changes.
        if row.adapter_type in {"openapi", "postman"} and ({"spec_url", "adapter_type", "allow_write"} & set(data.keys())):
            if not row.spec_url:
                raise ValueError(f"{'Postman Collection' if row.adapter_type == 'postman' else 'OpenAPI'} 目标必须提供 spec_url")
            row.endpoints_json = _import_endpoints(
                row.adapter_type,
                str(row.spec_url),
                settings,
                float(row.timeout_s or 10),
                row.base_url,
                bool(row.allow_write),
            )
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
# The inspector implementation lives in target_inspector.py; these thin wrappers
# preserve module-level network seams (httpx/socket) used by tests and callers.
def _reachability(base_url: str, timeout_s: float, settings: Settings | None = None) -> tuple[bool, str]:
    settings = settings or get_settings()
    return target_probes.check_reachability(
        base_url,
        timeout_s,
        settings,
        http_client_cls=httpx.Client,
        socket_create_connection=socket.create_connection,
    )


def _redis_reachable(redis_url: str) -> tuple[bool, str]:
    return target_probes.redis_reachable(redis_url, socket_create_connection=socket.create_connection)


def inspect_target(target_key: str, settings: Settings | None = None) -> dict[str, Any]:
    return target_inspector.inspect_target(
        target_key,
        settings,
        get_target=get_target,
        adapter_public=target_adapter_public,
        reachability=_reachability,
        redis_reachable=_redis_reachable,
    )
