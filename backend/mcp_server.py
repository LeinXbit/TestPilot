"""TestPilot local MCP server (stdio transport).

Exposes a small, business-level tool surface so a user's own MCP-capable coding
agent (Codex CLI, Claude Code, etc.) can run TestPilot without learning its Web UI:

    create_test_project -> analyze_api_contract -> analyze_requirements ->
    generate_test_cases -> get_generated_cases -> approve_test_cases ->
    run_api_tests -> get_project_status -> get_test_report

Design constraints:
- Tools call the shared TestPilot core service layer; no direct DB or shell access.
- External callers cannot pass local filesystem paths, commands or environment variables.
- Human approval is mandatory before execution; there is no auto-approve argument.
- Long-running work returns immediately with a project/operation id and is polled via
  get_project_status.
"""
from __future__ import annotations

import logging
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from backend.config import Settings, get_settings
from backend.core import (
    ApprovalRequired,
    ConfirmationRequired,
    CoreError,
    CoreValidationError,
    InvalidOperation,
    ProjectCreateInput,
    ProjectNotFound,
    analyze_contract,
    analyze_requirements,
    approve_cases,
    cancel_task,
    confirm_business_items,
    create_project,
    generate_test_cases,
    get_business_understanding,
    get_generated_cases,
    get_project_status,
    get_test_report,
    retry_task,
    run_api_tests,
)
from backend.database.session import init_db
from backend.rag.ingest import ensure_kb_indexed

logger = logging.getLogger("testpilot.mcp")

SERVER_INSTRUCTIONS = """TestPilot is a professional API testing toolset for MCP-capable user agents.

TestPilot owns requirement structuring, test-case design, deterministic validation,
human approval gating, real HTTP execution, defect analysis and reporting. Your agent
owns project context: read the user's requirement/contract, pass the requirement text
inline, and relay approval decisions from the user.

Recommended flow:
1. create_test_project(name, requirement_text, target_key/target_id/base_url) -> project_id
2. analyze_api_contract(project_id=...) (optional contract/readiness inspection)
3. analyze_requirements(project_id) (optional preview; long-running -> poll)
4. generate_test_cases(project_id) (long-running -> poll get_project_status)
5. Poll get_project_status(project_id) until phase=awaiting_approval
6. Call get_generated_cases(project_id) and present cases/risks to the user. Optionally call
   get_business_understanding(project_id) to inspect rules/state machine/scenarios and
   generated/approved/executed/verified coverage; confirm human-reviewed items with
   confirm_business_items(project_id, confirmed=true, ...) only after explicit user confirmation.
7. Ask the user to approve; only then call approve_test_cases(project_id, confirmed=true, ...)
8. run_api_tests(project_id) (long-running -> poll get_project_status)
9. get_test_report(project_id) -> summarize defects, evidence and report for the user
10. If a job fails, is interrupted or cancelled: inspect get_project_status next_actions, then use
    retry_project_task(project_id) to resume/restart safely or cancel_project_task(project_id)
    to stop an active job. Interrupted write requests are never replayed automatically.

Safety rules:
- Never claim user approval yourself. approve_test_cases requires confirmed=true only after
  the user explicitly approves the cases. There is no auto-approve option.
- TestPilot refuses execution without recorded approval.
- Do not pass local file paths; requirement_text is inline content. Target access is limited
  to configured built-in adapters or authorized local targets/allowed hosts.
- Polling: get_project_status is cheap and reports phase + next_actions.
"""


