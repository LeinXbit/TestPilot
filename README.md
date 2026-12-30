# TestPilot

**面向内部研发团队的 API Testing Platform**：从需求文档与显式授权的测试目标出发，完成需求分析、Agentic RAG 检索、测试用例生成、确定性校验与评审、人工审批、真实 HTTP 执行、缺陷分析与可追溯报告。

TestPilot 不是“套着 Dashboard 的 Agent Demo”。它把控制面、运行面与证据面分开：

- **控制面可配置**：测试目标、模型 Provider、Agent Runtime、MCP 配置、知识库与系统设置均可通过 Web 控制台或 REST API 管理，支持版本历史与回滚。
- **证据面只读**：运行状态、执行证据、Trace、审批记录、缺陷、报告与评估结果作为不可变审计资料保存。
- **同一套业务能力**：Web 控制台、REST API 与 MCP Server 共享 Core Service、项目空间、审批记录与报告。
- **显式测试目标**：不设隐含默认项目；OpenAPI/Postman/手工 HTTP Target 由用户显式接入并授权，内置 Mock Shop 只作为可选示例/回归夹具。
- **确定性核心不可替换**：TestCase Validator、HTTP 执行器、断言、去重、人工审批门与报告模板始终在进程内运行；LLM 只参与推理与生成，不决定 PASS/FAIL。

> 默认产品路径是通过任意 OpenAI-compatible API（如 SiliconFlow、DeepSeek）调用 LLM；本地 Ollama 是可选 Provider，离线桩仅用于自动化测试。

## 系统架构

```mermaid
flowchart LR
    UI["Web 控制台<br/>React/Vite"] -->|REST| API["FastAPI / REST API"]
    AGENT["外部 Agent"] -->|MCP stdio| MCP["MCP Server<br/>13 个业务工具"]
    API --> CORE["Core Service<br/>项目 / 契约 / 审批 / 任务"]
    MCP --> CORE
    CORE --> WF["LangGraph 工作流"]
    WF --> RT["Agent Runtime 层<br/>内置 LLM Runtime / 外部命令 Runtime"]
    RT --> ML["Model Provider 层<br/>OpenAI-compatible API / 可选 Ollama"]
    WF --> RAG["Agentic RAG 知识库"]
    WF --> TA["TargetAdapter<br/>OpenAPI / Postman / HTTP"]
    WF --> EXE["确定性 Executor<br/>HTTPX + 断言"]
    WF --> OBS["可观测性<br/>local JSONL / Langfuse 降级"]
    API --> CP["可写控制面<br/>Provider / Runtime / MCP / 知识库 / 设置"]
    CP --> RT
    CP --> ML
    CORE --> DB[("SQLite + 运行产物 / 报告 / Trace")]
    TA --> SUT[("被测系统")]
    EXE --> SUT
```

核心原则：`TargetAdapter`、`ModelProvider`、`Observability`、`VectorStore` 与 `AgentRuntime` 保持解耦；Runtime 可按角色替换，但 Validator、执行器、审批门和报告模板保持确定性。

## 核心工作流

```text
需求文档 / 文本 + 显式授权目标
  → Requirement Agent（结构化需求）
  → Agentic RAG（知识检索）
  → Business Understanding Agent（实体、业务规则、状态机、正常/异常业务场景）
  → Test Design Agent（单请求用例与多步骤业务链路）
  → Validator + Review/Critic（确定性校验、步骤依赖与变量作用域校验、去重、质量门）
  → Human Review（人工审批，审批前不可执行）
  → HTTP Executor（真实请求 + 确定性断言 + 多步骤 DAG 执行与变量传递）
  → Defect Analysis（分类、严重级别、证据）
  → Report（Markdown / HTML 可追溯报告）
```

Web 控制台适合人工操作与审阅；MCP 适合让外部 Coding Agent 调用同一套业务能力。MCP 的审批需要显式 `confirmed=true`，且审批只记录结果、不自动执行（与 Web 端“审批后自动继续执行”的入口语义不同，最终任务状态一致）。

