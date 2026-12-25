# TestPilot

**Multi-Agent 驱动的 API 测试与质量闭环平台（v0.5.0，V1.0 Reliability 阶段二 · Langfuse 可观测性）**

输入需求文档，TestPilot 通过本地 Ollama 或云端 API 完成：**需求分析 → Agentic RAG 知识检索 → 测试用例设计 → 自动评审 → 环境就绪检查与夹具 → 确定性 API 执行 → 缺陷归因 → 测试报告**。控制台提供目标接入、运行编排、用例审批、报告、知识与模型路由管理；接入 Langfuse 后，每个任务可按 `task_id` 关联到完整 Trace / Span / Generation。

> 默认模型为本地 Ollama（`LLM_MODE=ollama`），云端 OpenAI-compatible API 可按全局 / Agent / 单次任务切换；`LLM_MODE=offline` 仅用于自动化测试，不作为产品演示路径。

## 核心能力（v0.5.0）

| 领域 | 能力 |
| --- | --- |
| 可插拔测试目标 | `TestTarget` 实体 + Target Manager：OpenAPI/Swagger 导入、手动 HTTP 端点；预设 `gin_vue_admin` / `mock_shop` 适配器保留 |
| 统一适配契约 | `TargetAdapter`：连接/发现/接口目录/鉴权夹具/错误语义/默认请求头/示例需求；Agent 不依赖具体目标 |
| Environment Inspector | 启动前检查授权、连通性、OpenAPI 解析、认证、依赖服务、写操作范围，输出 Ready / Blocked 报告 |
| 模型 Provider 层 | 本地 Ollama / OpenAI-compatible 云 API / 测试桩；全局默认 + `LLM_AGENT_MODELS_JSON` 按 Agent 路由 + `model_override` 按任务覆盖；能力清单与密钥脱敏 |
| 完整 Agent 职责 | Supervisor、Requirement、Agentic RAG Knowledge、Test Design、Review/Critic、API Discovery、Deterministic Executor、Defect Analysis、Report |
| 可观测性 | Langfuse 原生 OTel 集成：一次任务 = 一个 Trace，LangGraph 节点 = Agent/Tool Span，每次模型调用 = Generation（模型、Token、耗时、Prompt 版本）；未配置密钥时自动 no-op，不阻断测试链路 |
| 深色工业化控制台 | Dashboard、Orchestrations、Test Cases、**Test Targets**、**Models & Agents**、Reports、Knowledge、System；无构建原生 ES Module |
| 可扩展基础设施 | SQLite、本地 hash embedding（可扩展）、Docker Compose（Redis/Qdrant/MySQL 可选）；OpenAPI/HTTP 适配器运行时动态加载 |

架构边界与扩展指南见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)；V1.0 分阶段规划与验收指标见 [docs/ROADMAP_V1.md](./docs/ROADMAP_V1.md)。

## v0.5.0 可观测性阶段二（Langfuse）

阶段二只做可观测性接入，不新增业务 Agent 或依赖中间件，保持核心测试链路与 Langfuse 解耦：

- **任务 → Trace**：`run_task` 为每个任务生成确定性 `trace_id`（`sha256(task_id)[:16]`，与 Langfuse `create_trace_id(seed=task_id)` 等价），并将 `trace_id` 持久化到任务表；`GET /api/tasks/{id}/trace` 可按 `task_id` 解析/补算 Trace 并返回 Langfuse 页面 URL。
- **LangGraph 节点 → Span**：`requirement_agent`、`knowledge_agent`、`test_design_agent`、`review_agent`、`post_validate`、`execute_tests`、`report_generator` 等节点均生成 `node.<name>` Span，按 Agent / Tool 类型标注并作为任务 Trace 的子 Span；保留原有事件流 `/events` 与图状态 `/graph`。
- **模型调用 → Generation**：每次实际 Ollama / OpenAI-compatible 请求都记录 `llm.<agent>` Generation，包含模型名、Prompt 模板版本（`prompt_name` / `prompt_version`）、尝试序号、输入/输出摘要、Token 用量与耗时；JSON/Schema 修复重试保留每次尝试并标记 WARNING；测试桩不产生 Generation。
- **可观测性不影响主链路**：`LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` 为空时全链路 no-op；任何 Langfuse SDK 异常只记录 warning，不阻断任务执行；密钥在 `/api/system/observability` 中脱敏。
- **API 与界面**：新增 `GET /api/system/observability`、`GET /api/tasks/{id}/trace`；任务列表/详情返回 `trace_id`、`trace_url`、`trace_provider`；Orchestrations 任务详情显示 Trace 短 ID，并可解析/打开 Langfuse Trace。
- **验证**：新增 `tests/test_langfuse_observability.py`，使用真实 Langfuse SDK + `InMemorySpanExporter` 离线验证 3 层嵌套（任务 Span → 节点 Span → Generation）、同 Trace ID、`task_id` 元数据、模型/版本/Token 字段，以及 LLM 客户端重试记录。
- **质量门补充**：云端真实验证发现模型可能生成契约中不存在的 `exists` 字段断言（如用 `$.id` 代替契约字段 `$.order_id`）；Validator 现会拒绝未文档化的成功响应字段断言，失败分类器也会将此类 `exists` 失败归为 `test_case_issue` 而非 `target_bug`。

