from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from backend.api import auth, control, documents, evaluations, system, targets, tasks
from backend.config import PROJECT_ROOT, get_settings
from backend.database.session import init_db
from backend.observability import get_tracer, shutdown_tracers
from backend.rag.ingest import ensure_kb_indexed
from backend.security.admin_auth import AdminAuthMiddleware
from backend.services.jobs import reconcile_interrupted_jobs
from backend.services.platform_config import ConfigConflictError
from backend.services.secret_migration import encrypt_legacy_secrets

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("testpilot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    try:
        migrated = encrypt_legacy_secrets()
        if migrated["config_versions_encrypted"] or migrated["targets_encrypted"]:
            logger.info("encrypted legacy secret material: %s", migrated)
    except Exception as exc:  # noqa: BLE001 - never block startup on migration failure
        logger.warning("legacy secret encryption migration failed: %s", exc)
    try:
        recovered_jobs = reconcile_interrupted_jobs(settings)
        if recovered_jobs:
            logger.warning(
                "recovered %d interrupted background job(s): %s",
                len(recovered_jobs),
                ", ".join(f"{j.get('kind')}:{str(j.get('id'))[:8]}" for j in recovered_jobs[:10]),
            )
    except Exception as exc:  # noqa: BLE001 - recovery is best effort
        logger.warning("background job recovery failed: %s", exc)
    try:
        stats = ensure_kb_indexed(settings)
        logger.info("knowledge base ready: %s", stats)
    except Exception as exc:  # noqa: BLE001 - app should still start; keyword retrieval can work
        logger.warning("knowledge base indexing failed: %s", exc)
    tracer = get_tracer(settings)
    info = tracer.describe()
    if info.get("effective_mode") == "off" or not tracer.enabled:
        logger.info("Observability disabled (OBSERVABILITY_MODE=%s)", info.get("mode") or settings.normalized_observability_mode)
    elif info.get("degraded"):
        logger.warning(
            "Observability degraded to %s (%s); local trace fallback=%s",
            info.get("effective_mode"),
            info.get("degraded_reason"),
            info.get("local_trace_enabled"),
        )
    else:
        logger.info(
            "Observability enabled: mode=%s provider=%s local_fallback=%s",
            info.get("mode"),
            info.get("provider"),
            info.get("local_fallback"),
        )
    yield
    shutdown_tracers()


app = FastAPI(
    title="TestPilot API",
    version=get_settings().app_version,
    description="API-first Testing Platform with Agentic RAG, pluggable Agent Runtime and MCP integration",
    lifespan=lifespan,
)
settings = get_settings()
# Auth middleware is added first so CORS stays outermost and can stamp headers on 401s.
app.add_middleware(AdminAuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-TestPilot-Token", "X-Config-Version"],
)
app.include_router(auth.router)
app.include_router(documents.router)


@app.exception_handler(ConfigConflictError)
async def config_conflict_handler(request: Request, exc: ConfigConflictError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})
app.include_router(tasks.router)
app.include_router(targets.router)
app.include_router(system.router)
app.include_router(control.router)
app.include_router(evaluations.router)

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
        "ui": "/ui/" if _DIST_DIR.exists() else "frontend/dist is missing; run the frontend build before serving the console",
    }


@app.get("/health")
def health() -> dict:
    settings = get_settings()
    tracer = get_tracer(settings)
    info = tracer.describe()
    from backend.llm import ModelRegistry

    active = ModelRegistry(settings).resolve("default").public()
    return {
        "status": "ok",
        "version": settings.app_version,
        "llm_mode": settings.llm_mode,
        "llm_provider": active.get("provider") or settings.effective_llm_mode,
        "model": active.get("model") or settings.model_name,
        "llm_configured": bool(active.get("configured")),
        "ollama_base_url": settings.ollama_base_url,
        "embedding_provider": settings.embedding_provider,
        "embedding_configured": settings.embedding_configured,
        "vector_backend": settings.vector_backend,
        "mock_api_base_url": settings.mock_api_base_url,
        "gin_vue_admin_base_url": settings.gin_vue_admin_base_url,
        "langfuse_configured": settings.langfuse_configured,
        "langfuse_enabled": bool(info.get("provider") == "langfuse" and tracer.enabled),
        "langfuse_host": settings.langfuse_host,
        "observability_mode": info.get("mode"),
        "observability_effective_mode": info.get("effective_mode"),
        "observability_provider": info.get("provider"),
        "observability_degraded": bool(info.get("degraded")),
        "observability_degraded_reason": info.get("degraded_reason"),
        "langfuse_auth_checked": bool(info.get("auth_checked")),
        "local_trace_enabled": bool(info.get("local_trace_enabled")),
        "auth_required": True,
        "ui": "/ui/" if _DIST_DIR.exists() else None,
    }