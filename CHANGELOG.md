# Changelog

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