def create_mcp_server(*, bootstrap: bool = True) -> FastMCP:
    settings = get_settings()
    mcp = FastMCP(name="testpilot", instructions=SERVER_INSTRUCTIONS, log_level="WARNING")
    # FastMCP does not expose a version constructor argument in the installed MCP SDK;
    # the low-level Server reads this attribute when answering initialize (serverInfo.version).
    mcp._mcp_server.version = settings.app_version

    if bootstrap:
        settings.ensure_dirs()
        init_db()
        try:
            ensure_kb_indexed(settings)
        except Exception as exc:  # noqa: BLE001 - knowledge indexing is optional at startup
            logger.warning("knowledge base indexing warning: %s", exc)

    @mcp.tool(
        name="create_test_project",
        description=(
            "Create a TestPilot test project bound to an authorized API target and inline requirement text. "
            "Returns project_id for all subsequent calls. Human approval is always required before execution."
        ),
    )
    def create_test_project_tool(
        name: Annotated[str, Field(description="Short project/test-plan name", min_length=1, max_length=200)],
        requirement_text: Annotated[
            str,
            Field(
                description="Requirement document content inline (read it from the user's project and pass the text). Do not pass local file paths.",
                min_length=1,
                max_length=200000,
            ),
        ],
        target_key: Annotated[
            str | None,
            Field(description="Built-in target key: mock_shop or gin_vue_admin, or tgt:<id>. Omit when using target_id/base_url."),
        ] = None,
        target_id: Annotated[
            str | None,
            Field(description="Id of an authorized configured target (created in TestPilot Test Targets)."),
        ] = None,
        base_url: Annotated[
            str | None,
            Field(description="Optional base URL override on an allowed host (e.g. http://127.0.0.1:8002)."),
        ] = None,
        model_override: Annotated[
            str | None,
            Field(description="Optional built-in LLM override such as cloud:deepseek-chat or local:qwen2.5:3b."),
        ] = None,
    ) -> dict[str, Any]:
        try:
            payload = ProjectCreateInput(
                name=name,
                requirement_text=requirement_text,
                target_key=target_key,
                target_id=target_id,
                base_url=base_url,
                model_override=model_override,
            )
            return create_project(payload, source="mcp")
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - pydantic validation errors
            raise ToolError(f"validation_error: {exc}") from exc

    @mcp.tool(
        name="analyze_api_contract",
        description=(
            "Analyze the target's API contract (OpenAPI/Swagger or configured catalogue): operations, auth scheme, "
            "typed request/response schemas, query parameters, business error codes, idempotency declarations, "
            "fixtures placeholders and optional environment readiness. Read-only."
        ),
    )
    def analyze_api_contract_tool(
        project_id: Annotated[
            str | None,
            Field(description="Project id returned by create_test_project. Optional if target_key is provided."),
        ] = None,
        target_key: Annotated[
            str | None,
            Field(description="Built-in target key (mock_shop, gin_vue_admin) or tgt:<id> when project_id is omitted."),
        ] = None,
        include_readiness: Annotated[
            bool,
            Field(description="Run connectivity/authorization readiness checks against the target (default true)."),
        ] = True,
    ) -> dict[str, Any]:
        try:
            return analyze_contract(project_id=project_id, target_key=target_key, include_readiness=include_readiness)
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="analyze_requirements",
        description=(
            "Start TestPilot's Requirement Agent to structure the project's inline requirement text into testable "
            "requirements. Long-running: returns immediately; poll get_project_status until requirement_analysis.job.status "
            "is completed/failed. The result is cached and reused by generate_test_cases."
        ),
    )
    def analyze_requirements_tool(
        project_id: Annotated[str, Field(description="Project id returned by create_test_project.")],
        refresh: Annotated[
            bool,
            Field(description="Re-run analysis even if a cached result exists (only before test design starts)."),
        ] = False,
    ) -> dict[str, Any]:
        try:
            return analyze_requirements(project_id, refresh=refresh)
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="generate_test_cases",
        description=(
            "Run the full TestPilot design workflow for a project: requirement analysis (or cached result), Agentic RAG "
            "evidence, Test Design, deterministic Validator and Review/Critic quality gate. Long-running: returns "
            "immediately; poll get_project_status until phase=awaiting_approval (or failed). It pauses at the human "
            "approval gate and never executes tests by itself."
        ),
    )
    def generate_test_cases_tool(
        project_id: Annotated[str, Field(description="Project id returned by create_test_project.")],
    ) -> dict[str, Any]:
        try:
            return generate_test_cases(project_id)
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="get_generated_cases",
        description=(
            "List generated test cases with request/expected/rationale, business_scenario_ids, review/quality-gate summary, "
            "coverage stats and approval state. Use this to present cases to the user before asking for approval."
        ),
    )
    def get_generated_cases_tool(
        project_id: Annotated[str, Field(description="Project id returned by create_test_project.")],
    ) -> dict[str, Any]:
        try:
            return get_generated_cases(project_id)
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="get_business_understanding",
        description=(
            "Read the persisted business understanding for a project: entities, relations, sourced business rules "
            "(provenance/confidence/confirmation), normal and illegal state transitions, action-to-API mappings, "
            "normal/exception business scenarios and five-dimension coverage (requirements/rules/transitions/scenarios/"
            "APIs) with generated/approved/executed/verified stages and linked case keys for traceability."
        ),
    )
    def get_business_understanding_tool(
        project_id: Annotated[str, Field(description="Project id returned by create_test_project.")],
    ) -> dict[str, Any]:
        try:
            return get_business_understanding(project_id)
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="confirm_business_items",
        description=(
            "Record human confirmation for extracted business rules, state transitions or scenarios. Only call AFTER "
            "the user explicitly confirms which IDs (or all via confirm_all=true); confirmed must be true. Confirmation "
            "annotates provenance/confidence but never approves or executes test cases."
        ),
    )
    def confirm_business_items_tool(
        project_id: Annotated[str, Field(description="Project id with persisted business understanding.")],
        rule_ids: Annotated[list[str] | None, Field(description="Business rule IDs confirmed by the user (e.g. ['BRULE-001']).")] = None,
        transition_ids: Annotated[list[str] | None, Field(description="State transition IDs confirmed by the user.")] = None,
        scenario_ids: Annotated[list[str] | None, Field(description="Business scenario IDs confirmed by the user.")] = None,
        confirm_all: Annotated[bool, Field(description="Confirm every extracted rule, transition and scenario. Only after explicit user confirmation.")] = False,
        confirmed: Annotated[bool, Field(description="Must be true and only after explicit user confirmation. TestPilot rejects false.")] = False,
        note: Annotated[str, Field(description="Optional short note about the user's confirmation.", max_length=500)] = "",
    ) -> dict[str, Any]:
        try:
            return confirm_business_items(
                project_id,
                rule_ids=rule_ids,
                transition_ids=transition_ids,
                scenario_ids=scenario_ids,
                confirm_all=confirm_all,
                confirmed=confirmed,
                note=note,
            )
        except (ConfirmationRequired, CoreError) as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="approve_test_cases",
        description=(
            "Record the human approval decision for a project waiting for review. Only call this AFTER the user "
            "explicitly approves the cases; confirmed must be true. Approve a subset with case_keys or all with "
            "approve_all=true. This records approval but does not execute tests; call run_api_tests next."
        ),
    )
    def approve_test_cases_tool(
        project_id: Annotated[str, Field(description="Project id in waiting_review state.")],
        case_keys: Annotated[
            list[str] | None,
            Field(description="Case keys explicitly approved by the user (e.g. ['TC-001','TC-002'])."),
        ] = None,
        approve_all: Annotated[
            bool,
            Field(description="Approve every generated case. Only use if the user explicitly confirmed all cases."),
        ] = False,
        confirmed: Annotated[
            bool,
            Field(description="Must be true and only after explicit user approval. TestPilot rejects false."),
        ] = False,
        note: Annotated[
            str,
            Field(description="Optional short note about the user's approval decision.", max_length=500),
        ] = "",
    ) -> dict[str, Any]:
        try:
            return approve_cases(
                project_id,
                case_keys=case_keys,
                approve_all=approve_all,
                confirmed=confirmed,
                note=note,
                source="mcp",
            )
        except (ConfirmationRequired, ApprovalRequired, CoreError) as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="run_api_tests",
        description=(
            "Execute approved test cases against the real target API and run Defect Analysis + Report Generation. "
            "Requires recorded approval from approve_test_cases. Long-running: returns immediately; poll "
            "get_project_status until phase=completed (or failed), then call get_test_report."
        ),
    )
    def run_api_tests_tool(
        project_id: Annotated[str, Field(description="Approved project id.")],
    ) -> dict[str, Any]:
        try:
            return run_api_tests(project_id)
        except (ApprovalRequired, InvalidOperation, CoreError) as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="retry_project_task",
        description=(
            "Resume or restart a failed/interrupted/cancelled project safely from its persisted checkpoint. "
            "If execution already started it resumes from the checkpoint; if design never completed it restarts design. "
            "Never replays an interrupted write request automatically; inspect request_state=unknown first."
        ),
    )
    def retry_project_task_tool(
        project_id: Annotated[str, Field(description="Project id in a failed, interrupted or cancelled state.")],
    ) -> dict[str, Any]:
        try:
            return retry_task(project_id)
        except (CoreError, ValueError) as exc:
            raise ToolError(f"{getattr(exc, 'code', 'invalid_operation')}: {exc}") from exc

    @mcp.tool(
        name="cancel_project_task",
        description=(
            "Request cancellation of an active TestPilot background job (design or execution). "
            "The worker is stopped as soon as the executor detects the cancellation flag; tasks already completed are unchanged."
        ),
    )
    def cancel_project_task_tool(
        project_id: Annotated[str, Field(description="Project id whose active job should be cancelled.")],
    ) -> dict[str, Any]:
        try:
            return cancel_task(project_id, reason="user")
        except (CoreError, ValueError) as exc:
            raise ToolError(f"{getattr(exc, 'code', 'invalid_operation')}: {exc}") from exc

    @mcp.tool(
        name="get_project_status",
        description=(
            "Poll project phase, task status, requirement-analysis job, business-understanding summary/coverage, approval "
            "state, case counts, execution stats and next_actions. Cheap and safe to call repeatedly."
        ),
    )
    def get_project_status_tool(
        project_id: Annotated[str, Field(description="Project id returned by create_test_project.")],
    ) -> dict[str, Any]:
        try:
            return get_project_status(project_id)
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    @mcp.tool(
        name="get_test_report",
        description=(
            "Get the consolidated test report: status, pass/fail summary, business-understanding coverage, executions, "
            "defects with evidence and root cause, markdown/HTML report (if ready), and trace information. If not ready yet, "
            "returns pending status and next_actions."
        ),
    )
    def get_test_report_tool(
        project_id: Annotated[str, Field(description="Project id returned by create_test_project.")],
        include_html: Annotated[bool, Field(description="Include full HTML report content (default false).")] = False,
    ) -> dict[str, Any]:
        try:
            return get_test_report(project_id, include_html=include_html)
        except CoreError as exc:
            raise ToolError(f"{exc.code}: {exc}") from exc

    return mcp


def main() -> None:
    server = create_mcp_server(bootstrap=True)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()