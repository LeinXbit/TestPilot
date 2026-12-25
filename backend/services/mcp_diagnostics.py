"""MCP integration diagnostics: generated client config and live tool registry probe."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import PROJECT_ROOT


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


def client_config(server_name: str = "testpilot") -> dict[str, Any]:
    """MCP stdio client snippet using the current Python interpreter and repo root."""
    python = sys.executable
    cwd = str(Path(PROJECT_ROOT))
    entry = {
        "command": python,
        "args": ["-m", "backend.mcp_server"],
        "cwd": cwd,
    }
    return {
        "mcpServers": {server_name: entry},
        "clients": {
            "claude_desktop": {"mcpServers": {server_name: entry}},
            "codex_generic": {"mcp_servers": {server_name: entry}},
        },
    }


async def mcp_diagnostics() -> dict[str, Any]:
    started = _iso_now()
    error = ""
    tools: list[dict[str, Any]] = []
    try:
        from backend.mcp_server import create_mcp_server

        server = create_mcp_server(bootstrap=False)
        raw_tools = await server.list_tools()
        tools = [
            {
                "name": tool.name,
                "description": (tool.description or "").strip().splitlines()[0][:240] if tool.description else "",
                "input_fields": sorted((tool.inputSchema or {}).get("properties", {}).keys()),
            }
            for tool in raw_tools
        ]
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    config = client_config()
    return {
        "ok": not error and len(tools) >= 9,
        "transport": "stdio",
        "server_name": "testpilot",
        "contract": "testpilot.agent.v1",
        "tool_count": len(tools),
        "tools": tools,
        "error": error or None,
        "client_config": config,
        "python": sys.executable,
        "cwd": str(Path(PROJECT_ROOT)),
        "safety": {
            "approval_required": True,
            "auto_approve_supported": False,
            "external_runtime_config_allowed": False,
            "external_file_paths_allowed": False,
            "shared_core_with_web": True,
        },
        "checked_at": started,
        "finished_at": _iso_now(),
    }