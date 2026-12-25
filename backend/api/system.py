from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.agent_runtime import describe_runtimes
from backend.config import get_settings
from backend.llm.management import describe_models_management
from backend.observability import get_tracer
from backend.services.analytics import (
    AGENT_CATALOG,
    get_knowledge_overview,
    get_overview,
    get_system_status,
    search_knowledge,
)
from backend.services.mcp_diagnostics import mcp_diagnostics
from backend.services.runtime_config import describe_runtime_management
from backend.services.system_config import describe_system_settings

router = APIRouter(prefix="/api", tags=["platform"])


class KnowledgeSearchRequest(BaseModel):
    query: str
    target_key: str | None = None
    top_k: int | None = None


@router.get("/overview")
def overview_endpoint() -> dict:
    return get_overview(get_settings())


@router.get("/system/status")
def system_status_endpoint() -> dict:
    return get_system_status(get_settings())


@router.get("/system/models")
def system_models_endpoint() -> dict:
    """Writable Model Provider configuration with active routing and version history."""
    return describe_models_management(get_settings())


@router.get("/system/runtimes")
def system_runtimes_endpoint() -> dict:
    """Writable Agent Runtime profiles, role bindings, protocol checks and history."""
    return describe_runtime_management(get_settings())


@router.get("/system/settings")
def system_settings_endpoint() -> dict:
    """Editable platform settings (currently the MCP override host allowlist)."""
    return describe_system_settings(get_settings())


@router.get("/system/observability")
def system_observability_endpoint() -> dict:
    """Langfuse tracing status/mapping (secrets are never returned)."""
    return get_tracer(get_settings()).describe()


@router.get("/system/mcp")
def system_mcp_config_endpoint() -> dict:
    """Generate MCP stdio client config snippets for this installation."""
    from backend.services.mcp_diagnostics import client_config

    return {
        "server_name": "testpilot",
        "transport": "stdio",
        "contract": "testpilot.agent.v1",
        "client_config": client_config(),
    }


@router.post("/system/mcp/test")
async def system_mcp_test_endpoint() -> dict:
    """Live MCP diagnostic: build the server, list tools and verify safety flags."""
    return await mcp_diagnostics()


@router.get("/agents")
def agents_endpoint() -> dict:
    return {"agents": AGENT_CATALOG}


@router.get("/knowledge")
def knowledge_endpoint() -> dict:
    return get_knowledge_overview(get_settings())


@router.post("/knowledge/search")
def knowledge_search_endpoint(payload: KnowledgeSearchRequest) -> dict:
    if not payload.query.strip():
        raise HTTPException(status_code=400, detail="query 不能为空")
    return search_knowledge(payload.query.strip(), target_key=payload.target_key, top_k=payload.top_k, settings=get_settings())