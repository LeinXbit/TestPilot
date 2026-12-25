# TestPilot

**Multi-Agent 驱动的 API 测试与质量闭环平台（v0.8.0）**

输入需求文档，TestPilot 通过本地 Ollama 或云端 API 完成：**需求分析 → Agentic RAG 知识检索 → 测试用例设计 → 确定性校验与自动评审 → 环境就绪检查与夹具 → 真实 API 执行 → 缺陷归因 → 测试报告**。控制台覆盖目标接入、运行编排、用例审批、测试报告、知识库、模型路由、Agent Runtime 与可重复的 Golden Dataset 系统评估。

两种使用方式共享同一套核心与项目数据：

- **独立运行**：打开深色工业化控制台，或在自动化流程中调用 REST API。
- **插件方式（MCP）**：把 TestPilot 作为本地 MCP Server 接入你自己的 coding agent；只需用自然语言告诉它「用 TestPilot 为这个需求生成并执行测试」，由你的 agent 调用 TestPilot 工具，无需学习控制台。
- **内部 Agent 可替换**：Requirement、Knowledge、Test Design、Review、Defect 五个推理角色可按角色切换到用户本地 CLI Agent；校验器、执行器、去重与人工审批保持确定性核心。

> 默认模型为本地 Ollama（`LLM_MODE=ollama`），云端 OpenAI-compatible API 可按全局 / Agent / 单次任务切换；`LLM_MODE=offline` 仅用于自动化测试，不作为产品演示路径。

## 核心能力

| 领域 | 能力 |
| --- | --- |
| 可插拔测试目标 | `TestTarget` 实体 + Target Manager：OpenAPI/Swagger 导入、手动 HTTP 端点；预设 `gin_vue_admin` / `mock_shop` 适配器保留 |
| 统一适配契约 | `TargetAdapter`：连接 / 发现 / 接口目录 / 鉴权夹具 / 错误语义 / 默认请求头 / 示例需求；Agent 不依赖具体目标 |
| Environment Inspector | 启动前检查授权、连通性、OpenAPI 解析、认证、依赖服务、写操作范围，输出 Ready / Blocked 报告 |
| 模型 Provider 层 | 本地 Ollama / OpenAI-compatible 云 API / 测试桩；全局默认 + `LLM_AGENT_MODELS_JSON` 按 Agent 路由 + `model_override` 按任务覆盖；能力清单与密钥脱敏 |
| Agent Runtime 层 | 统一 `AgentTask / AgentContext / AgentResult` 契约（`testpilot.agent.v1`）；内置 LLM Runtime 与本地 CLI Command Runtime 可替换；边界 Pydantic 校验、有限修复重试、超时与进程隔离 |
| MCP Server 插件入口 | 本地 stdio MCP Server，9 个业务级工具；长任务异步启动 + `get_project_status` 轮询；人工审批不可绕过；不暴露命令、路径或运行时配置给外部调用方 |
| Core Service | `backend/core` 统一项目编排：项目创建、契约/就绪检查、需求分析缓存任务、后台设计、审批记录、执行与报告；MCP 与控制台共享同一任务工作区 |
| 完整 Agent 职责 | Supervisor、Requirement、Agentic RAG Knowledge、Test Design、Review/Critic、API Discovery、Deterministic Executor、Defect Analysis、Report |
| 质量门 | TestCase Validator 硬校验、语义场景去重、需求覆盖与用例数量门、确定性失败预分类、有限修复重试 |
| 可观测性 | 规范化 `auto / local / langfuse / off` 模式；任务 = Trace、节点 = Span、模型或外部 Runtime 调用 = Generation；本地 JSONL 轨迹开箱即用，Langfuse 缺失或异常时优雅降级 |
| Golden Dataset 评估 | 版本化需求快照、预埋缺陷场景、有效用例率 / 需求覆盖率 / 缺陷检出率 / 误报数 / Token 成本 / 耗时、阈值门禁、跨版本对比 |
| 深色工业化控制台 | React + TypeScript + Vite 控制台：Dashboard、Projects & Targets、Requirements & Test Cases、Test Runs、Agent Workflow、Defects & Reports、Evaluations、Agent Runtime、MCP Integration、Observability、Knowledge Base、System；服务端状态由 TanStack Query 统一管理，Hash 路由兼容 `/ui/` 静态挂载 |
| 可扩展基础设施 | SQLite、本地 hash embedding（可扩展向量库）、Docker Compose（Redis/Qdrant/MySQL 可选）；OpenAPI/HTTP 适配器运行时动态加载 |

