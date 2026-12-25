from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.support import ADMIN_HEADERS


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload
        self.content = json.dumps(payload).encode("utf-8")

    def json(self) -> dict:
        return self._payload


class _FakeHttpxClient:
    calls: list[dict] = []
    status_code = 200
    payload: dict = {"data": [{"id": "deepseek-chat"}]}

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None):
        type(self).calls.append({"url": url, "headers": headers or {}})
        return _FakeResponse(type(self).status_code, type(self).payload)


def _raw_config_rows(namespace: str) -> list[dict]:
    from backend.database.models import PlatformConfig
    from backend.database.session import session_scope

    with session_scope() as session:
        rows = session.scalars(
            select(PlatformConfig).where(PlatformConfig.namespace == namespace).order_by(PlatformConfig.version)
        ).all()
        return [{"version": int(row.version), "payload": row.payload_json, "summary": row.summary} for row in rows]


def test_model_keys_encrypted_at_rest_and_rollback_decrypts(isolated_env, monkeypatch):
    _FakeHttpxClient.calls = []
    monkeypatch.setattr("backend.llm.management.httpx.Client", _FakeHttpxClient)

    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        created = client.post(
            "/api/system/models/profiles",
            json={
                "name": "cloud",
                "type": "openai",
                "label": "云端 API",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-key-one",
                "expected_version": 0,
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["version"] == 1

        updated = client.put(
            "/api/system/models/profiles/cloud",
            json={
                "name": "cloud",
                "type": "openai",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-key-two",
                "expected_version": 1,
            },
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["version"] == 2

        # Stale optimistic version conflicts instead of silently overwriting.
        stale = client.put(
            "/api/system/models/profiles/cloud",
            json={
                "name": "cloud",
                "type": "openai",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-stale",
                "expected_version": 1,
            },
        )
        assert stale.status_code == 409
        assert "其他会话更新" in stale.json()["detail"]

        # Current key is used, and listings/history never leak plaintext or ciphertext.
        tested = client.post("/api/system/models/profiles/cloud/test")
        assert tested.status_code == 200 and tested.json()["ok"] is True
        assert _FakeHttpxClient.calls[-1]["headers"]["Authorization"] == "Bearer sk-key-two"
        listing = client.get("/api/system/models")
        assert "sk-key-one" not in listing.text and "sk-key-two" not in listing.text
        versions = listing.json()["versions"]
        assert versions and all(v["secrets_encrypted"] for v in versions)
        assert all("sk-key" not in json.dumps(v) for v in versions)

        # Raw DB payload is ciphertext, not plaintext.
        rows = _raw_config_rows("models")
        assert len(rows) == 2
        raw_text = json.dumps(rows)
        assert "sk-key-one" not in raw_text and "sk-key-two" not in raw_text
        assert "enc:v1:" in raw_text

        # Rolling back restores the old key through decryption.
        rolled = client.post(
            "/api/system/models/rollback",
            json={"version": 1, "note": "回到旧密钥", "expected_version": 2},
        )
        assert rolled.status_code == 200, rolled.text
        assert rolled.json()["rolled_back_to"] == 1
        tested_old = client.post("/api/system/models/profiles/cloud/test")
        assert tested_old.status_code == 200 and tested_old.json()["ok"] is True
        assert _FakeHttpxClient.calls[-1]["headers"]["Authorization"] == "Bearer sk-key-one"

        stale_rollback = client.post(
            "/api/system/models/rollback",
            json={"version": 2, "expected_version": 2},
        )
        assert stale_rollback.status_code == 409


def test_deleting_provider_scrubs_historical_secret_material(isolated_env):
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        main_profile = client.post(
            "/api/system/models/profiles",
            json={
                "name": "cloud-main",
                "type": "openai",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-main-secret",
            },
        )
        assert main_profile.status_code == 201, main_profile.text
        temp = client.post(
            "/api/system/models/profiles",
            json={
                "name": "temp-provider",
                "type": "openai",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-temp-secret",
            },
        )
        assert temp.status_code == 201, temp.text
        # Rotate the temp key so several historical versions hold its secret.
        rotated = client.put(
            "/api/system/models/profiles/temp-provider",
            json={
                "name": "temp-provider",
                "type": "openai",
                "model": "deepseek-chat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-temp-secret-v2",
            },
        )
        assert rotated.status_code == 200, rotated.text

        deleted = client.delete("/api/system/models/profiles/temp-provider")
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["secrets_scrubbed_versions"] >= 2

        rows = _raw_config_rows("models")
        raw_text = json.dumps(rows)
        # No version carries the deleted provider's encrypted key anymore.
        for row in rows:
            payload = row["payload"] or {}
            profile = (payload.get("profiles") or {}).get("temp-provider")
            if profile is not None:
                assert not profile.get("api_key")
        from backend.security.secrets import decrypt_sensitive

        decrypted_text = json.dumps(decrypt_sensitive(rows))
        assert "sk-temp-secret" not in decrypted_text
        assert "sk-temp-secret-v2" not in decrypted_text
        assert "sk-main-secret" in decrypted_text  # untouched profile keeps working
        assert "sk-temp-secret" not in raw_text
        versions = client.get("/api/system/models").json()["versions"]
        assert any(v["secrets_scrubbed"] for v in versions)


def test_runtime_env_encrypted_and_scrubbed_on_delete(isolated_env):
    import sys

    from backend.main import app

    handshake = "import json;print(json.dumps({'ok': True, 'message': 'pong'}))"
    with TestClient(app, headers=ADMIN_HEADERS) as client:
        created = client.post(
            "/api/system/runtimes/profiles",
            json={
                "name": "temp-runtime",
                "kind": "command",
                "command": [sys.executable, "-c", handshake],
                "append_task_file": False,
                "env": {"API_TOKEN": "runtime-env-secret"},
            },
        )
        assert created.status_code == 201, created.text
        assert "runtime-env-secret" not in created.text
        rows = _raw_config_rows("runtimes")
        assert "runtime-env-secret" not in json.dumps(rows)
        assert "enc:v1:" in json.dumps(rows)
        # Saved runtime still gets its decrypted env while running protocol probes.
        tested = client.post("/api/system/runtimes/profiles/temp-runtime/test")
        assert tested.status_code == 200 and tested.json()["ok"] is True

        deleted = client.delete("/api/system/runtimes/profiles/temp-runtime")
        assert deleted.status_code == 200, deleted.text
        rows = _raw_config_rows("runtimes")
        for row in rows:
            profile = ((row["payload"] or {}).get("profiles") or {}).get("temp-runtime")
            if profile is not None:
                assert not profile.get("env")
        assert "runtime-env-secret" not in json.dumps(rows)
        versions = client.get("/api/system/runtimes").json()["versions"]
        assert any(v["secrets_scrubbed"] for v in versions)


def test_target_credentials_encrypted_at_rest_but_usable(isolated_env, mock_server):
    from backend.database.models import TestTarget
    from backend.database.session import session_scope
    from backend.main import app

    with TestClient(app, headers=ADMIN_HEADERS) as client:
        created = client.post(
            "/api/targets",
            json={
                "name": "encrypted-target",
                "adapter_type": "http",
                "base_url": mock_server,
                "auth_type": "bearer",
                "auth_config": {"token": "target-token-secret"},
                "headers": {"Authorization": "Bearer header-secret"},
                "endpoints": [{"method": "GET", "path": "/health"}],
                "authorized": True,
            },
        )
        assert created.status_code == 201, created.text
        target_id = created.json()["id"]
        # API still masks; raw adapter lookup still decrypts for execution.
        assert "target-token-secret" not in created.text
        assert "header-secret" not in created.text

    with session_scope() as session:
        row = session.get(TestTarget, target_id)
        assert row is not None
        raw = json.dumps({"auth": row.auth_config_json, "headers": row.headers_json})
        assert "target-token-secret" not in raw
        assert "header-secret" not in raw
        assert "enc:v1:" in raw

    from backend.services.targets import get_target

    decrypted = get_target(target_id, isolated_env, raw=True)
    assert decrypted is not None
    assert decrypted["auth_config"]["token"] == "target-token-secret"
    assert decrypted["headers"]["Authorization"] == "Bearer header-secret"
    # Encrypted secrets survive an update that only touches non-secret fields.
    from backend.schemas.target import TargetUpdate
    from backend.services.targets import update_target

    updated = update_target(target_id, TargetUpdate(description="updated"), isolated_env)
    assert updated["description"] == "updated"
    assert updated["has_credentials"] is True
    again = get_target(target_id, isolated_env, raw=True)
    assert again is not None
    assert again["auth_config"]["token"] == "target-token-secret"


def test_legacy_plaintext_secrets_are_migrated(isolated_env):
    from backend.database.models import PlatformConfig, TestTarget
    from backend.database.session import session_scope
    from backend.services.secret_migration import encrypt_legacy_secrets

    with session_scope() as session:
        session.add(
            PlatformConfig(
                namespace="legacy",
                version=1,
                payload_json={"profiles": {"old": {"api_key": "sk-legacy-plain"}}},
                summary="legacy",
                active=True,
            )
        )
        session.add(
            TestTarget(
                id="legacy-target",
                name="legacy",
                adapter_type="http",
                base_url="http://127.0.0.1:8001",
                auth_type="bearer",
                auth_config_json={"token": "legacy-token"},
                headers_json={"Authorization": "Bearer legacy-header"},
                endpoints_json=[{"method": "GET", "path": "/health"}],
                authorized=False,
            )
        )
    result = encrypt_legacy_secrets()
    assert result == {"config_versions_encrypted": 1, "targets_encrypted": 1}
    # Idempotent: second pass changes nothing.
    assert encrypt_legacy_secrets() == {"config_versions_encrypted": 0, "targets_encrypted": 0}
    with session_scope() as session:
        row = session.get(PlatformConfig, {"namespace": "legacy", "version": 1})
        assert row is not None and "sk-legacy-plain" not in json.dumps(row.payload_json)
        assert "enc:v1:" in json.dumps(row.payload_json)
        target = session.get(TestTarget, "legacy-target")
        assert target is not None
        raw = json.dumps({"auth": target.auth_config_json, "headers": target.headers_json})
        assert "legacy-token" not in raw and "legacy-header" not in raw
        assert "enc:v1:" in raw


def test_platform_config_conflict_and_secret_encryption_unit(isolated_env):
    from backend.services.platform_config import (
        ConfigConflictError,
        load_active_payload,
        save_config_version,
    )

    save_config_version("unit", {"token": "unit-secret", "label": "v1"}, "first", expected_version=0)
    payload, version = load_active_payload("unit")
    assert version == 1
    assert payload == {"token": "unit-secret", "label": "v1"}
    rows = _raw_config_rows("unit")
    assert "unit-secret" not in json.dumps(rows)
    try:
        save_config_version("unit", {"label": "stale"}, "bad", expected_version=0)
    except ConfigConflictError as exc:
        assert exc.actual == 1
    else:  # pragma: no cover
        raise AssertionError("expected ConfigConflictError")