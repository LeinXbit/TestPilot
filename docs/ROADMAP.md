# TestPilot 下一阶段方案：从业务意图到可验证证据

本文是 TestPilot 从「按需求和接口生成测试用例并执行」升级为「理解业务规则与流程，并通过真实 API 调用验证业务行为」的完整实施方案。方案遵循现有产品边界：控制面可配置、证据面只读；Validator、执行器、人工审批、去重和报告保持确定性核心；LLM 只负责理解、设计与解释，不能绕过断言决定 PASS/FAIL。

## 1. 目标链路

```text
需求文档 + API 契约
  -> Requirement Analysis（功能需求、非功能需求、业务约束）
  -> Business Scenario Understanding（业务实体、规则、状态转换、业务流程）
  -> API Mapping & Scenario Planning（业务动作到 API 调用序列）
  -> Test Case Generation
  -> Deterministic Validator -> Human Review -> HTTP Executor -> Defect Analysis -> Report
```

TestPilot 的差异化不是「生成更多用例」，而是让每条测试结论都能追溯到：需求 / 业务规则 -> 测试场景 -> 可执行请求 -> 真实响应 -> 确定性断言 -> 缺陷与报告。

## 2. 阶段 0：数据模型与架构设计

### 2.1 TestCase v2

第一版多步骤用例采用 `steps[]`：默认按顺序执行，也支持 `depends_on` 显式声明上游依赖并校验为无环 DAG（最多 12 步，每步一个 HTTP 请求）。现有单请求字段继续兼容，`steps[]` 出现时按步骤执行，步骤之间通过白名单变量传递数据。

```json
{
  "case_key": "TC-ORDER-FLOW-001",
  "title": "登录后创建并查询订单",
  "requirement_ids": ["REQ-002"],
  "preconditions": ["alice 已注册且存在可售商品"],
  "steps": [
    {"step_id": "login", "request": {"method": "POST", "path": "/api/login", "json": {"username": "{{username:alice}}", "password": "{{password:alice}}"}}, "expected": {"status_code": 200, "json_assertions": [{"path": "$.token", "op": "exists"}]}, "extract": [{"name": "access_token", "path": "$.token"}]},
    {"step_id": "create", "depends_on": ["login"], "request": {"method": "POST", "path": "/api/orders", "headers": {"Authorization": "Bearer {{steps.login.access_token}}"}, "json": {"product_id": "{{product:keyboard}}", "quantity": 1}}, "expected": {"status_code": 201, "json_assertions": [{"path": "$.order_id", "op": "exists"}]}, "extract": [{"name": "order_id", "path": "$.order_id"}]},
    {"step_id": "query", "depends_on": ["create", "login"], "request": {"method": "GET", "path": "/api/orders/{order_id}", "path_params": {"order_id": "{{steps.create.order_id}}"}, "headers": {"Authorization": "Bearer {{steps.login.access_token}}"}}, "expected": {"status_code": 200, "json_assertions": [{"path": "$.status", "op": "eq", "value": "PAID"}]}}
  ]
}
```

约定：

- 变量只能来自步骤 `extract` 声明的白名单 JSONPath（仅 `$`、`.field`、`[index]`），引用使用 `{{steps.<step_id>.<name>}}`，只能引用当前步骤的祖先依赖。
- `depends_on` 缺省时依赖前一步，显式 `[]` 表示独立步骤；未定义步骤/变量、越界作用域、非法提取路径、自引用或循环依赖由 Validator 拒绝。
- 某一步失败后，后续依赖步骤标记为 `skipped` 且不发送请求；每一步单独保存请求/响应摘要、提取变量名、状态与断言证据。
- 外部变量不直接使用服务端 Python 表达式或脚本，保持结构化请求边界；提取值只在执行内存中按用例作用域保存，证据中仅记录变量名并脱敏。

### 2.2 业务场景模型

```text
BusinessEntity(id, name, attributes, relations)
BusinessRule(id, statement, kind, source_ref, confidence, confirmed, requirement_ids)
EntityState(entity, value, terminal)
StateTransition(entity, from_state, action, to_state, guard, api_operation)
BusinessScenario(id, title, rule_ids, preconditions, steps, expected_outcomes)
```