## 已有能力

| 领域 | 能力 |
| --- | --- |
| 测试目标 | OpenAPI/Swagger（含 3.1）导入、Postman Collection v2.1 导入、手工 HTTP 端点配置；目标变量 `{{var:name}}` 加密存储与 `{{var:name}}` 占位符注入；Bearer/Basic/API Key（Header/Query/Cookie）；显式授权与 scope 固定；Environment Inspector；未授权目标拒绝创建与执行；执行前重新校验授权；内置 Mock Shop 可选验收夹具覆盖 7 条业务规则与 5 个可切换预埋缺陷 |
| API 契约 | OpenAPI 深层契约解析与透传：请求/响应嵌套对象、数组 item、字段类型与枚举、必填字段、path/query/header/cookie 参数、JSON 与 `application/x-www-form-urlencoded` 请求体（multipart 仅解析元数据）、业务错误码、`Idempotency-Key` 幂等声明；JSON Pointer 转义与 `$ref` 循环保护；Validator 按文档响应类型/枚举拒绝错误断言 |
| 需求与业务理解 | 需求文档上传/解析、Requirement Agent（区分功能需求与非功能需求 NFR）、Agentic RAG；Business Understanding Agent 抽取实体/关系/带来源与置信度的业务规则、正常与非法状态转换、动作到 API 映射及正常/异常业务场景；规则与场景支持人工确认并持久化 |
| 测试生成与覆盖 | Test Design Agent 结合深层契约、业务场景与已生成用例摘要生成单请求用例与多步骤业务链路用例，避免跨需求重复设计；Review/Critic 质量门；需求、业务规则、状态转换、业务场景与 API 五维覆盖，区分「已生成 / 已审批 / 已执行 / 已验证」并回溯到具体用例与执行证据；`preconditions`、`business_scenario_ids`、`steps` 全链路持久化 |
| 质量门 | 确定性 TestCase Validator（2xx 正例必须声明确定性断言、响应字段类型/枚举校验、API Key 位于 Header/Query/Cookie 时成功用例必须使用有效 fixture 占位符、多步骤依赖非法/未定义变量/越界作用域/循环依赖拦截、JSONPath 提取白名单；当 4xx 状态仅对应唯一契约错误码时自动补齐该 `$.error_code` 断言，多错误码状态仍要求显式选择；对 404/不存在资源场景拒绝使用有效夹具占位符（如 `{{product:keyboard}}`），必须使用 `{{product:not_exist}}`/`{{order:not_exist}}` 或无效字面值，避免自相矛盾用例被误读为目标缺陷）、重复场景合并、人工审批门、有限修复重试；Review 质量门额外检查高风险的异常/认证/权限/非法状态转换/负数边界业务场景是否被有效 4xx 用例覆盖，缺口会生成定向补测反馈并触发有限修复；被驳回用例不会进入 Executor |
| 执行与缺陷 | 真实 HTTPX 执行、fixture 占位符、单请求与多步骤用例统一执行；请求体支持 JSON、form-urlencoded 与 cookies；多步骤按 DAG 顺序发送请求，支持 `{{steps.<step_id>.<variable>}}` 作用域传递、`$.field`/`[index]` JSONPath 提取；依赖失败或提取失败时下游步骤标记 `skipped` 且不发请求，每步保留 HTTP 状态、请求/响应摘要、提取变量名与耗时；写请求在目标支持时携带幂等键，未发送允许一次有限重试，已发送结果未知则记录 `request_state=unknown` 且单次执行内不再自动重放；确定性失败预分类；缺陷分析按语义指纹去重合并（保留 `related_case_keys` 与 `occurrence_count`，指纹含响应错误码与期望错误码，报告给出合并审阅说明）并生成 Markdown/HTML 报告（含多步骤链路证据表） |
| Web 控制台 | React 18 + TypeScript + Vite；中文界面；浅色/深色/跟随系统主题；项目与目标、业务理解与场景覆盖、需求与用例（多步骤链路与变量提取展示）、运行详情（每步执行证据）、工作流、缺陷与报告、评估、控制面配置等页面 |
| MCP 集成 | 本地 stdio Server，13 个业务级工具（含业务理解查询、人工确认与 `retry_project_task` / `cancel_project_task` 任务生命周期管理）；`serverInfo.version` 对齐应用版本；异步任务 + 状态轮询；审批门不可绕过；与 Web/REST 共享任务、业务理解、覆盖统计、审批、执行证据和报告 |
| 控制面 | 模型 Provider 与 Agent Runtime Profile 的新增/修改/删除/连接测试/版本回滚；MCP 配置诊断；知识库管理；系统设置；凭据加密落库与脱敏 |
| 可观测性与评估 | 本地 Trace/Token/耗时/任务事件；Langfuse 可选接入与优雅降级；Golden Dataset v1（订单子集）与 v2（商品/购物车/订单/认证/管理员 7 条功能需求 + 3 条 NFR，固化 15 条核心规则、10 个业务场景、4 个结构化语义状态转换、7 个 API 映射、5 个预埋缺陷、10 条固定需求抽取规格与正常/缺陷模式预期）；确定性评估指标（用例有效率、拒绝/去重、需求覆盖率与固定需求清单抽取召回、业务规则/场景/转换/API 映射覆盖、缺陷检出与误报、Token/成本/耗时）、阈值门禁与版本对比；业务分析 Prompt 带输出规模预算与空值/对象列表容错，OpenAI-compatible 结构化调用超时下限 240 秒 |
| 可靠性与部署 | 任务状态机持久化，Worker 心跳/租约回收将中断任务标记为 `interrupted` 且不自动重放；重复提交复用活动 Job；人工审批数据库原子占用（并发冲突返回 409，Checkpoint 写入失败自动回滚），Web/REST/MCP 审批记录与数据库状态统一可读；取消/超时终止正在执行的 HTTP 套件子进程，写请求标记结果未知；解析后的 suite 仅存私有临时目录并清理，日志/证据/断言输出统一脱敏；SQLite 默认；Docker 镜像内置前端并自动迁移；Docker Compose 可选 Redis/Qdrant/MySQL；CI 覆盖后端全量测试、前端检查与构建、Alembic 单 head 一致性、Docker 健康检查及 Linux 符号链接路径安全 |

