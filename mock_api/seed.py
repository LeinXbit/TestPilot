"""In-memory seed data for the mock e-commerce API."""
from __future__ import annotations

import copy
import threading
from typing import Any

USERS: dict[str, dict[str, Any]] = {
    "alice": {"user_id": 1, "username": "alice", "password": "alice123"},
    "bob": {"user_id": 2, "username": "bob", "password": "bob123"},
}

INITIAL_ORDERS: dict[int, dict[str, Any]] = {
    1001: {"order_id": 1001, "user_id": 1, "status": "PAID", "amount": 199.0},
    1002: {"order_id": 1002, "user_id": 1, "status": "SHIPPED", "amount": 89.5},
    1003: {"order_id": 1003, "user_id": 2, "status": "PAID", "amount": 299.0},
    1004: {"order_id": 1004, "user_id": 1, "status": "CANCELLED", "amount": 59.9},
}

_lock = threading.Lock()
_orders: dict[int, dict[str, Any]] = copy.deepcopy(INITIAL_ORDERS)


def reset_state() -> None:
    """Restore seed orders. Called before every test-suite execution."""
    global _orders
    with _lock:
        _orders = copy.deepcopy(INITIAL_ORDERS)


def get_orders() -> dict[int, dict[str, Any]]:
    return _orders


def lock() -> threading.Lock:
    return _lock


def authenticate(username: str, password: str) -> dict[str, Any] | None:
    user = USERS.get(username)
    if user and user["password"] == password:
        return user
    return None


def user_by_token(token: str) -> dict[str, Any] | None:
    if token.startswith("token-"):
        username = token[len("token-"):]
        return USERS.get(username)
    return None