### 启用 Langfuse

1. 准备任意 Langfuse 实例：Langfuse Cloud，或按官方文档自托管（Langfuse v4 自托管包含 web/worker/postgres/clickhouse/redis/minio；本项目未强制绑定部署方式）。
2. 在 Langfuse 项目中创建 API Key，写入本地 `.env`（不要提交）：

```dotenv
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com   # 自托管示例：http://127.0.0.1:3000
LANGFUSE_ENVIRONMENT=development
LANGFUSE_RELEASE=testpilot@0.5.0
LANGFUSE_SAMPLE_RATE=1.0
```

3. 重启服务后访问 `GET /api/system/observability` 或 `/health` 确认 `langfuse_configured=true`、`langfuse_enabled=true`；运行任务的 Orchestrations 详情会显示 Trace 短 ID 与 **Open Langfuse trace**。
4. 若暂不接入 Langfuse，保持 Key 为空即可：任务照常执行，`trace_id` 为空，界面不显示 Trace 入口。

### v0.4.0 可靠性阶段一

对应 V1.0 规划阶段一（P0 核心质量与可靠性加固），在不增加 Agent / 中间件的前提下提升通用 OpenAPI 目标与请求执行的可信度：

- **通用 OpenAPI 契约**：解析并保留真实成功状态码（如 `201`）、`query_params`（required/type）、`request_body_required`、`response_schema`（object 字段 / array 元素字段）；请求体仅强制 OpenAPI 声明的 required 字段。
- **请求卫生校验**：`request.params` 仅允许标量或标量列表；header 名称/CR-LF 注入检查；禁止 `path` 内嵌查询串；GET/HEAD 不发送请求体；无请求体的写接口拒绝多余 JSON；路径参数必须为标量。
- **JSONPath 能力扩展**：支持根数组 `$[0].field`、投影 `$[].field`、`$.items[]`，新增断言操作符 `type`、`min_length`、`max_length`、`matches`；响应契约为数组时拒绝 `$.field` 对象根断言，避免执行期误判。
- **缺陷归因泛化**：失败分类器结合 OpenAPI `response_schema` 的字段定义，能够把数组元素/响应对象缺失契约字段归因为 `target_bug`，而不是笼统归为 `test_case_issue`。
- **回归覆盖**：新增请求卫生、OpenAPI 契约解析与通用数组断言回归测试；云端模型真实验证正常模式 21/21 通过、Bug 模式检出 3 个 `target_bug`（越权 + 已发货取消）、人工审核拒绝用例不执行（18/18 通过）。

## v0.3.1 质量与可靠性改造

针对自检中暴露的“失败全被判为用例问题、用例生成数量/覆盖不足、错误用例进入执行”等问题，v0.3.1 将质量保证前移为确定性流水线，LLM 只负责生成与解释：

- **TestCase Validator（硬门禁）**：校验方法/端点契约、路径参数、请求体字段、认证语义、JSONPath 与文档化错误码、需求关联与场景去重；未通过用例不会进入人工评审或执行器，审计明细写入 `runs/{task_id}/design_audit.json`（保留原始 LLM 输出、标准化结果、验证结果、拒绝原因与去重目标）。
- **语义去重**：不再按 `method + path` 简单合并；相同端点但不同身份、不同订单状态夹具、不同请求体、不同期望行为/错误码的用例全部保留；审计记录原始数、去重数、被删用例与被合并目标。
- **确定性请求构建**：路径参数替换、Query 编码、Header/Bearer 注入、JSON Body 与 JSONPath 断言全部由 Python 完成；未解析的路径参数会生成明确的构建错误而不会发送网络请求。
- **确定性失败预分类 + Defect Agent 解释**：先用规则把失败分为 `target_bug / test_case_issue / executor_issue / environment_issue / unknown`，Defect Agent 不得把已命中规则的 `target_bug` 改写为用例问题；每个缺陷保存实际请求/响应、期望/实际、需求 ID、分类依据与置信度。
- **用例生成质量门**：需求文档按需求生成最少用例数（默认 8 条且每条需求至少 2 条，可由 `MIN_DESIGN_CASES` 调整）；Review/Critic 同时做确定性校验与 LLM 复核，Supervisor 在覆盖不足、数量不足或存在阻塞问题时触发带反馈的有限重试（默认 2 次），预算耗尽仍不达标则任务失败而不是放行。
- **执行隔离与只读保护**：支持 `reset_before_case_url` 的目标在每个用例前复位状态；只读目标过滤写操作并在执行器侧二次拦截；报告包含每次失败的实际请求、响应、需求关联与分类依据。

