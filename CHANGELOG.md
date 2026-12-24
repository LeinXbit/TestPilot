# Changelog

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