架构边界与扩展方式见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)。

## 作为插件接入用户 Agent（MCP）

TestPilot Core 不依赖控制台即可运行。用户在自己的 MCP 客户端中登记一个本地 stdio Server：

```json
{
  "mcpServers": {
    "testpilot": {
      "command": "<path-to-testpilot>\\.venv\\Scripts\\python.exe",
      "args": ["-m", "backend.mcp_server"],
      "cwd": "<path-to-testpilot>"
    }
  }
}
```

Linux / macOS 将 `command` 换为对应的虚拟环境 Python 即可。模型、数据库与目标配置沿用项目的 `.env` / 环境变量（例如云端模型 `LLM_MODE=api`、`LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`）；Server 日志写 stderr，不污染 MCP 协议通道。

### 外部 Agent 调用流程

```text
用户：用 TestPilot 给订单需求生成测试，确认后执行
  → create_test_project(name, requirement_text, target_key/base_url)
  → analyze_api_contract(project_id)              # 可选：查看接口契约与就绪状态
  → analyze_requirements(project_id)              # 可选：先看结构化需求（异步）
  → generate_test_cases(project_id)               # 异步：设计 → 校验 → 评审 → 停在人工审批门
  → get_project_status(project_id)                # 轮询 phase / stats / next_actions
  → get_generated_cases(project_id)               # 把用例与评审结论展示给用户
  → approve_test_cases(confirmed=true, ...)       # 仅在用户明确同意后记录审批（不执行）
  → run_api_tests(project_id)                     # 异步：仅执行已审批用例
  → get_project_status(project_id)                # 等待 completed / failed
  → get_test_report(project_id)                   # 缺陷、证据、执行结果与报告
```

| 工具 | 作用 |
| --- | --- |
| `create_test_project` | 用内联需求文本与授权目标创建项目，返回 `project_id`；始终要求人工审批，无 `auto_approve` 参数 |
| `analyze_api_contract` | 查看目标接口目录、鉴权方式、夹具占位符、错误码与可选就绪检查 |
| `analyze_requirements` | 启动 Requirement Agent 结构化需求；结果按需求文本哈希缓存，供后续 `generate_test_cases` 复用 |
| `generate_test_cases` | 启动完整设计工作流，完成后停在 `awaiting_approval` |
| `get_generated_cases` | 返回用例、请求/期望/依据、评审结论、覆盖率与审批状态 |
| `approve_test_cases` | 记录人工审批结果；`confirmed=true` 是硬性要求，可批准子集或全部；仅记录审批不执行 |
| `run_api_tests` | 校验审批记录与工作流检查点后启动真实执行、缺陷分析与报告生成 |
| `get_project_status` | 轻量轮询：当前进度、任务状态、需求分析任务、审批、用例/执行统计与 `next_actions` |
| `get_test_report` | 汇总通过率、执行明细、缺陷证据与 Markdown/HTML 报告 |

**安全边界**：MCP 工具只接收业务参数，不能传入本地文件路径、Shell 命令、运行时命令或环境变量；目标限于内置适配器、已授权 `TestTarget` 或允许主机；未记录人工审批时 `run_api_tests` 直接拒绝；外部 Agent 无法绕过校验器、执行器与审批门。通过 MCP 创建的项目与报告保存在同一 SQLite/工作区，可直接在控制台查看。

## 用你的 Agent 替换 TestPilot 内部 Agent（Agent Runtime）

内部五个推理 Agent 不绑定具体 LLM 或具体 CLI。默认使用内置 `LLMRuntime`（保留 Ollama / 云端 API / 按 Agent 路由 / 单任务覆盖）；也可以按角色切换到任意本地 CLI Agent，无需修改工作流或 Agent 业务代码。

```dotenv
# 仅本地环境变量配置；MCP 外部调用方不能设置
AGENT_RUNTIMES_JSON={"test_design":{"type":"command","command":["my-agent-cli"],"args":["--json"],"timeout_s":180}}
```

