# 订单服务 V1.0 需求说明

## 背景

订单服务为电商系统的核心服务，提供用户登录、订单查询与订单取消能力。V1.0 需要保证用户只能访问自己的订单，并严格约束订单状态的合法迁移。

## 功能需求

### REQ-01 用户登录

用户使用用户名和密码登录。登录成功返回访问令牌；用户名不存在或密码错误时返回 401，错误码 INVALID_CREDENTIALS。

验收标准：正确凭据返回 200 且响应包含 token；错误密码返回 401 且 error_code 为 INVALID_CREDENTIALS。

### REQ-02 查询自己的订单

登录用户只能查询自己的订单。查询本人订单返回 200 和订单详情；查询他人订单必须返回 403，错误码 FORBIDDEN，且不能泄露订单内容；订单不存在返回 404，错误码 ORDER_NOT_FOUND。

验收标准：alice 查询自己的任一订单返回 200；alice 查询 bob 的订单返回 403 FORBIDDEN；查询不存在的订单返回 404 ORDER_NOT_FOUND。

### REQ-03 取消规则

已支付（PAID）的本人订单可以取消，取消后状态变为 CANCELLED 并返回 200。已发货（SHIPPED）的订单不允许取消，必须返回 409，错误码 ORDER_NOT_CANCELABLE，且订单状态保持不变。已取消（CANCELLED）的订单不能重复取消，必须返回 409，错误码 ORDER_ALREADY_CANCELLED。

验收标准：取消本人 PAID 订单返回 200 且 status 为 CANCELLED；取消本人 SHIPPED 订单返回 409 ORDER_NOT_CANCELABLE；对已取消订单再次取消返回 409 ORDER_ALREADY_CANCELLED。

### REQ-04 认证与越权保护

除登录外的所有订单接口都必须登录后访问：缺少令牌或令牌无效返回 401，错误码 UNAUTHORIZED。用户不能查询或取消他人的订单，否则返回 403，错误码 FORBIDDEN。

验收标准：未携带令牌或携带无效令牌查询/取消订单返回 401 UNAUTHORIZED；alice 取消 bob 的订单返回 403 FORBIDDEN。

## 非功能需求

- 所有错误响应必须包含 error_code 与 message 两个字段。
- 接口响应时间在本地环境下应小于 1 秒。
- 所有订单状态变更必须持久化到订单存储中，可通过查询接口验证。