from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.config import get_settings
from backend.llm import describe_models
from backend.services.analytics import (
    AGENT_CATALOG,
    get_knowledge_overview,
    get_overview,
    get_system_status,
    search_knowledge,
)
from backend.targets import list_adapters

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


@router.get("/targets")
def targets_endpoint() -> dict:
    settings = get_settings()
    return {"targets": list_adapters(settings), "default_target": "gin_vue_admin"}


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