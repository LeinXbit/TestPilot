# TestPilot V1.0 开发规划 — Reliability & Productization

> 目标：在现有可运行 MVP（v0.3.x）上，围绕**可靠性、通用性、可观测性和产品交付**完善系统，而不是继续增加 Agent 或中间件。V1.0 以验收指标为标准，不以代码量或 Agent 数量为标准。

## 1. 现状基线

- 已有完整多 Agent 链路：Requirement → Knowledge/RAG → Test Design → Deterministic Validator → Review → Human Review（可配置）→ Executor（HTTPX + pytest harness）→ Failure Classifier/Defect Analysis → Report。
- 已支持可插拔目标：Mock Shop（正常/Bug 回归）、本地 gin-vue-admin、通用 OpenAPI/HTTP 目标。
- 已验证版本 v0.3.1：正常模式 17/17 通过、Bug 模式准确检出越权与已发货取消 2 个目标缺陷、人工拒绝用例不执行、全量 pytest 回归通过。
- 默认模型为本地 Ollama；同时支持 OpenAI-compatible API 云端模型切换（配置见 README）。

## 2. 优先级与阶段

| 阶段 | 优先级 | 内容 | 状态 |
| --- | --- | --- | --- |
| 一、核心质量与可靠性加固 | P0 | Validator、请求构造、执行器、JSONPath、缺陷归因、回归测试 | 已完成（v0.4.0） |
| 二、Langfuse 可观测性 | P0 | 任务=Trace、LangGraph 节点=Span、模型/Token/耗时/Prompt 版本、`task_id` 关联 | **已完成（v0.5.0）** |
| 三、模型与系统评估 | P1 | Golden Dataset、pytest 确定性指标、Ollama vs 云端对比、有效用例率/覆盖率/缺陷检出率 | 待实施（下一步） |
| 四、产品体验 | P1 | 任务详情展示 Agent 轨迹、真实 HTTP 请求/响应、缺陷证据、报告下载与重跑 | 待实施 |
| 五、部署与交付 | P2 | Docker Compose、配置检查、GitHub Actions、README/架构图、演示数据 | 待实施 |

> 顺序约束：阶段一（已完成）优先于 Langfuse 集成；阶段二不先于核心链路可靠性。阶段四只做针对性增强，不进行前端大规模重写。

## 3. 本轮（阶段一）落地内容

### 3.1 通用 OpenAPI 契约增强

- OpenAPI 解析保留真实成功状态码（如 `201`），不再用宽泛的 `2xx` 掩盖契约差异。
- 捕获 `query_params`（名称/required/type）、`request_body_required`、`response_schema`（object fields、array item_fields）。
- 响应 schema 为 JSON 数组时，确定性拒绝 `$.field` 这类对象根断言，引导使用 `$[0].field` / `$[].field` / `$` + `type=array` / `min_length`。
- 请求体只校验 OpenAPI 声明的 required 字段，不再要求可选字段必须出现。

### 3.2 请求卫生与执行正确性（目标无关）

- `request.params` 校验：必须为对象；query 值必须为标量或标量列表，拒绝嵌套对象；拒绝控制字符。
- `request.headers` 校验：header 名符合 HTTP token 规则；值必须为字符串且不能包含 CR/LF（防 header 注入）。
- `request.path` 不允许内嵌 `?query=...`，查询参数统一放入 `request.params`。
- `GET`/`HEAD` 不允许携带 JSON 请求体；OpenAPI 明确无请求体的写接口不允许发送多余 JSON。
- 路径参数必须为标量且无控制字符。
- JSONPath 断言子集扩展：支持根数组 `$[0].id`、投影 `$[].id`、`$.items[]`；新增操作符 `type`、`min_length`、`max_length`、`matches`。非支持语法由 Validator 提前拒绝，避免执行期 `JSONPath not found` 误判。

### 3.3 缺陷分类与证据链

- 失败分类器读取 OpenAPI `response_schema` 的 object/item 字段，数组元素缺字段可正确归因为 `target_bug`（有文档字段依据），而不是一概归为 `test_case_issue`。
- 断言失败证据保留失败 JSONPath、实际 HTTP 状态、响应摘要与分类依据。

### 3.4 回归测试

