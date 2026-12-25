# TestPilot Architecture & Extension Guide

This document defines the boundaries that keep the MVP from turning into a monolith while the platform grows. The rule is simple: **Agent workflows depend only on stable contracts; external capabilities are injected through adapters.**

## 1. Dependency direction

```text
Frontend (frontend/dist, static ES modules)
    │ REST + polling
    ▼
FastAPI routes (backend/api)
    │
    ▼
Application services (backend/services) ──► SQLite / event log / analytics
    │
    ▼
Workflow (backend/graph) ──► Agents (backend/agents)
    │                              │
    │                              ├── Model Provider Layer (backend/llm)
    │                              ├── Agentic RAG (backend/rag)
    │                              └── Prompt templates (backend/agents/prompts)
    │
    ├── Target Adapter contract (backend/targets)
    │       ├── builtin: gin_vue_admin, mock_shop
    │       └── configurable: OpenAPI adapter, manual HTTP adapter (TestTarget rows)
    ├── Deterministic Executor (backend/executor)
    └── Report Generator (backend/reporting)
```

- Agents never import a vendor SDK, an HTTP client for the system under test, or a target-specific class.
- `backend/api` is a thin transport layer; business behavior lives in `backend/services` and `backend/graph`.
- The frontend depends only on `/api/*` JSON contracts. It can be replaced by React/Vite without touching the backend or Agent core.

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

- `authorized` must be true before a task can target a configured system.
- The executor host allowlist accepts either `ALLOWED_TARGET_HOSTS` or the exact host of an authorized `TestTarget`.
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

1. **Task override** — `TaskCreate.model_override`, e.g. `local:qwen2.5:3b` or `cloud:gpt-4o-mini`.
2. **Agent override** — `LLM_AGENT_MODELS_JSON`, e.g. `{"test_design":"cloud:gpt-4o-mini","defect":"local"}`.
3. **Global default** — `LLM_MODE=ollama` (profile `local`) or `LLM_MODE=api` (profile `cloud`).

Additional provider profiles can be declared with `LLM_PROVIDERS_JSON`; secrets use environment variable references (`api_key_env`) or local settings and are always masked by `/api/system/models`.

| Provider type | Transport | Typical use |
| --- | --- | --- |
| `ollama` | Native `/api/generate` with JSON mode + `keep_alive` | Local low-cost default |
| `openai` | OpenAI-compatible `/chat/completions` | Cloud API / local OpenAI-compatible server |
| `stub` | Deterministic test double | Unit tests only |

Capabilities (`structured_output`, `json_mode`, `tool_calling`, `streaming`, `local`, `low_cost`, `cloud`) are exposed for routing decisions and UI display. Small local models keep bounded context, compact prompts, JSON repair and Pydantic validation; they are not assumed to be equivalent to large cloud models.

## 4. Agent Runtime boundary (post-MVP)

Codex CLI, Claude Code, Gemini CLI and MCP servers are **execution runtimes**, not model providers. They will live behind a separate `BaseAgentRuntime` contract (`detect`, `execute`, `status`, `terminate`) with process isolation, working directory limits, timeouts and approval gates. They are intentionally not part of the model provider layer or the MVP workflow.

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

Cost controls: local Ollama default, per-agent routing (use cloud only where quality matters), per-task override, chunked prompts, bounded retries, deterministic executor (no LLM tokens during HTTP execution), SQLite + local hash embedding with optional Docker Redis/Qdrant.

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
| Change prompt / agent logic | `backend/agents/<agent>.py` + prompt template |
| Add workflow stage | `backend/graph/nodes.py`, `workflow.py`, `state.py`, `services/analytics.py` catalog |
| Add observability field/backend | `backend/observability/tracing.py` (+ call sites runner / node decorator / LLM client) |
| Add golden dataset or metric | `backend/evaluation/datasets/*.json`, `backend/evaluation/metrics.py` |
| Add UI screen | `frontend/dist/app.js` + `styles.css` (or replace with React against the same `/api`) |
| Add report field | `backend/reporting/generator.py` + `services/analytics.py` |