## 当前边界

以下限制来自当前版本的独立验收结果，后续版本会优先补齐：

- 多步骤用例当前支持**单用例内的顺序/DAG HTTP 链路**（最多 12 步、每步一个 HTTP 请求），暂不支持条件分支、循环、并行分支、跨用例共享变量或等待/轮询语义；变量提取限定为 `$.field` 与 `[index]` 白名单路径，不支持通配符、过滤器或脚本表达式。
- 多步骤失败会把下游依赖步骤标记为 `skipped` 且不发请求；跨步骤共享的值只保存在单次执行作用域内，不持久化变量值（证据仅记录变量名与脱敏后的请求/响应摘要）。
- 业务理解中的规则、状态转换与场景可能来自 LLM 推断或确定性兜底模型，需结合来源、置信度与人工确认结果审阅；人工确认只标注可信度，不替代测试用例审批门。
- 写请求结果未知时会记录并在本次执行内禁止自动重放，但人工对账/解除标记的专用交互尚未实现；记录为结果未知的写操作需人工核实后再决定是否重跑，没有服务端幂等键目标的高风险写操作请先在隔离环境验证。
- 审批并发冲突返回 HTTP 409，客户端需刷新任务状态后再决策；缺陷去重按 `category + method + 规范化 path + expected_status + response_status + 响应 error_code + 期望 error_code` 指纹合并，报告保留关联用例与合并审阅说明，但同一入口/同错误码仍可能存在多个根因，需结合关联用例人工复核。
- 真实云端 LLM 与 Langfuse 云端上报需要用户自行配置凭据；离线桩仅验证系统逻辑，不代表模型生成质量。业务分析、测试生成与评审仍可能随模型波动，结果以每次评估落盘记录为准。
- 目标变量与凭据不会明文回显；Postman/OpenAPI 导入以显式 Base URL 为准，不自动执行 Collection 中的脚本或预请求，也不解析 Postman 的 JavaScript 测试断言；`multipart/form-data` 仅解析契约元数据，执行器当前支持 JSON 与 `application/x-www-form-urlencoded`，二进制文件/文本 multipart 上传与 OpenAPI `servers` 前缀自动拼接暂不支持。
- 目标授权范围在创建目标与每次任务启动前校验 DNS 解析结果并禁止重定向；HTTP 客户端发起请求时仍会按系统解析器再次解析域名，未实现连接级 IP 固定，极端 DNS rebinding 场景建议配合部署网络隔离使用。
- 阶段 4 独立验收缺口及阶段 6 补足状态记录在 [docs/GAPS.md](./docs/GAPS.md)。

