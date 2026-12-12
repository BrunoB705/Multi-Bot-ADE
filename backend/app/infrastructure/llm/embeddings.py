from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import Any

import httpx

from app.core.config import Settings
from app.core.network import resolve_container_url_for_host

logger = logging.getLogger(__name__)


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Calcula la similitud coseno en Python puro (tolerante a vectores vacíos o distintos)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b, strict=True):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        norm_a += fx * fx
        norm_b += fy * fy
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


class EmbeddingClient:
    """Cliente OpenAI-compatible para embeddings con degradación limpia a `None`."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = http_transport

    @property
    def is_configured(self) -> bool:
        return bool(
            self._settings.embedding_base_url.strip() and self._settings.embedding_model.strip()
        )

    async def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        if not self.is_configured or not texts:
            return None
        base = resolve_container_url_for_host(self._settings.embedding_base_url.strip()).rstrip("/")
        url = base if base.endswith("/embeddings") else f"{base}/embeddings"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        api_key = self._settings.embedding_api_key.strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        kwargs: dict[str, Any] = {"timeout": 20.0}
        if self._transport is not None:
            kwargs["transport"] = self._transport

        try:
            async with httpx.AsyncClient(**kwargs) as client:
                resp = await client.post(
                    url,
                    headers=headers,
                    json={
                        "model": self._settings.embedding_model.strip(),
                        "input": [t[:8000] for t in texts],
                    },
                )
                resp.raise_for_status()
                body = resp.json()
        except Exception:
            logger.debug("embedding_request_failed_fallback_to_lexical", exc_info=True)
            return None

        data = body.get("data")
        if not isinstance(data, list) or len(data) != len(texts):
            return None
        vectors: list[list[float]] = []
        for item in sorted(data, key=lambda d: int(d.get("index", 0))):
            vec = item.get("embedding")
            if not isinstance(vec, list) or not vec:
                return None
            vectors.append([float(v) for v in vec])
        return vectors