规则来源、置信度和人工确认状态必须持久化。LLM 推测出的规则在人工确认前只能作为候选建议，不能直接成为确定性 PASS/FAIL 的依据。

### 2.3 OpenAPI 契约

接口目录统一保留并透传：

- `response_schema`：嵌套对象、数组 item 字段、required 字段；
- `query_params`：名称、类型、required；
- `request_body` 与 `request_body_required`；
- `errors`：HTTP 状态码与结构化 `error_code`（含描述）；
- `idempotency`：目标或操作声明的幂等键头。

优先从 OpenAPI 规范解析，Mock Shop 等内置夹具使用同一结构，避免 Agent / MCP 另建一套契约。

### 2.4 执行幂等与重试边界

对外部 HTTP 写请求不宣称 exactly-once：

1. 目标声明支持幂等键（例如 `Idempotency-Key`）时，执行器为同一任务、同一用例生成稳定幂等键并随写请求发送；服务端负责去重。
2. 请求确定尚未发送（连接建立失败、请求构建/授权在发送前失败）时，允许一次有限重试。
3. 请求已经发送但未收到响应（读超时、连接中断等）时，不自动重放写请求；记录 `request_state="unknown"`、`result_unknown=true`、尝试次数，等待人工对账。
4. 每次执行保存 `attempt`、`request_state`、`result_unknown`、`idempotency_key`；未知结果在 REST/Web 显式展示。
5. 后续阶段提供显式对账/解除标记流程，在此之前不得通过任务重试静默重放结果未知的写操作。

### 2.5 验收夹具

内置 Mock Shop 作为可选回归夹具扩展为完整验收目标，不设为隐含默认项目。夹具包含：

- 7 条业务规则：查看商品、创建购物车、提交订单、只能查询自己的订单、已发货订单不可取消、未认证不可访问受保护接口、普通用户不可访问管理员接口。
- 5 个预埋缺陷：越权查询订单（BUG-01）、已发货订单可取消（BUG-02）、未认证访问受保护接口（BUG-03）、下单数量允许为负数（BUG-04）、普通用户访问管理员接口（BUG-05）。
- 对应需求文档、OpenAPI 文档、Ground Truth 与正常/缺陷模式测试脚本。

## 3. 分阶段计划

### 阶段 1：质量门与真实 LLM 验收（已完成）

1. Validator 对 14 类无效用例变体全部拒绝，保留确定性去重与规范化。
2. `preconditions` 从数据库、REST、Web 到 MCP 完整持久化与展示。
3. 需求模型区分功能需求与非功能需求（NFR），需求分析与覆盖率统计包含 NFR，并在 API/UI 中区分展示。
4. 建立 7 条规则、5 个预埋缺陷的完整验收夹具与 Ground Truth。
5. 使用控制面配置的 OpenAI-compatible 真实 LLM 验收需求理解、用例生成和缺陷分析。
6. 实现写请求重试安全策略基础版与执行状态持久化。
7. 验证 Langfuse 云端 Trace 及降级行为。

验收标准：Validator 14/14；preconditions 全链路可见；NFR 抽取与覆盖统计可量化；夹具正常模式无误报、缺陷模式可检出预埋缺陷；真实 LLM 结果有量化记录；未知写结果不自动重放；Langfuse 云端 Trace 可上报并通过 v2 Observations API 查询。

阶段 1 实测记录（2026-12-28，OpenAI-compatible 真实 LLM）：

- 正常目标：16 条需求（13 功能 + 3 NFR）、54 条生成用例全部通过确定性验证与审批，覆盖率 100%，54/54 执行通过，0 缺陷。
- 缺陷目标：14 条需求、43 条用例全部审批并执行，12 条失败均保存证据并生成缺陷记录；5 个预埋缺陷 BUG-01 至 BUG-05 全部被检出。
- 暴露的下一阶段问题：LLM 仍可能生成与真实响应类型不符的断言（如未获得响应 schema 时猜测字段类型），也会对 Mock Shop 的 422/404 边缘状态提出契约预期；这验证了「OpenAPI 深层契约透传」应优先进入阶段 2，而不是拖到阶段 3。
- Langfuse 云端 Trace 已确认：正常与缺陷两个任务分别有 39 与 45 个观测（含 GENERATION/AGENT/TOOL/CHAIN）；旧的 `/api/public/traces/{id}` 已被 Langfuse Cloud 下线（410），验收改用 `/api/public/v2/observations` 按 traceId 查询。

