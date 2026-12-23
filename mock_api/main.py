"""Mock e-commerce API used as the system under test.

Three endpoints:
  POST /api/login
  GET  /api/orders/{order_id}
  POST /api/orders/{order_id}/cancel

Set MOCK_BUG_MODE=1 to enable the two seeded defects (see bug_mode.py).
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Header, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from mock_api import seed
from mock_api.bug_mode import bug_mode

app = FastAPI(title="TestPilot Mock E-Commerce API", version="1.0.0")


class LoginRequest(BaseModel):
    username: str
    password: str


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


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "bug_mode": bug_mode()}


@app.post("/api/admin/reset")
def admin_reset() -> dict[str, Any]:
    """Reset seed orders before a test suite run (mock-only helper endpoint)."""
    seed.reset_state()
    return {"reset": True}


@app.post("/api/login")
def login(payload: LoginRequest) -> Any:
    user = seed.authenticate(payload.username, payload.password)
    if user is None:
        return _error(status.HTTP_401_UNAUTHORIZED, "INVALID_CREDENTIALS", "用户名或密码错误")
    return {
        "token": f"token-{user['username']}",
        "user_id": user["user_id"],
        "username": user["username"],
    }


@app.get("/api/orders/{order_id}")
def get_order(order_id: int, authorization: str | None = Header(default=None)) -> Any:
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


@app.post("/api/orders/{order_id}/cancel")
def cancel_order(order_id: int, authorization: str | None = Header(default=None)) -> Any:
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

        current_status = order["status"]
        if current_status == "PAID":
            order["status"] = "CANCELLED"
            return {"order_id": order_id, "status": "CANCELLED"}
        if current_status == "SHIPPED":
            # BUG-02: SHIPPED orders can be cancelled in bug mode.
            if bug_mode():
                order["status"] = "CANCELLED"
                return {"order_id": order_id, "status": "CANCELLED"}
            return _error(status.HTTP_409_CONFLICT, "ORDER_NOT_CANCELABLE", "已发货订单不能取消")
        # CANCELLED
        return _error(status.HTTP_409_CONFLICT, "ORDER_ALREADY_CANCELLED", "订单已取消，不能重复取消")