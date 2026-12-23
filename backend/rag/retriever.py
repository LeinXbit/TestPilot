from __future__ import annotations

import re
from dataclasses import asdict, dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import KbChunk
from backend.rag.embedding import EmbeddingClient

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z0-9_]+", re.IGNORECASE)


@dataclass
class RetrievedChunk:
    chunk_key: str
    heading: str
    content: str
    score: float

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


class Retriever:
    def __init__(self, session: Session, settings: Settings | None = None, embedding_client: EmbeddingClient | None = None):
        self.session = session
        self.settings = settings or get_settings()
        self.embedding_client = embedding_client or EmbeddingClient(self.settings)

    def _vector_search(self, query: str, chunks: list[KbChunk], top_k: int) -> list[RetrievedChunk] | None:
        embedded = [c for c in chunks if c.embedding]
        if not embedded or not self.embedding_client.enabled:
            return None
        query_vectors = self.embedding_client.embed([query])
        if not query_vectors:
            return None
        query_vec = np.asarray(query_vectors[0], dtype=np.float32)
        q_norm = float(np.linalg.norm(query_vec)) or 1.0
        scored: list[RetrievedChunk] = []
        for chunk in embedded:
            vec = np.frombuffer(chunk.embedding, dtype=np.float32)
            if vec.shape != query_vec.shape:
                continue
            score = float(np.dot(query_vec, vec) / (q_norm * (float(np.linalg.norm(vec)) or 1.0)))
            if score >= self.settings.rag_min_score:
                scored.append(RetrievedChunk(chunk.chunk_key, chunk.heading, chunk.content, round(score, 4)))
        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:top_k]

    def search(self, query: str, top_k: int | None = None) -> list[RetrievedChunk]:
        top_k = top_k or self.settings.rag_top_k
        chunks = list(self.session.scalars(select(KbChunk).order_by(KbChunk.id)).all())
        if not chunks:
            return []

        vector_hits = self._vector_search(query, chunks, top_k)
        if vector_hits:
            return vector_hits

        # Keyword fallback (also used when no embedding key is configured).
        scored = []
        for chunk in chunks:
            text = f"{chunk.heading}\n{chunk.content}"
            score = keyword_score(query, text)
            if score > 0:
                scored.append(RetrievedChunk(chunk.chunk_key, chunk.heading, chunk.content, round(score, 4)))
        scored.sort(key=lambda item: (item.score, len(item.content)), reverse=True)
        return scored[:top_k]