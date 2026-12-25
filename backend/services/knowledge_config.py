"""Writable Knowledge Base management: add, delete and rebuild index."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select

from backend.config import Settings, get_settings
from backend.database.models import KbChunk, KbDocument
from backend.database.session import session_scope
from backend.rag.ingest import ensure_kb_indexed

_SAFE_NAME = re.compile(r"[^\w\u4e00-\u9fff-]+")


class KnowledgeCreateInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=500_000)
    scope: str = Field(default="", max_length=60, description="可选目标范围标识，用于按范围检索")


def _slug(title: str) -> str:
    normalized = unicodedata.normalize("NFKC", title).strip()
    value = _SAFE_NAME.sub("-", normalized).strip("-")
    return value[:80] or "document"


def _custom_dir(settings: Settings) -> Path:
    return Path(settings.knowledge_dir) / "custom"


def create_knowledge_document(payload: KnowledgeCreateInput, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    title = payload.title.strip()
    content = payload.content.strip()
    if not title:
        raise ValueError("知识标题不能为空")
    if not content:
        raise ValueError("知识内容不能为空")
    target_dir = _custom_dir(settings)
    target_dir.mkdir(parents=True, exist_ok=True)
    base_slug = _slug(title)
    if payload.scope.strip():
        scope_slug = _slug(payload.scope.strip())
        base_slug = f"{scope_slug}-{base_slug}"
    rel_name = f"custom/{base_slug}.md"
    with session_scope() as session:
        exists = session.scalar(select(KbDocument).where(KbDocument.name == rel_name))
        if exists is not None:
            raise ValueError(f"知识文档「{title}」已存在，请更换标题或先删除旧文档")
    markdown = content if content.lstrip().startswith("#") else f"# {title}\n\n{content}"
    path = Path(settings.knowledge_dir) / rel_name
    path.write_text(markdown, encoding="utf-8")
    stats = ensure_kb_indexed(settings)
    with session_scope() as session:
        doc = session.scalar(select(KbDocument).where(KbDocument.name == rel_name))
        if doc is None:
            # Ingestion failed to index the freshly written file; remove it to avoid orphans.
            path.unlink(missing_ok=True)
            raise ValueError("知识文档写入成功但索引失败，请检查知识库配置后重试")
        doc_id = doc.id
    return {
        "status": "ok",
        "document": {"id": doc_id, "name": rel_name, "title": title, "chunks": 0, "editable": True},
        "stats": stats,
    }


def delete_knowledge_document(doc_id: int, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    custom_root = _custom_dir(settings).resolve()
    with session_scope() as session:
        doc = session.get(KbDocument, doc_id)
        if doc is None:
            raise KeyError(doc_id)
        if not str(doc.name).startswith("custom/"):
            raise ValueError("内置示例知识为只读，不能删除；可删除自己添加的知识文档")
        source = Path(doc.source_path).resolve()
        if custom_root not in source.parents:
            raise ValueError("知识文档源文件不在可管理目录中，拒绝删除")
        chunks_deleted = session.execute(delete(KbChunk).where(KbChunk.doc_id == doc_id)).rowcount or 0
        name = doc.name
        session.delete(doc)
    try:
        source.unlink(missing_ok=True)
    except OSError:
        pass
    return {"status": "ok", "deleted": True, "id": doc_id, "name": name, "chunks_removed": int(chunks_deleted)}


def reindex_knowledge(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        from backend.rag.embedding import EmbeddingClient
        from backend.rag.ingest import ingest_knowledge

        stats = ingest_knowledge(session, settings=settings, embedding_client=EmbeddingClient(settings), force=True)
    return {"status": "ok", **stats}