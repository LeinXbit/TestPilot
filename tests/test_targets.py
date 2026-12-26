from __future__ import annotations

import json

import httpx
import pytest

from backend.schemas.target import EndpointSpec, TargetCreate, TargetUpdate
from backend.services.targets import (
    create_target,
    delete_target,
    get_target,
    inspect_target,
    is_host_allowed,
    list_targets,
    update_target,
)
from backend.targets import get_adapter
from backend.targets.configurable import load_openapi_document, parse_openapi_endpoints


def _spec(tmp_path):
    doc = {
        "openapi": "3.0.0",
        "info": {"title": "Pets", "version": "1.0"},
        "paths": {
            "/pets": {
                "get": {
                    "summary": "List pets",
                    "responses": {"200": {"description": "ok"}, "401": {"description": "unauthorized"}},
                },
                "post": {
                    "summary": "Create pet",
                    "security": [{"bearer": []}],
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name"],
                                    "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
                                }
                            }
                        }
                    },
                    "responses": {"201": {"description": "created"}, "422": {"description": "invalid"}},
                },
            },
            "/pets/{id}": {
                "get": {"summary": "Get pet", "security": [{"bearer": []}], "responses": {"200": {"description": "ok"}}},
            },
        },
    }
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path, doc


def test_openapi_parser_normalizes_endpoints(tmp_path):
    from backend.config import get_settings

    path, doc = _spec(tmp_path)
    settings = get_settings().model_copy(update={"openapi_allowed_dirs": str(tmp_path)})
    loaded = load_openapi_document(str(path), settings=settings)
    endpoints = parse_openapi_endpoints(loaded, allow_write=False)
    assert {(e["method"], e["path"]) for e in endpoints} == {("GET", "/pets"), ("POST", "/pets"), ("GET", "/pets/{id}")}
    post = next(e for e in endpoints if e["method"] == "POST")
    assert post["auth"] == "required"
    assert post["request_body"] == {"name": "string", "age": 1}
    assert post["safe_mutating"] is True  # writes disabled for read-only targets
    assert any(err["http_status"] == 422 for err in post["errors"])


def test_configured_http_target_crud_and_adapter(isolated_env, mock_server):
    settings = isolated_env
    payload = TargetCreate(
        name="Demo HTTP API",
        adapter_type="http",
        base_url=mock_server,
        auth_type="bearer",
        auth_config={"token": "demo-secret-token"},
        endpoints=[EndpointSpec(method="GET", path="/health", description="health check")],
        authorized=True,
    )
    created = create_target(payload, settings)
    assert created["adapter_key"] == f"tgt:{created['id']}"
    assert created["auth_config"]["token"] == "***"  # secrets are masked in API responses
    raw = get_target(created["id"], settings, raw=True)
    assert raw["auth_config"]["token"] == "demo-secret-token"

    adapter = get_adapter(created["adapter_key"], settings)
    assert adapter.key == created["adapter_key"]
    assert adapter.endpoints(settings)[0]["path"] == "/health"
    fixtures = adapter.prepare_fixtures(mock_server, settings)
    assert fixtures["token:valid"] == "Bearer demo-secret-token"
    assert "token:invalid" in fixtures
    # Read-only default: GET allowed, mutating request rejected by executor-side guard.
    assert adapter.allows_request("GET", "/health", settings) is True
    assert adapter.allows_request("POST", "/health", settings) is False

    updated = update_target(created["id"], TargetUpdate(auth_config={"token": "***", "api_key": "k"}), settings)
    assert updated["auth_config"]["token"] == "***"
    assert get_target(created["id"], settings, raw=True)["auth_config"]["token"] == "demo-secret-token"

    assert len(list_targets(settings)) == 1
    assert delete_target(created["id"]) is True
    assert get_target(created["id"], settings) is None


def test_openapi_target_inspector_ready_and_unauthorized_block(isolated_env, mock_server, tmp_path):
    settings = isolated_env
    # Local spec files must live inside OPENAPI_ALLOWED_DIRS; tests opt into pytest tmp_path.
    settings.openapi_allowed_dirs = str(tmp_path)
    path, _ = _spec(tmp_path)
    created = create_target(
        TargetCreate(
            name="Pets API",
            adapter_type="openapi",
            base_url=mock_server,
            spec_url=str(path),
            auth_type="none",
            authorized=True,
        ),
        settings,
    )
    assert created["endpoint_count"] == 3
    report = inspect_target(created["adapter_key"], settings)
    assert report["ready"] is True
    statuses = {c["id"]: c["status"] for c in report["checks"]}
    assert statuses["connectivity"] == "pass"
    assert statuses["openapi"] == "pass"
    assert statuses["authorization"] == "pass"

    update_target(created["id"], TargetUpdate(authorized=False), settings)
    report2 = inspect_target(created["adapter_key"], settings)
    assert report2["ready"] is False
    assert any("授权" in reason for reason in report2["blocking_reasons"])


def test_explicit_authorization_allows_registered_host(isolated_env, monkeypatch):
    settings = isolated_env
    monkeypatch.setattr(settings, "allowed_target_hosts", "127.0.0.1")
    created = create_target(
        TargetCreate(
            name="Scoped Host",
            adapter_type="http",
            base_url="http://localhost:8080",
            endpoints=[EndpointSpec(method="GET", path="/ping")],
            authorized=True,
        ),
        settings,
    )
    assert is_host_allowed("http://localhost:8080/ping", settings, created["adapter_key"]) is True
    assert is_host_allowed("http://other.test:8080/ping", settings, created["adapter_key"]) is False
    assert is_host_allowed("http://localhost:8080/ping", settings) is False
    # Scheme/port are part of the authorized scope.
    assert is_host_allowed("http://localhost:8081/ping", settings, created["adapter_key"]) is False
    assert is_host_allowed("https://localhost:8080/ping", settings, created["adapter_key"]) is False


def test_builtin_targets_still_resolve(isolated_env):
    settings = isolated_env
    gin = get_adapter("gin_vue_admin", settings)
    mock = get_adapter("mock_shop", settings)
    assert gin.key == "gin_vue_admin" and gin.endpoints(settings)
    assert mock.key == "mock_shop" and mock.endpoints(settings)