CLI Agent 只需实现 `testpilot.agent.v1` 协议：

1. TestPilot 将任务写入临时 `task.json`，字段包含 `task`（`role`、`node`、`task_id`、`system_prompt`、`context`、`schema_name`、`json_schema`）与 `context`（`attempt`、`previous_error`）。路径通过 `{task_file}` 占位符或 `TESTPILOT_AGENT_TASK_FILE` 传入，默认追加为最后一个参数。
2. CLI 向 stdout 输出一个符合 `json_schema` 的 JSON 对象；stderr 可用于日志。
3. TestPilot 在边界用 Pydantic 校验，失败时在有限预算内把校验错误放入下一次 `context.previous_error` 重试；超时、非零退出或非法 JSON 会按 Agent 降级策略明确上报，并记录 `runtime_call` 事件与 `llm.<node>` Generation Span。

- **可替换角色**：`requirement`、`knowledge`、`test_design`、`review`、`defect`。
- **不可替换核心**：TestCase Validator、语义去重、确定性 HTTP 执行器、人工审批门与报告模板始终在进程内运行。
- **查看生效配置**：`GET /api/system/runtimes` 或控制台 **Agent Runtime** 页面（不暴露 env 值）。默认全部为 `BUILT-IN LLM`，配置后对应角色显示 `EXTERNAL COMMAND`。

## 可观测性与优雅降级

`OBSERVABILITY_MODE` 统一管理链路追踪后端，任何模式都不会阻断测试主链路：

| 模式 | 行为 |
| --- | --- |
| `auto`（默认） | 配置了 Langfuse Key 时启用 Langfuse 并同时写本地 JSONL 镜像；未配置 Key 时自动降级为本地 JSONL，并标记 `degraded=true` |
| `local` | 只写 `runs/{task_id}/trace.jsonl`，不加载 Langfuse SDK，零外部依赖 |
| `langfuse` | 优先使用 Langfuse；Key 缺失或 SDK 不可用时优雅降级到本地 JSONL |
| `off` | 完全关闭追踪（`LANGFUSE_ENABLED=false` 也会关闭 `auto` 模式，保持兼容） |

- **任务 → Trace**：每个任务使用确定性 `trace_id = sha256(task_id)[:16]`，持久化 `trace_id`、`trace_url`、`trace_backend`。
- **节点 → Span / 模型调用 → Generation**：LangGraph 节点记录 `node.<name>` Span（agent / tool / span）；真实模型调用记录 `llm.<agent>` Generation，包含模型、Prompt 版本、尝试序号、Token、耗时与状态；离线测试桩不产生 Generation。
- **本地轨迹**：`runs/{task_id}/trace.jsonl` 按父子关系记录任务、节点与 Generation 事件，无需任何外部服务即可审计。
- **Langfuse 接入**：在 `.env` 中配置 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST`，重启后访问 `GET /api/system/observability` 或 `/health` 查看当前模式、生效后端与降级原因；`GET /api/tasks/{id}/trace` 返回 Trace 信息与 `local_trace_url`，`GET /api/tasks/{id}/trace/local` 返回本地事件；控制台 **Observability** 或 Run detail 的 **Trace & Logs** 可直接查看 trace 时间线、事件日志与节点级成本。

```dotenv
OBSERVABILITY_MODE=auto
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=http://127.0.0.1:3000
LANGFUSE_ENVIRONMENT=development
LANGFUSE_RELEASE=testpilot@0.8.0
```

## Golden Dataset 与系统评估

评估模块位于 `backend/evaluation/`，通过真实运行多 Agent 工作流并从持久化产物中计算确定性指标，所有结果落盘在 `runs/evaluations/{evaluation_id}.json`：

- **版本化数据集**：`backend/evaluation/datasets/mock_shop_v1.json` 固定需求快照（含 SHA256 校验）、目标、场景与验收阈值；`normal` 场景不预埋缺陷，`bug` 场景预埋 `BUG-01`（订单详情越权）与 `BUG-02`（已发货订单可取消）。
- **核心指标**：有效用例率（通过校验数 / (通过校验数 + 硬拒绝数)，来自 `design_audit.json`）、原始接受率（通过校验数 / LLM 原始生成数）、去重率（语义去重合并数 / 原始生成数）、需求覆盖率、缺陷检出率（归一化 HTTP 方法 / 路径正则 / 期望与实际状态码匹配，兼容新旧证据结构）、误报数、用例通过率、Token、估算成本（可配置单价与币种）与耗时。将硬拒绝与语义去重分开统计，既能发现非法用例，也能观察模型重复生成问题；聚合指标按分子分母汇总后重新计算，不做比率的简单平均。
- **质量门**：数据集与场景阈值自动转成可审计的 checks；CLI `--fail-on-threshold` 可在失败时返回退出码 1。
- **版本对比**：比较两次运行的有效率、覆盖率、检出率、误报、成本等变化，不要求两次用例数量相同；用例数单独展示为参考信息。
- **API 与界面**：`GET /api/evaluations`、`GET /api/evaluations/datasets`、`GET /api/evaluations/{id}`、`GET /api/evaluations/compare`；控制台 **Evaluations** 页面展示数据集、评分结果、场景证据、缺陷命中与失败检查项。

```powershell
# 启动 Mock Shop 正常与 Bug 两个实例（8001 正常 / 8002 预埋缺陷）后运行完整评估
.\.venv\Scripts\python.exe -m backend.evaluation run --dataset mock_shop_v1 --label "baseline" --fail-on-threshold

