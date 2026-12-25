# TestPilot

**Multi-Agent 驱动的 API 测试与质量闭环平台（v0.6.0）**

输入需求文档，TestPilot 通过本地 Ollama 或云端 API 完成：**需求分析 → Agentic RAG 知识检索 → 测试用例设计 → 确定性校验与自动评审 → 环境就绪检查与夹具 → 真实 API 执行 → 缺陷归因 → 测试报告**。控制台覆盖目标接入、运行编排、用例审批、测试报告、知识库、模型路由，以及可重复的 Golden Dataset 系统评估。

> 默认模型为本地 Ollama（`LLM_MODE=ollama`），云端 OpenAI-compatible API 可按全局 / Agent / 单次任务切换；`LLM_MODE=offline` 仅用于自动化测试，不作为产品演示路径。

## 核心能力

| 领域 | 能力 |
| --- | --- |
| 可插拔测试目标 | `TestTarget` 实体 + Target Manager：OpenAPI/Swagger 导入、手动 HTTP 端点；预设 `gin_vue_admin` / `mock_shop` 适配器保留 |
| 统一适配契约 | `TargetAdapter`：连接 / 发现 / 接口目录 / 鉴权夹具 / 错误语义 / 默认请求头 / 示例需求；Agent 不依赖具体目标 |
| Environment Inspector | 启动前检查授权、连通性、OpenAPI 解析、认证、依赖服务、写操作范围，输出 Ready / Blocked 报告 |
| 模型 Provider 层 | 本地 Ollama / OpenAI-compatible 云 API / 测试桩；全局默认 + `LLM_AGENT_MODELS_JSON` 按 Agent 路由 + `model_override` 按任务覆盖；能力清单与密钥脱敏 |
| 完整 Agent 职责 | Supervisor、Requirement、Agentic RAG Knowledge、Test Design、Review/Critic、API Discovery、Deterministic Executor、Defect Analysis、Report |
| 质量门 | TestCase Validator 硬校验、语义场景去重、需求覆盖与用例数量门、确定性失败预分类、有限修复重试 |
| 可观测性 | 规范化 `auto / local / langfuse / off` 模式；任务 = Trace、节点 = Span、LLM 调用 = Generation；本地 JSONL 轨迹开箱即用，Langfuse 缺失或异常时优雅降级 |
| Golden Dataset 评估 | 版本化需求快照、预埋缺陷场景、有效用例率 / 需求覆盖率 / 缺陷检出率 / 误报数 / Token 成本 / 耗时、阈值门禁、跨版本对比 |
| 深色工业化控制台 | Dashboard、Orchestrations、Test Cases、Test Targets、Models & Agents、Reports、Evaluations、Knowledge、System；无构建原生 ES Module |
| 可扩展基础设施 | SQLite、本地 hash embedding（可扩展向量库）、Docker Compose（Redis/Qdrant/MySQL 可选）；OpenAPI/HTTP 适配器运行时动态加载 |

架构边界与扩展方式见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)。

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
- **Langfuse 接入**：在 `.env` 中配置 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST`，重启后访问 `GET /api/system/observability` 或 `/health` 查看当前模式、生效后端与降级原因；`GET /api/tasks/{id}/trace` 返回 Trace 信息与 `local_trace_url`，`GET /api/tasks/{id}/trace/local` 返回本地事件；Orchestrations 详情可直接打开 Langfuse Trace 或本地轨迹。

```dotenv
OBSERVABILITY_MODE=auto
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=http://127.0.0.1:3000
LANGFUSE_ENVIRONMENT=development
LANGFUSE_RELEASE=testpilot@0.6.0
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
    UI["控制台 /ui<br/>静态 ES Module"] -->|REST + 轮询| API["FastAPI"]
    API --> SVC["Application Services<br/>tasks / targets / analytics / evaluations"]
    SVC --> WF["LangGraph Workflow + Agents"]
    WF --> ML["Model Provider Layer<br/>local Ollama / cloud API"]
    WF --> RAG["Agentic RAG<br/>plan → retrieve → grade"]
    WF --> TA["TargetAdapter<br/>preset | OpenAPI | HTTP"]
    WF --> EXE["Deterministic Executor<br/>HTTPX + placeholders"]
    WF --> OBS["Observability<br/>local JSONL / Langfuse"]
    SVC --> EVAL["Golden Dataset Evaluation<br/>metrics / thresholds / compare"]
    TA --> TGT[("System under test")]
    EXE --> TGT
    EXE -. fixtures .-> REDIS[("Docker Redis<br/>optional")]
    SVC --> DB[("SQLite")]
```

关键原则：**Workflow/Agent 不直接依赖某个模型厂商、某个测试对象、某个追踪服务或某个 CLI；外部能力全部通过适配层注入。**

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

复制 `.env.example` 为 `.env` 并按本机环境修改。关键项：

```dotenv
APP_VERSION=0.6.0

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
LANGFUSE_RELEASE=testpilot@0.6.0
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

1. **Test Targets** → `Connect target`：选择 `OpenAPI / Swagger import` 或 `Manual HTTP endpoints`，填写 Base URL / 鉴权 / 写操作范围并确认授权。
2. 点击 **Run inspector**，确认授权、连通性、OpenAPI 解析、认证、依赖与写范围检查全部通过。
3. 点击 **New run on this target**（或右上角 **New run**）：粘贴需求；可选填写本次任务的模型覆盖，例如 `local:qwen2.5:3b` 或 `cloud:gpt-4o-mini`；选择是否自动审批。
4. 在 **Orchestrations** 观察节点流程、Agent trace 与事件流，打开 Langfuse 或本地轨迹；在 **Test Cases / Reports** 查看用例、结果与缺陷报告。
5. 使用 **Evaluations** 页面或 `python -m backend.evaluation` 对固定 Golden Dataset 进行可重复评估与版本对比。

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

## 目录

```text
backend/
  agents/        专业 Agent、Prompt 模板、LLM 客户端、校验器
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
  services/      tasks / targets / inspector / analytics / events
  targets/       TargetAdapter 契约 + 预设与可配置 OpenAPI/HTTP 适配器
frontend/
  dist/          零构建深色工业化控制台
  src/           后续 React/Vite 迁移源码（可选）
knowledge_base/  领域 API 知识文档
sample_docs/     示例需求文档
scripts/         start.ps1 / start-gva.ps1 / demo.py
docs/            ARCHITECTURE.md（架构边界与扩展指南）
docker-compose.yml  Redis / Qdrant / MySQL 可选中间件
```

---

Python · LangGraph · FastAPI · Pydantic v2 · HTTPX · SQLite · Ollama / OpenAI-compatible · Docker · 原生 ES Module 控制台
