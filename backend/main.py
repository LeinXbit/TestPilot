from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import documents, tasks
from backend.config import get_settings
from backend.database.session import init_db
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
    yield


app = FastAPI(
    title="TestPilot API",
    version="0.1.0",
    description="Multi-Agent intelligent API testing and quality analysis platform",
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


@app.get("/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "llm_mode": settings.llm_mode,
        "llm_configured": settings.llm_mode == "offline" or bool(settings.llm_api_key and settings.llm_api_key != "sk-xxx"),
        "embedding_configured": bool(settings.embedding_api_key),
        "mock_api_base_url": settings.mock_api_base_url,
    }