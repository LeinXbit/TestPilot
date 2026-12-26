# TestPilot

**支持独立运行与 MCP 集成、具备可插拔 Agent Runtime 的智能 API Testing Platform（v0.9.0）**

输入需求文档与测试目标，TestPilot 完成：**需求分析 → Agentic RAG 知识检索 → 测试用例设计 → 确定性校验与 Review → 人工审批 → 真实 API 执行 → 缺陷归因 → 测试报告**。平台把「控制面 / 运行面 / 证据面」分开：模型 Provider、Agent Runtime、MCP 配置、知识库、测试目标与系统设置都可写、可验证、可版本回滚；运行记录、Trace、审批记录、报告与评估结果保持只读，作为可审计的质量证据。

三种使用方式共享同一套 Core Service、项目空间、审批记录与产物：

- **Web 控制台**：中文优先、支持浅色 / 深色 / 跟随系统主题的 React 控制台，独立完成首次配置到测试报告的完整闭环。
- **MCP 插件**：作为本地 stdio MCP Server 接入用户自己的 coding agent，用自然语言驱动 TestPilot 生成、审批并执行测试。
- **可插拔 Agent Runtime**：五个推理角色可绑定内置 LLM Runtime 或本地命令 Runtime（`testpilot.agent.v1`）；Validator、执行器、去重、人工审批门与报告模板是不可替换的确定性核心。

> 默认产品路径为 **API-first**：通过任意 OpenAI-compatible API（SiliconFlow、DeepSeek 等）调用 LLM。本地 Ollama 是可选 Provider；离线桩只用于自动化测试。平台不设隐含默认测试目标，首次使用会引导接入你自己的目标。

## 核心能力

| 领域 | 能力 |
| --- | --- |
| 控制面（可写） | 模型 Provider Profile 的新增/修改/删除/连接测试、默认模型与角色路由；Agent Runtime Profile 的 CRUD、协议握手测试、角色绑定、启停、降级策略与运行记录；MCP 配置生成与实时工具诊断；知识库新增/删除/重建索引/检索；系统设置与健康检查 |
| 版本与回滚 | 模型、Runtime、系统设置每次保存都生成不可变新版本；回滚通过复制历史版本生成新版本，保留完整审计轨迹 |
| 证据面（只读） | 测试运行、执行证据、Trace 时间线、审批记录、缺陷与报告、Golden Dataset 评估结果 |
| 显式测试目标 | `TestTarget` 可插拔：OpenAPI/Swagger 导入或手工 HTTP 端点；内置适配器只是可选示例/回归夹具，创建任务必须显式选择目标，后端同样校验 |
| Model Provider | OpenAI-compatible API（默认）/ 可选 Ollama / 测试桩；密钥只写不读、始终脱敏；连接测试返回延迟与可用模型列表 |
| Agent Runtime | 统一 `AgentTask / AgentContext / AgentResult`（`testpilot.agent.v1`）；运行时按角色解析生效 Runtime；Profile 停用或缺失时按降级策略回退内置或明确失败 |
| MCP Server | 本地 stdio，9 个业务级工具；长任务异步 + 轮询；人工审批不可绕过；外部调用者不能传入 Shell、工作目录、环境变量或 Runtime 配置 |
| 完整 Agent 职责 | Supervisor、Requirement、Agentic RAG Knowledge、Test Design、Review/Critic、API Discovery、Deterministic Executor、Defect Analysis、Report |
| 质量门 | TestCase Validator 硬校验、语义场景去重、需求覆盖与用例数量门、确定性失败预分类、有限修复重试 |
| 可观测性 | 规范化 `auto / local / langfuse / off`；任务 = Trace、节点 = Span、模型或外部 Runtime = Generation；本地 JSONL 轨迹默认可用，Langfuse 缺失时优雅降级 |
| 安全基线 | 所有 `/api/*` 控制面接口默认要求管理员认证（Bearer Token；本机浏览器通过 loopback bootstrap 自动换取会话）；CORS 收紧到配置来源；外部命令 Runtime 使用安全环境变量白名单、输出上限与进程树终止；未保存的命令 Runtime 禁止内联测试；目标默认未授权，鉴权信息与自定义请求头只写不读并脱敏 |
| 密钥与配置保护 | 模型 API Key、目标凭据、Runtime 环境变量使用 Fernet 加密落库（启动时自动迁移旧明文）；历史版本同样以密文保存，删除 Provider / Runtime 后自动清理历史版本中的旧密钥；配置写入带 `expected_version` 乐观锁，冲突返回 409；密钥查询/回滚/历史版本均不回显明文 |
| 可靠后台任务 | 需求分析、用例设计与测试执行均记录到 `background_jobs`（尝试次数、超时上限、心跳、worker PID）；支持取消、超时中止与检查点重试；服务重启或 worker 心跳超时后自动将中断任务标记为 `interrupted / failed` 并允许重试；运行详情页展示后台任务记录与取消确认 |
| Golden Dataset | 版本化需求快照、预埋缺陷场景、有效率/覆盖率/检出率/误报/Token/耗时指标、阈值门禁与版本对比 |
| 中文主题控制台 | React 18 + TypeScript + Vite；浅色/深色/跟随系统三态主题；中文界面；TanStack Query 服务端状态与 Hash 路由兼容 `/ui/` 静态挂载 |
| 基础设施 | SQLite、本地 hash embedding（向量库可扩展）、Docker Compose 可选 Redis/Qdrant/MySQL；OpenAPI/HTTP 适配器运行时加载 |

