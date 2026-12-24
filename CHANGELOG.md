# Changelog

## v0.4.0 — V1.0 Reliability 阶段一

### Added

- OpenAPI parser now captures exact success status codes, `query_params`, `request_body_required`, and compact `response_schema` metadata (object fields + array item fields).
- Request-hygiene validation: scalar-only query values, HTTP token header names, CR/LF/control-character rejection, no query strings embedded in `request.path`, no JSON body on GET/HEAD, no stray body on bodyless mutation endpoints.
- JSONPath subset extended with root-array indexing (`$[0].field`), projections (`$[].field`), and assertions `type`, `min_length`, `max_length`, `matches`.
- Failure classifier grounds missing-field verdicts in `response_schema` (including array item fields), so documented contract fields are attributed to `target_bug` instead of `test_case_issue`.
- Stage 1 regression suite `tests/test_v1_stage1_reliability.py` and V1.0 roadmap `docs/ROADMAP_V1.md`.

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