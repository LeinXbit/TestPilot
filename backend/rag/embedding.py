from __future__ import annotations

import hashlib
import logging
import math
import re
from collections import Counter

import numpy as np

from backend.config import Settings, get_settings

logger = logging.getLogger(__name__)
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-zA-Z0-9_]+")


def local_features(text: str) -> list[str]:
    """Word + CJK unigram/bigram features for dependency-free lexical embeddings."""
    features: list[str] = []
    for run in _CJK_RUN.findall(text or ""):
        for ch in run:
            features.append("c1:" + ch)
        for i in range(len(run) - 1):
            features.append("c2:" + run[i:i + 2])
    for word in _WORD.findall((text or "").lower()):
        if len(word) > 1:
            features.append("w:" + word)
    return features


def hash_embedding(text: str, dim: int = 384) -> list[float]:
    """Deterministic feature-hashing embedding (normalized), used as local baseline."""
    vector = np.zeros(dim, dtype=np.float32)
    counts = Counter(local_features(text))
    for feature, count in counts.items():
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[bucket] += sign * (1.0 + math.log1p(count))
    norm = float(np.linalg.norm(vector))
    if norm > 0:
        vector /= norm
    return vector.astype(float).tolist()


class EmbeddingClient:
    """Embedding provider adapter.

    ``local`` uses dependency-free hashing embeddings (always available).
    ``openai`` uses an OpenAI-compatible endpoint and falls back to local on failure.
    """

    def __init__(self, settings: Settings | None = None, force_local: bool = False) -> None:
        self.settings = settings or get_settings()
        self.force_local = force_local
        self.provider = "local" if force_local or self.settings.embedding_provider == "local" else "openai"

    @property
    def enabled(self) -> bool:
        return True

    @property
    def dim(self) -> int:
        return int(self.settings.embedding_dim)

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not texts:
            return []
        if self.provider == "openai" and self.settings.embedding_api_key.strip():
            remote = self._embed_openai(texts)
            if remote:
                return remote
        return [hash_embedding(text, self.dim) for text in texts]

    def _embed_openai(self, texts: list[str]) -> list[list[float]] | None:
        try:
            from openai import OpenAI

            client = OpenAI(
                api_key=self.settings.embedding_api_key,
                base_url=self.settings.embedding_base_url,
                timeout=30.0,
                max_retries=1,
            )
            response = client.embeddings.create(model=self.settings.embedding_model, input=texts)
            vectors = [list(item.embedding) for item in response.data]
            if len(vectors) != len(texts):
                logger.warning("Embedding count mismatch: expected %d, got %d", len(texts), len(vectors))
                return None
            return vectors
        except Exception as exc:  # noqa: BLE001 - fallback is expected behaviour
            logger.warning("Embedding API failed, falling back to local hash embeddings: %s", exc)
            return None