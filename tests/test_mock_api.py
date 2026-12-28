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


def test_acceptance_fixture_business_rules_normal_mode(client):
    alice = _login(client)
    admin = _login(client, "admin", "admin123")

    products = client.get("/api/products", headers=_auth(alice))
    assert products.status_code == 200
    assert len(products.json()["items"]) >= 1

    cart = client.post("/api/cart", headers=_auth(alice), json={"product_id": 101, "quantity": 1})
    assert cart.status_code == 201
    assert cart.json()["status"] == "OPEN"
    assert client.post("/api/cart", headers=_auth(alice), json={"product_id": 101, "quantity": 0}).status_code == 400
    for invalid_quantity in (1.5, "abc"):
        invalid = client.post("/api/cart", headers=_auth(alice), json={"product_id": 101, "quantity": invalid_quantity})
        assert invalid.status_code == 400, invalid.text
        assert invalid.json()["error_code"] == "INVALID_QUANTITY"

    created = client.post("/api/orders", headers=_auth(alice), json={"product_id": 101, "quantity": 2})
    assert created.status_code == 201
    assert created.json()["status"] == "PAID"
    assert created.json()["quantity"] == 2
    negative = client.post("/api/orders", headers=_auth(alice), json={"product_id": 101, "quantity": -1})
    assert negative.status_code == 400
    assert negative.json()["error_code"] == "INVALID_QUANTITY"

    regular_admin = client.get("/api/admin/users", headers=_auth(alice))
    assert regular_admin.status_code == 403
    assert regular_admin.json()["error_code"] == "FORBIDDEN"
    admin_users = client.get("/api/admin/users", headers=_auth(admin))
    assert admin_users.status_code == 200
    assert len(admin_users.json()["items"]) == 3


def test_write_endpoints_are_idempotent_when_key_supplied(client):
    alice = _login(client)
    headers = {**_auth(alice), "Idempotency-Key": "tp-key-1"}
    first = client.post("/api/orders", headers=headers, json={"product_id": 101, "quantity": 1})
    second = client.post("/api/orders", headers=headers, json={"product_id": 101, "quantity": 1})
    assert first.status_code == second.status_code == 201
    assert first.json()["order_id"] == second.json()["order_id"]
    assert second.headers.get("Idempotency-Replayed") == "true"
    assert len(seed.get_orders()) == 5

    cancel_headers = {**_auth(alice), "Idempotency-Key": "tp-cancel-1"}
    c1 = client.post("/api/orders/1001/cancel", headers=cancel_headers)
    c2 = client.post("/api/orders/1001/cancel", headers=cancel_headers)
    assert c1.status_code == c2.status_code == 200
    assert c2.headers.get("Idempotency-Replayed") == "true"


def test_bug_mode_injects_five_defects(client, monkeypatch):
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

    # BUG-03: missing/invalid token is treated as alice on order detail
    unauth = client.get("/api/orders/1001")
    assert unauth.status_code == 200
    invalid = client.get("/api/orders/1001", headers=_auth("invalid-token"))
    assert invalid.status_code == 200

    # BUG-04: negative order quantity is accepted
    negative = client.post("/api/orders", headers=_auth(alice), json={"product_id": 101, "quantity": -1})
    assert negative.status_code == 201
    assert negative.json()["quantity"] == -1

    # BUG-05: regular user can access admin endpoint
    admin_access = client.get("/api/admin/users", headers=_auth(alice))
    assert admin_access.status_code == 200

    # Other rules remain correct
    repeated = client.post("/api/orders/1004/cancel", headers=_auth(alice))
    assert repeated.status_code == 409
    assert repeated.json()["error_code"] == "ORDER_ALREADY_CANCELLED"


def test_admin_reset_restores_seed(client):
    alice = _login(client)
    client.post("/api/orders/1001/cancel", headers=_auth(alice))
    assert client.post("/api/admin/reset").status_code == 200
    assert client.get("/api/orders/1001", headers=_auth(alice)).json()["status"] == "PAID"