架构边界与扩展方式见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)。

## 快速开始

### 1. 安装

需要 Python 3.11+ 与 Node.js 20+（仅在修改或重新构建控制台时需要；仓库已包含 `frontend/dist`）。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. 配置

复制 `.env.example` 为 `.env`。默认路径使用 OpenAI-compatible API：

```dotenv
APP_VERSION=0.9.0
LLM_MODE=openai
LLM_BASE_URL=https://api.siliconflow.cn/v1
LLM_MODEL=deepseek-ai/DeepSeek-V3
LLM_API_KEY=sk-...

# 可选：本地 Ollama Provider
# LLM_MODE=ollama
# OLLAMA_BASE_URL=http://127.0.0.1:11434
# OLLAMA_MODEL=codellama-test:latest
```

也可以启动后在控制台 **模型与 Agent 运行时 → 模型 Provider** 中可视化新增、测试、设置默认模型与角色路由；控制台保存的配置拥有更高优先级，并带版本历史与回滚。密钥只放在环境变量或本地配置中，不会写入仓库或被 API 回显。

配置保存后，密钥（模型 API Key、目标鉴权信息、Runtime 环境变量）会使用 Fernet 加密存储；设置 `SECRET_ENCRYPTION_KEY`（或让系统自动生成 `data/secret.key`）即可，旧明文会在启动时自动迁移。**管理接口认证**默认开启：远程或多人部署请设置强随机 `ADMIN_API_TOKEN`；本机开发可留空，此时系统在 `ADMIN_TOKEN_FILE`（默认 `data/admin_token`）生成随机 Token，只有本机回环地址的浏览器可以自动完成引导，外部脚本需读取该 Token 或使用 `Authorization: Bearer`。如需彻底关闭本机自动引导，设置 `ADMIN_ALLOW_LOCAL_BOOTSTRAP=false`。`CORS_ALLOW_ORIGINS` 仅允许列出的控制台来源。

后台任务默认超时 30 分钟（`JOB_TIMEOUT_S=1800`）、心跳超时 5 分钟（`JOB_HEARTBEAT_TIMEOUT_S=300`）；服务重启后会把之前仍处于排队/运行中的任务恢复为中断状态，并在运行详情页允许重试。

可选中间件（Redis 用于验证码夹具等，Qdrant 用于向量检索；MySQL 需先设置环境变量 `MYSQL_ROOT_PASSWORD`）：

```powershell
docker compose up -d redis
# 或启用 MySQL 中间件（不要提交真实密码）：
# $env:MYSQL_ROOT_PASSWORD="<set-a-strong-password>"; docker compose --profile mysql up -d
```

### 3. 启动

```powershell
.\scripts\start.ps1
```

