from __future__ import annotations

import re
from dataclasses import asdict, dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import KbChunk, KbDocument
from backend.rag.embedding import EmbeddingClient

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z0-9_]+", re.IGNORECASE)


@dataclass
class RetrievedChunk:
    chunk_key: str
    heading: str
    content: str
    score: float
    method: str = "hybrid"
    doc_name: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _query_terms(query: str) -> set[str]:
    terms: set[str] = set()
    for run in _CJK_RUN.findall(query):
        if len(run) == 1:
            terms.add(run)
        for i in range(len(run) - 1):
            terms.add(run[i:i + 2])
    for word in _WORD.findall(query):
        terms.add(word.lower())
    return terms


def keyword_score(query: str, content: str) -> float:
    terms = _query_terms(query)
    if not terms:
        return 0.0
    lowered = content.lower()
    matched = sum(1 for term in terms if term in lowered)
    return matched / len(terms)


def _scope_slug(scope: str) -> str:
    import unicodedata

    normalized = unicodedata.normalize("NFKC", str(scope or "")).strip()
    return re.sub(r"[^\w\u4e00-\u9fff-]+", "-", normalized).strip("-").lower()


def _scope_matches(doc_name: str, scope: str | None) -> bool:
    if not scope or scope in {"all", "auto"}:
        return True
    name = doc_name.lower()
    if "test_standard" in name or name.startswith("common"):
        return True
    if scope == "gin_vue_admin":
        return "gin_vue" in name or "gva" in name or "gin-vue" in name
    if scope == "mock_shop":
        return "order_" in name or "mock" in name or "shop" in name
    if scope.lower() in name:
        return True
    slug = _scope_slug(scope)
    if not slug:
        return False
    basename = name.replace("\\", "/").rsplit("/", 1)[-1]
    # Custom target scopes are materialised as custom/<slug>-<title>.md or <slug>-<title>.md.
    return (
        f"custom/{slug}-" in name
        or basename.startswith(f"{slug}-")
        or basename.startswith(f"{slug}_")
        or basename == f"{slug}.md"
    )


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom else 0.0


class Retriever:
    """Hybrid retriever: local/Qdrant-ready vector store + lexical BM25-like scoring.

    The interface `search(query, top_k, scope)` is intentionally small so Milvus /
    Chroma / Qdrant adapters can be swapped in without touching agent code.
    """

    def __init__(self, session: Session, settings: Settings | None = None, embedding_client: EmbeddingClient | None = None):
        self.session = session
        self.settings = settings or get_settings()
        self.embedding_client = embedding_client or EmbeddingClient(self.settings)

    def _load_chunks(self, scope: str | None) -> list[tuple[KbChunk, str]]:
        rows = self.session.execute(
            select(KbChunk, KbDocument.name).join(KbDocument, KbChunk.doc_id == KbDocument.id).order_by(KbChunk.id)
        ).all()
        return [(chunk, name) for chunk, name in rows if _scope_matches(name, scope)]

    def _hybrid_scores(self, query: str, rows: list[tuple[KbChunk, str]]) -> list[tuple[KbChunk, str, float, float, float]]:
        query_vec = None
        query_vectors = self.embedding_client.embed([query])
        if query_vectors:
            query_vec = np.asarray(query_vectors[0], dtype=np.float32)
        scored = []
        for chunk, doc_name in rows:
            lexical = keyword_score(query, f"{chunk.heading}\n{chunk.content}")
            semantic = 0.0
            if query_vec is not None and chunk.embedding:
                vec = np.frombuffer(chunk.embedding, dtype=np.float32)
                semantic = max(0.0, _cosine(query_vec, vec))
            combined = 0.6 * lexical + 0.4 * semantic
            scored.append((chunk, doc_name, combined, lexical, semantic))
        return scored

    def search(self, query: str, top_k: int | None = None, scope: str | None = None) -> list[RetrievedChunk]:
        top_k = top_k or self.settings.rag_top_k
        rows = self._load_chunks(scope)
        if not rows:
            return []
        scored = self._hybrid_scores(query, rows)
        scored.sort(key=lambda item: (item[2], item[3], -len(item[0].content)), reverse=True)
        hits: list[RetrievedChunk] = []
        for chunk, doc_name, combined, lexical, semantic in scored:
            if combined < self.settings.rag_min_score and len(hits) > 0:
                continue
            if combined <= 0:
                continue
            hits.append(
                RetrievedChunk(
                    chunk_key=chunk.chunk_key,
                    heading=chunk.heading,
                    content=chunk.content,
                    score=round(combined, 4),
                    method=f"hybrid(lex={lexical:.2f},vec={semantic:.2f})",
                    doc_name=doc_name,
                )
            )
            if len(hits) >= top_k:
                break
        if not hits:
            # Last-resort lexical fallback ensures the workflow has something to grade.
            fallback = [c for c in scored if c[3] > 0][:top_k]
            hits = [
                RetrievedChunk(
                    chunk_key=chunk.chunk_key,
                    heading=chunk.heading,
                    content=chunk.content,
                    score=round(lexical, 4),
                    method="lexical",
                    doc_name=doc_name,
                )
                for chunk, doc_name, _combined, lexical, _semantic in fallback
            ]
        return hits