"""Stage 5 tests: general API contracts, Postman import, target variables, form/cookie execution."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.agents.validation import validate_cases
from backend.executor.runner import run_suite
from backend.schemas.target import EndpointSpec, TargetCreate, TargetUpdate, normalize_variables
from backend.schemas import test_case as test_case_schema
from backend.services.targets import create_target, get_target, inspect_target, update_target
from backend.targets import get_adapter
from backend.targets.configurable import (
    load_postman_document,
    parse_openapi_endpoints,
    parse_postman_endpoints,
)


def test_openapi_31_refs_parameters_and_form_content():
    doc = {
        "openapi": "3.1.0",
        "info": {"title": "Sync API", "version": "1.0"},
        "components": {
            "schemas": {
                "Sync/Form": {
                    "type": "object",
                    "required": ["name", "quantity"],
                    "properties": {
                        "name": {"type": ["string", "null"]},
                        "quantity": {"type": "integer"},
                        "meta": {"$ref": "#/components/schemas/Meta~1Info"},
                    },
                },
                "Meta/Info": {
                    "type": "object",
                    "properties": {"trace": {"type": "string"}},
                },
                "Error": {
                    "type": "object",
                    "properties": {"error_code": {"type": "string", "enum": ["INVALID_FORM"]}},
                },
            }
        },
        "paths": {
            "/tenants/{tenant_id}/items": {
                "post": {
                    "summary": "Submit item",
                    "security": [{"bearerAuth": []}],
                    "parameters": [
                        {"name": "tenant_id", "in": "path", "required": True, "schema": {"type": "string"}},
                        {"name": "tag", "in": "query", "schema": {"type": "string"}},
                        {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
                        {"name": "session", "in": "cookie", "schema": {"type": "string"}},
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/x-www-form-urlencoded": {
                                "schema": {"$ref": "#/components/schemas/Sync~1Form"},
                                "example": {"name": "demo", "quantity": 2},
                            }
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "created",
                            "content": {
                                "application/json": {
                                    "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}
                                }
                            },
                        },
                        "400": {
                            "description": "bad form",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Error"}
                                }
                            },
                        },
                    },
                }
            }
        },
    }
    endpoints = parse_openapi_endpoints(doc, allow_write=True)
    assert len(endpoints) == 1
    endpoint = endpoints[0]
    assert endpoint["request_content_type"] == "application/x-www-form-urlencoded"
    assert endpoint["request_body_required"] == ["name", "quantity"]
    assert endpoint["request_body"] == {"name": "demo", "quantity": 2}
    form_schema = endpoint["request_form_schema"]
    assert form_schema["fields"] == ["name", "quantity", "meta"]
    assert form_schema["properties"]["name"]["nullable"] is True
    assert form_schema["properties"]["meta"]["type"] == "object"
    assert {p["in"] for p in endpoint["parameters"]} == {"path", "query", "header", "cookie"}
    assert endpoint["query_params"] == [{"name": "tag", "required": False, "type": "string", "description": ""}]
    assert endpoint["errors"][0]["http_status"] == 400
    assert endpoint["errors"][0]["error_code"] == "INVALID_FORM"


def test_postman_collection_import_and_target_creation(isolated_env, mock_server, tmp_path):
    settings = isolated_env
    allowed = tmp_path / "collections"
    allowed.mkdir()
    settings.openapi_allowed_dirs = str(allowed)
    collection = {
        "info": {
            "name": "User Service",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "{{token}}"}]},
        "item": [
            {
                "name": "Users",
                "item": [
                    {
                        "name": "Get user",
                        "request": {
                            "method": "GET",
                            "url": {
                                "raw": "{{baseUrl}}/api/users/:user_id?include=roles",
                                "path": ["api", "users", ":user_id"],
                                "query": [{"key": "include", "value": "roles"}],
                            },
                            "header": [{"key": "X-Tenant", "value": "demo"}],
                            "description": "Fetch one user",
                        },
                        "response": [{"code": 200, "name": "OK"}, {"code": 404, "name": "Not found"}],
                    },
                    {
                        "name": "Create user",
                        "request": {
                            "method": "POST",
                            "url": "{{baseUrl}}/api/users",
                            "header": [{"key": "Content-Type", "value": "application/x-www-form-urlencoded"}],
                            "body": {
                                "mode": "urlencoded",
                                "urlencoded": [
                                    {"key": "name", "value": "Ada"},
                                    {"key": "email", "value": "ada@example.com"},
                                ],
                            },
                        },
                    },
                ],
            }
        ],
    }
    path = allowed / "users.postman_collection.json"
    path.write_text(json.dumps(collection), encoding="utf-8")

    loaded = load_postman_document(str(path), settings)
    endpoints = parse_postman_endpoints(loaded, allow_write=False)
    assert [(e["method"], e["path"]) for e in endpoints] == [
        ("GET", "/api/users/{user_id}"),
        ("POST", "/api/users"),
    ]
    get_user, create_user = endpoints
    assert get_user["auth"] == "required"
    assert {p["name"] for p in get_user["parameters"]} == {"user_id", "include", "X-Tenant"}
    assert get_user["query_params"][0]["name"] == "include"
    assert get_user["success"] == "200: OK"
    assert any(err["http_status"] == 404 for err in get_user["errors"])

    assert create_user["safe_mutating"] is True
    assert create_user["request_content_type"] == "application/x-www-form-urlencoded"
    assert create_user["request_form_schema"]["fields"] == ["name", "email"]
    assert create_user["request_body"] == {"name": "Ada", "email": "ada@example.com"}

    # Path safety is inherited from the shared loader (outside allowed roots rejected).
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(collection), encoding="utf-8")
    with pytest.raises(ValueError, match="允许目录"):
        load_postman_document(str(outside), settings)

    created = create_target(
        TargetCreate(
            name="User Service",
            adapter_type="postman",
            base_url=mock_server,
            spec_url=str(path),
            auth_type="bearer",
            auth_config={"token": "collection-token"},
            authorized=True,
            allow_write=True,
        ),
        settings,
    )
    assert created["endpoint_count"] == 2
    adapter = get_adapter(created["adapter_key"], settings)
    assert adapter.discover(settings)["mode"] == "postman_import"
    assert {e["path"] for e in adapter.endpoints(settings)} == {"/api/users/{user_id}", "/api/users"}
    report = inspect_target(created["adapter_key"], settings)
    checks = {c["id"]: c["status"] for c in report["checks"]}
    assert checks["postman"] == "pass"
    assert checks["discovery"] == "pass"


def test_target_variables_are_encrypted_masked_and_exposed_as_placeholders(isolated_env, mock_server):
    settings = isolated_env
    with pytest.raises(ValueError, match="非法变量名"):
        normalize_variables({"bad-name": "x"})

    created = create_target(
        TargetCreate(
            name="Variable Target",
            adapter_type="http",
            base_url=mock_server,
            auth_type="api_key",
            auth_config={"api_key": "variable-secret-key", "location": "query", "name": "api_key"},
            variables={"tenant_id": "tenant-7", "api_token": "variable-secret-token"},
            endpoints=[EndpointSpec(method="GET", path="/health")],
            authorized=True,
        ),
        settings,
    )
    # Non-sensitive variables are readable; sensitive values and credentials are masked.
    assert created["variables"] == {"tenant_id": "tenant-7", "api_token": "***"}
    assert created["variable_count"] == 2
    assert created["auth_config"]["api_key"] == "***"

    raw = get_target(created["id"], settings, raw=True)
    assert raw["variables"] == {"tenant_id": "tenant-7", "api_token": "variable-secret-token"}
    assert raw["auth_config"]["api_key"] == "variable-secret-key"

    adapter = get_adapter(created["adapter_key"], settings)
    assert adapter.auth_location == "query"
    assert adapter.auth_header == ""
    assert adapter.auth_name == "api_key"
    assert "var:tenant_id" in adapter.allowed_placeholder_keys(settings)
    assert "api_key:valid" in adapter.allowed_placeholder_keys(settings)
    catalog = {item["placeholder"]: item["meaning"] for item in adapter.placeholder_catalog(settings)}
    assert "{{var:tenant_id}}" in catalog
    assert "查询参数 api_key" in catalog["{{api_key:valid}}"]
    fixtures = adapter.prepare_fixtures(mock_server, settings)
    assert fixtures["var:tenant_id"] == "tenant-7"
    assert fixtures["var:api_token"] == "variable-secret-token"
    assert fixtures["api_key:valid"] == "variable-secret-key"

    # Updating with masked values preserves the stored secret and lets non-secret values change.
    updated = update_target(
        created["id"],
        TargetUpdate(variables={"tenant_id": "tenant-8", "api_token": "***"}),
        settings,
    )
    assert updated["variables"] == {"tenant_id": "tenant-8", "api_token": "***"}
    raw_after = get_target(created["id"], settings, raw=True)
    assert raw_after["variables"] == {"tenant_id": "tenant-8", "api_token": "variable-secret-token"}


class _GeneralApiHandler(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, format, *args):  # noqa: A002
        return

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        entry = {
            "method": self.command,
            "path": self.path,
            "content_type": self.headers.get("Content-Type") or "",
            "cookie": self.headers.get("Cookie") or "",
            "body": raw.decode("utf-8", errors="replace"),
        }
        _GeneralApiHandler.seen.append(entry)
        return entry

    def do_POST(self):
        from urllib.parse import parse_qs, urlsplit

        entry = self._record()
        split = urlsplit(self.path)
        query = parse_qs(split.query)
        form = parse_qs(entry["body"])
        if (
            split.path == "/submit"
            and "application/x-www-form-urlencoded" in entry["content_type"]
            and query.get("api_key") == ["variable-secret-key"]
            and form.get("title") == ["hello world"]
            and form.get("tenant") == ["tenant-7"]
            and "session=cookie-abc" in entry["cookie"]
        ):
            return self._json(200, {"ok": True, "tenant": form.get("tenant", [""])[0]})
        return self._json(400, {"error_code": "INVALID_FORM"})

    def do_GET(self):
        entry = self._record()
        if self.path == "/cookie-auth" and "api_key=cookie-secret-key" in entry["cookie"]:
            return self._json(200, {"allowed": True})
        return self._json(401, {"error_code": "UNAUTHORIZED"})


@pytest.fixture
def general_api_server():
    _GeneralApiHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _GeneralApiHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_form_cookie_and_query_api_key_execution_end_to_end(isolated_env, general_api_server):
    settings = isolated_env
    target = create_target(
        TargetCreate(
            name="General Form API",
            adapter_type="http",
            base_url=general_api_server,
            auth_type="api_key",
            auth_config={"api_key": "variable-secret-key", "location": "query", "name": "api_key"},
            variables={"tenant_id": "tenant-7"},
            endpoints=[
                EndpointSpec(
                    method="POST",
                    path="/submit",
                    auth="required",
                    request_content_type="application/x-www-form-urlencoded",
                    request_body={"title": "string", "tenant": "string"},
                    request_body_required=["title", "tenant"],
                    request_form_schema={
                        "type": "object",
                        "fields": ["title", "tenant"],
                        "required": ["title", "tenant"],
                        "properties": {"title": {"type": "string"}, "tenant": {"type": "string"}},
                    },
                    success="200: ok",
                )
            ],
            authorized=True,
            allow_write=True,
        ),
        settings,
    )
    adapter = get_adapter(target["adapter_key"], settings)
    endpoints = adapter.endpoints(settings)
    case = test_case_schema.TestCase.model_validate(
        {
            "case_key": "TC-FORM-1",
            "title": "Submit form with query API key, cookie and target variable",
            "requirement_ids": ["REQ-001"],
            "request": {
                "method": "POST",
                "path": "/submit",
                "params": {"api_key": "{{api_key:valid}}"},
                "cookies": {"session": "cookie-abc"},
                "form": {"title": "hello world", "tenant": "{{var:tenant_id}}"},
            },
            "expected": {
                "status_code": 200,
                "json_assertions": [
                    {"path": "$.ok", "op": "eq", "value": True},
                    {"path": "$.tenant", "op": "eq", "value": "tenant-7"},
                ],
            },
        }
    )
    valid, rejected = validate_cases(
        [case],
        allowed_placeholders=adapter.allowed_placeholder_keys(settings),
        requirement_ids={"REQ-001"},
        allowed_operations={("POST", "/submit")},
        auth_header=adapter.auth_header,
        endpoints=endpoints,
    )
    assert rejected == []
    assert len(valid) == 1

    results = run_suite("stage5-form-task", valid, general_api_server, settings, target_key=target["adapter_key"])
    assert len(results) == 1
    assert results[0].status == "passed", results[0].assertion_message
    assert "api_key" not in (results[0].request_excerpt or "") or "variable-secret-key" not in (results[0].request_excerpt or "")
    sent = _GeneralApiHandler.seen[-1]
    assert "api_key=variable-secret-key" in sent["path"]
    assert "session=cookie-abc" in sent["cookie"]
    assert "title=hello+world" in sent["body"] and "tenant=tenant-7" in sent["body"]

    # Cookie-located API key: placeholder resolves into request.cookies and arrives as Cookie header.
    cookie_target = create_target(
        TargetCreate(
            name="Cookie Key API",
            adapter_type="http",
            base_url=general_api_server,
            auth_type="api_key",
            auth_config={"api_key": "cookie-secret-key", "location": "cookie", "name": "api_key"},
            endpoints=[EndpointSpec(method="GET", path="/cookie-auth", auth="required", success="200: allowed")],
            authorized=True,
        ),
        settings,
    )
    cookie_adapter = get_adapter(cookie_target["adapter_key"], settings)
    cookie_case = test_case_schema.TestCase.model_validate(
        {
            "case_key": "TC-COOKIE-1",
            "title": "Cookie API key auth",
            "requirement_ids": ["REQ-002"],
            "request": {
                "method": "GET",
                "path": "/cookie-auth",
                "cookies": {"api_key": "{{api_key:valid}}"},
            },
            "expected": {"status_code": 200, "json_assertions": [{"path": "$.allowed", "op": "eq", "value": True}]},
        }
    )
    valid_cookie, rejected_cookie = validate_cases(
        [cookie_case],
        allowed_placeholders=cookie_adapter.allowed_placeholder_keys(settings),
        requirement_ids={"REQ-002"},
        allowed_operations={("GET", "/cookie-auth")},
        auth_header=cookie_adapter.auth_header,
        endpoints=cookie_adapter.endpoints(settings),
    )
    assert rejected_cookie == []
    cookie_results = run_suite(
        "stage5-cookie-task", valid_cookie, general_api_server, settings, target_key=cookie_target["adapter_key"]
    )
    assert cookie_results[0].status == "passed", cookie_results[0].assertion_message
    assert "api_key=cookie-secret-key" in _GeneralApiHandler.seen[-1]["cookie"]


def test_request_rejects_dual_json_and_form_bodies():
    with pytest.raises(ValueError, match="both json and form"):
        test_case_schema.TestCase.model_validate(
            {
                "case_key": "TC-DUAL",
                "title": "invalid dual body",
                "requirement_ids": ["REQ-1"],
                "request": {
                    "method": "POST",
                    "path": "/x",
                    "json": {"a": 1},
                    "form": {"b": 2},
                },
                "expected": {"status_code": 200, "json_assertions": [{"path": "$.ok", "op": "exists"}]},
            }
        )