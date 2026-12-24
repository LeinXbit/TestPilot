"""Pluggable target adapters for user-configured OpenAPI and HTTP targets.

A ``TestTarget`` row is converted into one of these adapters at runtime.  The
Agent workflow only sees the common ``TargetAdapter`` contract (endpoints,
fixtures, discovery, auth header), so adding a new target never changes agents.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx

from backend.config import PROJECT_ROOT, Settings
from backend.targets.base import FixturePreparationError, TargetAdapter

HTTP_METHODS = ("get", "post", "put", "patch", "delete")


def _resolve_spec_location(spec_url: str, settings: Settings) -> Path | None:
    if not spec_url:
        return None
    if spec_url.startswith(("http://", "https://")):
        return None
    path = Path(spec_url)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def load_openapi_document(spec_url: str, settings: Settings, timeout_s: float | None = None) -> dict[str, Any]:
    """Load a Swagger/OpenAPI JSON (or YAML) document from file path or HTTP URL."""
    if not spec_url:
        raise ValueError("OpenAPI 目标需要 spec_url（文件路径或 URL）")
    if spec_url.startswith(("http://", "https://")):
        with httpx.Client(timeout=timeout_s or 10.0) as client:
            response = client.get(spec_url)
        response.raise_for_status()
        text = response.text
    else:
        path = _resolve_spec_location(spec_url, settings)
        if path is None or not path.exists():
            raise ValueError(f"OpenAPI 文档不存在：{spec_url}")
        text = path.read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        try:
            import yaml  # type: ignore[import-untyped]

            doc = yaml.safe_load(text)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"OpenAPI 文档既不是 JSON 也不是 YAML：{exc}") from exc
    if not isinstance(doc, dict) or not (doc.get("paths") or doc.get("openapi") or doc.get("swagger")):
        raise ValueError("文档不包含 OpenAPI/Swagger 的 paths 字段")
    return doc


def _resolve_schema(node: Any, doc: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    if not isinstance(node, dict) or depth > 4:
        return {}
    if "$ref" in node:
        ref = str(node["$ref"])
        parts = ref.lstrip("#/").split("/")
        cur: Any = doc
        for part in parts:
            if isinstance(cur, dict):
                cur = cur.get(part)
            else:
                return {}
        return _resolve_schema(cur, doc, depth + 1) if isinstance(cur, dict) else {}
    return node


def _example_from_schema(schema: Any, doc: dict[str, Any], depth: int = 0) -> Any:
    schema = _resolve_schema(schema, doc, depth)
    if not isinstance(schema, dict) or depth > 3:
        return None
    if "example" in schema:
        return schema["example"]
    if "default" in schema:
        return schema["default"]
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    typ = schema.get("type")
    if typ == "object" or "properties" in schema:
        required = set(schema.get("required") or [])
        props = schema.get("properties") or {}
        result: dict[str, Any] = {}
        for name, prop in props.items():
            if len(result) >= 8:
                break
            if required and name not in required and depth >= 1:
                continue
            value = _example_from_schema(prop, doc, depth + 1)
            result[name] = value if value is not None else "string"
        return result
    if typ == "array":
        item = _example_from_schema(schema.get("items"), doc, depth + 1)
        return [item if item is not None else "string"]
    if typ == "integer":
        return 1
    if typ == "number":
        return 1.0
    if typ == "boolean":
        return True
    return "string"


def _operation_request_body(operation: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any] | None:
    body = operation.get("requestBody")
    if isinstance(body, dict):
        body = _resolve_schema(body, doc)
        content = body.get("content") or {}
        for mime in ("application/json", "application/*+json", "*/*"):
            if mime in content:
                schema = content[mime].get("schema")
                example = _example_from_schema(schema, doc)
                if isinstance(example, dict):
                    return example
        return {}
    # Swagger 2.0: parameters in body
    for param in operation.get("parameters") or []:
        if isinstance(param, dict) and param.get("in") == "body":
            example = _example_from_schema(param.get("schema"), doc)
            return example if isinstance(example, dict) else {}
    return None


def parse_openapi_endpoints(doc: dict[str, Any], *, allow_write: bool = False, max_operations: int = 30) -> list[dict[str, Any]]:
    paths = doc.get("paths") or {}
    global_security = doc.get("security")
    endpoints: list[dict[str, Any]] = []
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        path_security = path_item.get("security", global_security)
        for method in HTTP_METHODS:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            if len(endpoints) >= max_operations:
                break
            summary = str(operation.get("summary") or operation.get("description") or f"{method.upper()} {path}")[:240]
            secured = bool(operation.get("security", path_security))
            responses = operation.get("responses") or {}
            success_desc = ""
            for code in ("200", "201", "202", "204", "default"):
                resp = _resolve_schema(responses.get(code), doc) if code in responses else None
                if isinstance(resp, dict):
                    success_desc = str(resp.get("description") or "success")
                    break
            errors: list[dict[str, Any]] = []
            for code, resp in responses.items():
                if str(code).startswith(("4", "5")):
                    resp = _resolve_schema(resp, doc)
                    errors.append({"http_status": int(code) if str(code).isdigit() else 0, "message": str((resp or {}).get("description") or "")[:120]})
            endpoints.append(
                {
                    "method": method.upper(),
                    "path": str(path),
                    "description": summary,
                    "auth": "required" if secured else "none",
                    "request_body": _operation_request_body(operation, doc),
                    "success": f"2xx: {success_desc}",
                    "errors": errors[:4],
                    "safe_mutating": method.upper() not in {"GET"} and not allow_write,
                }
            )
    return endpoints


class ConfigurableHttpAdapter(TargetAdapter):
    """Adapter backed by a persisted TestTarget row (HTTP endpoints or OpenAPI document)."""

    def __init__(self, target: dict[str, Any]) -> None:
        self.target = target
        self.key = str(target.get("adapter_key") or f"tgt:{target['id']}")
        self.name = str(target.get("name") or target["id"])
        self.description = str(target.get("description") or "")
        self.auth_type = str(target.get("auth_type") or "none")
        self.auth_config = dict(target.get("auth_config_json") or target.get("auth_config") or {})
        self._base_url = str(target.get("base_url") or "").rstrip("/")
        self._endpoints_cache: list[dict[str, Any]] | None = None
        if self.auth_type == "api_key":
            self.auth_scheme = "api_key"
            self.auth_header = str(self.auth_config.get("header") or "X-API-Key")
        elif self.auth_type == "basic":
            self.auth_scheme = "basic"
            self.auth_header = "Authorization"
        elif self.auth_type == "bearer":
            self.auth_scheme = "bearer"
            self.auth_header = "Authorization"
        else:
            self.auth_scheme = "none"
            self.auth_header = ""

    @property
    def default_base_url(self) -> str:
        return self._base_url

    def endpoints(self, settings: Settings) -> list[dict[str, Any]]:
        if self._endpoints_cache is not None:
            return self._endpoints_cache
        adapter_type = str(self.target.get("adapter_type") or "http")
        if adapter_type == "openapi":
            try:
                doc = load_openapi_document(str(self.target.get("spec_url") or ""), settings, timeout_s=float(self.target.get("timeout_s") or 10))
                self._endpoints_cache = parse_openapi_endpoints(doc, allow_write=bool(self.target.get("allow_write")))
            except Exception:
                self._endpoints_cache = []
        else:
            self._endpoints_cache = [dict(item) for item in (self.target.get("endpoints_json") or self.target.get("endpoints") or [])]
        if not bool(self.target.get("allow_write")):
            self._endpoints_cache = [
                {**ep, "safe_mutating": True} if str(ep.get("method") or "GET").upper() != "GET" else {**ep, "safe_mutating": False}
                for ep in self._endpoints_cache
            ]
        return self._endpoints_cache

    def allows_request(self, method: str, path: str, settings: Settings) -> bool:
        if bool(self.target.get("allow_write")):
            return True
        return str(method or "GET").upper() == "GET"

    def error_codes(self, settings: Settings) -> list[str]:
        return []

    def placeholder_catalog(self, settings: Settings) -> list[dict[str, str]]:
        if self.auth_type == "bearer":
            return [
                {"placeholder": "{{token:valid}}", "meaning": "有效 Bearer Token"},
                {"placeholder": "{{token:invalid}}", "meaning": "无效 Bearer Token"},
            ]
        if self.auth_type == "api_key":
            return [
                {"placeholder": "{{api_key:valid}}", "meaning": f"有效 API Key（请求头 {self.auth_header}）"},
                {"placeholder": "{{api_key:invalid}}", "meaning": "无效 API Key"},
            ]
        if self.auth_type == "basic":
            return [
                {"placeholder": "{{token:valid}}", "meaning": "有效 Basic 认证头值"},
                {"placeholder": "{{username:valid}}", "meaning": "测试账号用户名"},
                {"placeholder": "{{password:valid}}", "meaning": "测试账号密码"},
                {"placeholder": "{{password:wrong}}", "meaning": "错误密码"},
            ]
        return []

    def placeholder_aliases(self, settings: Settings) -> dict[str, str]:
        return {
            "token": "token:valid",
            "token:admin": "token:valid",
            "auth_token": "token:valid",
            "apiKey": "api_key:valid",
            "api_key": "api_key:valid",
            "username": "username:valid",
            "password": "password:valid",
            "wrong_password": "password:wrong",
        }

    def default_headers(self, settings: Settings) -> dict[str, str]:
        return {str(k): str(v) for k, v in dict(self.target.get("headers_json") or self.target.get("headers") or {}).items()}

    def prepare_fixtures(self, base_url: str, settings: Settings) -> dict[str, str]:
        cfg = self.auth_config
        token = str(cfg.get("token") or cfg.get("password") or "testpilot-valid-token")
        mapping: dict[str, str] = {
            "token:valid": token,
            "token:invalid": "invalid.token.value",
            "api_key:valid": str(cfg.get("api_key") or cfg.get("token") or "testpilot-api-key"),
            "api_key:invalid": "invalid-api-key",
            "username:valid": str(cfg.get("username") or "demo"),
            "password:valid": str(cfg.get("password") or "demo-password"),
            "password:wrong": "wrong-password",
        }
        if self.auth_type == "basic":
            raw = f"{mapping['username:valid']}:{mapping['password:valid']}".encode()
            mapping["token:valid"] = "Basic " + base64.b64encode(raw).decode()
        elif self.auth_type == "bearer" and token and not token.lower().startswith("bearer "):
            mapping["token:valid"] = f"Bearer {token}"
        if not self.base_url_available(base_url):
            raise FixturePreparationError(f"target unreachable: {base_url}")
        return mapping

    @staticmethod
    def base_url_available(base_url: str) -> bool:
        return bool(base_url and base_url.startswith(("http://", "https://")))

    def discover(self, settings: Settings) -> dict[str, Any]:
        adapter_type = str(self.target.get("adapter_type") or "http")
        if adapter_type == "openapi":
            try:
                doc = load_openapi_document(str(self.target.get("spec_url") or ""), settings, timeout_s=float(self.target.get("timeout_s") or 10))
                paths = doc.get("paths") or {}
                operations = sum(1 for item in paths.values() if isinstance(item, dict) for m in item if m.lower() in HTTP_METHODS)
                endpoints = self.endpoints(settings)
                return {
                    "supported": True,
                    "mode": "openapi_import",
                    "available": True,
                    "operations": operations,
                    "selected": [f"{e['method']} {e['path']}" for e in endpoints],
                    "verified": [f"{e['method']} {e['path']}" for e in endpoints],
                    "missing": [],
                }
            except Exception as exc:  # noqa: BLE001
                return {"supported": True, "mode": "openapi_import", "available": False, "error": str(exc)[:300], "operations": 0, "selected": [], "verified": [], "missing": []}
        endpoints = self.endpoints(settings)
        return {
            "supported": True,
            "mode": "manual_http",
            "available": bool(endpoints),
            "operations": len(endpoints),
            "selected": [f"{e.get('method', 'GET')} {e.get('path', '')}" for e in endpoints],
            "verified": [f"{e.get('method', 'GET')} {e.get('path', '')}" for e in endpoints],
            "missing": [],
        }

    def sample_requirement(self, settings: Settings) -> str:
        lines = [f"# {self.name} 接口测试需求", ""]
        for idx, ep in enumerate(self.endpoints(settings)[:8], start=1):
            lines.append(f"## {idx}. {ep.get('description') or ep.get('path')}")
            lines.append(f"接口 `{ep.get('method')} {ep.get('path')}`，描述：{ep.get('description') or '无'}。")
            lines.append("")
        return "\n".join(lines)


def build_configured_adapter(target: dict[str, Any]) -> ConfigurableHttpAdapter:
    return ConfigurableHttpAdapter(target)