- 控制台：<http://127.0.0.1:8000/ui/>
- OpenAPI：<http://127.0.0.1:8000/docs>
- 健康检查：`GET /health`（公开；返回 `auth_required`，只探测当前启用的 Provider 与已授权目标；未启用的 Ollama/中间件不会显示为核心故障）
- 管理员会话：`GET /api/auth/session`、`POST /api/auth/login`；所有控制面写接口必须携带 `Authorization: Bearer <ADMIN_API_TOKEN>`（只读下载可使用登录后设置的 HttpOnly Cookie）

服务默认仅监听 `127.0.0.1:8000`。不要将未配置 `ADMIN_API_TOKEN` 的实例直接暴露到公网；如需跨主机访问，请显式配置强 Token 与反向代理 HTTPS，并调整 `CORS_ALLOW_ORIGINS`。

### 3.1 Docker 部署

镜像内置前端静态产物，容器启动时先执行 `alembic upgrade head`，迁移失败会直接退出，不会带着不一致的数据库对外提供服务。SQLite 数据库、运行产物、报告和自定义知识库通过命名卷持久化；镜像不包含 `.env` 与本机数据。

```powershell
# 可选：准备 .env；远程访问请设置强随机 ADMIN_API_TOKEN
Copy-Item .env.example .env
docker compose up -d --build
# 健康检查与数据库版本
Invoke-RestMethod http://127.0.0.1:8000/health
docker compose exec app python -m alembic current
```

升级镜像或重启后，命名卷中的数据、任务与报告保留；重启前仍在排队/运行的后台任务会恢复为 `interrupted`，在运行详情页显式重试，不会自动重复执行。只启动可选中间件时使用 `docker compose up -d redis` 或对应的 profile。网络访问默认 PyPI 较慢时，可在构建时通过 `--build-arg PIP_INDEX_URL=<镜像源地址>` 指定可用的 PyPI 源。

### 3.2 数据库迁移

