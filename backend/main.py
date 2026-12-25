from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from backend.api import documents, system, targets, tasks
from backend.config import PROJECT_ROOT, get_settings
from backend.database.session import init_db
from backend.observability import get_tracer, shutdown_tracers
from backend.rag.ingest import ensure_kb_indexed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("testpilot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    try:
        stats = ensure_kb_indexed(settings)
        logger.info("knowledge base ready: %s", stats)
    except Exception as exc:  # noqa: BLE001 - app should still start; keyword retrieval can work
        logger.warning("knowledge base indexing failed: %s", exc)
    tracer = get_tracer(settings)
    if tracer.enabled:
        logger.info("Langfuse tracing enabled: host=%s release=%s", settings.langfuse_host, settings.langfuse_effective_release)
    else:
        logger.info("Langfuse tracing disabled (set LANGFUSE_PUBLIC_KEY/LANGFUSE_SECRET_KEY to enable)")
    yield
    shutdown_tracers()


app = FastAPI(
    title="TestPilot API",
    version=get_settings().app_version,
    description="Multi-Agent intelligent API testing and quality analysis platform (Ollama + Agentic RAG)",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(documents.router)
app.include_router(tasks.router)
app.include_router(targets.router)
app.include_router(system.router)

_DIST_DIR: Path = PROJECT_ROOT / "frontend" / "dist"
if _DIST_DIR.exists():
    app.mount("/ui", StaticFiles(directory=str(_DIST_DIR), html=True), name="ui")


@app.get("/")
def root():
    if _DIST_DIR.exists():
        return RedirectResponse(url="/ui/")
    return {
        "name": "TestPilot API",
        "version": get_settings().app_version,
        "docs": "/docs",
        "health": "/health",
        "ui": "frontend/dist is missing; restore the zero-build console files under frontend/dist/",
    }


@app.get("/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "version": settings.app_version,
        "llm_mode": settings.llm_mode,
        "llm_provider": settings.effective_llm_mode,
        "model": settings.model_name,
        "llm_configured": settings.llm_configured,
        "ollama_base_url": settings.ollama_base_url,
        "embedding_provider": settings.embedding_provider,
        "embedding_configured": settings.embedding_configured,
        "vector_backend": settings.vector_backend,
        "mock_api_base_url": settings.mock_api_base_url,
        "gin_vue_admin_base_url": settings.gin_vue_admin_base_url,
        "langfuse_configured": settings.langfuse_configured,
        "langfuse_enabled": get_tracer(settings).enabled,
        "langfuse_host": settings.langfuse_host,
        "ui": "/ui/" if _DIST_DIR.exists() else None,
    }