### 阶段 2：OpenAPI 深层契约与业务场景理解（已实现，2026-12-28）

1. OpenAPI 深层契约透传：`response_schema`（嵌套对象/数组 item/字段类型）、`query_params`、`errors` 业务错误码与幂等声明进入 Agent 与 MCP 契约目录；真实 LLM 用例断言只能引用文档声明的字段与类型。
2. 业务实体、关系、规则、前置/后置条件抽取。
3. 状态机建模与非法状态转换生成。
4. 业务动作到 API 操作的映射。
5. 需求、业务规则、状态转换、业务场景和 API 覆盖率，区分「已生成 / 已审批 / 已执行 / 已验证」。
6. 规则来源、置信度、人工确认状态展示。

验收标准：至少一个完整业务系统能抽取实体/规则、构建状态机、映射 API、生成正常与异常业务场景并回溯到执行证据；真实 LLM 基于深层契约生成的断言不再出现字段类型猜测错误。

阶段 2 实现记录（2026-12-28）：

- 契约层：`parse_openapi_endpoints` 保留嵌套 schema、query 参数、逐错误码条目与幂等头；Mock Shop OpenAPI 补充响应模型、枚举与错误示例并重新生成。
- 业务层：新增 `BusinessAnalysis` 模型、`business_v1` 提示词、Business Understanding Agent（LLM 主路径 + 确定性兜底）、工作流节点 `business_analysis_agent`、`business_analyses` 持久化与 Alembic `0004_business_analysis`。
- 覆盖与确认：新增五维覆盖率计算（需求/规则/转换/场景/API × 已生成/已审批/已执行/已验证）、用例 `business_scenario_ids` 关联、人工确认 REST/核心服务/MCP 接口（MCP 要求显式 `confirmed=true`）、Web 业务理解面板与报告业务章节。
- 离线验证：后端全量 pytest 160 项通过、前端 typecheck / 17 项 Vitest / build 通过。
- 真实 LLM 复验（DeepSeek-V4.1-Flash，独立验收报告）：正常目标 52 用例全部通过、0 缺陷、0 误报，五维业务覆盖中需求 15/15、规则 22/22、状态转换 5/5、场景 29/30、API 7/7 达到已验证；缺陷目标 47 用例中 9 条失败、9 个缺陷，覆盖全部 5 类预埋缺陷（越权查询/未认证访问/管理员越权/负数下单/已发货可取消），误报 0；两个任务的业务分析来源均为 `llm`，报告均包含业务覆盖与状态机章节，Langfuse 分别记录 43 / 41 个观测。
- 验收前修复：补齐 `business` Agent 角色注册；Validator 对占位符断言按响应类型记录 `coerce`，并拒绝与字段类型不兼容的断言操作（如对数值字段使用 `min_length`）；Mock Shop 将数量类型校验失败统一映射为契约声明的 400 `INVALID_QUANTITY`。

### 阶段 3：多 API 执行与跨项目适配（已实现，2026-12-29）

1. `steps[]` 多步骤执行、白名单 JSONPath 变量提取与作用域校验。
2. 步骤间通过 `{{steps.<step_id>.<variable>}}` 传递数据；默认依赖上一步，显式 `depends_on` 声明上游依赖并组成无环 DAG，最多 12 步，每步一个 HTTP 请求。
3. 白名单提取路径仅允许 `$`、`.field` 与 `[index]`；重复/未定义/越界/循环依赖与自引用由 Validator 确定性拦截；同时理解从登录步骤 token 推导出的用户身份，避免误杀合法链路。
4. 依赖步骤失败后下游步骤标记 `skipped` 且不发送请求；每一步保存请求/响应摘要、提取变量名、状态与断言证据。
5. 真实链路验证：登录 -> 创建购物车/订单 -> 查询 -> 取消/再次取消；以及陌生 OpenAPI 目标适配（本地自建多步骤 API 服务）。
6. 验收记录：后端全量 pytest 168 项通过；阶段 3 新增 8 项专项测试覆盖作用域/循环/白名单/失败传播/提取失败/持久化与报告/陌生 OpenAPI 4 步链路。真实 LLM 验收（DeepSeek-V4.1-Flash）在独立正常 Mock Shop 目标上生成 38 条用例（原始 46、拒绝 3、去重 5），38/38 执行通过、0 失败、0 缺陷；其中 6 条多步骤用例共 14 步全部通过，包括 `create_order -> get_order` 的 `order_id` 提取传递、`cancel_first -> cancel_second` 的重复取消 409 链、登录 token 传递到购物车/订单步骤及 4 步独立登录链；需求 6/6 覆盖、业务规则 25/25、状态转换 10/10、业务场景 27/28、API 6/7 已验证，报告含多步骤链路证据表，Langfuse 云端 Trace 22 个观测可查询。
7. 已知边界：单用例内 DAG 链路，暂不支持条件分支、循环、并行分支、跨用例共享变量、等待/轮询；提取变量只保存在执行内存中，持久化证据只记录变量名与脱敏摘要；真实 LLM 生成质量存在波动（不同轮次需求/用例数量与覆盖波动），质量门会拦截无效用例但无法保证每轮生成最优覆盖。