数据库结构由 Alembic 管理（默认继续使用 SQLite）。全新环境与已有数据库都在启动时自动升级到最新版本；也可手动执行：

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
```

旧版（尚未接入 Alembic）数据库首次升级时会补齐缺失的表、列与索引，已有数据保留；迁移失败会返回明确错误并指向当前数据库，不会静默跳过。

### 4. 首次使用流程

1. **总览 → 开始使用**：引导完成「配置模型 Provider → 接入测试目标 → 创建测试项目 → 审核并执行」，已完成的步骤自动跳过。
2. **项目与测试目标 → 接入测试目标**：导入 OpenAPI 或手工配置 HTTP 端点，填写 Base URL、鉴权与写操作范围并授权；可运行环境检查。内置 Mock Shop 等只作为「可选示例适配器」。
3. **新建测试项目**：显式选择测试目标，粘贴需求文本或上传需求文档；可选模型覆盖与自动审批，然后创建并运行。
4. **需求与测试用例**：查看需求覆盖与生成的用例，按条或批量审批，系统自动继续执行；运行状态与阶段在 **测试运行 / 运行详情** 中实时刷新。
5. **缺陷与报告**：查看缺陷证据、执行明细与 Markdown / HTML 质量报告；在 **评估结果** 中查看 Golden Dataset 指标、阈值检查与版本对比。
6. **平台管理**：在 **模型与 Agent 运行时**、**MCP 集成**、**知识库**、**系统设置** 中管理外部依赖与执行能力；在 **可观测性** 查看 Trace 与 Token 成本。

React 控制台开发与构建：

```powershell
npm --prefix frontend install
npm --prefix frontend run dev       # 开发服务，代理 /api 与 /health 到 127.0.0.1:8000
npm --prefix frontend run build     # 类型检查并输出到 frontend/dist
npm --prefix frontend test          # Vitest 单元测试
npm --prefix frontend run test:e2e  # 控制台冒烟验收（需后端运行且已构建）
```

## 平台控制面 API

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/system/models` | Provider Profile 列表（脱敏）、默认模型、角色路由、配置版本 |
| `POST/PUT/DELETE /api/system/models/profiles[/{name}]` | 新增/修改/删除 Provider Profile；编辑时占位密钥保留旧值 |
| `POST /api/system/models/test`、`POST /api/system/models/profiles/{name}/test` | 连接测试（OpenAI `/models`，Ollama `/api/tags`），返回延迟与可用模型 |
| `PUT /api/system/models/routing`、`POST /api/system/models/rollback` | 保存默认模型与角色路由；回滚到历史版本（生成新版本） |
| `GET /api/system/runtimes` | Runtime Profile（env 脱敏）、角色绑定、降级策略、生效矩阵、测试记录、版本 |
| `POST/PUT/DELETE /api/system/runtimes/profiles[/{name}]` | Runtime Profile 管理；内置 Runtime 不可删除或篡改类型 |
| `PUT /api/system/runtimes/config`、`POST /api/system/runtimes/rollback` | 保存角色绑定与 fallback（`builtin` / `fail`）；版本回滚 |
| `POST /api/system/runtimes/test`、`POST .../profiles/{name}/test` | 协议测试：内置探测生效模型连接，外部命令执行 `protocol_test` 握手并写入测试记录 |
| `GET /api/system/runtimes/records` | 最近的协议与连接测试记录 |
| `GET /api/system/mcp`、`POST /api/system/mcp/test` | 生成 Claude Desktop / Codex 通用 stdio 配置；实时拉起 MCP Server 列出真实工具与安全边界 |
| `POST /api/knowledge/documents`、`DELETE /api/knowledge/documents/{id}`、`POST /api/knowledge/reindex` | 新增自定义知识文档、删除自定义文档、强制重建索引；内置示例知识只读 |
| `GET/PUT /api/system/settings`、`POST /api/system/settings/rollback` | 外部 MCP 访问白名单（主机级）与版本回滚；本地控制台可接入任意合法自有目标 |
| `GET /api/targets`、`POST /api/targets`、`GET/PUT/PATCH/DELETE /api/targets/{id}` | 显式测试目标管理（`default_target: null`，`explicit_target_required: true`）；OpenAPI/HTTP 导入与授权 |
| `POST /api/targets/{target_key}/check` | Environment Inspector：授权、连通性、接口解析、认证、依赖与写范围检查 |
| `POST /api/tasks` | 创建任务；必须显式提供 `target_id`、`target_key` 或 `base_url`（自定义地址需同时提供目标标识） |
| `POST /api/tasks/{id}/cancel`、`POST /api/tasks/{id}/retry`、`GET /api/tasks/{id}/jobs` | 取消当前后台任务（用户确认或超时）、从检查点重试、查询持久化后台任务记录（含尝试次数/心跳/中断状态） |
| `GET /api/auth/session`、`POST /api/auth/login` | 管理员认证会话：loopback 浏览器自动引导或显式登录；所有 `/api/*` 业务请求需 Bearer Token |
| `GET /api/tasks/{id}/graph`、`/trace`、`/trace/local` | 节点状态与 Agent 编排图、Trace 摘要与本地 JSONL 事件 |
| `GET /api/evaluations*` | Golden Dataset 评估列表、数据集、详情与版本对比 |

Runtime 配置默认通过控制台或上述 REST API 管理。`AGENT_RUNTIMES_JSON` 仅作为无持久化配置时的本地环境变量兼容入口；MCP 业务参数不能覆盖 Runtime 配置。

## 作为插件接入用户 Agent（MCP）

在控制台 **MCP 集成** 页面或 `GET /api/system/mcp` 可获取当前环境可直接复制的 stdio 配置（Claude Desktop 的 `mcpServers` 与 Codex 通用 `mcp_servers` 两种格式），并在页面内一键诊断工具列表与安全边界。

外部 Agent 调用流程：

