# Changelog

## Unreleased — 安全基线、密钥保护与可靠后台任务

### Added

- 阶段一安全基线加固（SEC-01～SEC-06）：
  - 统一 Target 授权入口 `backend/services/target_access.py`：REST / MCP / CLI / Core 创建任务与执行前复核共用同一解析器，修复 `target_key="tgt:<id>"` 绕过授权、`target_id` 与 `target_key` 冲突以及仅按 hostname 匹配导致端口/Scheme 绕过的问题；目标变更地址自动撤销授权，需重新确认。
  - 目标授权范围固定 `Scheme/Host/Port/Resolved IP`（`TestTarget.authorized_scope_json`，SQLite 自动补列），执行前与 Inspector 校验 DNS 解析不超出授权范围；重定向统一禁止跟随；链路本地/元数据、组播、未指定、保留地址默认拒绝，显式授权的 localhost/内网/Docker 目标保持可用。
  - OpenAPI 导入安全：本地文档仅限 `OPENAPI_ALLOWED_DIRS`（默认项目根目录）且拒绝路径穿越与符号链接；URL 下载限制内网同源/主机白名单、大小上限 `OPENAPI_MAX_BYTES`、超时且不跟随重定向；YAML 禁止锚点/别名；补齐 `PyYAML` 依赖声明。
  - 外部命令 Runtime 边界：可执行文件白名单（`RUNTIME_ALLOWED_EXECUTABLES`）+ 可信目录（PATH/项目虚拟环境/`RUNTIME_ALLOWED_BIN_DIRS`）、`working_dir` 限制在项目根或 `RUNTIME_ALLOWED_WORK_DIRS`；保存 Runtime Profile 时即校验并写入含可执行文件/工作目录的审计摘要；POSIX 资源限制增加内存/文件描述符上限；仍明确“命令白名单≠OS 沙箱”。
  - 敏感信息回归保护：请求/响应证据、LLM 原始输出、本地 Trace JSONL、Langfuse 观测、任务事件统一脱敏（Bearer/Basic、Provider/Langfuse Key、JWT、URL 凭据、敏感字段与查询参数）；请求头不再保留真实凭据片段。
