"""In-memory seed data for the mock e-commerce API."""
from __future__ import annotations

import copy
import threading
from typing import Any

USERS: dict[str, dict[str, Any]] = {
    "alice": {"user_id": 1, "username": "alice", "password": "alice123", "role": "user"},
    "bob": {"user_id": 2, "username": "bob", "password": "bob123", "role": "user"},
    "admin": {"user_id": 3, "username": "admin", "password": "admin123", "role": "admin"},
}

INITIAL_PRODUCTS: dict[int, dict[str, Any]] = {
    101: {"product_id": 101, "name": "机械键盘", "price": 199.0, "stock": 50},
    102: {"product_id": 102, "name": "无线鼠标", "price": 89.5, "stock": 80},
    103: {"product_id": 103, "name": "27 英寸显示器", "price": 599.0, "stock": 20},
}

INITIAL_ORDERS: dict[int, dict[str, Any]] = {
    1001: {"order_id": 1001, "user_id": 1, "product_id": 101, "quantity": 1, "status": "PAID", "amount": 199.0},
    1002: {"order_id": 1002, "user_id": 1, "product_id": 102, "quantity": 1, "status": "SHIPPED", "amount": 89.5},
    1003: {"order_id": 1003, "user_id": 2, "product_id": 103, "quantity": 1, "status": "PAID", "amount": 299.0},
    1004: {"order_id": 1004, "user_id": 1, "product_id": 102, "quantity": 1, "status": "CANCELLED", "amount": 59.9},
}

_lock = threading.Lock()
_products: dict[int, dict[str, Any]] = copy.deepcopy(INITIAL_PRODUCTS)
_orders: dict[int, dict[str, Any]] = copy.deepcopy(INITIAL_ORDERS)
_carts: dict[int, dict[str, Any]] = {}
_idempotency: dict[tuple[str, str, str], tuple[int, dict[str, Any]]] = {}
_next_order_id = 1005
_next_cart_id = 1


def reset_state() -> None:
    """Restore seed state. Called before every test-suite execution."""
    global _products, _orders, _carts, _idempotency, _next_order_id, _next_cart_id
    with _lock:
        _products = copy.deepcopy(INITIAL_PRODUCTS)
        _orders = copy.deepcopy(INITIAL_ORDERS)
        _carts = {}
        _idempotency = {}
        _next_order_id = 1005
        _next_cart_id = 1


def get_orders() -> dict[int, dict[str, Any]]:
    return _orders


def get_products() -> dict[int, dict[str, Any]]:
    return _products


def get_carts() -> dict[int, dict[str, Any]]:
    return _carts


def get_idempotency_store() -> dict[tuple[str, str, str], tuple[int, dict[str, Any]]]:
    return _idempotency


def next_order_id() -> int:
    global _next_order_id
    value = _next_order_id
    _next_order_id += 1
    return value


def next_cart_id() -> int:
    global _next_cart_id
    value = _next_cart_id
    _next_cart_id += 1
    return value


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