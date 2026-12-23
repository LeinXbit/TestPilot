# 订单服务 API 接口说明

## 基础信息

- 服务地址（本地模拟）：`http://127.0.0.1:8001`
- 请求与响应均为 JSON。
- 需要认证的接口使用请求头：`Authorization: Bearer <token>`。
- 错误响应格式：`{"error_code": string, "message": string}`。

## POST /api/login

用户登录。

请求体：`{"username": "alice", "password": "alice123"}`。

成功响应 200：`{"token": "token-alice", "user_id": 1, "username": "alice"}`。

失败响应 401：`{"error_code": "INVALID_CREDENTIALS", "message": "用户名或密码错误"}`。

## GET /api/orders/{order_id}

查询订单详情，需要登录。

成功响应 200：订单对象 `{"order_id": 1001, "user_id": 1, "status": "PAID", "amount": 199.0}`。status 取值：PAID、SHIPPED、CANCELLED。

错误响应：

- 401 `UNAUTHORIZED`：缺少或无效令牌。
- 403 `FORBIDDEN`：查询他人订单（水平越权）。
- 404 `ORDER_NOT_FOUND`：订单不存在。

## POST /api/orders/{order_id}/cancel

取消订单，需要登录，无请求体。

成功响应 200：`{"order_id": 1001, "status": "CANCELLED"}`。

错误响应：

- 401 `UNAUTHORIZED`：缺少或无效令牌。
- 403 `FORBIDDEN`：取消他人订单。
- 404 `ORDER_NOT_FOUND`：订单不存在。
- 409 `ORDER_NOT_CANCELABLE`：订单已发货，不允许取消。
- 409 `ORDER_ALREADY_CANCELLED`：订单已取消，不能重复取消。

## 测试数据说明

本地模拟服务提供两个用户：alice（user_id=1）与 bob（user_id=2）。alice 拥有 PAID、SHIPPED、CANCELLED 三种状态的订单；bob 拥有一笔 PAID 订单，用于验证越权场景。每次测试执行前模拟服务会重置为初始种子数据。