- `tests/test_security_phase1.py` 覆盖授权绕过、范围固定、DNS 越界、特殊地址、OpenAPI 路径/重定向/大小/YAML、Runtime 白名单与脱敏。
- 阶段一补充验收：Runtime 环境变量拒绝 `TESTPILOT_*` 平台保留变量、动态加载器/解释器注入变量（`LD_PRELOAD`、`NODE_OPTIONS`、`PYTHONSTARTUP` 等）以及含 NUL/换行的值（保存与执行双重阻断）；授权撤销后已暂停在人工审批的任务经 Web/MCP 恢复执行时由执行器再次复核并以 `ENV_TARGET_NOT_ALLOWED` 快速失败，不再进入缺陷分析/报告；新增 `tests/test_security_phase1_paths.py`。
- 管理接口认证（`backend/security/admin_auth.py`）：所有 `/api/*` 控制面接口默认要求管理员认证，支持 `Authorization: Bearer`、HttpOnly 会话 Cookie、`POST /api/auth/login` 与登录限流；本机回环浏览器可通过 loopback bootstrap 自动建立会话，远端/共享部署使用显式 `ADMIN_API_TOKEN`。前端新增 `AuthGate` 登录/引导界面。
- 密钥加密落库（`backend/security/secrets.py`）：模型 API Key、目标凭据/请求头、Runtime 环境变量使用 Fernet（`SECRET_ENCRYPTION_KEY` 或 0600 权限自动生成密钥文件）加密；启动时幂等迁移旧明文；删除 Provider/Runtime 时清理历史配置版本中的旧密钥；历史版本与回滚不回显明文。
- 配置乐观并发：配置保存/回滚支持 `expected_version`，版本冲突返回 HTTP 409；平台配置写入使用跨进程文件锁。
- 持久化后台任务（`background_jobs`）：需求分析、用例设计、测试执行均记录尝试次数、超时上限、心跳、worker PID 与结果；支持 `POST /api/tasks/{id}/cancel`、`POST /api/tasks/{id}/retry`、`GET /api/tasks/{id}/jobs`；节点间协作式取消、超时中止、服务重启后恢复中断任务，并可从检查点重试；新增 `cancelled` 任务状态。
- 阶段二任务生命周期与恢复语义（不引入 Celery/Redis/Kafka）：
  - 统一任务状态机 `backend/services/task_state.py`：保留 `created/running/waiting_review/completed/failed/cancelled` 并新增 `interrupted`；集中定义合法迁移、可重试/可取消/可审批状态，并提供带 `WHERE status IN (...)` 条件更新的 `transition_task()`，避免并发请求把终态任务改回运行或互相覆盖。
  - 数据库级并发控制：`background_jobs.active_key` 唯一索引（活动任务等于 `task_id`，终态清空）保证每个任务最多一个排队/运行中作业；`mark_running` 使用原子条件更新领取作业；`finish_job` 只允许一次终态写入并校验租约所有者，迟到/重复 worker 无法覆盖取消或中断结果。
  - Worker 租约与心跳：新增 `lease_owner`（`hostname:pid:instance`）与 `lease_expires_at`；心跳按 `JOB_HEARTBEAT_TIMEOUT_S` 续租，只有当前持有者可以续租/完成。租约过期、同机 owner 进程退出或心跳超时后，读取状态或启动核对会把作业标记为 `interrupted`、对应任务标记为 `interrupted` 并记录审计事件；API Server 重启不会误判其他健康 Worker（含远端持有有效租约的 Worker）的任务。
  - 恢复原则明确为“持久化不等于自动恢复”：中断任务不自动重放（可能已发出有副作用的 HTTP 请求），保留原作业记录与检查点，需用户显式点击重试，由状态机与唯一活动约束保证重复重试幂等；取消、审批与终态均保持幂等/不可逆语义。
  - 补充 `tests/test_task_lifecycle_stage2.py`，并调整 `tests/test_reliability_jobs.py` 以模拟旧进程租约；前端任务状态、运行详情与需求用例页支持显示和重试 `interrupted` 任务。
- 阶段三工程验收与可维护性收尾：
  - Alembic 数据库迁移：新增 `alembic.ini`、`migrations/`（`0001_initial`）与旧库兼容补齐模块 `backend/database/legacy.py`；启动时自动升级到 head，旧库补齐缺失表/列/索引并保留已有数据，迁移失败抛出明确错误；提供手动 `alembic upgrade head` / `alembic current`，并新增全新库与旧库升级测试 `tests/test_migrations_stage3.py`。
  - 后端职责拆分：`backend/core/service.py` 拆出后台 worker 循环（`workers.py`）与任务取消/重试/作业查询（`job_control.py`）；`backend/services/targets.py` 拆出连通性探测（`target_probes.py`）与 Environment Inspector（`target_inspector.py`），保留原入口薄封装与测试替换点。
  - 前端页面拆分：`RunDetailPage` 抽出概览面板与执行证据弹窗；`AgentRuntimePage` 抽出 Runtime Profile 卡片、角色绑定与降级策略、协议与安全边界、生效矩阵、测试记录组件。
  - Docker 部署与恢复：新增多阶段 `Dockerfile` 与启动入口，构建前端静态产物，容器启动时先执行迁移并校验版本；`docker-compose.yml` 增加 `app` 服务、健康检查以及 SQLite/运行产物/报告/自定义知识库持久化卷，重启或替换容器后数据保留。
  - CI 完整验收：干净环境 `pip install -e ".[dev]"` + 全量 pytest + Alembic 全新库迁移冒烟 + 前端 typecheck/unit/build + Docker 镜像构建与容器健康检查。