## 快速开始

环境要求：Python 3.11+；Node.js 20+（仅在修改或重新构建前端时需要）。仓库已包含前端构建产物。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

编辑 `.env`，默认接入 OpenAI-compatible API（密钥不要提交到仓库）：

```dotenv
LLM_MODE=openai
LLM_BASE_URL=https://api.siliconflow.cn/v1
LLM_MODEL=deepseek-ai/DeepSeek-V3
LLM_API_KEY=<your-api-key>
```

启动服务：

```powershell
.\scripts\start.ps1
```

访问地址：

- Web 控制台：<http://127.0.0.1:8000/ui/>
- OpenAPI：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/health>

首次使用请在控制台完成：配置模型 Provider → 接入并授权测试目标 → 创建测试项目 → 审批并执行 → 查看报告。远程或多人部署请设置强随机 `ADMIN_API_TOKEN`；本机默认通过 loopback bootstrap 获取管理员会话。测试目标、API Key、目标凭据与 Runtime 环境变量均不会以明文形式回显。

Docker 部署、数据库迁移与完整环境变量说明见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)、`.env.example` 与 `docker-compose.yml`。

## 扩展与测试

- **接入自己的 Agent Runtime**：在控制台“Agent Runtime”创建外部命令 Profile，实现 `testpilot.agent.v1` 协议并绑定到 `requirement`、`knowledge`、`business`、`test_design`、`review` 或 `defect` 角色；协议校验失败时按配置回退内置 Runtime 或明确失败。Validator、执行器、审批门与报告模板不可替换。
- **接入自己的测试目标**：在“项目与测试目标”创建 OpenAPI、Postman Collection 或 HTTP Target，配置 Base URL、鉴权（API Key 可选 Header/Query/Cookie）与目标变量后显式授权。
- **运行测试与评估**：

```powershell
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pytest
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build

# 离线一键演示（使用隔离的 demo 数据目录，不触碰控制面数据库）
.\.venv\Scripts\python.exe scripts\demo.py --hitl
# Golden Dataset v2 列表与评估（先启动本地 Mock Shop 或使用已有授权目标）
.\.venv\Scripts\python.exe -m backend.evaluation list-datasets
```

- 架构细节与 API 说明：[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)
- CI 配置：`.github/workflows/ci.yml`（后端全量测试、Alembic 全新库单 head 迁移校验、POSIX 符号链接路径安全、前端检查与构建、Docker 健康检查）

---

Python · LangGraph · FastAPI · Pydantic v2 · MCP · HTTPX · SQLite · OpenAI-compatible API / optional Ollama · Docker · React / TypeScript / Vite