## 架构概览

```mermaid
flowchart LR
    UI["控制台 /ui<br/>静态 ES Module"] -->|REST + 轮询| API["FastAPI"]
    API --> SVC["Application Services<br/>tasks / targets / analytics"]
    SVC --> WF["LangGraph Workflow + Agents"]
    WF --> ML["Model Provider Layer<br/>local Ollama / cloud API"]
    WF --> RAG["Agentic RAG<br/>plan → retrieve → grade"]
    WF --> TA["TargetAdapter<br/>preset | OpenAPI | HTTP"]
    WF --> EXE["Deterministic Executor<br/>HTTPX + placeholders"]
    TA --> TGT[("System under test")]
    EXE --> TGT
    EXE -. fixtures .-> REDIS[("Docker Redis<br/>optional")]
    SVC --> DB[("SQLite")]
```

关键原则：**Workflow/Agent 不直接依赖某个模型厂商、某个测试对象或某个 CLI；外部能力全部通过适配层注入。**

## 快速开始

### 1. 环境要求

- Python 3.11+（推荐项目虚拟环境）
- Windows PowerShell 7（其他系统可用等价命令）
- 可选：Docker Desktop（Redis、Qdrant 等中间件）、本地 Ollama、本地 gin-vue-admin 实例

```powershell
# 在项目根目录执行
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. 配置

复制 `.env.example` 为 `.env` 并按本机环境修改。默认值的关键项：

```dotenv
LLM_MODE=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=codellama-test:latest
OLLAMA_NUM_CTX=2048
OLLAMA_NUM_PREDICT=620
OLLAMA_KEEP_ALIVE=30m

# 云端 OpenAI-compatible API（可选）
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=
LLM_MODEL=deepseek-chat

# 也可用 JSON 声明更多 Provider Profile 与 Agent 路由
# LLM_PROVIDERS_JSON={"cloud":{"type":"openai","base_url":"https://api.example.com/v1","model":"your-model","api_key_env":"LLM_API_KEY"}}
# LLM_AGENT_MODELS_JSON={"requirement":"cloud:your-model","defect":"local"}

EMBEDDING_PROVIDER=local
VECTOR_BACKEND=local
REDIS_URL=redis://127.0.0.1:6380/0
GIN_VUE_ADMIN_BASE_URL=http://127.0.0.1:8888
GIN_VUE_ADMIN_USERNAME=admin
GIN_VUE_ADMIN_PASSWORD=123456
GIN_VUE_ADMIN_SWAGGER_PATH=./vendor/gin-vue-admin/server/docs/swagger.json

# 可选：Langfuse 可观测性（留空 Key 自动关闭，不影响任务执行）
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_HOST=http://127.0.0.1:3000
LANGFUSE_ENVIRONMENT=development
LANGFUSE_RELEASE=
```

> 密钥只放在环境变量或本地配置中，不会写入仓库；`/api/system/models` 与 `/api/targets` 返回的敏感字段均已脱敏。

### 3. 启动（可选中间件与预设目标）

```powershell
# 可选：Redis（gin-vue-admin 使用 Redis 缓存验证码时提供确定性夹具；Qdrant 用 --profile vector）
docker compose up -d redis

# 预设目标 gin-vue-admin：脚本基于其 config.yaml 生成派生配置并启动，不修改源目录
.\scripts\start-gva.ps1 -GvaRoot "<your-gin-vue-admin-root>"

# 启动 TestPilot API + 控制台
.\scripts\start.ps1
```

- 控制台：<http://127.0.0.1:8000/ui/>
- OpenAPI：<http://127.0.0.1:8000/docs>
- 健康检查：`GET /health`

如不使用 Docker Redis，gin-vue-admin 的进程内缓存也能运行，验证码夹具会回退到 OCR，登录正例可能偶发失败。

### 4. 使用流程（低成本闭环）

1. **Test Targets** → `Connect target`：
   - 选择 `OpenAPI / Swagger import`，填写 Base URL 与 spec 文件路径/URL；或
   - 选择 `Manual HTTP endpoints`，按 `METHOD /path | description` 每行一个接口；
   - 选择鉴权方式（none / bearer / api_key / basic）、环境与写操作范围，确认授权。
2. 点击 **Run inspector**：确认授权、连通性、OpenAPI 解析、认证/依赖与写范围检查全部通过。
3. 点击 **New run on this target**（或右上角 **New run**）：粘贴需求；可选填写本次任务的模型覆盖，例如 `local:qwen2.5:3b` 或 `cloud:gpt-4o-mini`；选择是否自动审批。
4. 在 **Orchestrations** 观察节点流程、Agent trace 与事件流；在 **Test Cases / Reports** 查看用例、结果与缺陷报告。

CLI 等价示例：

```powershell
# 预设 gin-vue-admin 目标
.\.venv\Scripts\python.exe -m backend.cli run `
  --doc sample_docs\gin_vue_admin_requirement.md `
  --target gin_vue_admin --title "Gin-Vue-Admin 回归" --auto-approve