- 控制台运行详情页支持取消确认、重试/从检查点继续与后台任务记录面板；测试运行列表增加已取消筛选。
- Core Service 按职责拆分：`backend/core/` 新增 `state.py`、`views.py`、`contract.py`、`requirements.py`、`reporting.py`；前端拆出 `components/TargetCards.tsx` 与 `components/runtime/`（共享 helper、模型配置弹窗、运行时配置弹窗）。
- 测试与工程：`tests/test_security_baseline.py`、`tests/test_security_config.py`、`tests/test_reliability_jobs.py`；前端业务组件测试 `frontend/src/components/business.test.tsx`；GitHub Actions CI 执行后端 pytest 与前端 typecheck/test/build；E2E `console-smoke.mjs` 在干净数据库上自动通过公共 API 准备已完成任务，不依赖库中历史数据；`.env.example` 补充认证、密钥、CORS 与任务超时配置说明。

### Changed

- Langfuse 集成加固：首次启用时通过 `auth_check()` 探测凭据与连通性（`LANGFUSE_AUTH_CHECK`，默认开启）；Key 被拒绝、服务不可达或 SDK 初始化失败时优雅降级到本地 JSONL，并给出精确 `degraded_reason`（`langfuse_auth_failed` / `langfuse_unreachable`），探测错误文本会脱敏 Key。
- 任务启动时即解析并持久化 Langfuse `trace_url`，控制台可直接跳转对应 Trace；`/health` 增加 `langfuse_auth_checked`。
- 测试隔离：`TESTPILOT_ENV_FILE` 可指定配置文件路径，自动化测试指向不存在的环境文件，避免读取开发者本地 `.env` 中的真实密钥或向外部 Langfuse 发送测试 Trace。
- 外部命令 Runtime 安全加固：环境变量白名单继承、`env_from` 拒绝敏感变量与 `TESTPILOT_*`、输出字节上限、进程树终止、未保存的命令 Runtime 内联测试返回 403。
- 安全默认值收紧：新建测试目标默认未授权（`authorized=false`）；目标鉴权信息、敏感请求头在 API 响应中脱敏；CORS 默认只允许控制台来源，忽略通配符配置。
- `docker-compose.yml` 的 MySQL root 密码改为必须由环境变量 `MYSQL_ROOT_PASSWORD` 注入，不再硬编码默认密码。
- `gin_vue_admin_swagger_path` 默认值改为通用相对路径，启动脚本提示不再包含特定机器目录。
- 依赖新增 `cryptography`。

### Fixed

- 修复 `pyproject.toml` 缺少 `[build-system]` 与显式包发现配置导致 CI 中 `pip install -e ".[dev]"` 失败的问题：使用 setuptools 显式发现 `backend*` 与 `mock_api*`，排除 `tests`、`frontend` 及运行时数据目录，并声明 Prompt、评估数据集和报告模板等包内资源。
- 修复 Python 3.11 CI 下 Runtime/安全测试的三处失败：测试夹具使用显式 `python` 包装器指向当前测试解释器并隔离 Runtime 白名单环境变量，不修改生产白名单；未保存的内联命令 Runtime 测试在配置校验之前即返回 403；OpenAPI 本地导入在 `resolve()` 前检查允许目录树中的符号链接并返回明确拒绝信息。

## v0.9.0 — 可写控制面、显式目标与中文多主题控制台

### Added

