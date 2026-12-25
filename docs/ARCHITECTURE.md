# TestPilot Architecture & Extension Guide

This document defines the boundaries that keep the MVP from turning into a monolith while the platform grows. The rule is simple: **Agent workflows depend only on stable contracts; external capabilities are injected through adapters.**

## 1. Dependency direction

```text
User's MCP-capable agent (Codex CLI / Claude Code / custom client)
    │ MCP (stdio)
    ▼
MCP Server (backend/mcp_server.py, 9 business tools) ──┐
                                                       ▼
Frontend (React/Vite console, frontend/dist) ──► FastAPI routes (backend/api)
    │ REST + polling                                    │
    └──────────────────────► Application core (backend/core + backend/services)
                                                       │
                                                       ▼
                                SQLite / event log / analytics / project artifacts
                                                       │
                                                       ▼
                                Workflow (backend/graph) ──► Agents (backend/agents)
                                                                 │
                                                                 ├── Agent Runtime layer (backend/agent_runtime)
                                                                 │       ├── builtin LLM (backend/llm)
                                                                 │       └── user-supplied local CLI command runtime
                                                                 ├── Agentic RAG (backend/rag)
                                                                 └── Prompt templates (backend/agents/prompts)
                                ├── Target Adapter contract (backend/targets)
                                │       ├── optional fixtures: gin_vue_admin, mock_shop
                                │       └── configurable: OpenAPI / manual HTTP adapter (TestTarget rows)
                                ├── Writable control plane (versioned + rollback)
                                │       ├── Model Provider profiles / role routing (backend/llm/management.py)
                                │       ├── Agent Runtime profiles / bindings / fallback (backend/services/runtime_config.py)
                                │       ├── Knowledge Base management (backend/services/knowledge_config.py)
                                │       └── MCP config & diagnostics + system allowlist
                                ├── Deterministic Executor (backend/executor)
                                └── Report Generator (backend/reporting)
```

- Agents never import a vendor SDK, an HTTP client for the system under test, or a target-specific class.
- `backend/api` and `backend/mcp_server.py` are thin transport adapters; business behavior lives in `backend/core`, `backend/services` and `backend/graph`.
- The frontend depends only on `/api/*` JSON contracts; Web and MCP share the same business services, database and artifacts.
- Control-plane settings (providers, runtimes, allowlist) are versioned in `platform_configs`; evidence (runs, traces, approvals, reports, evaluations) stays read-only and immutable for audit.
- MCP callers cannot pass shell commands, filesystem paths or runtime configuration; the plugin surface exposes only business-level operations.

## 2. Test Target pluggability

### Contract

`backend/targets/base.py:TargetAdapter` is the single contract consumed by the workflow:

| Capability | Method | Consumer |
| --- | --- | --- |
| Identity / metadata | `key`, `name`, `default_base_url`, `profile()` | API discovery, UI |
| API catalogue | `endpoints(settings)` | Test Design Agent, validation |
| Error semantics | `error_codes(settings)` | Test Design Agent |
| Fixtures | `placeholder_catalog()`, `placeholder_aliases()`, `prepare_fixtures()` | Validation + Executor |
| Discovery | `discover(settings)` | API Discovery node, Environment Inspector |
| Static headers | `default_headers(settings)` | Executor suite builder |
| Sample requirement | `sample_requirement(settings)` | Console "New Run" helper |

### Persisted `TestTarget`

`TestTarget` rows in SQLite represent user-configured systems under test:

- `adapter_type`: `openapi` (imports Swagger/OpenAPI JSON or YAML from file path or URL) or `http` (manually listed endpoints).
- `base_url`, `spec_url`, `auth_type` (`none`/`bearer`/`basic`/`api_key`), `auth_config` (secrets stored locally and masked in API responses), static `headers`.
- `environment` (`development`/`testing`/`staging`/`production`), `allow_write`, `authorized`.
- `endpoints_json`: normalized endpoint catalogue; for OpenAPI it is regenerated from the spec on create/update.

At runtime a row is exposed under the adapter key `tgt:<target_id>` through `get_adapter(key)`. `Task.target_key` stores that key, so the workflow stays unaware that the target came from the database.

### Safety boundaries