# 单独运行场景、指定目标地址或模型覆盖
.\.venv\Scripts\python.exe -m backend.evaluation run --dataset mock_shop_v1 --scenarios bug `
  --bug-url http://127.0.0.1:8002 --model-override cloud:deepseek-chat

# 计费估算、查看历史与版本对比
.\.venv\Scripts\python.exe -m backend.evaluation run --dataset mock_shop_v1 `
  --input-cost-per-1k 0.001 --output-cost-per-1k 0.002 --currency USD
.\.venv\Scripts\python.exe -m backend.evaluation list
.\.venv\Scripts\python.exe -m backend.evaluation compare --old <old_evaluation_id> --new <new_evaluation_id>
.\.venv\Scripts\python.exe -m backend.evaluation list-datasets
```

## 架构概览

```mermaid
flowchart LR
    UA["用户 Agent<br/>MCP client"] -->|stdio MCP| MCP["MCP Server<br/>9 个业务工具"]
    UI["React/Vite 控制台 /ui<br/>TanStack Query + REST 轮询"] -->|REST| API["FastAPI"]
    MCP --> CORE["Core Service<br/>项目 / 契约 / 审批 / 异步任务"]
    API --> CORE
    CORE --> SVC["Application Services<br/>tasks / targets / analytics / evaluations"]
    CORE --> WF["LangGraph Workflow + Agents"]
    WF --> RT["Agent Runtime Layer<br/>builtin LLM | local command"]
    RT --> ML["Model Provider Layer<br/>local Ollama / cloud API"]
    RT --> EXT["用户本地 CLI Agent<br/>testpilot.agent.v1"]
    WF --> RAG["Agentic RAG<br/>plan → retrieve → grade"]
    WF --> TA["TargetAdapter<br/>preset | OpenAPI | HTTP"]
    WF --> EXE["Deterministic Executor<br/>HTTPX + placeholders"]
    WF --> OBS["Observability<br/>local JSONL / Langfuse"]
    CORE --> EVAL["Golden Dataset Evaluation<br/>metrics / thresholds / compare"]
    TA --> TGT[("System under test")]
    EXE --> TGT
    EXE -. fixtures .-> REDIS[("Docker Redis<br/>optional")]
    CORE --> DB[("SQLite + runs/{task_id} artifacts")]
```

关键原则：**Workflow/Agent 不直接依赖某个模型厂商、某个测试对象、某个追踪服务或某个 CLI；外部能力全部通过适配层注入。MCP 只调用 Core Service 的业务能力，校验器、执行器与审批门始终是进程内确定性核心。**

## 快速开始

### 1. 环境要求

- Python 3.11+（推荐项目虚拟环境）
- Node.js 20+（仅在修改或重新构建 React 控制台时需要；仓库已包含构建产物 `frontend/dist`）
- Windows PowerShell 7（其他系统可用等价命令）
- 可选：Docker Desktop（Redis、Qdrant 等中间件）、本地 Ollama、本地 gin-vue-admin 实例

```powershell
# 在项目根目录执行
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. 配置