```text
用户：用 TestPilot 给订单需求生成测试，确认后执行
  → create_test_project(name, requirement_text, target_key/target_id/base_url)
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
| `create_test_project` | 用内联需求文本与显式授权目标创建项目；始终要求人工审批，无 `auto_approve` 参数 |
| `analyze_api_contract` | 查看目标接口目录、鉴权方式、夹具占位符、错误码与可选就绪检查 |
| `analyze_requirements` | 启动 Requirement Agent 结构化需求；按需求文本哈希缓存供设计复用 |
| `generate_test_cases` | 启动完整设计工作流，完成后停在 `awaiting_approval` |
| `get_generated_cases` | 返回用例、请求/期望/依据、评审结论、覆盖率与审批状态 |
| `approve_test_cases` | 记录人工审批结果；`confirmed=true` 是硬性要求，可批准子集或全部；仅记录审批不执行 |
| `run_api_tests` | 校验审批记录与工作流检查点后启动真实执行、缺陷分析与报告生成 |
| `get_project_status` | 轻量轮询：进度、任务状态、审批、用例/执行统计与 `next_actions` |
| `get_test_report` | 汇总通过率、执行明细、缺陷证据与 Markdown/HTML 报告 |

**安全边界**：外部 MCP 调用者不能传入本地文件路径、Shell 命令、工作目录、环境变量或 Runtime 配置；`base_url` 覆盖受外部访问白名单约束；未记录人工审批时 `run_api_tests` 直接拒绝。Web 与 MCP 共享同一 SQLite 工作区、审批记录与报告，两侧创建的任务会出现在同一任务空间并标注来源。

## 用你的 Agent 替换 TestPilot 内部 Agent

在控制台 **模型与 Agent 运行时 → Agent Runtime** 中可创建外部命令 Runtime Profile、绑定到推理角色（`requirement`、`knowledge`、`test_design`、`review`、`defect`）、执行协议测试、配置降级策略并回滚版本。外部 Agent 只需实现 `testpilot.agent.v1`：

1. TestPilot 将任务写入临时 `task.json`，字段包含 `task`（`role`、`node`、`task_id`、`system_prompt`、`context`、`schema_name`、`json_schema`）与 `context`（`attempt`、`previous_error`）。路径通过 `{task_file}` 占位符或 `TESTPILOT_AGENT_TASK_FILE` 传入，默认追加为最后一个参数。
2. CLI 向 stdout 输出一个符合 `json_schema` 的 JSON 对象；stderr 用于日志。
3. TestPilot 在边界用 Pydantic 校验，失败时在有限预算内把校验错误放入下一次 `context.previous_error` 重试；超时、非零退出或非法 JSON 会按降级策略回退内置 Runtime 或明确失败，并记录 `runtime_call` 事件与 Generation Span。

**不可替换核心**：TestCase Validator、语义去重、确定性 HTTP 执行器、人工审批门与报告模板始终在进程内运行。

## 可观测性与优雅降级

`OBSERVABILITY_MODE` 统一管理追踪后端，任何模式都不会阻断测试主链路：

| 模式 | 行为 |
| --- | --- |
| `auto`（默认） | 配置了 Langfuse Key 时启用 Langfuse 并写入本地 JSONL 镜像；未配置时自动降级为本地 JSONL，标记 `degraded=true` |
| `local` | 只写 `runs/{task_id}/trace.jsonl`，不加载 Langfuse SDK |
| `langfuse` | 优先 Langfuse；Key 缺失、SDK 不可用、认证失败或服务不可达时降级到本地 JSONL，并给出 `degraded_reason`（`langfuse_not_configured` / `langfuse_auth_failed` / `langfuse_unreachable`） |
| `off` | 关闭追踪 |

- **Langfuse 云配置**：`LANGFUSE_HOST` 填项目所在区域地址（EU `https://cloud.langfuse.com`，US `https://us.cloud.langfuse.com`），并设置 `LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`、`LANGFUSE_ENVIRONMENT`（如 `developer`）。密钥只放在本地 `.env` 或部署环境变量中，不进入仓库。
- **启动探测与降级**：`LANGFUSE_AUTH_CHECK=true`（默认）会在首次使用时用 `auth_check()` 校验凭据与连通性；失败时自动切换本地 JSONL，健康检查与 `/api/system/observability` 会显示实际生效模式和降级原因，测试主链路不受影响。离线环境可设 `LANGFUSE_AUTH_CHECK=false` 跳过网络探测。
- **任务 → Trace**：`trace_id = sha256(task_id)[:16]`，任务运行时即持久化 `trace_id`、`trace_url`、`trace_backend`；控制台可直接跳转 Langfuse Trace 页面。
- **节点 → Span / 模型调用 → Generation**：记录节点耗时、模型、Prompt 版本、尝试序号与 Token；离线桩不产生 Generation。
- **查看方式**：控制台 **可观测性** 或运行详情的 **Trace 与日志** 查看时间线、事件日志、节点级成本与 JSON 详情；本地 JSONL 始终作为镜像/回退保留。