- 版本化配置存储 `platform_configs`：模型 Provider、Agent Runtime 与系统设置每次保存生成新版本；回滚复制历史 payload 生成新版本，保留审计轨迹。
- 可写 Model Provider 控制面：新增/修改/删除 Profile、密钥只写不读并脱敏、保存态与内联连接测试（OpenAI `/models`、Ollama `/api/tags`）、默认模型与五个推理角色的路由校验及版本回滚。
- 可写 Agent Runtime 控制面：Profile CRUD、启用/停用、角色绑定、fallback=`builtin|fail`、协议握手测试（`protocol_test`）与持久化测试记录；执行期外部命令失败时按策略回退内置 LLM；内置 Runtime 不可删除或篡改类型。
- Knowledge Base 可写管理：新增自定义 Markdown 文档、删除自定义文档、强制重建索引；内置示例只读；文档列表不再暴露绝对路径。
- MCP 配置与诊断：动态生成 Claude Desktop (`mcpServers`) 与 Codex 通用 (`mcp_servers`) stdio 配置片段；诊断端点实时拉起 MCP Server 列出真实工具、输入字段与安全边界。
- 系统设置与健康检查：外部 MCP 访问主机白名单版本化可回滚；本地控制台可接入任意合法自有目标；健康检查只探测当前启用 Provider 与已授权目标，未启用的 Ollama/中间件保持中性可选。
- 显式测试目标：`POST /api/tasks` 必须显式提供 `target_id`、`target_key` 或 `base_url`；`GET /api/targets` 返回 `default_target: null`；Mock Shop 与 gin-vue-admin 仅作为可选示例/回归夹具。
- 控制台产品能力：模型与 Agent 运行时（三个标签页完整可写控制台）、知识库管理、MCP 集成诊断与共享任务空间、系统设置白名单、首次使用四步引导、新建项目显式目标选择与缺配置引导。
- 中文优先与主题：新增浅色 / 深色 / 跟随系统三态主题（默认跟随系统），语义化设计 token，页面与组件文案中文化并保留必要专业英文。
- 测试与文档：新增 `tests/test_control_plane.py`，覆盖控制面 CRUD、连接/协议测试、回滚、执行失败回退、知识库、白名单、显式目标、MCP 诊断与健康检查；E2E 脚本同步中文界面与显式目标流程。

### Changed

- 默认 `LLM_MODE` 改为 `openai`（API-first），Ollama 为可选 Provider；离线桩仅用于自动化测试。
- 版本同步至 `0.9.0`（`APP_VERSION`、`pyproject.toml`、`.env.example`、`frontend/package.json`）；README 与 `docs/ARCHITECTURE.md` 同步为实际能力。
- `knowledge_base/custom/` 作为运行时上传目录不纳入版本控制。

## v0.8.0 — React Testing Platform console

### Added

- React 18 + TypeScript + Vite 6 console replacing the previous static ES-module UI; built assets remain served by FastAPI at `/ui/` without backend routing changes.
- Unified API layer (`frontend/src/api/`): typed resource facade, AbortSignal-aware fetch client with timeout and normalized `ApiError` kinds, shared error descriptions, and TanStack Query key factory with task-status polling.
- Console shell with grouped navigation, live API/LLM/target health pills, breadcrumbs, global refresh and responsive mobile drawer.
- Workspace pages: Dashboard, Projects & Targets (OpenAPI/HTTP target onboarding, inspector diagnostics, authorization toggles, delete confirmation), Requirements & Test Cases (requirement coverage, case filters, evidence/review drawer, selective or bulk approval gate), Test Runs and Run detail (overview, workflow, results & defects, trace & logs, requirement).
- Quality pages: Defects & Reports (severity/category filters, evidence cards, rendered HTML/Markdown report, execution table), Evaluations (Golden Dataset summary, scenario table, aggregate threshold checks, raw JSON).
- Platform pages: Agent Workflow (12-stage orchestration board and node inspector), Agent Runtime (model profiles, per-role runtime matrix, command runtime contract), MCP Integration (client config, 9-tool catalogue, shared MCP/Web projects), Observability (tracer diagnostics, global agent throughput, per-task trace timeline/event log/cost), Knowledge Base (stats, retrieval playground, documents, chunks), System (LLM/Ollama, embedding/vector, targets, middleware, guardrails, raw status).
- Frontend engineering: reusable UI primitives, dark industrial design tokens, skeleton/loading/empty/error states, toast notifications, modal focus/escape handling, route-level and render-level error boundaries, Vitest unit tests, and Playwright smoke + real full-loop E2E scripts.

### Changed

- Console version bumped to `0.8.0`; Web and MCP continue to share the same Core Service, SQLite workspace, approval records, artifacts and reports.
- README usage and directory overview updated for the React console.
- No backend API or workflow architecture changes; `/health` remains the single root-level health probe.

## v0.7.0 — Agent Runtime layer & MCP plugin surface

### Added