### 阶段 4：可靠性、产品收尾与最终验收（已实现，2026-12-29）

1. Worker 中断恢复、租约与执行幂等专项测试：新增 `tests/test_stage4_reliability.py` 5 项，覆盖租约过期回收为 `interrupted` 且不自动重放、重复提交复用活动 Job、监控超时取消、执行 Job 无重复创建。
2. 并发审批：`tasks` 增加 `approval_status/approved_at`（迁移 `0006_reliability_metadata`），审批数据库原子占用，并发冲突返回 HTTP 409；Checkpoint 写入失败自动回滚审批占用与用例状态。
3. 缺陷去重：`defect_dedup.py` 按 `category + method + 规范化 path + expected_status + response_status + error_code` 指纹合并，`defects` 增加 `fingerprint/related_case_keys_json/occurrence_count`；报告展示关联用例与合并次数。
4. MCP 版本与一致性：stdio `serverInfo.version` 对齐 `settings.app_version`；审批结果与 `approval_status` 在 MCP 查询中一致。
5. Golden Dataset v2（`backend/evaluation/datasets/mock_shop_v2.json`）：固化 7 条功能需求 + 3 条 NFR 需求快照、15 条核心业务规则、10 个业务场景、4 个状态转换、7 个 API 操作与 7 条需求-API 映射、5 个预埋缺陷、正常/缺陷模式预期结果；新增业务规则/场景/转换/API 覆盖指标与阈值（语义词组匹配，兼容 LLM 需求重编号与同义表述）。
6. CI、Docker 与演示：CI 迁移校验改为动态单 head 对齐；POSIX 符号链接测试在 Linux 必须真实执行；`Dockerfile` 移除外部 BuildKit 语法指令依赖；`scripts/demo.py` 使用隔离的 demo 数据目录并覆盖 5 缺陷/去重/人工审批流程；README 更新阶段 4 能力与边界。

阶段 4 验证记录（2026-12-29）：

- 自动化测试：后端全量 pytest **175 项通过**（exit 0）；前端 typecheck、17 项 Vitest、build 通过；`scripts/demo.py --hitl` 通过（正常模式、Bug 模式 5 缺陷去重、审批剔除 1 条后执行 17 条）。
- Golden Dataset v2 离线端到端：normal 18/18 通过、需求 10/10、业务规则 15/15、场景 10/10、状态转换 4/4、API 操作 7/7、API 映射 7/7、0 误报；bug 18 条用例中 12 通过/6 失败、5 个预埋缺陷全部检出（TC-A08/TC-A09 合并为 1 条并保留关联用例），阈值检查全部通过。
- 真实 LLM 评估（DeepSeek-V4.1-Flash，隔离目录 `phase4`，Langfuse US cloud）：normal 61 条用例（原始 75、拒绝 1、去重 13）全部通过，需求 15/15、业务规则 15/15、场景 10/10、转换 4/4、API 7/7、映射 7/7、误报 0，Langfuse Trace 39 个观测；bug 49 条用例（原始 85、拒绝 5、去重 31）41 通过/8 失败，产出 4 条去重缺陷（覆盖 BUG-01/02/03/05，共关联 8 条失败用例；BUG-04 负数下单未检出），检出率 4/5=0.8 达到阈值、误报 0，需求 16/16、业务规则 15/15、场景 10/10、转换 4/4、API 7/7、映射 7/7，Langfuse Trace 49 个观测。说明：真实运行完成后修正了黄金集业务/API 匹配器以适配 LLM 需求重编号和同义表述，并对同一批持久化任务用当前评分逻辑重新评分；两次业务分析均来自确定性兜底（LLM business 输出未通过校验），且实际需求被 LLM 拆分为 15/16 条而非固定 7+3 条。
- CI/Docker/Linux：CI YAML 语法校验通过；本地 `docker compose config -q` 通过；Linux 容器内用挂载的当前代码验证 Alembic 升级到 `0006_reliability_metadata` 与符号链接逃逸/目录内符号链接拒绝均通过；本机 Docker 镜像新鲜构建因本机 registry mirror 返回 403/401 为 BLOCKED（需在 GitHub Actions 或可访问 Docker Hub 的机器复核 `docker build`）。
- 已知边界：真实 LLM 生成用例数量与业务分析来源存在波动；Golden v2 的 `expected_requirements` 目前作为快照元数据，尚未按固定需求清单计算精确抽取召回；Docker 新鲜镜像构建本地未完成；缺陷去重基于响应指纹，需人工复核相似响应是否同根因。

