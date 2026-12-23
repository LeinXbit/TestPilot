from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mock_api import seed
from mock_api.main import app


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    seed.reset_state()
    yield
    seed.reset_state()


@pytest.fixture
def client():
    return TestClient(app)


def _login(client: TestClient, username: str = "alice", password: str = "alice123") -> str:
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_login_success_and_failure(client):
    ok = client.post("/api/login", json={"username": "alice", "password": "alice123"})
    assert ok.status_code == 200
    assert ok.json()["token"] == "token-alice"

    bad = client.post("/api/login", json={"username": "alice", "password": "wrong"})
    assert bad.status_code == 401
    assert bad.json()["error_code"] == "INVALID_CREDENTIALS"


def test_query_order_rules(client):
    alice = _login(client)
    bob = _login(client, "bob", "bob123")

    own = client.get("/api/orders/1001", headers=_auth(alice))
    assert own.status_code == 200
    assert own.json()["order_id"] == 1001

    other = client.get("/api/orders/1003", headers=_auth(alice))
    assert other.status_code == 403
    assert other.json()["error_code"] == "FORBIDDEN"
    assert "order_id" not in other.json()

    assert client.get("/api/orders/1001").status_code == 401
    assert client.get("/api/orders/1001", headers=_auth("invalid-token")).status_code == 401
    missing = client.get("/api/orders/9999", headers=_auth(alice))
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "ORDER_NOT_FOUND"
    assert client.get("/api/orders/1001", headers=_auth(bob)).status_code == 403


def test_cancel_order_rules_normal_mode(client):
    alice = _login(client)
    shipped = client.post("/api/orders/1002/cancel", headers=_auth(alice))
    assert shipped.status_code == 409
    assert shipped.json()["error_code"] == "ORDER_NOT_CANCELABLE"
    # state remains SHIPPED
    assert client.get("/api/orders/1002", headers=_auth(alice)).json()["status"] == "SHIPPED"

    cancelled = client.post("/api/orders/1004/cancel", headers=_auth(alice))
    assert cancelled.status_code == 409
    assert cancelled.json()["error_code"] == "ORDER_ALREADY_CANCELLED"

    other = client.post("/api/orders/1003/cancel", headers=_auth(alice))
    assert other.status_code == 403
    assert other.json()["error_code"] == "FORBIDDEN"

    assert client.post("/api/orders/1001/cancel").status_code == 401
    assert client.post("/api/orders/9999/cancel", headers=_auth(alice)).status_code == 404

    paid = client.post("/api/orders/1001/cancel", headers=_auth(alice))
    assert paid.status_code == 200
    assert paid.json()["status"] == "CANCELLED"
    assert client.get("/api/orders/1001", headers=_auth(alice)).json()["status"] == "CANCELLED"


def test_bug_mode_injects_exactly_two_defects(client, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    alice = _login(client)

    # BUG-01: horizontal privilege escalation returns 200
    leak = client.get("/api/orders/1003", headers=_auth(alice))
    assert leak.status_code == 200
    assert leak.json()["order_id"] == 1003

    # BUG-02: shipped order can be cancelled
    cancelled = client.post("/api/orders/1002/cancel", headers=_auth(alice))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    # Other rules remain correct
    repeated = client.post("/api/orders/1004/cancel", headers=_auth(alice))
    assert repeated.status_code == 409
    assert repeated.json()["error_code"] == "ORDER_ALREADY_CANCELLED"


def test_admin_reset_restores_seed(client):
    alice = _login(client)
    client.post("/api/orders/1001/cancel", headers=_auth(alice))
    assert client.post("/api/admin/reset").status_code == 200
    assert client.get("/api/orders/1001", headers=_auth(alice)).json()["status"] == "PAID"