- 新增 `tests/test_v1_stage1_reliability.py`：覆盖 JSONPath 根数组/投影/新操作符、OpenAPI 解析、required query/body 校验、请求走私/header 注入拒绝、通用 OpenAPI 数组字段缺失归因。
- 保留既有质量门、去重、Review、Defect、Mock Shop 回归测试。

## 4. 后续阶段验收重点

### 阶段二（Langfuse，P0）

- 一次任务 = 一个 Trace，LangGraph 每个节点 = Span；记录模型名、Token、耗时、Prompt 版本。
- 通过 `task_id` 关联 TestPilot 任务与 Langfuse Trace；不再自研 Trace 存储/展示系统。
- 验收：可在 Langfuse 查看完整多 Agent 执行链路，且 TestPilot 任务详情可按 `task_id` 跳转。

**阶段二落地（v0.5.0）**：

- `backend/observability/tracing.py` 封装 Langfuse v5 / OTel：确定性 `trace_id = sha256(task_id)[:16]`，Key 为空自动 no-op，SDK 异常不阻断主流程。
- 任务根 Span（`task.run` / `task.resume`）→ LangGraph 节点 Span（Agent / Tool 类型）→ LLM Generation（模型、Prompt 版本、Token、耗时、重试尝试）。
- `tasks.trace_id` / `tasks.trace_url` 持久化；`GET /api/tasks/{id}/trace` 与 `GET /api/system/observability`；Orchestrations 任务详情展示 Trace 入口。
- 自动化验证：`tests/test_langfuse_observability.py` 使用真实 Langfuse SDK + `InMemorySpanExporter` 验证三层嵌套与关联；本地/云端 Langfuse 服务接入后无需改代码（本轮未验证真实 Langfuse 服务端 UI）。

### 阶段三（Golden Dataset & 评估，P1）

- 固定需求、目标服务与预埋缺陷，形成版本化数据集。
- pytest 自动统计：有效用例率、需求覆盖率、缺陷检出率、误报数、Token/成本/耗时。
- 比较模型不要求生成相同数量用例；修改模型/Prompt 后可自动对比新旧版本。

### 阶段四（产品体验，P1）

- 任务详情页展示 Agent 执行过程、真实脱敏 HTTP Request/Response、缺陷分类依据与证据。
- 报告下载、历史任务、重新执行、失败原因提示可用。

### 阶段五（部署与交付，P2）

- Docker Compose 一键启动 TestPilot + 目标/中间件。
- GitHub Actions 自动运行全量 pytest；README、架构图、演示数据与流程完整。

## 5. V1.0 验收表

| 维度 | 目标 |
| --- | --- |
| 正常 API 测试 | 全部符合预期 |
| 已知缺陷检测 | Golden Dataset 中已知缺陷全部检出 |
| 缺陷误报 | 有明确统计并持续降低 |
| 测试用例质量 | Schema、参数、断言均通过校验 |
| 人工审核 | 拒绝用例绝不进入执行器 |
| 多模型切换 | 本地 Ollama 与云端 API 均可运行 |
| 可观测性 | 完整 Trace、Token、耗时 |
| 历史任务 | 重启后可恢复 |
| 安全性 | 目标授权、SSRF、凭据脱敏检查通过 |
| 部署 | Docker Compose 一键启动 |
| 自动化测试 | CI 自动运行回归测试 |

## 6. 技术栈边界

保留：FastAPI、LangGraph、Pydantic、HTTPX + pytest、SQLite、Ollama + OpenAI-compatible。
按计划新增：Langfuse、按需 DeepEval、Docker Compose、GitHub Actions。

暂不引入：Redis/Kafka、Kubernetes、微服务拆分、独立 Prometheus+Grafana、第二套 Trace 平台 Phoenix、Codex/Gemini CLI Runtime、为展示技术而增加的额外 Agent。

## 7. 开发与发布约定

- `main` 保持可发布；功能/修复使用短生命周期分支（`feat/*`、`fix/*`），小步提交，验证后 `--no-ff` 合并。
- 每次交付：全量 pytest 通过 + 至少一次真实目标闭环验证 + 更新 `CHANGELOG.md` + push `origin/main`。
- 版本号遵循 SemVer；阶段一交付版本为 `v0.4.0`，阶段二交付版本为 `v0.5.0`，V1.0 最终验收通过后发布 `v1.0.0`。