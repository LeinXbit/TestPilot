from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import KbChunk, KbDocument
from backend.rag.embedding import EmbeddingClient
from backend.rag.loader import chunk_markdown


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ingest_knowledge(
    session: Session,
    settings: Settings | None = None,
    embedding_client: EmbeddingClient | None = None,
    force: bool = False,
) -> dict[str, int]:
    """Index knowledge_base/*.md. Unchanged documents are skipped (idempotent)."""
    settings = settings or get_settings()
    embedding_client = embedding_client or EmbeddingClient(settings)
    knowledge_dir = Path(settings.knowledge_dir)
    stats = {"documents": 0, "skipped": 0, "chunks": 0, "embedded_chunks": 0}

    if not knowledge_dir.exists():
        return stats

    for path in sorted(knowledge_dir.rglob("*.md")):
        rel_name = path.relative_to(knowledge_dir).as_posix()
        content = path.read_text(encoding="utf-8")
        digest = _sha256(content)
        existing = session.scalar(select(KbDocument).where(KbDocument.name == rel_name))

        if existing and existing.sha256 == digest and not force:
            existing_chunks = session.scalars(select(KbChunk).where(KbChunk.doc_id == existing.id)).all()
            needs_embedding = embedding_client.enabled and any(c.embedding is None for c in existing_chunks)
            if not needs_embedding:
                stats["skipped"] += 1
                continue
            vectors = embedding_client.embed([c.content for c in existing_chunks]) or []
            for chunk, vec in zip(existing_chunks, vectors):
                chunk.embedding = _to_blob(vec)
                chunk.dim = len(vec)
                stats["embedded_chunks"] += 1
            stats["documents"] += 1
            continue

        if existing:
            session.execute(delete(KbChunk).where(KbChunk.doc_id == existing.id))
            session.delete(existing)
            session.flush()

        document = KbDocument(name=rel_name, source_path=str(path), sha256=digest)
        session.add(document)
        session.flush()

        drafts = chunk_markdown(content)
        vectors: list[list[float]] | None = None
        if embedding_client.enabled and drafts:
            vectors = embedding_client.embed([f"{d.heading}\n{d.content}" for d in drafts])

        chunk_prefix = rel_name[:-3].replace("/", "-") if rel_name.endswith(".md") else rel_name.replace("/", "-")
        for index, draft in enumerate(drafts):
            embedding_blob = None
            dim = None
            if vectors and index < len(vectors):
                embedding_blob = _to_blob(vectors[index])
                dim = len(vectors[index])
                stats["embedded_chunks"] += 1
            session.add(
                KbChunk(
                    doc_id=document.id,
                    chunk_key=f"{chunk_prefix}#chunk-{index}",
                    chunk_index=index,
                    heading=draft.heading,
                    content=draft.content,
                    embedding=embedding_blob,
                    dim=dim,
                )
            )
            stats["chunks"] += 1
        stats["documents"] += 1
        session.flush()

    return stats


def _to_blob(vector: list[float]) -> bytes:
    import numpy as np

    return np.asarray(vector, dtype=np.float32).tobytes()


def ensure_kb_indexed(settings: Settings | None = None) -> dict[str, int]:
    """Called at startup / before a workflow run. Safe to call repeatedly."""
    from backend.database.session import session_scope

    with session_scope() as session:
        return ingest_knowledge(session, settings=settings)