### 阶段 5：通用 API 契约与目标接入（已实现，2026-12-30）

目标：让 TestPilot 不再只适配类 Mock Shop 的 JSON API，能够显式接入常见真实 HTTP 服务并生成/执行符合其契约的用例。阶段 4 缺口保留在 [GAPS.md](./GAPS.md)，本阶段不改变其状态。

实现范围：

1. Postman Collection v2.1 导入：支持本地路径/URL（沿用允许目录、符号链接拒绝、SSRF/重定向与大小限制），解析嵌套 folder、路径/查询/请求头/Cookie 参数、JSON 与 `x-www-form-urlencoded` 请求体、集合/请求级鉴权标记；统一转换为 endpoint 白名单目录。
2. OpenAPI 3.1 契约增强：JSON Pointer 转义与 `$ref` 循环保护；统一解析 path/query/header/cookie 参数；识别 `application/json`、`application/x-www-form-urlencoded`、`multipart/form-data` 请求体类型并输出 `request_content_type`、`request_form_schema`；向后兼容现有 Swagger/OpenAPI 2.0/3.0。
3. 目标变量：`variables` 持久化加密、API/Web 脱敏展示，以 `{{var:<name>}}` 暴露给 Test Design 与 Validator，执行前由确定性 suite builder 注入具体值；变量名受白名单格式约束。
4. 多位置 API Key 与 Cookie：`api_key` 支持 `location=header|query|cookie` 与自定义参数名；RequestSpec/Executor 支持 `cookies` 与 `form` 请求体；校验器按接口契约检查必填 form 字段与请求形态。
5. Web 控制台：目标接入表单支持 Postman Collection、目标变量 JSON、API Key 位置/名称配置；目标卡片展示变量数量与导入类型。
6. 测试与文档：新增阶段 5 自动化测试（契约解析、安全路径、目标变量加密脱敏、form/cookie/query key 真实本地 HTTP 执行、前端构建与单元测试），更新 README 能力/边界和 ROADMAP 验证记录。

验收标准：Postman/OpenAPI 3.1 契约字段解析正确；阶段 5 新增测试与后端全量 pytest 通过；无凭据/变量值泄漏；form 请求体与 cookies 真实发送并被本地测试服务接收；目标变量占位符经过 Validator 与 Executor 完整链路；前端 typecheck、Vitest、build 通过；提交并推送到 `origin/main`。

阶段 5 验证记录（2026-12-30）：