- No implicit default target: tasks must provide `target_id`, `target_key` or an explicit `base_url` (custom URLs also need a target identifier). Built-in fixtures (`mock_shop`, `gin_vue_admin`) are optional examples only.
- `authorized` must be true before a task can target a configured system.
- Local console administrators may connect any valid http/https target. External MCP `base_url` overrides use the versioned host allowlist (`PUT /api/system/settings`) or an authorized configured target host.
- `production` + `allow_write=true` is blocked by the Environment Inspector.
- Write operations on read-only targets are marked `safe_mutating=true` in the normalized catalogue so the design agent avoids destructive cases.

### Adding a new adapter type

1. Create `backend/targets/<name>.py` subclassing `TargetAdapter`.
2. Normalize its inputs into the endpoint dict shape (`method`, `path`, `description`, `auth`, `request_body`, `success`, `errors`, `safe_mutating`).
3. Register it in `backend/targets/base.py` if it is a preset; or extend `ConfigurableHttpAdapter`/`services/targets.py` if it is user-configured.
4. No changes are required in `backend/graph` or `backend/agents`.

Future adapters explicitly reserved: Docker Compose environment lifecycle, Postman collections, MCP tools.

## 3. Model Provider layer

`backend/llm/__init__.py` defines `ModelRegistry` and `ResolvedModel`. Every `LLMClient` receives a role (`requirement`, `knowledge`, `test_design`, `review`, `defect`) and resolves its model through three levels:

1. **Task override** — `TaskCreate.model_override`, e.g. `cloud:deepseek-chat` or `local:qwen2.5:3b`.
2. **Agent override / control-plane role routing** — persisted `models.roles` (console writable) overrides `LLM_AGENT_MODELS_JSON`, e.g. `{"test_design":"cloud:deepseek-chat","defect":"local"}`.
3. **Global default** — persisted `models.default_ref`, otherwise `LLM_MODE=openai` (profile `cloud`, API-first default) or optional `LLM_MODE=ollama` (profile `local`).

`backend/llm/management.py` provides CRUD, saved/inline connection tests, routing validation and version rollback on top of the versioned `platform_configs` store. Provider profiles and routes can be managed from the console **模型与 Agent 运行时** page; secrets are write-only and masked by `/api/system/models`.

| Provider type | Transport | Typical use |
| --- | --- | --- |
| `openai` | OpenAI-compatible `/chat/completions` + `/models` | Default: cloud API / any OpenAI-compatible endpoint |
| `ollama` | Native `/api/generate` with JSON mode + `keep_alive`, `/api/tags` probe | Optional local provider |
| `stub` | Deterministic test double | Automated tests only |

Capabilities (`structured_output`, `json_mode`, `tool_calling`, `streaming`, `local`, `low_cost`, `cloud`) are exposed for routing decisions and UI display. Small local models keep bounded context, compact prompts, JSON repair and Pydantic validation; they are not assumed to be equivalent to large cloud models.

## 4. Agent Runtime layer (replaceable per-role execution)

The five reasoning roles (`requirement`, `knowledge`, `test_design`, `review`, `defect`) run behind a runtime-neutral contract in `backend/agent_runtime/`:

- `AgentTask` / `AgentContext` / `AgentResult` (`base.py`): serializable task envelope (`testpilot.agent.v1`) with role, node, task id, prompt name, system prompt, context, schema name + JSON Schema; attempt and previous validation error live in `AgentContext`.
- `LLMRuntime`: default built-in runtime. Wraps the existing `LLMClient`, so Ollama / OpenAI-compatible / per-agent model routing and model-layer observability remain unchanged.
- `CommandRuntime`: generic local CLI runtime. Configured through the local control plane (versioned runtime profiles + bindings, with rollback) or the legacy `AGENT_RUNTIMES_JSON` environment variable; it writes the envelope to a temp `task.json`, starts the configured argv without a shell, enforces a bounded timeout, and expects a single JSON object on stdout. No vendor-specific adapter is hard-coded.
- `RuntimeBackedAgentClient` (`facade.py`): boundary adapter used by graph nodes. It builds `AgentTask`, selects the role runtime, validates every result with Pydantic and performs bounded repair retries for external runtimes using `context.previous_error`. External calls emit the same `llm.<node>` Generation spans and `runtime_call` events as built-in calls.
- Resolved runtime selection for versioned control-plane profiles: when a bound profile is missing/disabled, `fallback=builtin` resolves to the built-in LLM runtime (with `fallback_reason`), while `fallback=fail` raises an explicit configuration error. When an external command fails at execution time (timeout, non-zero exit, protocol/validation failure), `RuntimeBackedAgentClient` emits a fallback event and retries once with the built-in LLM runtime when `fallback=builtin`; `fail` surfaces the error. Legacy `AGENT_RUNTIMES_JSON` keeps its original fail-fast semantics. External commands cannot be created or overridden by MCP business parameters.
- Deterministic components are **not** replaceable: TestCase Validator, dedup, executor, approval gate and report template stay in-process. Fallback can never bypass validation, authorization or approval.
- Discovery/status: `GET /api/system/runtimes` reports profiles (env masked), bindings, fallback policy, effective per-role runtime, test records and versions. `POST /api/system/runtimes/profiles/{name}/test` probes built-in model connectivity or performs a `protocol_test` handshake with an external command and persists the result in `runtime_test_records`.

