"""OpenAI-compatible query embedding adapter."""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

from openai import OpenAI


class OpenAIQueryEmbedder:
    """Create query vectors with an OpenAI-compatible embedding endpoint."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        model: str | None = None,
    ) -> None:
        self.client = client or OpenAI(
            api_key=os.getenv("EMBEDDING_API_KEY") or "not-configured",
            base_url=os.getenv("EMBEDDING_BASE_URL") or None,
        )
        self.model = model or os.getenv("EMBEDDING_MODEL", "text-embedding-v3")

    def __call__(self, text: str) -> Sequence[float]:
        response = self.client.embeddings.create(model=self.model, input=text)
        return response.data[0].embedding