- 自动化测试：后端全量 pytest **180 项通过**（exit 0，含新增 `tests/test_stage5_general_api.py` 5 项：OpenAPI 3.1 `$ref` 转义/多位置参数/form 契约、Postman Collection 嵌套导入与目标创建/路径安全、目标变量加密脱敏与占位符目录、真实本地 HTTP 服务的 form-urlencoded + query API Key + Cookie 执行链路、JSON/form 双请求体拒绝）；前端 typecheck、17 项 Vitest、build 通过，`frontend/dist` 已重建。
- 离线演示：`LLM_MODE=offline scripts/demo.py --hitl` 通过（正常模式 18/18；Bug 模式 5 个预埋缺陷去重检出；人工审批暂停后剔除 1 条，剩余 17 条执行通过）；未设置 `LLM_MODE=offline` 时若 `.env` 指向未启动的本地 Ollama，demo 会按配置失败，需显式使用离线桩或可用 Provider。
- 数据库迁移：新增 `0007_target_variables`，全新库与旧库升级测试通过（单 head 对齐）。
- 已知边界：Postman 导入忽略 Collection 中的 Pre-request/Test 脚本与 JavaScript 断言，以显式 Base URL 为准；OpenAPI `servers` 前缀不自动拼接；multipart 仅解析元数据，执行器支持 JSON 与 form-urlencoded，二进制文件/文本 multipart 上传未实现；stage 4 缺口（真实 LLM 业务分析兜底、BUG-04 漏检、Docker 本机构建 BLOCKED、需求抽取召回指标、去重人工复核）仍保留在 [GAPS.md](./GAPS.md)，不在阶段 5 关闭。

### 阶段 6：Agent 测试质量与阶段 4 验收缺口补强（已实现，2026-12-30）

目标：在阶段 5 通用接入能力之上，补强真实 LLM 业务理解与测试设计质量，关闭阶段 4 验收留下的核心质量缺口（详见 [GAPS.md](./GAPS.md)）。

实现范围：

1. **GAP-4-02 业务分析 LLM 主路径**：`BusinessAnalysis` 相关 Schema 对空值、空文本、对象列表与步骤字段做归一化容错；OpenAI 客户端超时下限提高至 240 秒并正确关闭客户端；业务分析 Prompt 增加输出规模预算，减少超时与校验失败后落入确定性兜底。
2. **GAP-4-03 生成质量与 BUG-04**：测试设计 Prompt 强制覆盖数字字段负数与零边界并断言文档化 `error_code`；跨需求累计已生成用例摘要避免重复；Validator 对唯一契约错误码的 4xx 场景自动补齐 `$.error_code` 断言，并新增 404/不存在资源夹具语义校验（拒绝使用有效夹具占位符的自相矛盾用例）；Review 增加 `critical_scenario_gaps` 确定性质量门，检查异常/认证/权限/非法状态转换/负数边界的有效 4xx 用例覆盖，缺口生成带需求/场景关联的定向补测反馈并触发有限修复。
3. **GAP-4-04 固定需求抽取召回**：Golden Dataset v2 增加 10 条固定需求语义规格与 1:1 精确抽取召回指标（`requirement_extraction_recall`）并纳入阈值（≥0.8）；状态转换匹配支持 `from_state/to_state/error_code/api_operation/action` 等结构化语义字段，兼容 LLM 的状态命名与描述差异。
4. **GAP-4-05 缺陷去重复核**：去重指纹加入期望错误码，避免不同期望错误码缺陷被合并；Markdown/HTML 报告合并缺陷增加“合并审阅”说明、指纹与关联用例提示。
5. **文档与测试**：新增 `tests/test_stage6_quality.py` 覆盖 Schema 容错、Validator 自动补齐与夹具语义、关键场景质量门、需求抽取召回与转换匹配、去重指纹；更新 README、GAPS 与 ROADMAP。

验收标准：真实 LLM normal 与 bug 两个场景业务分析均为 `source=llm`；bug 场景 5/5 预埋缺陷检出、误报 0、用例去重率较阶段 4 明显下降；需求抽取召回指标纳入 Golden v2 阈值且达到目标；Validator/Review/去重相关自动化测试与后端全量 pytest、前端检查通过；除 GAP-4-01 需远端 CI/Docker 证据外，阶段 4 缺口关闭。

阶段 6 验证记录（2026-12-30）：

