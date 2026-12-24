# TestPilot

**Multi-Agent 驱动的 API 测试与质量闭环平台（MVP）**

输入一份需求文档，TestPilot 在本地 Ollama 小模型上完成：**需求分析 → Agentic RAG 知识检索 → 测试用例设计 → 自动评审 → 等价类/边界夹具准备 → 确定性 API 执行 → 缺陷归因 → 测试报告**。全流程可在深色工业化控制台中观察、审批和导出。

> 本地小模型：默认 Ollama `codellama-test:latest`（`http://127.0.0.1:11434`）；离线桩 `LLM_MODE=offline` 只用于自动化测试，不作为产品默认路径。
>
> 真实被测对象：本地 `D:\gin-vue-admin`（`http://127.0.0.1:8888`，Swagger 文档 + RBAC 鉴权）；Mock Shop 保留用于回归。

## MVP 闭环（已验证）

| 项 | 结果 |
| --- | --- |
| 真实任务 | `Gin-Vue-Admin 登录与鉴权回归（MVP）` |
| LLM | Ollama `codellama-test:latest`（无云端依赖） |
| 需求 | 5 条需求全部覆盖（覆盖率 100%） |
| 设计 | 8 条用例：健康检查、验证码、登录正/负例、用户信息鉴权正/负例、用户列表鉴权正/负例 |
| 执行 | 8 执行 / 8 通过 / 0 缺陷（Redis 夹具提供确定性验证码答案） |
| 报告 | Markdown / HTML：`reports/{task_id}/report.md` / `report.html` |
| 控制台 | `http://127.0.0.1:8000/ui/`（Dashboard / Orchestrations / Test Cases / Reports / Knowledge / System） |

> 早期 OCR 识别验证码会导致登录正例偶发失败；现由 Docker Redis（`testpilot-redis`，端口 6380）+ gin-vue-admin Redis 缓存配置读取 `CAPTCHA_<captchaId>` 精确答案，OCR 仅作为未启用 Redis 时的回退。

## 架构

```mermaid
flowchart LR
    UI["深色控制台 /ui<br/>静态 ES Module（无构建步骤）"] -->|REST + 轮询| API["FastAPI :8000"]
    API --> DB[("SQLite<br/>tasks / cases / results / kb_chunks")]
    API --> WF["LangGraph 工作流"]
    WF --> SA["Supervisor<br/>路由 / 重试 / 预算"]
    WF --> RA["Requirement Agent<br/>分块抽取 + 校验"]
    WF --> KA["Knowledge Agent<br/>Agentic RAG plan→retrieve→grade"]
    WF --> TD["Test Design Agent<br/>端点选择 + 占位符 + 断言"]
    WF --> RV["Review Agent<br/>风险 / 覆盖 / 可执行性"]
    WF --> EX["执行器<br/>HTTPX + 夹具 + 断言"]
    WF --> DA["Defect Agent<br/>product/test_case/env"]
    WF --> RG["Report Generator<br/>Markdown / HTML"]
    KA --> KB[("kb_chunks<br/>本地 hash embedding + 混合检索")]
    EX --> GVA["gin-vue-admin :8888"]
    EX -.回归.-> MOCK["Mock Shop :8001"]
    EX -.夹具.-> REDIS[("Docker Redis :6380<br/>CAPTCHA_<id>")]
    WF --> LLM["本地 Ollama :11434"]
```

### Agent 职责

- **Supervisor**：状态机路由、阶段事件、最大重试/错误收敛，不替代专业 Agent。
- **Requirement Agent**：按 Markdown 章节分块，控制上下文与 `num_predict`，避免截断；输出 REQ 结构化需求与验收规则。
- **Knowledge Agent（Agentic RAG）**：LLM 生成检索计划 → 混合检索 → LLM 评估证据充分性 → 不足则补检；全过程 trace 在任务节点与报告中可见。
- **Test Design Agent**：结合 OpenAPI/Swagger 端点、业务错误码、等价类/边界夹具与知识片段生成可执行 JSON 用例；校验器自动纠正单方法路径、归一化占位符别名、清理纯文本端点的 JSON 断言。
- **Review Agent**：对每条用例评分/结论/问题清单，可在人工审批前先行拦截低质量用例。
- **Executor**：不依赖 LLM 的 HTTPX 执行器；占位符夹具、主机白名单、断言算子白名单、超时隔离；仅白名单/低风险接口执行。
- **Defect Agent**：只分析失败用例，区分 `product_defect` / `test_case_issue` / `env_issue` / `unknown`，给出证据与建议。
- **Report Generator**：确定性模板输出 Markdown/HTML，含概览、需求覆盖、用例结果、缺陷、Agent trace、知识引用。

## 快速开始

### 1. 环境

- Windows PowerShell 7，Python 3.13（项目 `.venv`）
- Docker Desktop（Redis 中间件）
- 本地 Ollama（`D:\Ollama`，模型在 `D:\OllamaModels`）
- 本地 gin-vue-admin（`D:\gin-vue-admin`，`admin/123456`）

```powershell
Set-Location D:\TestPilot
# 安装（已创建 .venv 可跳过）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. 配置

复制 `.env.example` 为 `.env`，关键默认值：

```dotenv
LLM_MODE=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=codellama-test:latest
OLLAMA_NUM_CTX=2048
OLLAMA_NUM_PREDICT=620
OLLAMA_KEEP_ALIVE=30m
REQUIREMENT_CHUNK_CHARS=450
EMBEDDING_PROVIDER=local
VECTOR_BACKEND=local
REDIS_URL=redis://127.0.0.1:6380/0
GIN_VUE_ADMIN_BASE_URL=http://127.0.0.1:8888
GIN_VUE_ADMIN_USERNAME=admin
GIN_VUE_ADMIN_PASSWORD=123456
GIN_VUE_ADMIN_SWAGGER_PATH=D:/gin-vue-admin/server/docs/swagger.json
```

### 3. 启动中间件与目标

```powershell
# 1) Redis（captcha 夹具 / 预留缓存）
docker compose up -d redis