复制 `.env.example` 为 `.env` 并按本机环境修改。关键项：

```dotenv
APP_VERSION=0.8.0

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

# 可观测性：auto | local | langfuse | off
OBSERVABILITY_MODE=auto
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_HOST=http://127.0.0.1:3000
LANGFUSE_ENVIRONMENT=development
LANGFUSE_RELEASE=testpilot@0.8.0

# 可选：按角色替换内部推理 Agent 为本地 CLI Agent（仅本地配置）
# AGENT_RUNTIMES_JSON={"test_design":{"type":"command","command":["my-agent-cli"],"timeout_s":180}}
```

> 密钥只放在环境变量或本地配置中，不会写入仓库；`/api/system/models`、`/api/system/observability` 与 `/api/targets` 返回的敏感字段均已脱敏。

### 3. 启动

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

### 4. 使用流程

1. **Projects & Targets** → `Connect target`：选择 `OpenAPI / Swagger import` 或 `Manual HTTP endpoints`，填写 Base URL / 鉴权 / 写操作范围并确认授权。
2. 点击 **Inspect**，确认授权、连通性、OpenAPI 解析、认证、依赖与写范围检查全部通过。
3. 点击右上角 **New test project**：选择目标环境；粘贴需求文本或上传需求文档；可选填写本次任务的模型覆盖，例如 `local:qwen2.5:3b` 或 `cloud:gpt-4o-mini`；选择是否自动审批并立即运行。
4. 在 **Test Runs / Run detail → Workflow** 观察节点流程，在 **Trace & Logs** 查看 trace 时间线、事件日志与节点级成本；运行停在 `waiting_review` 时，在 **Requirements & Test Cases** 逐条审查用例并审批后触发真实执行。
5. 在 **Defects & Reports** 查看缺陷证据、执行明细与 Markdown/HTML 报告；在 **Evaluations** 页面或 `python -m backend.evaluation` 对固定 Golden Dataset 进行可重复评估与版本对比。
6. 在 **Agent Runtime** 查看模型路由与 Agent Runtime 矩阵；在 **MCP Integration** 查看外部 Agent 接入配置；通过 **Observability / Knowledge Base / System** 检查追踪、证据库与依赖状态。

React 控制台的开发与构建（修改 `frontend/src` 后执行）：

```powershell
npm --prefix frontend install
npm --prefix frontend run dev       # 本地开发服务，代理 /api 与 /health 到 127.0.0.1:8000
npm --prefix frontend run build     # 类型检查并输出到 frontend/dist，由 FastAPI 在 /ui/ 提供
npm --prefix frontend test          # 前端单元测试（Vitest）
npm --prefix frontend run test:e2e  # 控制台冒烟验收（需后端运行且已构建）
```

MCP Server 可单独启动调试（stdio 模式，通常由 MCP 客户端拉起）：

```powershell
.\.venv\Scripts\python.exe -m backend.mcp_server
```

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
| `GET /api/system/runtimes` | 各推理角色的 Agent Runtime 解析结果：内置 LLM 或外部本地 CLI 命令、生效模型/执行器、配置错误 |
| `GET /api/system/observability` | 可观测性模式、生效后端、降级原因与映射关系（密钥脱敏） |
| `POST /api/tasks` | 创建任务（支持 `target_id`、`target_base_url`、`model_override`） |
| `GET /api/tasks/{id}/graph` | 节点状态、Agent trace、discovery/Agentic RAG 事件 |
| `GET /api/tasks/{id}/trace` | 解析任务 Trace（Langfuse URL 或本地轨迹可用性） |
| `GET /api/tasks/{id}/trace/local` | 返回 `runs/{task_id}/trace.jsonl` 记录的事件 |
| `GET /api/evaluations` | 已保存的系统评估列表与摘要指标 |
| `GET /api/evaluations/datasets` | Golden Dataset 列表、阈值与场景定义 |
| `GET /api/evaluations/{id}` | 单次评估完整结果（场景、指标、缺陷命中、检查项） |
| `GET /api/evaluations/compare` | 两次评估指标对比（允许用例数量不同） |

## 测试

```powershell
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pytest
```

