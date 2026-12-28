"""Mock e-commerce API used as the optional regression / acceptance fixture.

Business endpoints (normal mode):
  GET  /api/products
  POST /api/cart
  POST /api/orders
  GET  /api/orders/{order_id}
  POST /api/orders/{order_id}/cancel
  GET  /api/admin/users

Set MOCK_BUG_MODE=1 to enable the five seeded defects (see bug_mode.py).
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, Header, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from mock_api import seed
from mock_api.bug_mode import bug_mode

app = FastAPI(title="TestPilot Mock E-Commerce API", version="2.0.0")


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Map framework request validation failures to the documented 400 error contract."""
    locations = [tuple(error.get("loc") or ()) for error in exc.errors()]
    if any("quantity" in loc for loc in locations):
        error_code, message = "INVALID_QUANTITY", "商品数量必须为正整数"
    else:
        error_code, message = "VALIDATION_ERROR", "请求参数校验失败"
    return JSONResponse(status_code=400, content={"error_code": error_code, "message": message})


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str
    user_id: int
    username: str
    role: str


class Product(BaseModel):
    product_id: int
    name: str
    price: float
    stock: int


class ProductListResponse(BaseModel):
    items: list[Product]
    total: int


class CartRequest(BaseModel):
    product_id: int
    quantity: int


class CartResponse(BaseModel):
    cart_id: int
    user_id: int
    product_id: int
    quantity: int
    amount: float
    status: Literal["OPEN"]


class OrderCreateRequest(BaseModel):
    product_id: int
    quantity: int


class OrderResponse(BaseModel):
    order_id: int
    user_id: int
    product_id: int
    quantity: int
    status: Literal["PAID", "SHIPPED", "CANCELLED"]
    amount: float


class CancelOrderResponse(BaseModel):
    order_id: int
    status: Literal["CANCELLED"]


class AdminUser(BaseModel):
    user_id: int
    username: str
    role: str


class AdminUsersResponse(BaseModel):
    items: list[AdminUser]
    total: int


class ErrorResponse(BaseModel):
    error_code: str
    message: str


def _error_responses(*items: tuple[int, str, str, str]) -> dict[int | str, dict[str, Any]]:
    """Build OpenAPI error response declarations with concrete error_code examples."""
    responses: dict[int | str, dict[str, Any]] = {}
    for http_status, error_code, description, message in items:
        entry = responses.setdefault(
            http_status,
            {
                "model": ErrorResponse,
                "description": description,
                "content": {"application/json": {"examples": {}}},
            },
        )
        entry["content"]["application/json"]["examples"][error_code] = {
            "summary": error_code,
            "value": {"error_code": error_code, "message": message},
        }
    return responses


AUTH_ERROR_RESPONSES = _error_responses(
    (401, "UNAUTHORIZED", "缺少或无效的认证令牌", "缺少或无效的认证令牌"),
)


