from __future__ import annotations

import logging

from backend.config import Settings, get_settings

logger = logging.getLogger(__name__)


class EmbeddingClient:
    """OpenAI-compatible embedding client.

    Disabled automatically in offline mode or when no embedding API key is configured.
    Callers must handle ``None`` by falling back to keyword retrieval.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.enabled = bool(self.settings.embedding_api_key) and self.settings.llm_mode != "offline"

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.enabled or not texts:
            return None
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
            logger.warning("Embedding API failed, falling back to keyword retrieval: %s", exc)
            return None