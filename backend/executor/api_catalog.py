"""Whitelisted API operations exposed to the Test Design Agent and the post-validator."""
from __future__ import annotations

API_OPERATIONS: list[dict] = [
    {
        "method": "POST",
        "path": "/api/login",
        "description": "用户登录，返回 token、user_id、username 与 role",
        "auth": "none",
        "request_body": {"username": "string", "password": "string"},
        "success": "200 {token, user_id, username, role}",
        "errors": [{"status": 401, "error_code": "INVALID_CREDENTIALS"}],
    },
    {
        "method": "GET",
        "path": "/api/products",
        "description": "查看商品列表，需要 Authorization: Bearer <token>",
        "auth": "required",
        "request_body": None,
        "success": "200 {items: [{product_id, name, price, stock}], total}",
        "errors": [{"status": 401, "error_code": "UNAUTHORIZED"}],
    },
    {
        "method": "POST",
        "path": "/api/cart",
        "description": "创建购物车，需要登录，数量必须为正整数",
        "auth": "required",
        "request_body": {"product_id": "integer", "quantity": "integer"},
        "success": "201 {cart_id, user_id, product_id, quantity, amount, status: OPEN}",
        "errors": [
            {"status": 400, "error_code": "INVALID_QUANTITY"},
            {"status": 401, "error_code": "UNAUTHORIZED"},
            {"status": 404, "error_code": "PRODUCT_NOT_FOUND"},
        ],
    },
    {
        "method": "POST",
        "path": "/api/orders",
        "description": "提交订单，需要登录，下单数量必须为正整数",
        "auth": "required",
        "request_body": {"product_id": "integer", "quantity": "integer"},
        "success": "201 {order_id, user_id, product_id, quantity, status: PAID, amount}",
        "errors": [
            {"status": 400, "error_code": "INVALID_QUANTITY"},
            {"status": 401, "error_code": "UNAUTHORIZED"},
            {"status": 404, "error_code": "PRODUCT_NOT_FOUND"},
        ],
    },
    {
        "method": "GET",
        "path": "/api/orders/{order_id}",
        "description": "查询订单详情，需要 Authorization: Bearer <token>，只能查询自己的订单",
        "auth": "required",
        "request_body": None,
        "success": "200 {order_id, user_id, product_id, quantity, status, amount}",
        "errors": [
            {"status": 401, "error_code": "UNAUTHORIZED"},
            {"status": 403, "error_code": "FORBIDDEN"},
            {"status": 404, "error_code": "ORDER_NOT_FOUND"},
        ],
    },
    {
        "method": "POST",
        "path": "/api/orders/{order_id}/cancel",
        "description": "取消订单，需要 Authorization: Bearer <token>，无请求体；已发货订单不可取消",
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
    {
        "method": "GET",
        "path": "/api/admin/users",
        "description": "查看用户列表，仅管理员可访问；普通用户访问返回 403",
        "auth": "required",
        "request_body": None,
        "success": "200 {items: [{user_id, username, role}], total}",
        "errors": [
            {"status": 401, "error_code": "UNAUTHORIZED"},
            {"status": 403, "error_code": "FORBIDDEN"},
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
    "INVALID_QUANTITY",
    "PRODUCT_NOT_FOUND",
]