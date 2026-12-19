"""Pluggable Embedder implementations (OpenAI-compatible and deterministic local)."""

from __future__ import annotations

import hashlib
import re
from typing import Any

import httpx
import numpy as np

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class OpenAICompatibleEmbedder:
    """Async embedder calling any OpenAI-compatible `/embeddings` endpoint."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "text-embedding-3-small",
        base_url: str = "https://api.openai.com/v1",
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._external_client = client

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Generate embedding vectors for `texts` via `/embeddings`."""
        if not texts:
            return []

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "input": texts,
        }
        url = f"{self.base_url}/embeddings"

        if self._external_client is not None:
            response = await self._external_client.post(
                url, headers=headers, json=payload, timeout=self.timeout_seconds
            )
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(url, headers=headers, json=payload)

        response.raise_for_status()
        body = response.json()
        data = sorted(body["data"], key=lambda item: item.get("index", 0))
        return [list(map(float, entry["embedding"])) for entry in data]


class DeterministicLocalEmbedder:
    """Offline, deterministic hashed-feature embedder for testing and fallback."""

    def __init__(self, dimensions: int = 256) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        self.dimensions = dimensions

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return L2-normalized deterministic vectors derived from text tokens."""
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        vec = np.zeros(self.dimensions, dtype=np.float64)
        tokens = _TOKEN_RE.findall(text.lower())
        if not tokens:
            return vec.tolist()

        features = list(tokens)
        features.extend(
            f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)
        )

        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign

        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= norm
        return vec.tolist()