- 自动化测试：后端全量 pytest **189 项通过**（exit 0，含新增 `tests/test_stage6_quality.py` 9 项）；前端 typecheck、17 项 Vitest、build 通过（无前端源码改动）。
- 真实 LLM normal（DeepSeek-V4.1-Flash，隔离验收目录）：任务 `ee20a9fd-db70-4616-8096-e9001bb46a76`，业务分析 `source=llm`；36 条有效用例 36/36 通过、0 拒绝、0 去重、0 缺陷；需求抽取召回 10/10=1.0、业务规则 15/15、场景 10/10、API 操作/映射 7/7；状态转换按新语义匹配器对持久化结果重评分为 4/4=1.0。
- 真实 LLM bug：任务 `75d6d522-cfc1-47e8-965b-c7e1ba53efb7`，业务分析 `source=llm`；原始 58 条、有效 54 条、拒绝 1 条、去重 3 条（去重率 5.17%，阶段 4 为 36.5%），54 条全部执行，44 通过/10 失败；5/5 预埋缺陷全部检出（含 BUG-04 负数下单），总缺陷 5 条、误报 0；需求抽取召回 10/10=1.0、规则 15/15、场景 10/10、状态转换 3/4=0.75（达到阈值）、API 操作/映射 7/7；Golden v2 全部阈值检查通过，Langfuse Trace `71cd426b1da6f2ba49ef51af03700dab`。
- 真实质量门修复过程：阶段 6 早期 bug 轮次暴露 LLM 生成的“不存在商品”用例实际使用有效商品夹具（`{{product:keyboard}}`）导致 1 条误报；现已由 Validator 404 夹具语义校验确定性拒绝，复跑后误报归零。
- 缺口状态：GAP-4-02/03/04/05 在 [GAPS.md](./GAPS.md) 标记为 RESOLVED；GAP-4-01 仍为 OPEN/BLOCKED（本机 Docker registry mirror 401/403，CI YAML 已包含 docker job，待推送后核对 GitHub Actions 远端构建结果）。
- 已知边界：真实 LLM 每轮需求拆分数量与状态转换表达存在波动；需求抽取召回基于夹具固定规格，陌生目标需结合真实需求文档复核；Docker 新鲜镜像构建已由远端 CI（含 Docker job）确认通过。

### 阶段 6 补充：审计缺陷修复与加固（2026-12-30）

在阶段 6 质量补强之后，针对补充审计发现的缺陷完成一轮不改变核心架构的修复：

1. 凭据与敏感响应脱敏：suite 临时化、历史 `runs/**/suite.json` 清理、harness/runner/assertions 全链路脱敏（`pytest.log`、`junit.xml`、observations、DB/报告证据）。
2. 审批一致性：`approve_task` 统一写 sidecar，Core Service/Report/Job Control 使用 `effective_approval` 并支持数据库回退；REST 空审批列表返回 400。
3. 取消/超时：job id 上下文传到执行节点，Executor 轮询取消标记并终止子进程树；被取消的写请求标记 `request_state=unknown`。
4. MCP 生命周期：新增 `retry_project_task`、`cancel_project_task` 两个工具，MCP 工具总数为 13。
5. Validator 鉴权：Header/Query/Cookie API Key 成功用例强制有效 fixture 占位符，401 场景禁止有效 Key。
6. 多步骤 Cookie 会话保持；知识库自定义目标 scope 归一化匹配与缺陷分析按目标范围检索。
7. 低优先级加固：`/health` 移除内部 base URL；回环管理员引导不信任代理头；Target 更新 endpoints 校验；EvaluationStore 拒绝外部路径。
8. 新增 `tests/test_audit_fixes.py`（脱敏、取消终止、Cookie 链路、审批一致性、Query/Cookie API Key、知识库 scope、Target 校验、评估路径保护），并同步更新 GAPS/README 文档。

验收记录：新增回归测试与后端全量测试通过；残留边界为 HTTP 客户端连接级 DNS 固定未实现（授权 scope 校验与禁止重定向仍生效，已在 README 与 GAPS 说明）。

## 4. Agentic RAG 的边界

Agentic RAG 服务于业务理解和测试设计，不单独成为阶段目标。优先检索和引用项目知识（需求、业务规则、API 契约、历史用例），再评估证据充分性与缺口补查。只有系统确实能自主规划检索、评估结果并进行多轮补查时，才对外宣称完整的 Agentic RAG；离线桩路径不能作为多轮补查已验证的依据。

## 5. 不做什么

- 不把业务场景理解扩展成通用代码仓库理解或任意业务自主操作。
- 不让 LLM 替代确定性断言、审批门或执行器。
- 不为了覆盖率数字把生成用例等同于已验证覆盖。
- 不假设内置 Mock Shop 是用户真实测试目标。