# Mock Shop 回归（先启动 mock API，见 scripts/start.ps1 -Mock）
.\.venv\Scripts\python.exe -m backend.cli run --doc sample_docs\order_requirement.md --auto-approve
```

## API 摘要（关键接口）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/targets` | 预设适配器 + 已接入的 `TestTarget` 列表 |
| `POST /api/targets` | 接入 OpenAPI 或 HTTP 目标（创建时自动导入/规范化端点） |
| `GET/PUT/PATCH/DELETE /api/targets/{id}` | 目标详情、更新、删除（密钥脱敏） |
| `POST /api/targets/{target_key}/check` | Environment Inspector，返回 `ready` / `checks` / `blocking_reasons` |
| `GET /api/system/models` | Provider profiles、能力清单、各 Agent 生效模型与密钥脱敏状态 |
| `GET /api/system/observability` | Langfuse 配置摘要、启停状态、映射关系（密钥脱敏） |
| `POST /api/tasks` | 新增 `target_id`、`model_override` 字段；返回任务 `model_override` |
| `GET /api/tasks/{id}/graph` | 节点状态、Agent trace、discovery/Agentic RAG 事件 |
| `GET /api/tasks/{id}/trace` | 按 `task_id` 解析 Langfuse Trace ID 与 Trace URL（启用时按需补算并持久化） |

## 测试

```powershell
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pytest -q
```

- 自动化测试使用 `LLM_MODE=offline` 桩与临时 SQLite，不消耗真实模型时间。
- `tests/test_model_provider.py` 覆盖本地/云端/Agent 路由/任务覆盖与脱敏；`tests/test_targets.py` 覆盖 OpenAPI 解析、HTTP 目标 CRUD、适配器解析、授权主机与 Inspector。
- `tests/test_langfuse_observability.py` 使用真实 Langfuse SDK 与内存 Span 导出器离线验证 Trace/Span/Generation 结构与关联，不需要外部 Langfuse 服务。
- 真实闭环验证记录见 `reports/{task_id}/report.md` / `report.html`。

## 目录

```text
backend/
  agents/        专业 Agent、Prompt 模板、LLM 客户端、校验器
  llm/           Provider-neutral Model Registry / ResolvedModel
  api/           tasks / targets / system / documents 路由
  database/      SQLAlchemy 模型与会话（含 forward-only SQLite 迁移）
  executor/      HTTPX 执行器、占位符夹具、断言、suite builder
  graph/         LangGraph 状态、节点、工作流、runner
  observability/ Langfuse / OpenTelemetry Trace、Span、Generation 适配
  rag/           知识库摄取、embedding、混合检索
  reporting/     Markdown/HTML 报告生成
  schemas/       Pydantic 契约
  services/      tasks / targets / inspector / analytics / events
  targets/       TargetAdapter 契约 + 预设与可配置 OpenAPI/HTTP 适配器
frontend/
  dist/          当前可用的零构建深色工业化控制台
  src/           后续 React/Vite 迁移源码（可选）
knowledge_base/  领域 API 知识文档
sample_docs/     示例需求文档
scripts/         start.ps1 / start-gva.ps1 / demo.py
docs/            ARCHITECTURE.md（架构边界与扩展指南）
docker-compose.yml  Redis / Qdrant / MySQL 可选中间件
```

## 后续路线（预留边界）

1. **前端**：可将 `frontend/src` 的 React 版本构建落地，继续复用现有 `/api/*`，不影响后端与 Agent 核心。
2. **向量库**：接入 Qdrant 实际适配器（当前为本地 SQLite BLOB + 余弦检索）。
3. **更多 Target Adapter**：Docker Compose 环境生命周期、Postman、MCP 工具；仅需实现 `TargetAdapter` 契约。
4. **本地 Coding Agent Runtime**：Codex CLI / Claude Code 等属于执行运行时而非模型 Provider，后续通过独立 `BaseAgentRuntime` 接入并做进程隔离与权限审批。
5. **可观测性扩展**：已完成 Langfuse Trace/Span/Generation 接入；后续可增加成本面板、告警与模型/版本对比，无需改动业务 Agent。

---

Python · LangGraph · FastAPI · Pydantic v2 · HTTPX · SQLite · Ollama / OpenAI-compatible · Docker · 原生 ES Module 控制台