## Golden Dataset 与系统评估

评估模块位于 `backend/evaluation/`，从持久化运行产物计算确定性指标，结果落盘在 `runs/evaluations/{evaluation_id}.json`：

- **版本化数据集**：`backend/evaluation/datasets/mock_shop_v1.json`（需求 SHA256 校验、正常与缺陷场景、阈值）；Mock Shop 仅作为可选回归夹具。
- **指标**：有效用例率、原始接受率、去重率、需求覆盖率、缺陷检出率、误报数、用例通过率、Token、估算成本与耗时；聚合按分子分母重算。
- **质量门与对比**：阈值转成可审计 checks；CLI `--fail-on-threshold` 失败返回退出码 1；跨版本对比不要求用例数相同。
- **界面**：**评估结果** 页面展示数据集、评分、场景证据、阈值检查与原始 JSON。

```powershell
.\.venv\Scripts\python.exe -m backend.evaluation run --dataset mock_shop_v1 --label "baseline" --fail-on-threshold
.\.venv\Scripts\python.exe -m backend.evaluation list
.\.venv\Scripts\python.exe -m backend.evaluation compare --old <old_evaluation_id> --new <new_evaluation_id>
```

## 架构概览

```mermaid
flowchart LR
    UA["用户 Agent<br/>MCP client"] -->|stdio MCP| MCP["MCP Server<br/>9 个业务工具"]
    UI["React/Vite 控制台 /ui<br/>中文 · 浅色/深色/跟随系统"] -->|REST| API["FastAPI"]
    API --> CP["可写控制面<br/>Models · Runtimes · MCP · KB · Settings<br/>版本化 + 回滚"]
    MCP --> CORE["Core Service<br/>项目 / 契约 / 审批 / 异步任务"]
    API --> CORE
    CP --> RT
    CP --> ML
    CORE --> WF["LangGraph Workflow + Agents"]
    WF --> RT["Agent Runtime Layer<br/>builtin LLM | command"]
    RT --> ML["Model Provider Layer<br/>OpenAI-compatible API | optional Ollama"]
    RT --> EXT["用户本地 CLI Agent<br/>testpilot.agent.v1"]
    WF --> RAG["Agentic RAG<br/>plan → retrieve → grade"]
    WF --> TA["TargetAdapter<br/>OpenAPI | HTTP | optional fixtures"]
    WF --> EXE["Deterministic Executor<br/>HTTPX + assertions"]
    WF --> OBS["Observability<br/>local JSONL / Langfuse fallback"]
    CORE --> EVAL["Golden Dataset Evaluation"]
    TA --> TGT[("System under test")]
    EXE --> TGT
    CORE --> DB[("SQLite + runs/{task_id} artifacts")]
```

关键原则：**Workflow/Agent 不直接依赖某个模型厂商、某个测试对象、某个追踪服务或某个 CLI；控制面配置全部经版本化存储与校验，证据面保持只读。MCP 只调用 Core Service 的业务能力。**

## 测试

```powershell
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pytest
```

