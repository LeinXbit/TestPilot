# Gin-Vue-Admin 接口约定（真实目标）

## 统一响应包

除 `/health` 外，gin-vue-admin 接口统一返回 JSON 壳：

```json
{"code": 0, "data": {}, "msg": "操作成功"}
```

- `code=0` 表示业务成功；`code=7` 表示业务失败（包括验证码错误、用户名或密码错误）。
- 登录失败等业务错误仍返回 HTTP 200，必须断言响应体的 `code` 与 `msg`，不能只看 HTTP 状态码。
- 鉴权中间件失败返回 HTTP 401，响应体为 `{"code": 7, "data": null, "msg": "未登录或非法访问，请登录"}`。

## 鉴权方式

登录成功后从 `data.token` 取出 JWT；访问受保护接口时放在请求头 `x-token` 中，不是 `Authorization: Bearer`。

## 接口清单

- `GET /health`：无需鉴权，HTTP 200，响应体为 JSON 字符串 `"ok"`。
- `POST /base/captcha`：无需鉴权，返回 `data.captchaId`、`data.picPath`、`data.captchaLength`、`data.openCaptcha`。
- `POST /base/login`：请求体 `{username, password, captcha, captchaId}`；验证码一次性使用，校验通过即失效；成功时 `code=0` 且 `data.token` 存在。
- `GET /user/getUserInfo`：请求头 `x-token`；成功时 `data.userInfo` 存在；无 token 或无效 token 返回 HTTP 401、`code=7`。
- `POST /user/getUserList`：请求头 `x-token`，请求体 `{page, pageSize}`；成功时 `data.list` 存在且 `data.total` 为非负整数；未登录返回 HTTP 401、`code=7`。

## 测试夹具约束

- 用户名、密码、token、验证码必须使用占位符：`{{gva:username}}`、`{{gva:password}}`、`{{gva:wrong_password}}`、`{{token:admin}}`、`{{token:invalid}}`。
- 有效验证码一次性使用：正常管理员登录用例使用 `{{captcha_id:valid1}}` + `{{captcha:valid1}}`；错误密码用例使用 `{{captcha_id:valid2}}` + `{{captcha:valid2}}`；验证码错误用例使用 `{{captcha_id:invalid}}` + `{{captcha:wrong}}`。