# 2) gin-vue-admin 使用 Redis 配置：脚本会在 data/gva.redis.yaml 生成派生配置
#    （use-redis: true + cache 端口 6380），不修改 D:\gin-vue-admin 源文件
.\scripts\start-gva.ps1
```

> 如果使用原 `D:\gin-vue-admin\server` 的进程内缓存，不启动 Redis 也可运行；此时验证码夹具回退到 ddddocr OCR，正例可能因识别误差失败。建议 MVP 演示固定使用 Redis 配置。

### 4. 启动 TestPilot

```powershell
.\scripts\start.ps1
```

- 控制台：<http://127.0.0.1:8000/ui/>
- OpenAPI：<http://127.0.0.1:8000/docs>
- 健康检查：`GET http://127.0.0.1:8000/health`

> `frontend/dist` 是零构建原生 ES Module 控制台，直接由 FastAPI 挂载在 `/ui`；`frontend/src` 为后续 React/Vite 迁移源码（当前未要求构建）。

### 5. 创建并运行任务

控制台左侧 **Orchestrations → New Run** 选择目标 `gin_vue_admin`、粘贴/加载示例需求并开启 `auto_approve`；或使用 CLI：

```powershell
.\.venv\Scripts\python.exe -m backend.cli run `
  --doc sample_docs\gin_vue_admin_requirement.md `
  --target gin_vue_admin `
  --title "Gin-Vue-Admin 登录与鉴权回归（MVP）" `
  --auto-approve
```

Mock Shop 回归：

```powershell
.\scripts\start.ps1 -Mock
.\.venv\Scripts\python.exe -m backend.cli run --doc sample_docs\order_requirement.md --auto-approve
```

## 配置项（扩展点）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LLM_MODE` | `ollama` | `ollama` / `openai`(兼容) / `offline`(仅测试) |
| `OLLAMA_*` | 见 `.env.example` | 本地模型地址、模型名、上下文/输出上限、keep-alive |
| `EMBEDDING_PROVIDER` | `local` | 本地 hash embedding；可扩展 OpenAI/其他 |
| `VECTOR_BACKEND` | `local` | 目前 SQLite BLOB + numpy 余弦；`qdrant` 已预留 compose 服务/配置，适配器待扩展 |
| `REDIS_URL` | `redis://127.0.0.1:6380/0` | Docker Redis，目标夹具缓存（验证码答案） |
| `QDRANT_URL` | `http://127.0.0.1:6333` | 预留向量库服务（`docker compose --profile vector up -d qdrant`） |
| `GIN_VUE_ADMIN_*` | 见上 | 目标地址、账号、swagger 路径 |
| `MOCK_API_BASE_URL` | `http://127.0.0.1:8001` | Mock 回归目标 |

设计上所有中间件均为“可替换实现”：`backend/targets` 以适配器注册目标；`backend/agents/*` 按 Agent 分离；`backend/graph/nodes.py` 为编排扩展点；`backend/api/system.py` 暴露运行时/中间件状态，前端 System 页直接展示。

## 目录

```text
backend/
  agents/          Supervisor 之外的各专业 Agent、Ollama/OpenAI 客户端、prompt 模板、校验器
  api/             tasks / system 路由
  database/        SQLAlchemy 模型与会话
  executor/        HTTPX 执行器与占位符夹具
  graph/           LangGraph 状态、节点、工作流、runner
  rag/             知识库摄取、embedding、混合检索
  reporting/       Markdown/HTML 报告生成
  schemas/         Pydantic 契约
  services/        任务、事件、分析聚合
  targets/         mock_shop / gin_vue_admin 目标适配器
frontend/
  dist/            当前可用的深色工业化控制台（index.html/styles.css/app.js）
  src/             后续 React 迁移源码
knowledge_base/    领域 API 知识文档（gin_vue_admin_api.md 等）
sample_docs/       示例需求文档
tests/             pytest：工作流、RAG/校验、LLM 客户端等
docker-compose.yml Redis / Qdrant / MySQL 可选中间件
```

## 测试

```powershell
Set-Location D:\TestPilot
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pytest -q
```

- 单元/集成测试默认使用 `LLM_MODE=offline` 桩，不消耗 Ollama 时间；真实 Ollama + gin-vue-admin 的闭环通过控制台/CLI 运行验证。
- 已验证真实任务：5 需求 / 8 用例 / 8 通过 / 0 缺陷 / 100% 覆盖。

## 后续优化方向

1. **前端**：将 `frontend/src` React 版本在可用 npm 环境构建，或继续增强原生控制台的图表交互与报告内嵌。
2. **Qdrant 适配器**：将 `VECTOR_BACKEND=qdrant` 接入实际向量读写与过滤检索。
3. **更多目标**：新增适配器（如 Swagger/OpenAPI 通用适配器），扩展 `backend/targets`。
4. **Agent 深度**：RAG 查询改写/多轮补检、评审规则库、缺陷聚类与历史对比、执行器并行化。
5. **可观测性**：Agent 级 token/耗时指标已记录，可接 OpenTelemetry/Prometheus。

---

个人独立项目 · Python · LangGraph · FastAPI · Pydantic v2 · HTTPX · SQLite · Ollama · Docker · 原生 ES Module 控制台