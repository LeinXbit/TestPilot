from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from backend.config import PROJECT_ROOT, get_settings
from backend.services.project_artifacts import load_approval
from backend.services.tasks import get_task, latest_event

SAMPLE_REQUIREMENT = (PROJECT_ROOT / "sample_docs" / "order_requirement.md").read_text(encoding="utf-8")

EXPECTED_TOOLS = {
    "create_test_project",
    "analyze_api_contract",
    "analyze_requirements",
    "generate_test_cases",
    "get_generated_cases",
    "approve_test_cases",
    "run_api_tests",
    "get_project_status",
    "get_test_report",
    "retry_project_task",
    "cancel_project_task",
}


def _parse_result(result: Any, *, expect_error: bool = False) -> Any:
    texts = [getattr(item, "text", "") for item in (result.content or [])]
    if result.isError:
        text = " ".join(t for t in texts if t)
        if expect_error:
            return text
        raise AssertionError(f"MCP tool returned error unexpectedly: {text}")
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured.keys()) == {"result"} and isinstance(structured["result"], dict):
            return structured["result"]
        return structured
    for text in texts:
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                continue
    raise AssertionError(f"cannot parse MCP tool result: {texts}")


async def _run_mcp_flow(settings) -> None:
    env = dict(os.environ)
    env.update(
        {
            "LLM_MODE": "offline",
            "DATABASE_URL": settings.database_url,
            "REPORTS_DIR": str(settings.reports_dir),
            "RUNS_DIR": str(settings.runs_dir),
            "MOCK_API_BASE_URL": settings.mock_api_base_url,
            "MOCK_BUG_MODE": "0",
            "PYTHONIOENCODING": "utf-8",
            "AGENT_RUNTIMES_JSON": "",
        }
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "backend.mcp_server"],
        cwd=str(PROJECT_ROOT),
        env=env,
    )

    async def call(session: ClientSession, name: str, arguments: dict[str, Any], *, expect_error: bool = False) -> Any:
        result = await session.call_tool(name, arguments)
        return _parse_result(result, expect_error=expect_error)

    async def poll(session: ClientSession, project_id: str, predicate, timeout_s: float = 60.0) -> dict[str, Any]:
        deadline = anyio.current_time() + timeout_s
        last: dict[str, Any] = {}
        while anyio.current_time() < deadline:
            last = await call(session, "get_project_status", {"project_id": project_id})
            if predicate(last):
                return last
            if last.get("phase") == "failed":
                raise AssertionError(f"MCP project failed: {last.get('task', {}).get('error')}")
            await anyio.sleep(0.2)
        raise AssertionError(f"MCP poll timeout; last phase={last.get('phase')} task={last.get('task')}")

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            assert init.serverInfo.name == "testpilot"
            assert init.serverInfo.version == settings.app_version
            tools = await session.list_tools()
            tool_names = {tool.name for tool in tools.tools}
            assert EXPECTED_TOOLS <= tool_names, tool_names
            by_name = {tool.name: tool for tool in tools.tools}
            assert "confirmed" in by_name["approve_test_cases"].inputSchema["properties"]
            assert "auto_approve" not in by_name["create_test_project"].inputSchema["properties"]
            assert "confirmed" in by_name["approve_test_cases"].description.lower()

            # Security: arbitrary non-allowed base_url is rejected by the same core policy.
            err = await call(
                session,
                "create_test_project",
                {"name": "blocked", "requirement_text": "x", "target_key": "mock_shop", "base_url": "http://example.com"},
                expect_error=True,
            )
            assert "not allowed" in err

            created = await call(
                session,
                "create_test_project",
                {
                    "name": "MCP user-agent flow",
                    "requirement_text": SAMPLE_REQUIREMENT,
                    "target_key": "mock_shop",
                    "base_url": settings.mock_api_base_url,
                },
            )
            project_id = created["project_id"]
            assert created["status"] == "ok" and created["approval_policy"].startswith("human approval")

            contract = await call(session, "analyze_api_contract", {"project_id": project_id, "include_readiness": False})
            assert contract["operation_count"] == 7
            assert any(op["path"] == "/api/orders/{order_id}/cancel" for op in contract["operations"])
            assert any(op["path"] == "/api/admin/users" for op in contract["operations"])

            started_analysis = await call(session, "analyze_requirements", {"project_id": project_id})
            assert started_analysis["status"] in {"running", "completed"}
            status_ready = await poll(
                session,
                project_id,
                lambda s: s["phase"] in {"requirements_ready", "requirement_analysis_failed"},
            )
            assert status_ready["phase"] == "requirements_ready", status_ready
            assert status_ready["requirement_analysis"]["job"]["status"] == "completed"
            assert len(status_ready["requirements"]) == 7
            assert [r["kind"] for r in status_ready["requirements"]].count("non_functional") == 3

            started_gen = await call(session, "generate_test_cases", {"project_id": project_id})
            assert started_gen["status"] == "running"
            status_review = await poll(session, project_id, lambda s: s["phase"] == "awaiting_approval")
            assert status_review["cases_count"] == 11
            assert status_review["approval"]["recorded"] is False

            generated = await call(session, "get_generated_cases", {"project_id": project_id})
            assert generated["cases_count"] == 11
            assert generated["review"]["verdict"]
            keys = [c["case_key"] for c in generated["cases"]]
            assert "TC-001" in keys

            before_approval = await call(session, "run_api_tests", {"project_id": project_id}, expect_error=True)
            assert "approval_required" in before_approval
            no_confirm = await call(
                session, "approve_test_cases", {"project_id": project_id, "approve_all": True, "confirmed": False}, expect_error=True
            )
            assert "confirmation_required" in no_confirm

            approved = await call(
                session,
                "approve_test_cases",
                {"project_id": project_id, "approve_all": True, "confirmed": True, "note": "approved by simulated external user agent"},
            )
            assert approved["status"] == "approved"
            assert approved["phase"] == "approved_awaiting_run"
            assert len(approved["approved_case_ids"]) == 11

            started_run = await call(session, "run_api_tests", {"project_id": project_id})
            assert started_run["status"] == "running"
            status_done = await poll(session, project_id, lambda s: s["phase"] in {"completed", "failed"})
            assert status_done["phase"] == "completed", status_done["task"].get("error")
            assert status_done["stats"]["executed"] == 11
            assert status_done["stats"]["passed"] == 11
            assert status_done["report_ready"] is True

            report = await call(session, "get_test_report", {"project_id": project_id})
            assert report["report_ready"] is True
            assert report["summary"]["executed"] == 11
            assert "TestPilot 测试报告" in report["report"]["markdown"]
            assert report["trace"]["trace_id"]

            # Same SQLite workspace is visible to the Web/console adapters.
            detail = get_task(project_id)
            assert detail["status"] == "completed"
            assert detail["approval_status"] == "approved"
            approval = load_approval(get_settings(), project_id)
            assert approval and len(approval["approved_case_ids"]) == 11
            created_event = latest_event(project_id, "task_created")
            assert created_event and created_event["payload"]["source"] == "mcp"
            assert latest_event(project_id, "approval_recorded") is not None
            assert latest_event(project_id, "execution_finished") is not None


def test_mcp_stdio_server_full_user_agent_flow(isolated_env, mock_server):
    anyio.run(_run_mcp_flow, isolated_env)