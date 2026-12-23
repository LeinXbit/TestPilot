# 订单业务规则

## 登录与会话

用户使用用户名和密码登录。登录成功后返回用户令牌（token）和 user_id；用户名不存在或密码错误时，返回 401，错误码为 INVALID_CREDENTIALS。除登录接口外，所有订单接口都必须携带 `Authorization: Bearer <token>` 请求头；未携带、格式错误或令牌无效时返回 401，错误码为 UNAUTHORIZED。

## 订单查询权限

用户只能查询自己的订单。查询本人订单返回 200 及订单信息（order_id、user_id、status、amount）；查询他人订单必须返回 403，错误码为 FORBIDDEN，且不得返回任何订单数据；订单不存在时返回 404，错误码为 ORDER_NOT_FOUND。

## 取消规则：已支付订单

只有状态为 PAID 的本人订单可以取消。取消成功后订单状态变为 CANCELLED，接口返回 200 及 `{order_id, status: "CANCELLED"}`。

## 取消规则：已发货订单

已发货（SHIPPED）的订单不允许取消。用户尝试取消已发货订单时，系统必须返回 409，错误码为 ORDER_NOT_CANCELABLE，订单状态保持 SHIPPED 不变。该规则优先级高于普通取消流程。

## 取消规则：已取消订单

已取消（CANCELLED）的订单不能重复取消。重复取消必须返回 409，错误码为 ORDER_ALREADY_CANCELLED，订单状态保持 CANCELLED 不变。

## 取消的权限与异常

取消接口与查询接口一样需要登录：未携带或无效令牌返回 401 UNAUTHORIZED；取消他人订单返回 403 FORBIDDEN；订单不存在返回 404 ORDER_NOT_FOUND。所有错误响应体统一为 `{"error_code": "...", "message": "..."}`。