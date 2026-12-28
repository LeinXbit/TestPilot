"""Pluggable target adapters for user-configured OpenAPI and HTTP targets.

A ``TestTarget`` row is converted into one of these adapters at runtime.  The
Agent workflow only sees the common ``TargetAdapter`` contract (endpoints,
fixtures, discovery, auth header), so adding a new target never changes agents.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

import httpx

from backend.config import PROJECT_ROOT, Settings, get_settings
from backend.security.network import NetworkPolicyError, host_in_allowlist, inspect_url, parse_http_url
from backend.targets.base import FixturePreparationError, TargetAdapter

HTTP_METHODS = ("get", "post", "put", "patch", "delete")


def _allowed_spec_roots(settings: Settings) -> list[Path]:
    raw = (settings.openapi_allowed_dirs or "").strip()
    entries = [item.strip() for item in raw.split(",") if item.strip()] if raw else ["."]
    roots: list[Path] = []
    for entry in entries:
        path = Path(entry)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        roots.append(path.resolve())
    return roots


def _lexical_spec_roots(settings: Settings) -> list[Path]:
    """Configured roots without resolving symlinks (for link checks before read)."""
    raw = (settings.openapi_allowed_dirs or "").strip()
    entries = [item.strip() for item in raw.split(",") if item.strip()] if raw else ["."]
    roots: list[Path] = []
    for entry in entries:
        path = Path(entry)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        roots.append(Path(os.path.abspath(path)))
    return roots


def _reject_symlinks_in_allowed_tree(raw_candidate: Path, settings: Settings, spec_url: str) -> None:
    """Inspect the path before resolve() so a link is reported as a link, not merely
    as an out-of-root target after it has already been dereferenced."""
    candidate = Path(os.path.abspath(raw_candidate))
    for root in _lexical_spec_roots(settings):
        if candidate == root or root in candidate.parents:
            probe = root
            for part in candidate.relative_to(root).parts:
                probe = probe / part
                if probe.is_symlink():
                    raise ValueError(f"OpenAPI 文档路径不允许包含符号链接：{spec_url}")
            return


def _resolve_spec_location(spec_url: str, settings: Settings) -> Path | None:
    if not spec_url:
        return None
    if spec_url.startswith(("http://", "https://")):
        return None
    if "\x00" in spec_url:
        raise ValueError("OpenAPI 文档路径包含非法字符")
    raw_path = Path(spec_url)
    candidate = raw_path if raw_path.is_absolute() else (PROJECT_ROOT / raw_path)
    # Follow no symlinks: reject links by their configured-tree path before dereferencing.
    _reject_symlinks_in_allowed_tree(candidate, settings, spec_url)
    resolved = candidate.resolve(strict=False)
    roots = _allowed_spec_roots(settings)
    matched_root: Path | None = None
    for root in roots:
        if resolved == root or root in resolved.parents:
            matched_root = root
            break
    if matched_root is None:
        raise ValueError(
            "OpenAPI 本地文档只能从允许目录读取（OPENAPI_ALLOWED_DIRS，默认项目根目录）；"
            f"拒绝路径：{spec_url}"
        )
    # Reject symlinks anywhere under the allowed root so a link cannot escape the directory.
    probe = matched_root
    for part in resolved.relative_to(matched_root).parts:
        probe = probe / part
        if probe.is_symlink():
            raise ValueError(f"OpenAPI 文档路径不允许包含符号链接：{spec_url}")
    return resolved


def _effective_allowed_hosts(settings: Settings) -> set[str]:
    try:
        from backend.services.system_config import effective_allowed_hosts

        return set(effective_allowed_hosts(settings))
    except Exception:  # noqa: BLE001
        return set(settings.allowed_hosts)


def _fetch_openapi_url(url: str, settings: Settings, timeout_s: float | None, target_base_url: str | None) -> str:
    try:
        parsed, rows = inspect_url(url, allow_special=settings.target_allow_special_ips, label="spec_url")
    except NetworkPolicyError as exc:
        raise ValueError(str(exc)) from exc
    categories = {row["category"] for row in rows}
    if categories & {"private", "loopback"}:
        same_origin = False
        if target_base_url:
            try:
                same_origin = parse_http_url(target_base_url).origin == parsed.origin
            except NetworkPolicyError:
                same_origin = False
        if not same_origin and not host_in_allowlist(parsed, _effective_allowed_hosts(settings)):
            raise ValueError(
                "spec_url 指向内网/回环地址，仅允许与目标 base_url 同源或在 allowed_target_hosts 白名单中的主机"
            )
    max_bytes = max(1024, int(settings.openapi_max_bytes))
    limit_s = min(float(timeout_s or 10.0), 15.0)
    try:
        with httpx.Client(timeout=limit_s, follow_redirects=False) as client:
            with client.stream("GET", url) as response:
                if 300 <= response.status_code < 400:
                    raise ValueError("spec_url 返回重定向，已按安全策略拒绝跟随")
                response.raise_for_status()
                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise ValueError(f"OpenAPI 文档超过下载大小限制（{max_bytes} bytes）")
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"OpenAPI 文档超过下载大小限制（{max_bytes} bytes）")
                    chunks.append(chunk)
                data = b"".join(chunks)
    except ValueError:
        raise
    except httpx.TimeoutException as exc:
        raise ValueError(f"OpenAPI 文档下载超时：{limit_s}s") from exc
    except httpx.HTTPError as exc:
        raise ValueError(f"OpenAPI 文档下载失败：{type(exc).__name__}: {str(exc)[:160]}") from exc
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("OpenAPI 文档不是有效的 UTF-8 文本") from exc


def _load_yaml_no_aliases(text: str) -> Any:
    try:
        import yaml  # type: ignore[import-untyped]
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"解析 YAML 需要 PyYAML 依赖：{exc}") from exc

    class _NoAliasSafeLoader(yaml.SafeLoader):
        pass

    original_compose = _NoAliasSafeLoader.compose_node

    def compose_node(self: Any, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.events.AliasEvent):
            raise ValueError("OpenAPI YAML 不允许使用锚点/别名（防止别名展开攻击）")
        return original_compose(self, parent, index)

    _NoAliasSafeLoader.compose_node = compose_node  # type: ignore[assignment]
    try:
        return yaml.load(text, Loader=_NoAliasSafeLoader)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"YAML 解析失败：{exc}") from exc


def load_openapi_document(
    spec_url: str,
    settings: Settings | None = None,
    timeout_s: float | None = None,
    *,
    target_base_url: str | None = None,
) -> dict[str, Any]:
    """Load a Swagger/OpenAPI JSON (or YAML) document from an allowed file path or HTTP URL."""
    settings = settings or get_settings()
    if not spec_url:
        raise ValueError("OpenAPI 目标需要 spec_url（文件路径或 URL）")
    if spec_url.startswith(("http://", "https://")):
        text = _fetch_openapi_url(spec_url, settings, timeout_s, target_base_url)
    else:
        path = _resolve_spec_location(spec_url, settings)
        if path is None or not path.exists() or not path.is_file():
            raise ValueError(f"OpenAPI 文档不存在：{spec_url}")
        max_bytes = max(1024, int(settings.openapi_max_bytes))
        if path.stat().st_size > max_bytes:
            raise ValueError(f"OpenAPI 文档超过大小限制（{max_bytes} bytes）")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("OpenAPI 文档不是有效的 UTF-8 文本") from exc
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        doc = _load_yaml_no_aliases(text)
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


def _operation_request_schema(operation: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any] | None:
    body = operation.get("requestBody")
    if isinstance(body, dict):
        body = _resolve_schema(body, doc)
        content = body.get("content") or {}
        for mime in ("application/json", "application/*+json", "*/*"):
            if mime in content:
                schema = content[mime].get("schema")
                resolved = _resolve_schema(schema, doc)
                return resolved if isinstance(resolved, dict) else {}
        return {}
    # Swagger 2.0: parameters in body
    for param in operation.get("parameters") or []:
        if isinstance(param, dict) and param.get("in") == "body":
            resolved = _resolve_schema(param.get("schema"), doc)
            return resolved if isinstance(resolved, dict) else {}
    return None


def _operation_request_body(operation: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any] | None:
    schema = _operation_request_schema(operation, doc)
    if schema is None:
        return None
    example = _example_from_schema(schema, doc)
    return example if isinstance(example, dict) else ({} if schema is not None else None)


def _required_body_fields(operation: dict[str, Any], doc: dict[str, Any]) -> list[str]:
    schema = _operation_request_schema(operation, doc)
    if not isinstance(schema, dict):
        return []
    return [str(name) for name in (schema.get("required") or []) if isinstance(name, str)]


def _query_parameters(path_item: dict[str, Any], operation: dict[str, Any], doc: dict[str, Any]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for raw in [*(path_item.get("parameters") or []), *(operation.get("parameters") or [])]:
        param = _resolve_schema(raw, doc)
        if not isinstance(param, dict) or param.get("in") != "query":
            continue
        name = str(param.get("name") or "").strip()
        if not name:
            continue
        schema = _resolve_schema(param.get("schema"), doc)
        typ = schema.get("type") or ("array" if isinstance(schema.get("items"), dict) else "string")
        merged[name] = {
            "name": name,
            "required": bool(param.get("required")),
            "type": str(typ),
            "description": str(param.get("description") or "")[:120],
        }
    return list(merged.values())


def _compact_schema(node: Any, doc: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    """Convert JSON Schema into a compact typed shape passed to agents and validators.

    Keeps nested object/array types (bounded depth and property count) so the Test
    Design Agent can assert documented fields without guessing their types.
    """
    if depth > 5:
        return {"type": "unknown"}
    schema = _resolve_schema(node, doc, depth)
    if not isinstance(schema, dict):
        return {"type": "unknown"}
    if "allOf" in schema and isinstance(schema["allOf"], list):
        merged: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
        for part in schema["allOf"]:
            compact = _compact_schema(part, doc, depth + 1)
            merged["properties"].update(compact.get("properties") or {})
            merged["required"].extend(compact.get("required") or [])
        return merged
    for union_key in ("anyOf", "oneOf"):
        if isinstance(schema.get(union_key), list):
            branches = [b for b in schema[union_key] if not (isinstance(b, dict) and b.get("type") == "null")]
            if len(branches) == 1:
                compact = _compact_schema(branches[0], doc, depth + 1)
                compact["nullable"] = True
                return compact
            if branches:
                types = []
                merged_props: dict[str, Any] = {}
                merged_required: list[str] = []
                for branch in branches:
                    compact = _compact_schema(branch, doc, depth + 1)
                    if compact.get("type"):
                        types.append(compact["type"])
                    merged_props.update(compact.get("properties") or {})
                    merged_required.extend(compact.get("required") or [])
                if merged_props:
                    return {"type": "object", "properties": merged_props, "required": sorted(set(merged_required)), "nullable": True}
                return {"type": "+".join(dict.fromkeys(types)) or "unknown", "nullable": True}
    nullable = bool(schema.get("nullable"))
    typ = schema.get("type")
    if isinstance(typ, list):
        non_null = [str(t) for t in typ if t != "null"]
        nullable = nullable or ("null" in typ)
        typ = non_null[0] if len(non_null) == 1 else ("+" .join(non_null) if non_null else "unknown")
    if not typ:
        if "properties" in schema:
            typ = "object"
        elif "items" in schema:
            typ = "array"
        else:
            typ = "string"
    typ = str(typ)
    compact: dict[str, Any] = {"type": typ}
    if nullable:
        compact["nullable"] = True
    if "enum" in schema and isinstance(schema["enum"], list):
        compact["enum"] = schema["enum"][:40]
    if "format" in schema:
        compact["format"] = str(schema["format"])
    if typ == "object" or "properties" in schema:
        props = schema.get("properties") or {}
        children: dict[str, Any] = {}
        for name, prop in list(props.items())[:40]:
            children[str(name)] = _compact_schema(prop, doc, depth + 1)
        compact["properties"] = children
        compact["fields"] = list(children.keys())
        compact["required"] = [str(k) for k in (schema.get("required") or [])][:40]
    if typ == "array":
        item_compact = _compact_schema(schema.get("items") or {}, doc, depth + 1)
        compact["items"] = item_compact
        if item_compact.get("type") == "object":
            compact["item_fields"] = list(item_compact.get("fields") or [])
            compact["item_required"] = list(item_compact.get("required") or [])
    return compact


def _success_response(operation: dict[str, Any], doc: dict[str, Any]) -> tuple[str, str, dict[str, Any] | None]:
    """Return (code, description, compact typed schema) for the first documented success response."""
    responses = operation.get("responses") or {}
    for code in ("200", "201", "202", "203", "204", "default"):
        if code not in responses:
            continue
        resp = _resolve_schema(responses.get(code), doc)
        if not isinstance(resp, dict):
            continue
        desc = str(resp.get("description") or "success")
        schema_summary: dict[str, Any] | None = None
        content = resp.get("content") or {}
        for mime in ("application/json", "application/*+json", "*/*"):
            if mime not in content:
                continue
            raw_schema = content[mime].get("schema")
            if not isinstance(raw_schema, dict):
                continue
            schema_summary = _compact_schema(raw_schema, doc)
            break
        return str(code), desc, schema_summary
    return "", "", None


def _extract_error_codes(resp: dict[str, Any], doc: dict[str, Any]) -> list[tuple[str, str]]:
    """Return [(field_name, code)] discovered from response schema/examples, if declared."""
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(field: str, value: Any) -> None:
        if isinstance(value, str) and value.strip():
            pair = (field, value.strip())
            if pair not in seen and len(found) < 8:
                seen.add(pair)
                found.append(pair)

    def inspect_payload(payload: Any) -> None:
        if isinstance(payload, dict):
            for field in ("error_code", "code"):
                if field in payload:
                    add(field, payload.get(field))
        elif isinstance(payload, list):
            for item in payload[:8]:
                inspect_payload(item)

    content = resp.get("content") or {}
    for mime in ("application/json", "application/*+json", "*/*"):
        media = content.get(mime) or {}
        if not isinstance(media, dict):
            continue
        schema = _resolve_schema(media.get("schema"), doc)
        props = (schema or {}).get("properties") if isinstance(schema, dict) else None
        if isinstance(props, dict):
            for field in ("error_code", "code"):
                prop = _resolve_schema(props.get(field), doc)
                if not isinstance(prop, dict):
                    continue
                for key in ("enum", "examples"):
                    if isinstance(prop.get(key), list):
                        for value in prop[key][:8]:
                            add(field, value)
                for key in ("const", "example", "default"):
                    if key in prop:
                        add(field, prop.get(key))
                enum_ref = prop.get("$ref") or prop.get("items")
                if isinstance(enum_ref, dict) and isinstance(enum_ref.get("enum"), list):
                    for value in enum_ref["enum"][:8]:
                        add(field, value)
        if "example" in media:
            inspect_payload(media.get("example"))
        if isinstance(media.get("examples"), dict):
            for example in list(media["examples"].values())[:6]:
                example = _resolve_schema(example, doc)
                if isinstance(example, dict):
                    inspect_payload(example.get("value"))
    if "example" in resp:
        inspect_payload(resp.get("example"))
    return found


def _idempotency_header(path_item: dict[str, Any], operation: dict[str, Any], doc: dict[str, Any]) -> str:
    for key in ("x-idempotency-header", "x-idempotency-header-name"):
        value = operation.get(key) or path_item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for key in ("x-idempotency-key", "x-idempotent"):
        if operation.get(key) is True:
            return "Idempotency-Key"
    for raw in [*(path_item.get("parameters") or []), *(operation.get("parameters") or [])]:
        param = _resolve_schema(raw, doc)
        if isinstance(param, dict) and param.get("in") == "header" and str(param.get("name") or "").lower() == "idempotency-key":
            return str(param.get("name") or "Idempotency-Key")
    return ""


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
            success_code, success_desc, response_schema = _success_response(operation, doc)
            query_params = _query_parameters(path_item, operation, doc)
            errors: list[dict[str, Any]] = []
            for code, resp in responses.items():
                if str(code).startswith(("4", "5")):
                    resp = _resolve_schema(resp, doc) or {}
                    http_status = int(code) if str(code).isdigit() else 0
                    message = str((resp or {}).get("description") or "")[:120]
                    declared = _extract_error_codes(resp if isinstance(resp, dict) else {}, doc)
                    if declared:
                        for field, error_code in declared:
                            entry: dict[str, Any] = {"http_status": http_status, "message": message, "error_code": error_code}
                            if field != "error_code":
                                entry["code_field"] = field
                                entry["code"] = error_code
                            errors.append(entry)
                    else:
                        errors.append({"http_status": http_status, "message": message})
            request_schema = _operation_request_schema(operation, doc)
            endpoint: dict[str, Any] = {
                "method": method.upper(),
                "path": str(path),
                "description": summary,
                "auth": "required" if secured else "none",
                "request_body": _operation_request_body(operation, doc),
                "request_body_required": _required_body_fields(operation, doc),
                "request_body_schema": _compact_schema(request_schema, doc) if isinstance(request_schema, dict) else None,
                "query_params": query_params,
                "success": f"{success_code or '2xx'}: {success_desc}",
                "errors": errors[:12],
                "idempotency_header": _idempotency_header(path_item, operation, doc),
                "safe_mutating": method.upper() not in {"GET"} and not allow_write,
            }
            if response_schema:
                endpoint["response_schema"] = response_schema
            endpoints.append(endpoint)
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
                doc = load_openapi_document(
                    str(self.target.get("spec_url") or ""),
                    settings,
                    timeout_s=float(self.target.get("timeout_s") or 10),
                    target_base_url=self._base_url,
                )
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
                doc = load_openapi_document(
                    str(self.target.get("spec_url") or ""),
                    settings,
                    timeout_s=float(self.target.get("timeout_s") or 10),
                    target_base_url=self._base_url,
                )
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