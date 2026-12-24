"""Whitelisted API operations exposed to the Test Design Agent and the post-validator."""
from __future__ import annotations

API_OPERATIONS: list[dict] = [
    {
        "method": "POST",
        "path": "/api/login",
        "description": "用户登录，返回 token 与 user_id",
        "auth": "none",
        "request_body": {"username": "string", "password": "string"},
        "success": "200 {token, user_id, username}",
        "errors": [{"status": 401, "error_code": "INVALID_CREDENTIALS"}],
    },
    {
        "method": "GET",
        "path": "/api/orders/{order_id}",
        "description": "查询订单详情，需要 Authorization: Bearer <token>",
        "auth": "required",
        "request_body": None,
        "success": "200 {order_id, user_id, status, amount}",
        "errors": [
            {"status": 401, "error_code": "UNAUTHORIZED"},
            {"status": 403, "error_code": "FORBIDDEN"},
            {"status": 404, "error_code": "ORDER_NOT_FOUND"},
        ],
    },
    {
        "method": "POST",
        "path": "/api/orders/{order_id}/cancel",
        "description": "取消订单，需要 Authorization: Bearer <token>，无请求体",
        "auth": "required",
        "request_body": None,
        "success": "200 {order_id, status: CANCELLED}",
        "errors": [
            {"status": 401, "error_code": "UNAUTHORIZED"},
            {"status": 403, "error_code": "FORBIDDEN"},
            {"status": 404, "error_code": "ORDER_NOT_FOUND"},
            {"status": 409, "error_code": "ORDER_NOT_CANCELABLE"},
            {"status": 409, "error_code": "ORDER_ALREADY_CANCELLED"},
        ],
    },
]

ERROR_CODES: list[str] = [
    "INVALID_CREDENTIALS",
    "UNAUTHORIZED",
    "FORBIDDEN",
    "ORDER_NOT_FOUND",
    "ORDER_NOT_CANCELABLE",
    "ORDER_ALREADY_CANCELLED",
]