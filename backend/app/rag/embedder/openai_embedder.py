from __future__ import annotations

import hashlib
import logging
import math
import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from urllib.parse import urlparse

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class BaseEmbedder(ABC):
    """Abstract embedding interface."""

    @property
    @abstractmethod
    def dimension(self) -> int:
        """Expected embedding vector dimension."""

    @abstractmethod
    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a sequence of text strings into float vectors."""

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""
        vectors = self.embed_texts([text])
        if not vectors:
            raise ValueError("Failed to generate embedding for query text.")
        return vectors[0]


class OpenAIEmbedder(BaseEmbedder):
    """OpenAI-compatible Embedding client (DashScope / DeepSeek / OpenAI / Ollama)."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        batch_size: int | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        send_dimensions: bool = True,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.embedding_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.embedding_api_key
        self.model = model or settings.embedding_model
        self._dimensions = dimensions if dimensions is not None else settings.embedding_dim
        self.batch_size = max(1, batch_size or settings.embedding_batch_size)
        self.timeout_seconds = timeout_seconds or settings.embedding_timeout_seconds
        self.max_retries = max(1, max_retries or settings.embedding_max_retries)
        self._send_dimensions = send_dimensions

        effective_api_key = self.api_key.strip()
        if not effective_api_key:
            if self._is_local_endpoint(self.base_url):
                effective_api_key = "ollama"
            else:
                raise ValueError(
                    "EMBEDDING_API_KEY is empty. Please set EMBEDDING_API_KEY in `.env` "
                    "or use a local OpenAI-compatible endpoint (e.g. Ollama)."
                )

        self._client = OpenAI(
            api_key=effective_api_key,
            base_url=self.base_url,
            timeout=self.timeout_seconds,
            max_retries=0,  # Managed explicitly below for clearer retry behavior
        )

    @property
    def dimension(self) -> int:
        return self._dimensions

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []

        cleaned_inputs = [t.strip() if t and t.strip() else " " for t in texts]
        all_vectors: list[list[float]] = []

        for start in range(0, len(cleaned_inputs), self.batch_size):
            batch = cleaned_inputs[start : start + self.batch_size]
            batch_vectors = self._embed_batch_with_retry(batch)
            all_vectors.extend(batch_vectors)

        if all_vectors:
            self._dimensions = len(all_vectors[0])
        return all_vectors

    def _embed_batch_with_retry(self, batch: list[str]) -> list[list[float]]:
        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                return self._call_api(batch)
            except BadRequestError as exc:
                # Some OpenAI-compatible servers (e.g., Ollama) reject the `dimensions` param.
                if self._send_dimensions and "dimension" in str(exc).lower():
                    logger.warning(
                        "Embedding provider rejected `dimensions` parameter; retrying without it."
                    )
                    self._send_dimensions = False
                    return self._call_api(batch)
                raise
            except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = min(10.0, 1.5 * (2 ** (attempt - 1)))
                    logger.warning(
                        "Embedding request failed (attempt %d/%d): %s. Retrying in %.1fs...",
                        attempt,
                        self.max_retries,
                        exc,
                        delay,
                    )
                    time.sleep(delay)
            except APIStatusError as exc:
                last_error = exc
                if exc.status_code >= 500 and attempt < self.max_retries:
                    delay = min(10.0, 1.5 * (2 ** (attempt - 1)))
                    logger.warning(
                        "Embedding server error %d (attempt %d/%d). Retrying in %.1fs...",
                        exc.status_code,
                        attempt,
                        self.max_retries,
                        delay,
                    )
                    time.sleep(delay)
                else:
                    raise

        raise RuntimeError(
            f"Embedding request failed after {self.max_retries} attempts: {last_error}"
        ) from last_error

    def _call_api(self, batch: list[str]) -> list[list[float]]:
        kwargs: dict[str, object] = {
            "model": self.model,
            "input": batch,
            "encoding_format": "float",
        }
        if self._send_dimensions and self._dimensions > 0:
            kwargs["dimensions"] = self._dimensions

        response = self._client.embeddings.create(**kwargs)
        ordered = sorted(response.data, key=lambda item: item.index)
        vectors = [list(item.embedding) for item in ordered]
        if len(vectors) != len(batch):
            raise RuntimeError(
                f"Embedding count mismatch: sent {len(batch)} texts, got {len(vectors)} vectors."
            )
        return vectors

    @staticmethod
    def _is_local_endpoint(url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


class MockHashEmbedder(BaseEmbedder):
    """Deterministic unit-vector embedder for offline unit tests and smoke runs."""

    def __init__(self, dimensions: int = 1024) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be a positive integer.")
        self._dimensions = dimensions

    @property
    def dimension(self) -> int:
        return self._dimensions

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._hash_to_vector(text) for text in texts]

    def _hash_to_vector(self, text: str) -> list[float]:
        vec = [0.0] * self._dimensions
        normalized = text.strip().lower() or "empty"
        # Use overlapping character 2-grams/3-grams so semantically similar texts share overlap
        tokens: list[str] = []
        for n in (2, 3):
            if len(normalized) >= n:
                tokens.extend(normalized[i : i + n] for i in range(len(normalized) - n + 1))
        if not tokens:
            tokens = [normalized]

        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "little") % self._dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign

        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]