- Replaceable per-role Agent Runtime layer (`backend/agent_runtime/`):
  - runtime-neutral `AgentTask` / `AgentContext` / `AgentResult` contract (`testpilot.agent.v1`);
  - built-in `LLMRuntime` wraps the existing Ollama / OpenAI-compatible / stub `LLMClient` and keeps three-level model routing intact;
  - generic local `CommandRuntime` executes a user-supplied CLI agent from a temp JSON envelope without a shell, with bounded timeout and clean stdout/JSON error reporting; no vendor-specific CLI adapter is hard-coded;
  - `RuntimeBackedAgentClient` validates every result with Pydantic, performs bounded repair retries with `context.previous_error`, emits `llm.<node>` Generation spans and `runtime_call` audit events;
  - deterministic Validator, dedup, Executor, approval gate and report template remain in-process and cannot be replaced;
  - `GET /api/system/runtimes` and a live per-role runtime matrix on the Models & Agents console page.
- Shared Core Service facade (`backend/core/`):
  - project creation with `auto_approve` forbidden and allowed-host validation;
  - API contract inspection with fixture/auth/error/readiness summary;
  - async requirement analysis job with cached `RequirementAnalysis` (SHA256-keyed) reused by the design workflow;
  - async test-case generation paused at the human approval gate;
  - explicit, persisted approval record (`approved_case_ids`, note, source, timestamp) that must match the LangGraph checkpoint before execution;
  - async execution and consolidated report retrieval with `phase`, `stats` and `next_actions`; project artifacts are stored atomically under `runs/{task_id}/`.
- Local stdio MCP server (`backend/mcp_server.py`) with 9 business-level tools: `create_test_project`, `analyze_api_contract`, `analyze_requirements`, `generate_test_cases`, `get_generated_cases`, `approve_test_cases`, `run_api_tests`, `get_project_status`, `get_test_report`.
  - Long-running operations return immediately with `project_id` and are polled via `get_project_status`;
  - MCP callers cannot pass local paths, shell commands, runtime config or `auto_approve`;
  - approval is mandatory (`confirmed=true`) and execution refuses without recorded approval;
  - projects created over MCP use the same SQLite workspace and appear in the Web console.
- Tests: `tests/test_agent_runtime.py`, `tests/test_core_service.py`, `tests/test_mcp_server.py` (real stdio MCP client flow).

### Changed

- Requirement Agent reuses validated cached requirement analysis when available.
- REST task creation shares the Core Service creator (`source=web` audit event).
- Models & Agents console page replaces the reserved runtime placeholder with live runtime matrix and configuration guidance; console version is `v0.7.0`.
- `mcp` Python SDK dependency added; version bumped to `0.7.0`.

## v0.6.0 — Golden Dataset evaluation & normalized observability

### Added

- Normalized observability modes (`OBSERVABILITY_MODE=auto|local|langfuse|off`) with alias normalization and a composite `ObservabilityTracer`; `describe()` reports requested/effective mode, provider, degraded state, degradation reason and local trace availability with secrets redacted.
- Local JSONL trace backend (`LocalTracer` + `LocalTraceStore`): `runs/{task_id}/trace.jsonl` records task, node and Generation spans with `span_id`/`parent_span_id` hierarchy, model, usage, metadata and duration using zero external services.
- Graceful degradation: `auto` without Langfuse keys and `langfuse` mode with missing keys or unavailable SDK fall back to local JSONL instead of failing or dropping observability; Langfuse mode keeps a local mirror as an audit trail.
- `tasks.trace_backend` column with forward-only SQLite migration; task serialization returns the real `trace_provider`.
- Trace APIs extended: `GET /api/tasks/{id}/trace` now returns `mode`, `effective_mode`, `degraded`, `degraded_reason`, `local_trace_available` and `local_trace_url`; new `GET /api/tasks/{id}/trace/local` returns local trace events. `/health` exposes observability mode/effective mode/provider/degraded fields.
- Golden Dataset evaluation package (`backend/evaluation/`):
  - versioned `mock_shop_v1` dataset with SHA256-verified requirement snapshot, `normal` and `bug` scenarios, seeded defect matchers (`BUG-01`, `BUG-02`) and acceptance thresholds;
  - deterministic metrics for valid case rate (accepted vs hard-rejected submissions), raw acceptance rate, dedup rate, requirement coverage, defect detection rate, false positives, pass rate, token usage, estimated cost and duration; aggregate metrics recompute rates from summed counts;
  - standalone CLI initializes the SQLite schema and output directories automatically (verified with a regression test);
  - explicit threshold checks, persisted results under `runs/evaluations/`, and cross-run comparison that supports different test-case counts;
  - CLI `python -m backend.evaluation {run,compare,list,list-datasets}` with `--fail-on-threshold`, `--json`, model override, base URL override and cost pricing options;
  - read-only API `GET /api/evaluations*` and console **Evaluations** page with datasets, runs, scenario evidence, defect hits and failed checks.
