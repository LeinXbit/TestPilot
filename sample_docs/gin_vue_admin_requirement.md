# Gin-Vue-Admin 管理后台接口测试需求

## 1. 服务健康检查

系统应提供 `GET /health` 接口用于存活探测，不需要登录；服务正常时返回 HTTP 200，响应体为 JSON 字符串 `"ok"`。

## 2. 登录验证码

登录前需要先调用 `POST /base/captcha` 获取图形验证码。接口不需要登录，返回 HTTP 200，响应体 JSON 的 `code` 为 0，`data.captchaId` 与 `data.picPath` 必须存在。

## 3. 管理员登录与错误处理

管理员使用 `POST /base/login` 登录，请求体包含 `username`、`password`、`captchaId`、`captcha` 四个字段。

- 使用正确的管理员账号、密码以及一组有效且未使用的验证码登录时，返回 HTTP 200，响应体 `code` 为 0，且 `data.token` 存在。
- 使用错误验证码（或不存在的 captchaId）登录时，返回 HTTP 200，响应体 `code` 为 7，`msg` 包含“验证码错误”。
- 验证码有效但密码错误时，返回 HTTP 200，响应体 `code` 为 7，`msg` 包含“用户名不存在或者密码错误”。

## 4. 用户信息接口鉴权

`GET /user/getUserInfo` 用于读取当前登录管理员信息，必须在请求头携带 `x-token: <JWT>`。成功后返回 HTTP 200，响应体 `code` 为 0，且 `data.userInfo` 存在。未携带 `x-token` 或携带无效 token 时，必须返回 HTTP 401，响应体 `code` 为 7。

## 5. 用户列表查询与鉴权

`POST /user/getUserList` 用于分页查询用户列表，请求头必须携带 `x-token`，请求体为 `{"page": 1, "pageSize": 2}`。成功后返回 HTTP 200，响应体 `code` 为 0，`data.list` 存在且 `data.total` 大于等于 0。未登录访问时必须返回 HTTP 401，响应体 `code` 为 7。