"""Department-filtered hybrid retrieval (dense + BM25) with RRF fusion."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from qdrant_client import QdrantClient, models


@dataclass(slots=True)
class RetrievedChunk:
    """A Qdrant chunk returned by retrieval, with its source metadata."""

    id: str
    content: str
    document_title: str
    score: float = 0.0
    payload: dict[str, Any] = field(default_factory=dict)


class Reranker(Protocol):
    """Optional reranker, e.g. a BGE-Reranker adapter."""

    def rerank(self, query: str, chunks: Sequence[RetrievedChunk]) -> Sequence[RetrievedChunk]: ...


def department_filter(user_dept_ids: Iterable[int]) -> models.Filter | None:
    """Build the mandatory Qdrant pre-filter; empty department sets fail closed."""
    ids = sorted({int(dept_id) for dept_id in user_dept_ids})
    if not ids:
        return None
    return models.Filter(
        must=[models.FieldCondition(key="allowed_depts", match=models.MatchAny(any=ids))]
    )


def _tokens(text: str) -> list[str]:
    """Tokenize Latin words and Chinese text without requiring a model download.

    Jieba can be plugged in by replacing this function. Chinese unigrams and
    bigrams keep BM25 useful for Chinese queries while preserving exact words.
    """
    tokens: list[str] = []
    for part in re.findall(r"[\u3400-\u9fff]+|[a-zA-Z0-9_]+", text.lower()):
        if re.fullmatch(r"[\u3400-\u9fff]+", part):
            tokens.extend(part)
            tokens.extend(part[i : i + 2] for i in range(len(part) - 1))
        else:
            tokens.append(part)
    return tokens


def _bm25_scores(query: str, chunks: Sequence[RetrievedChunk]) -> list[tuple[int, float]]:
    query_terms = _tokens(query)
    if not query_terms or not chunks:
        return []
    documents = [_tokens(chunk.content) for chunk in chunks]
    lengths = [len(doc) for doc in documents]
    average_length = sum(lengths) / len(lengths) if lengths else 0.0
    document_frequency: Counter[str] = Counter()
    for tokens in documents:
        document_frequency.update(set(tokens))
    n_documents = len(documents)
    k1, b = 1.5, 0.75
    results: list[tuple[int, float]] = []
    for index, tokens in enumerate(documents):
        frequencies = Counter(tokens)
        score = 0.0
        for term in query_terms:
            frequency = frequencies.get(term, 0)
            if frequency == 0:
                continue
            df = document_frequency[term]
            inverse_document_frequency = math.log(1 + (n_documents - df + 0.5) / (df + 0.5))
            denominator = frequency + k1 * (1 - b + b * lengths[index] / (average_length or 1))
            score += inverse_document_frequency * frequency * (k1 + 1) / denominator
        if score > 0:
            results.append((index, score))
    return sorted(results, key=lambda item: item[1], reverse=True)


def _point_to_chunk(point: Any) -> RetrievedChunk:
    payload = dict(getattr(point, "payload", None) or {})
    return RetrievedChunk(
        id=str(point.id),
        content=str(payload.get("content") or payload.get("text") or ""),
        document_title=str(
            payload.get("document_title")
            or payload.get("title")
            or payload.get("filename")
            or "未命名文档"
        ),
        score=float(getattr(point, "score", 0.0) or 0.0),
        payload=payload,
    )


class HybridRetriever:
    """Run ACL-filtered dense and BM25 retrieval, then fuse with reciprocal ranks.

    The BM25 corpus is paged from Qdrant using the same ACL filter as dense
    retrieval. This keeps keyword search pre-filtered too, including before any
    local ranking takes place. For large installations, this provider can be
    replaced with a permission-filtered lexical index behind the same interface.
    """

    def __init__(
        self,
        client: QdrantClient,
        embed_query: Callable[[str], Sequence[float]],
        collection_name: str = "feidoc_chunks",
        *,
        reranker: Reranker | Callable[[str, Sequence[RetrievedChunk]], Sequence[RetrievedChunk]] | None = None,
        dense_vector_name: str = "dense",
        rrf_k: int = 60,
        bm25_corpus_limit: int = 10_000,
        bm25_page_size: int = 256,
    ) -> None:
        self.client = client
        self.embed_query = embed_query
        self.collection_name = collection_name
        self.reranker = reranker
        self.dense_vector_name = dense_vector_name
        self.rrf_k = rrf_k
        self.bm25_corpus_limit = bm25_corpus_limit
        self.bm25_page_size = bm25_page_size

    def _resolve_dense_vector_name(self) -> str | None:
        """Use named dense vector when configured, or default unnamed vector for single-vector collections."""
        get_collection = getattr(self.client, "get_collection", None)
        if not callable(get_collection):
            return self.dense_vector_name
        try:
            info = get_collection(self.collection_name)
            vectors = info.config.params.vectors
            return self.dense_vector_name if isinstance(vectors, dict) else None
        except Exception:
            return self.dense_vector_name

    def retrieve(self, query: str, user_dept_ids: Iterable[int], top_k: int = 5) -> list[RetrievedChunk]:
        allowed_depts = {int(dept_id) for dept_id in user_dept_ids}
        dept_filter = department_filter(allowed_depts)
        if dept_filter is None or not query.strip() or top_k <= 0:
            return []

        # Both retrieval paths receive this filter. Never fall back to an
        # unfiltered request if the client or a backend call fails.
        query_kwargs: dict[str, Any] = {
            "collection_name": self.collection_name,
            "query": list(self.embed_query(query)),
            "query_filter": dept_filter,
            "limit": max(top_k * 4, top_k),
            "with_payload": True,
        }
        using = self._resolve_dense_vector_name()
        if using is not None:
            query_kwargs["using"] = using

        dense_points = self.client.query_points(**query_kwargs).points
        dense_chunks = [
            chunk
            for chunk in (_point_to_chunk(point) for point in dense_points)
            if allowed_depts.intersection(chunk.payload.get("allowed_depts") or [])
        ]
        lexical_chunks = self._filtered_bm25_corpus(dept_filter, allowed_depts)
        lexical_ranked = _bm25_scores(query, lexical_chunks)[: max(top_k * 4, top_k)]

        # Keep one canonical chunk per point ID; scores only influence rank in
        # their respective channels, not cross-channel scale.
        fused: dict[str, tuple[RetrievedChunk, float]] = {}
        for ranked in (dense_chunks, [lexical_chunks[index] for index, _ in lexical_ranked]):
            for rank, chunk in enumerate(ranked, start=1):
                current = fused.get(chunk.id)
                fused[chunk.id] = (chunk, (current[1] if current else 0.0) + 1.0 / (self.rrf_k + rank))
        results = [chunk for chunk, _ in sorted(fused.values(), key=lambda item: item[1], reverse=True)]
        for chunk in results:
            chunk.score = fused[chunk.id][1]

        if self.reranker is not None and results:
            authorized_chunks = {chunk.id: chunk for chunk in results}
            rerank = getattr(self.reranker, "rerank", self.reranker)
            reranked = rerank(query, results)
            # A reranker may reorder existing candidates, but cannot introduce
            # new chunks or replace their trusted Qdrant payload/content.
            reranked_ids = dict.fromkeys(
                chunk.id for chunk in reranked if getattr(chunk, "id", None) in authorized_chunks
            )
            results = [authorized_chunks[chunk_id] for chunk_id in reranked_ids]
        return results[:top_k]

    def _filtered_bm25_corpus(
        self,
        dept_filter: models.Filter,
        allowed_depts: set[int],
    ) -> list[RetrievedChunk]:
        chunks: list[RetrievedChunk] = []
        offset: Any = None
        while len(chunks) < self.bm25_corpus_limit:
            points, next_offset = self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=dept_filter,
                limit=min(self.bm25_page_size, self.bm25_corpus_limit - len(chunks)),
                offset=offset,
                with_payload=[
                    "content",
                    "text",
                    "document_title",
                    "title",
                    "filename",
                    "allowed_depts",
                    "doc_id",
                    "document_id",
                    "page_number",
                    "chunk_index",
                ],
                with_vectors=False,
            )
            chunks.extend(
                chunk
                for chunk in (_point_to_chunk(point) for point in points)
                if allowed_depts.intersection(chunk.payload.get("allowed_depts") or [])
            )
            if next_offset is None or not points:
                break
            offset = next_offset
        return chunks


_default_retriever: HybridRetriever | None = None


def configure_retriever(retriever: HybridRetriever) -> None:
    """Set the process default used by the convenience retrieve function."""
    global _default_retriever
    _default_retriever = retriever


def retrieve(query: str, user_dept_ids: Iterable[int], top_k: int = 5) -> list[RetrievedChunk]:
    """Retrieve authorized chunks using the configured hybrid retriever."""
    if _default_retriever is None:
        raise RuntimeError("Retriever is not configured")
    return _default_retriever.retrieve(query, user_dept_ids, top_k=top_k)