### 4.1 MCP server boundary

`backend/mcp_server.py` is a local stdio MCP server intended to be imported by a user's own coding agent. Its tools call `backend/core/service.py` only; it does not touch the database, filesystem or subprocess directly:

- Tool surface (9): `create_test_project`, `analyze_api_contract`, `analyze_requirements`, `generate_test_cases`, `get_generated_cases`, `approve_test_cases`, `run_api_tests`, `get_project_status`, `get_test_report`.
- Long-running tools (`analyze_requirements`, `generate_test_cases`, `run_api_tests`) start bounded background workers and return immediately; clients poll `get_project_status` for `phase`, stats and `next_actions`.
- Approval is mandatory: `approve_test_cases` requires `confirmed=true`; generated cases pause at `waiting_review`; execution refuses without a persisted approval record and a matching LangGraph checkpoint (`approved_case_ids`). There is no `auto_approve` argument on MCP tools.
- Input safety: `requirement_text` is inline text only; targets are limited to built-in adapters or authorized configured targets/allowed hosts; `base_url` overrides are host-allowlisted; external callers cannot provide commands, runtime env or local paths.
- Product positioning: the Web console stays an optional independent entrypoint; the MCP server is a plugin-style entry for users who prefer to work inside their own agent without learning TestPilot's UI. Both share the same task workspace and artifacts, so a project created over MCP appears in the console.

### 4.2 Core service facade and project artifacts

`backend/core/service.py` centralizes the plugin workflow above the existing services/graph without changing workflow semantics:

- A project is a task-backed test workspace (`project_id` == task id). Projects are always created with `auto_approve=false`; `ProjectCreateInput` forbids extra fields such as `auto_approve` and validates allowed hosts.
- Reusable artifacts live atomically under `runs/{task_id}/`: `requirement_analysis.json` (cached RequirementAnalysis keyed by requirement text SHA256 and reused by `generate_test_cases`), `requirement_analysis_job.json` (async job state; orphaned workers after restart are reported failed), and `approval.json` (recorded human decision with source/note/timestamp). The LangGraph checkpoint remains the source of truth for execution approval.
- Background workers are registered in-process; `get_project_status` merges task state, analysis job, approval and report readiness into a single `phase` plus `next_actions`, so MCP clients do not need to know internal graph node names.
- Existing REST routes and the MCP server share the core task creator, workflow runner, services and database. Future adapters (HTTP MCP transport, IDE plugin, CLI) should call `backend/core` rather than reaching into graph internals.

## 5. Environment Inspector

`POST /api/targets/{target_key}/check` returns an **Environment Readiness** report with per-check status and blocking reasons:

- target authorization and write-scope policy;
- base URL reachability (HTTP/TCP probe);
- OpenAPI document parsing and operation count;
- authentication readiness (credential presence / built-in login fixture);
- dependency probe (e.g. Redis for gin-vue-admin captcha fixtures);
- endpoint discovery count.

The console gates "New run on this target" on a ready report. The same checks can be called from CLI/automation.

## 6. Low-cost closed loop

The primary product flow is:

```text
Connect target (OpenAPI / HTTP / preset)
  → Environment Inspector
  → New run (requirements + optional model override)
  → Requirement → Agentic RAG → Test Design → Review → Execute → Defect → Report
  → Report download / task history
```

Cost controls: API-first default with provider/role routing (use cheaper or local models only where quality permits), per-task override, chunked prompts, bounded retries, deterministic executor (no LLM tokens during HTTP execution), SQLite + local hash embedding with optional Docker Redis/Qdrant.

## 7. Observability boundary (normalized modes + graceful degradation)

`backend/observability/tracing.py` isolates all tracing concerns behind a normalized facade (`ObservabilityTracer`) with two interchangeable backends:

- **`LocalTracer` / `LocalTraceStore`**: append-only JSONL under `runs/{task_id}/trace.jsonl` with `trace_id`, `span_id`, `parent_span_id`, type, input/output, metadata, model, usage and duration. Zero external dependencies; parent/child relationships are maintained with a ContextVar span stack.
- **`LangfuseTracer`**: native Langfuse v5 SDK / OpenTelemetry mapping — task → Trace, LangGraph node → Span, LLM attempt → Generation (model, prompt name/version, attempt, tokens, latency, status).
- **Modes** (`OBSERVABILITY_MODE`): `off` (no-op), `local` (JSONL only, never loads Langfuse), `langfuse` (Langfuse, falling back to local JSONL if keys are missing or SDK initialisation fails), `auto` (Langfuse + local mirror when configured, otherwise local). `LANGFUSE_ENABLED=false` still disables `auto` mode for backward compatibility.
- Every non-off mode keeps the local JSONL trace available; `describe()` reports `mode`, `effective_mode`, `provider`, `degraded`, `degraded_reason`, `local_trace_enabled`, `local_mirror_enabled` and `local_fallback` with secrets redacted.
- Every task gets a deterministic trace ID `sha256(task_id)[:16]`, persisted as `tasks.trace_id`; `tasks.trace_backend` records the effective provider. SDK/export failures are warning-only and never fail a test task.
- APIs: `GET /api/system/observability`, `GET /api/tasks/{id}/trace` (resolves URL only when Langfuse is active, reports local trace availability), `GET /api/tasks/{id}/trace/local` (returns local events); `/health` exposes observability mode/effective mode/degraded fields.

## 8. Golden Dataset evaluation boundary

`backend/evaluation/` is an independent read-mostly layer on top of the public task services and persisted artifacts:

- **Datasets** (`backend/evaluation/datasets/*.json`): versioned dataset metadata, fixed requirement snapshot with SHA256 integrity check, scenario definitions, expected seeded defects and acceptance thresholds.
- **Runner** (`runner.py`): for each scenario creates a normal task (`create_task` → `run_task` with `auto_approve=True`), then computes metrics from cases, executions, defects, requirements, `design_audit.json` and task accounting. Dataset requirement hash mismatch aborts the run before executing tasks.
- **Metrics** (`metrics.py`): pure functions for valid case rate, requirement coverage, normalized defect matching (method, path regex, expected/actual HTTP status; supports both current and legacy evidence shapes), defect detection rate, false positives, pass rate, token totals, estimated cost and duration. Aggregate metrics recompute rates from summed numerators/denominators. Threshold checks are explicit records (`scope`, `metric`, `comparator`, `value`, `actual`, `passed`). Comparison does not assume equal test-case counts.
- **Storage / interfaces**: `EvaluationStore` persists JSON under `runs/evaluations/`; CLI is `python -m backend.evaluation {run,compare,list,list-datasets}`; read-only API is `/api/evaluations/*`; console page **Evaluations** renders datasets, runs, scenario evidence and failed checks. Adding a new dataset requires no workflow changes.

## 9. Database additions (forward-only SQLite migrations)

- `test_targets`: configured targets (see `backend/database/models.py`).
- `tasks.target_id`, `tasks.model_override`, `tasks.trace_id`, `tasks.trace_url`, `tasks.trace_backend`: target reference, per-run model override and observability correlation/backend.
- `test_cases.review_json`: review agent output (existing forward migration in `backend/database/session.py`).

## 10. Where to change what

| Change | Touch only |
| --- | --- |
| Add API target type | `backend/targets`, `backend/services/targets.py`, `backend/schemas/target.py` |
| Add model provider | `backend/llm/__init__.py`, `backend/agents/llm.py` transport methods |
| Add agent runtime type | `backend/agent_runtime/` implementing `AgentRuntime`; register in `registry.py`; keep MCP unable to configure it |
| Add MCP tool | `backend/mcp_server.py` + `backend/core/service.py`; no graph/database access in the tool wrapper |
| Change prompt / agent logic | `backend/agents/<agent>.py` + prompt template |
| Add workflow stage | `backend/graph/nodes.py`, `workflow.py`, `state.py`, `services/analytics.py` catalog |
| Add observability field/backend | `backend/observability/tracing.py` (+ call sites runner / node decorator / LLM client) |
| Add golden dataset or metric | `backend/evaluation/datasets/*.json`, `backend/evaluation/metrics.py` |
| Add UI screen | `frontend/dist/app.js` + `styles.css` (or replace with React against the same `/api`) |
| Add report field | `backend/reporting/generator.py` + `services/analytics.py` |