- 自动化测试使用临时 SQLite / 临时知识库与 `LLM_MODE=offline` 桩，不消耗真实模型时间，也不写入仓库知识库目录；测试桩只验证系统逻辑，不代表模型生成质量。
- `tests/test_control_plane.py` 覆盖模型 Provider CRUD/密钥脱敏/连接测试/路由/回滚、Runtime Profile 协议握手与绑定回滚、知识库新增/检索/删除/重建索引、系统白名单版本回滚、显式目标校验、MCP 配置诊断与健康检查中性降级。
- 新增安全与可靠性测试：`tests/test_security_baseline.py`（认证边界、CORS、内联命令限制、CLI 环境隔离、目标默认未授权与脱敏）、`tests/test_security_config.py`（密钥加密落库、历史版本清理、旧明文迁移、`expected_version` 并发冲突）、`tests/test_reliability_jobs.py`（持久化任务、取消/重试、超时心跳、重启恢复）。
- 控制面与 MCP 请求需要管理员 Token；自动化测试通过 `ADMIN_API_TOKEN` 注入固定测试 Token。配置写接口支持 `expected_version`，版本过期返回 HTTP 409。
- 其余测试覆盖模型路由、Agent Runtime 协议、Core Service 全链路、MCP stdio 端到端、可观测性降级、Golden Dataset 评估与测试目标适配。
- 前端 `frontend/src/**/*.test.{ts,tsx}` 使用 Vitest 覆盖 API 错误归一化、格式化工具、目标卡片与 Agent Runtime 表单/脱敏逻辑；`frontend/e2e/console-smoke.mjs` 不依赖库中已有历史任务：没有 completed 任务时通过公共 API 自动创建一个隔离任务再验证只读视图；`frontend/e2e/full-flow.mjs` 从 Web 完成「显式选择目标 → 创建 → 生成 → 审批 → 执行 → 报告」真实闭环（需真实模型与可选的 Mock Shop 夹具）。
- CI（`.github/workflows/ci.yml`）在干净环境安装依赖并执行后端 pytest、Alembic 全新库迁移冒烟、前端 typecheck / unit test / production build，以及 Docker 镜像构建与容器健康检查。

## 目录

```text
backend/
  agent_runtime/  Runtime 契约、内置 LLM Runtime、命令 Runtime、持久化注册表与降级解析
  agents/         专业 Agent、Prompt 模板、LLM 客户端、校验器
  api/            tasks / targets / system / control / documents / evaluations 路由
  core/           共享 Core Service 门面（项目、契约、需求任务、设计、审批、执行、报告）；views / contract / requirements / reporting / state 分模块
  database/       SQLAlchemy 模型、会话与旧库兼容补齐（结构变更由 Alembic 管理，background_jobs 持久化任务）
  evaluation/     Golden Dataset、确定性指标、阈值门禁、版本对比与评估 CLI
  executor/       HTTPX 执行器、占位符夹具、断言、suite builder
  graph/          LangGraph 状态、节点、工作流、runner
  llm/            Provider-neutral Model Registry 与 Provider 管理服务
  observability/  规范化追踪门面：本地 JSONL + Langfuse/OpenTelemetry 适配
  rag/            知识库摄取、embedding、混合检索
  reporting/      Markdown/HTML 报告生成
  schemas/        Pydantic 契约
  security/       管理接口认证中间件、敏感字段脱敏、Fernet 密钥加密
  services/       tasks / targets / analytics / platform_config / runtime_config / knowledge_config / system_config / jobs / secret_migration / mcp_diagnostics
  targets/        TargetAdapter 契约 + OpenAPI/HTTP 与可选示例适配器
  mcp_server.py   本地 stdio MCP Server
frontend/
  dist/           React/Vite 构建产物（FastAPI 在 /ui/ 提供）
  src/            控制台源码：api 客户端与类型、components（含 TargetCards / runtime 表单组件）、pages、lib 主题与常量
  e2e/            Playwright 浏览器冒烟与完整闭环验收脚本
knowledge_base/   内置领域知识（custom/ 为用户运行时上传目录，不纳入版本控制）
sample_docs/      示例需求文档
scripts/          start.ps1 等启动脚本
docs/             ARCHITECTURE.md
.github/          CI 工作流（后端测试 + 前端类型检查/单测/构建）
migrations/       Alembic 迁移脚本与旧库接入引导
Dockerfile        多阶段构建：前端产物 + 后端运行时，启动前自动执行迁移
docker-compose.yml 应用服务（含持久化卷与健康检查）及 Redis / Qdrant / MySQL 可选中间件
```

---

Python · LangGraph · FastAPI · Pydantic v2 · MCP · HTTPX · SQLite · OpenAI-compatible API / optional Ollama · Docker · React / TypeScript / Vite