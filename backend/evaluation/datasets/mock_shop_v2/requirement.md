# Mock Shop 完整业务验收夹具 V2

## 业务背景

Mock Shop 是一个用于验证 TestPilot 业务场景测试能力的电商接口夹具。系统包含商品浏览、购物车、订单、管理员四类业务能力，所有业务接口（除登录外）都必须认证后访问。

## 功能需求

### REQ-01 查看商品

登录用户可以查看商品列表。调用 GET /api/products 返回 200，响应包含 items 商品数组与 total 数量，items 至少包含一个商品。

验收标准：携带 alice 有效令牌请求 GET /api/products，返回 200 且 items 为非空数组。

### REQ-02 创建购物车

登录用户可以创建购物车。调用 POST /api/cart 提交 product_id 与 quantity，成功返回 201，包含 cart_id 且 status 为 OPEN。quantity 必须为正整数，否则返回 400 INVALID_QUANTITY；商品不存在返回 404 PRODUCT_NOT_FOUND。

验收标准：alice 使用 {{product:keyboard}} 和正整数数量创建购物车返回 201；数量为 0 返回 400 INVALID_QUANTITY。

### REQ-03 提交订单

登录用户可以提交订单。调用 POST /api/orders 提交 product_id 与 quantity，成功返回 201，包含 order_id、quantity 与 status=PAID。下单数量必须为正整数，数量为负数或 0 时必须返回 400 INVALID_QUANTITY，且不能创建订单；商品不存在返回 404 PRODUCT_NOT_FOUND。

验收标准：alice 提交正整数数量订单返回 201；提交负数数量返回 400 INVALID_QUANTITY；提交不存在的商品返回 404 PRODUCT_NOT_FOUND。

### REQ-04 查询订单与越权保护

登录用户只能查询自己的订单。查询本人订单返回 200 和订单详情；查询他人订单必须返回 403 FORBIDDEN，且不能泄露订单内容；订单不存在返回 404 ORDER_NOT_FOUND。

验收标准：alice 查询自己的订单返回 200；alice 查询 bob 的订单返回 403 FORBIDDEN。

### REQ-05 取消订单规则

已支付（PAID）的本人订单可以取消，返回 200 且 status 变为 CANCELLED。已发货（SHIPPED）的订单不允许取消，必须返回 409 ORDER_NOT_CANCELABLE。已取消（CANCELLED）的订单不能重复取消，必须返回 409 ORDER_ALREADY_CANCELLED。用户不能取消他人订单，返回 403 FORBIDDEN。

验收标准：取消本人 PAID 订单返回 200 CANCELLED；取消本人 SHIPPED 订单返回 409 ORDER_NOT_CANCELABLE；取消已取消订单返回 409 ORDER_ALREADY_CANCELLED；取消他人订单返回 403 FORBIDDEN。

### REQ-06 认证保护

除登录外的所有业务接口（商品、购物车、订单、管理员）都必须登录后访问。缺少令牌或令牌无效时返回 401，错误码 UNAUTHORIZED；不能以未认证身份读取订单或取消订单。

验收标准：未携带令牌或携带无效令牌访问受保护接口返回 401 UNAUTHORIZED。

### REQ-07 管理员权限

管理员接口 GET /api/admin/users 仅管理员可访问。管理员携带有效令牌返回 200，包含用户数组 items；普通用户携带有效令牌访问必须返回 403 FORBIDDEN。

验收标准：admin 访问管理员接口返回 200；alice 访问管理员接口返回 403 FORBIDDEN；未认证访问返回 401 UNAUTHORIZED。

## 非功能需求

- 所有错误响应必须包含 error_code 与 message 两个字段。
- 接口响应时间在本地环境下应小于 1 秒。
- 所有订单状态变更必须持久化到订单存储中，可通过查询接口验证。