def _error(status_code: int, error_code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error_code": error_code, "message": message})


def _current_user(authorization: str | None) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    if not authorization or not authorization.startswith("Bearer "):
        return None, _error(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", "缺少或无效的认证令牌")
    token = authorization[len("Bearer "):].strip()
    user = seed.user_by_token(token)
    if user is None:
        return None, _error(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", "缺少或无效的认证令牌")
    return user, None


def _cached_idempotent(scope: str, user_id: int, key: str | None) -> JSONResponse | None:
    if not key:
        return None
    cached = seed.get_idempotency_store().get((scope, str(user_id), key))
    if cached is None:
        return None
    status_code, body = cached
    return JSONResponse(status_code=status_code, content=body, headers={"Idempotency-Replayed": "true"})


def _remember_idempotent(scope: str, user_id: int, key: str | None, status_code: int, body: dict[str, Any]) -> None:
    if key:
        seed.get_idempotency_store()[(scope, str(user_id), key)] = (status_code, body)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "bug_mode": bug_mode(), "version": "2.0.0"}


@app.post("/api/admin/reset")
def admin_reset() -> dict[str, Any]:
    """Reset seed state before a test-suite run (mock-only helper endpoint)."""
    seed.reset_state()
    return {"reset": True}


@app.post("/api/login", response_model=LoginResponse, responses=_error_responses(
    (401, "INVALID_CREDENTIALS", "用户名或密码错误", "用户名或密码错误"),
))
def login(payload: LoginRequest) -> Any:
    user = seed.authenticate(payload.username, payload.password)
    if user is None:
        return _error(status.HTTP_401_UNAUTHORIZED, "INVALID_CREDENTIALS", "用户名或密码错误")
    return {
        "token": f"token-{user['username']}",
        "user_id": user["user_id"],
        "username": user["username"],
        "role": user["role"],
    }


@app.get("/api/products", response_model=ProductListResponse, responses=AUTH_ERROR_RESPONSES)
def list_products(authorization: str | None = Header(default=None)) -> Any:
    _, err = _current_user(authorization)
    if err is not None:
        return err
    with seed.lock():
        items = [dict(item) for item in seed.get_products().values()]
    return {"items": items, "total": len(items)}


@app.post("/api/cart", status_code=status.HTTP_201_CREATED, response_model=CartResponse, responses=_error_responses(
    (400, "INVALID_QUANTITY", "购买数量必须为正整数", "购买数量必须为正整数"),
    (401, "UNAUTHORIZED", "缺少或无效的认证令牌", "缺少或无效的认证令牌"),
    (404, "PRODUCT_NOT_FOUND", "商品不存在", "商品不存在"),
))
def create_cart(payload: CartRequest, authorization: str | None = Header(default=None)) -> Any:
    user, err = _current_user(authorization)
    if err is not None:
        return err
    assert user is not None
    with seed.lock():
        product = seed.get_products().get(payload.product_id)
        if product is None:
            return _error(status.HTTP_404_NOT_FOUND, "PRODUCT_NOT_FOUND", "商品不存在")
        if payload.quantity <= 0:
            return _error(status.HTTP_400_BAD_REQUEST, "INVALID_QUANTITY", "购买数量必须为正整数")
        cart_id = seed.next_cart_id()
        cart = {
            "cart_id": cart_id,
            "user_id": user["user_id"],
            "product_id": payload.product_id,
            "quantity": payload.quantity,
            "amount": round(float(product["price"]) * payload.quantity, 2),
            "status": "OPEN",
        }
        seed.get_carts()[cart_id] = cart
        return cart


@app.post("/api/orders", status_code=status.HTTP_201_CREATED, response_model=OrderResponse, responses=_error_responses(
    (400, "INVALID_QUANTITY", "下单数量必须为正整数", "下单数量必须为正整数"),
    (401, "UNAUTHORIZED", "缺少或无效的认证令牌", "缺少或无效的认证令牌"),
    (404, "PRODUCT_NOT_FOUND", "商品不存在", "商品不存在"),
))
def create_order(
    payload: OrderCreateRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Any:
    user, err = _current_user(authorization)
    if err is not None:
        return err
    assert user is not None
    with seed.lock():
        replay = _cached_idempotent("create_order", user["user_id"], idempotency_key)
        if replay is not None:
            return replay
        product = seed.get_products().get(payload.product_id)
        if product is None:
            return _error(status.HTTP_404_NOT_FOUND, "PRODUCT_NOT_FOUND", "商品不存在")
        # BUG-04: negative order quantity is accepted in bug mode.
        if payload.quantity <= 0 and not (bug_mode() and payload.quantity < 0):
            return _error(status.HTTP_400_BAD_REQUEST, "INVALID_QUANTITY", "下单数量必须为正整数")
        order_id = seed.next_order_id()
        order = {
            "order_id": order_id,
            "user_id": user["user_id"],
            "product_id": payload.product_id,
            "quantity": payload.quantity,
            "status": "PAID",
            "amount": round(float(product["price"]) * payload.quantity, 2),
        }
        seed.get_orders()[order_id] = order
        _remember_idempotent("create_order", user["user_id"], idempotency_key, status.HTTP_201_CREATED, order)
        return JSONResponse(status_code=status.HTTP_201_CREATED, content=order)


@app.get("/api/orders/{order_id}", response_model=OrderResponse, responses=_error_responses(
    (401, "UNAUTHORIZED", "缺少或无效的认证令牌", "缺少或无效的认证令牌"),
    (403, "FORBIDDEN", "无权访问他人订单", "无权访问他人订单"),
    (404, "ORDER_NOT_FOUND", "订单不存在", "订单不存在"),
))
def get_order(order_id: int, authorization: str | None = Header(default=None)) -> Any:
    if bug_mode():
        # BUG-03: missing or invalid token is silently mapped to alice in bug mode.
        if not authorization or not authorization.startswith("Bearer "):
            user = seed.USERS["alice"]
        else:
            user = seed.user_by_token(authorization[len("Bearer "):].strip()) or seed.USERS["alice"]
    else:
        user, err = _current_user(authorization)
        if err is not None:
            return err
    assert user is not None

    with seed.lock():
        order = seed.get_orders().get(order_id)
        if order is None:
            return _error(status.HTTP_404_NOT_FOUND, "ORDER_NOT_FOUND", "订单不存在")
        # BUG-01: ownership check is skipped in bug mode.
        if not bug_mode() and order["user_id"] != user["user_id"]:
            return _error(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "无权访问他人订单")
        return dict(order)


@app.post("/api/orders/{order_id}/cancel", response_model=CancelOrderResponse, responses=_error_responses(
    (401, "UNAUTHORIZED", "缺少或无效的认证令牌", "缺少或无效的认证令牌"),
    (403, "FORBIDDEN", "无权操作他人订单", "无权操作他人订单"),
    (404, "ORDER_NOT_FOUND", "订单不存在", "订单不存在"),
    (409, "ORDER_NOT_CANCELABLE", "已发货订单不能取消", "已发货订单不能取消"),
    (409, "ORDER_ALREADY_CANCELLED", "订单已取消，不能重复取消", "订单已取消，不能重复取消"),
))
def cancel_order(
    order_id: int,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Any:
    user, err = _current_user(authorization)
    if err is not None:
        return err
    assert user is not None

    with seed.lock():
        orders = seed.get_orders()
        order = orders.get(order_id)
        if order is None:
            return _error(status.HTTP_404_NOT_FOUND, "ORDER_NOT_FOUND", "订单不存在")
        if order["user_id"] != user["user_id"]:
            return _error(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "无权操作他人订单")
        replay = _cached_idempotent(f"cancel_order:{order_id}", user["user_id"], idempotency_key)
        if replay is not None:
            return replay

        current_status = order["status"]
        if current_status == "PAID":
            order["status"] = "CANCELLED"
            body = {"order_id": order_id, "status": "CANCELLED"}
            _remember_idempotent(f"cancel_order:{order_id}", user["user_id"], idempotency_key, 200, body)
            return body
        if current_status == "SHIPPED":
            # BUG-02: SHIPPED orders can be cancelled in bug mode.
            if bug_mode():
                order["status"] = "CANCELLED"
                body = {"order_id": order_id, "status": "CANCELLED"}
                _remember_idempotent(f"cancel_order:{order_id}", user["user_id"], idempotency_key, 200, body)
                return body
            return _error(status.HTTP_409_CONFLICT, "ORDER_NOT_CANCELABLE", "已发货订单不能取消")
        # CANCELLED
        return _error(status.HTTP_409_CONFLICT, "ORDER_ALREADY_CANCELLED", "订单已取消，不能重复取消")


@app.get("/api/admin/users", response_model=AdminUsersResponse, responses=_error_responses(
    (401, "UNAUTHORIZED", "缺少或无效的认证令牌", "缺少或无效的认证令牌"),
    (403, "FORBIDDEN", "需要管理员权限", "需要管理员权限"),
))
def admin_users(authorization: str | None = Header(default=None)) -> Any:
    user, err = _current_user(authorization)
    if err is not None:
        return err
    assert user is not None
    # BUG-05: regular users can access the admin endpoint in bug mode.
    if not bug_mode() and user.get("role") != "admin":
        return _error(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "需要管理员权限")
    with seed.lock():
        items = [
            {"user_id": item["user_id"], "username": item["username"], "role": item["role"]}
            for item in seed.USERS.values()
        ]
    return {"items": items, "total": len(items)}