- 自动化测试使用 `LLM_MODE=offline` 桩与临时 SQLite，不消耗真实模型时间；测试桩仅用于验证系统逻辑，不代表模型生成质量。
- `tests/test_model_provider.py` 覆盖本地 / 云端 / Agent 路由 / 任务覆盖与脱敏；`tests/test_targets.py` 覆盖 OpenAPI 解析、HTTP 目标 CRUD、适配器解析、授权主机与 Inspector。
- `tests/test_langfuse_observability.py` 使用真实 Langfuse SDK 与内存 Span 导出器离线验证 Trace / Span / Generation 结构与关联；`tests/test_observability_modes.py` 覆盖模式规范化、本地 JSONL 父子关系与 Langfuse 缺失时的优雅降级。
- `tests/test_evaluation.py` 覆盖数据集完整性、缺陷证据匹配、指标聚合、阈值门禁、版本对比、评估 API/CLI 与离线端到端评估闭环。
- `tests/test_agent_runtime.py` 覆盖内置/命令 Runtime 解析、`testpilot.agent.v1` 信封、Pydantic 边界校验、有限修复重试、超时/异常上报，以及真实工作流替换 Requirement Runtime 的集成。
- `tests/test_core_service.py` 覆盖 Core Service 的项目创建安全校验、契约检查、需求分析异步缓存、用例生成、审批绕过拦截、执行与报告全链路。
- `tests/test_mcp_server.py` 通过真实 MCP stdio 客户端完成初始化、工具发现、异步轮询、安全拒绝、审批门拦截、执行与报告的端到端验证。
- `frontend/src/**/*.test.ts` 使用 Vitest 覆盖 API 客户端错误归一化与格式化工具；`frontend/e2e/console-smoke.mjs`（`npm --prefix frontend run test:e2e`）通过真实浏览器覆盖全部路由、检索、已完成任务视图、新建项目表单与移动端布局；`frontend/e2e/full-flow.mjs`（`npm --prefix frontend run test:e2e:full`）从 Web 新建项目、等待 Agent 生成、人工审批到执行与报告完成一次真实闭环（需要可用的 LLM 与 Mock Shop 目标）。

## 目录

```text
backend/
  agent_runtime/ Runtime 契约、内置 LLM Runtime、本地 CLI Command Runtime、边界校验与注册表
  agents/        专业 Agent、Prompt 模板、LLM 客户端、校验器
  core/          共享 Core Service 门面（项目、契约、需求任务、设计、审批、执行、报告）
  llm/           Provider-neutral Model Registry / ResolvedModel
  evaluation/    Golden Dataset、确定性指标、阈值门禁、版本对比与评估 CLI
  api/           tasks / targets / system / documents / evaluations 路由
  database/      SQLAlchemy 模型与会话（含 forward-only SQLite 迁移）
  executor/      HTTPX 执行器、占位符夹具、断言、suite builder
  graph/         LangGraph 状态、节点、工作流、runner
  observability/ 规范化追踪门面：本地 JSONL 后端 + Langfuse/OpenTelemetry 适配
  rag/           知识库摄取、embedding、混合检索
  reporting/     Markdown/HTML 报告生成
  schemas/       Pydantic 契约
  services/      tasks / targets / inspector / analytics / events / project_artifacts
  targets/       TargetAdapter 契约 + 预设与可配置 OpenAPI/HTTP 适配器
  mcp_server.py  本地 stdio MCP Server（业务级工具适配外部用户 Agent）
frontend/
  dist/           React/Vite 构建产物（由 FastAPI 在 /ui/ 提供）
  src/            控制台源码：api 客户端与类型、components 基础组件与业务组件、pages 页面、lib 工具与常量
  e2e/            Playwright 浏览器冒烟与完整闭环验收脚本
  package.json    React 18 / TypeScript / Vite 6 / TanStack Query / React Router / Vitest
knowledge_base/  领域 API 知识文档
sample_docs/     示例需求文档
scripts/         start.ps1 / start-gva.ps1 / demo.py
docs/            ARCHITECTURE.md（架构边界与扩展指南）
docker-compose.yml  Redis / Qdrant / MySQL 可选中间件
```

---

Python · LangGraph · FastAPI · Pydantic v2 · MCP · HTTPX · SQLite · Ollama / OpenAI-compatible · Docker · React / TypeScript / Vite 控制台
