# Mock Shop 验收夹具

该目录保存 TestPilot 业务验收夹具的 Ground Truth，不参与产品默认测试目标选择。

- `mock_shop.json`：7 条业务规则、5 个预埋缺陷与需求/接口映射。
- 需求文档：`sample_docs/acceptance_mock_shop.md`。
- 被测服务：`mock_api/main.py`，正常模式不注入缺陷；设置 `MOCK_BUG_MODE=1` 启用 BUG-01 至 BUG-05。
- OpenAPI 描述：`mock_api/openapi.json`（由 FastAPI 应用生成，包含商品/购物车/订单/管理员接口）。

## 安全说明

- Mock Shop 是可选示例/回归夹具，不是隐含默认测试目标。
- 5 个预埋缺陷只存在于本地 Mock 服务，不涉及任何生产或外部地址。
- 验收时先启动正常模式确认 0 误报，再启动 Bug 模式确认预埋缺陷被检出；不得把缺陷位置提前暴露给生成用例的 Agent。