- Tests: `tests/test_observability_modes.py` (mode normalization, local span tree, off no-op, Langfuse degradation, Langfuse + local mirror, trace APIs) and `tests/test_evaluation.py` (dataset integrity, evidence matching, metrics/cost, thresholds, comparison, API/CLI and offline end-to-end evaluation).

### Changed

- Orchestrations task detail shows the effective trace provider and opens either the Langfuse trace or the local trace; console navigation includes Evaluations and displays version `v0.6.0`.
- README is product-focused; internal development-planning markdown files were removed from the repository.
- Version bumped to `0.6.0` (`APP_VERSION`, `pyproject.toml`, `.env.example`).

## v0.5.0 — V1.0 Reliability 阶段二（Langfuse 可观测性）

### Added

- Langfuse observability layer (`backend/observability/tracing.py`): task → Trace, LangGraph node → Span, LLM call → Generation, built on the Langfuse v5 SDK / OpenTelemetry.
- Deterministic `trace_id` per task (`sha256(task_id)[:16]`, equivalent to `Langfuse.create_trace_id(seed=task_id)`) persisted as `tasks.trace_id`; task API now exposes `trace_id`, `trace_url`, `trace_provider`.
- Task and node tracing wrappers: root `task.run` / `task.resume` span with task metadata, per-node `node.<name>` spans classified as agent/tool/span, with input summaries, outputs, duration and error status.
- LLM Generation spans for real Ollama / OpenAI-compatible attempts, including model name, prompt template version, attempt number, input/output, token usage and latency; JSON/schema repair retries are kept as separate attempts with WARNING status.
- New endpoints: `GET /api/system/observability` (redacted tracing config/mapping) and `GET /api/tasks/{task_id}/trace` (resolve/backfill trace ID and Langfuse URL); `/health` reports `langfuse_configured`, `langfuse_enabled`, `langfuse_host`.
- Orchestrations task detail shows the Trace short ID and an **Open Langfuse trace** / **Resolve trace link** action.
- `tests/test_langfuse_observability.py`: real Langfuse SDK + `InMemorySpanExporter` assertion of the three-level hierarchy, shared trace ID, `task_id` metadata, model/version/usage fields, and LLM retry recording.

### Changed

- Langfuse tracing is opt-in via `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`; with blank keys the entire path is a no-op, and SDK errors are logged without blocking tasks.
- Default Langfuse configuration added to `.env.example`; version bumped to `0.5.0` (API metadata now follows `APP_VERSION`).
- README, architecture guide and V1.0 roadmap updated with Langfuse configuration and enabled/disabled behavior.

### Fixed

- Deterministic validator now rejects `exists` assertions on success responses that reference fields not documented by the endpoint contract (OpenAPI `response_schema` or preset `success` field lists), preventing fabricated aliases such as `$.id` from becoming false target defects.
- Failure classifier now treats `assertion failed: $.field expected to exist` like a missing-path failure: documented fields remain `target_bug`, undocumented fields are classified as `test_case_issue`. Found by the v0.5.0 cloud E2E run (Mock Shop normal mode, `$.id` vs documented `$.order_id`).
- Added regression tests for both the validator gate and the `exists` failure classification.

### Notes

