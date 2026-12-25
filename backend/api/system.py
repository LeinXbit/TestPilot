from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.agent_runtime import describe_runtimes
from backend.config import get_settings
from backend.llm import describe_models
from backend.observability import get_tracer
from backend.services.analytics import (
    AGENT_CATALOG,
    get_knowledge_overview,
    get_overview,
    get_system_status,
    search_knowledge,
)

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
    """Provider-neutral model layer: profiles, capabilities and per-agent resolution."""
    return describe_models(get_settings())


@router.get("/system/runtimes")
def system_runtimes_endpoint() -> dict:
    """Per-role agent runtime resolution (built-in LLM or local command runtime)."""
    return describe_runtimes(get_settings())


@router.get("/system/observability")
def system_observability_endpoint() -> dict:
    """Langfuse tracing status/mapping (secrets are never returned)."""
    return get_tracer(get_settings()).describe()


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