- No self-hosted Langfuse server was running in the verification environment; the SDK export path was verified offline with an in-memory span exporter. Configure any Langfuse Cloud or self-hosted instance via environment variables to view traces in the UI.

## v0.4.0 — V1.0 Reliability 阶段一

### Added

- OpenAPI parser now captures exact success status codes, `query_params`, `request_body_required`, and compact `response_schema` metadata (object fields + array item fields).
- Request-hygiene validation: scalar-only query values, HTTP token header names, CR/LF/control-character rejection, no query strings embedded in `request.path`, no JSON body on GET/HEAD, no stray body on bodyless mutation endpoints.
- JSONPath subset extended with root-array indexing (`$[0].field`), projections (`$[].field`), and assertions `type`, `min_length`, `max_length`, `matches`.
- Failure classifier grounds missing-field verdicts in `response_schema` (including array item fields), so documented contract fields are attributed to `target_bug` instead of `test_case_issue`.
- Stage 1 regression suite `tests/test_v1_stage1_reliability.py`.

### Changed

- Array-root response contracts reject object-root assertions such as `$.id` at validation time, directing cases to `$[0].id` / `$[].id` / `$` length assertions.
- OpenAPI request-body validation checks only documented required fields instead of requiring every example property.
- Test Design prompt documents query-param placement, array-root JSONPath rules and the supported assertion operators.
- Version bumped to `0.4.0`.

### Verified (cloud model, Mock Shop E2E)

- Normal mode: 21/21 cases passed, no defects.
- Bug mode: 19 cases, 3 `target_bug` defects (two authorization-bypass cases + shipped-order cancellation), no `test_case_issue` misclassification.
- Human-review mode: rejected case `TC-002-6` never executed; remaining 18/18 passed.

## v0.3.1 — Quality & Reliability

### Added

- Deterministic TestCase Validator with audit trail (`runs/{task_id}/design_audit.json`) and semantic scenario deduplication.
- Deterministic request builder (`path_params`, path template rendering, unresolved-parameter rejection, write-operation guard).
- Per-case target reset hook (`reset_before_case_url`) and request excerpt capture in execution results.
- Deterministic failure pre-classification (`target_bug / test_case_issue / executor_issue / environment_issue / unknown`) with structured evidence merged into defect records and reports.
- Design quality gate: per-requirement minimum cases, required total cases (`MIN_DESIGN_CASES`), blocking review issues, feedback-driven limited redesign retries.
- Regression tests for validator, dedup semantics, request building, failure classification.

### Changed

- Defect schema supports canonical categories while normalizing legacy `product_defect` / `env_issue`.
- Review and Supervisor agents enforce coverage/case-count/validation gates instead of approving weak suites.
- Prompt templates for test design, review, and defect analysis hardened for path params, error code fields, credential semantics and evidence requirements.
- Reports now include actual request/response evidence, requirement linkage and classification basis; completion timestamp is always populated.

### Infrastructure

- Read-only targets (`allow_write=false`) filter mutating endpoints and executor blocks non-GET requests as a second line of defence.

### Fixed (cloud-model verification)

- Cross-requirement semantic duplicates are merged by core HTTP behaviour (method/path/fixtures/auth/body/expected status), unioning `requirement_ids` and assertions instead of keeping near-identical cases or losing coverage.
- Case keys are guaranteed unique even when per-requirement design batches reuse raw keys (`TC-001-2` collisions).
- Ownership/state consistency checks reject self-contradictory order cases (e.g. alice expecting 403 on her own order, or `409 ORDER_NOT_CANCELABLE` on a PAID fixture, `401` with a valid token) before execution, preventing bad cases from masquerading as product defects.
- `{{username:notexist}}` fixture added for nonexistent-user login negative cases.
- Deterministic review is the authoritative quality gate; LLM Review/Critic findings are surfaced as advisory and can no longer trigger unbounded redesign loops or fail an already validated suite.
- Deterministic failure classification/title/severity/root cause takes precedence over LLM wording when a known failure category is identified.
- Added regression tests for cross-requirement dedup, unique keys, ownership/state semantics, conflicting duplicates and deterministic defect grounding.
