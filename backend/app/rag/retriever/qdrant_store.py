from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

from app.core.config import get_settings
from app.rag.chunker.text_splitter import TextChunk

logger = logging.getLogger(__name__)


def normalize_allowed_depts(allowed_depts: Sequence[str | int]) -> list[str]:
    """Normalize department IDs into a deduplicated, non-empty list of strings."""
    if not allowed_depts:
        raise ValueError("allowed_depts must not be empty; every chunk requires department scope.")

    normalized: list[str] = []
    seen: set[str] = set()
    for dept in allowed_depts:
        dept_str = str(dept).strip()
        if dept_str and dept_str not in seen:
            seen.add(dept_str)
            normalized.append(dept_str)

    if not normalized:
        raise ValueError("allowed_depts contains no valid department IDs.")
    return normalized


def _serialize_allowed_depts(allowed_depts: Sequence[str | int]) -> list[int] | list[str]:
    """Preserve integer department IDs for PG-backed ACL filtering; keep strings for code-based IDs."""
    normalized = normalize_allowed_depts(allowed_depts)
    if all(isinstance(d, int) and not isinstance(d, bool) for d in allowed_depts):
        return sorted({int(d) for d in allowed_depts})
    return normalized


class QdrantVectorStore:
    """Qdrant vector store enforcing department permission payload and Pre-filtering."""

    def __init__(
        self,
        *,
        client: QdrantClient | None = None,
        host: str | None = None,
        port: int | None = None,
        api_key: str | None = None,
        collection_name: str | None = None,
        in_memory: bool = False,
    ) -> None:
        settings = get_settings()
        self.collection_name = collection_name or settings.qdrant_collection
        self._is_local = in_memory

        if client is not None:
            self.client = client
            self._is_local = type(getattr(client, "_client", None)).__name__ == "QdrantLocal"
        elif in_memory:
            self.client = QdrantClient(":memory:")
        else:
            effective_host = host or settings.qdrant_host
            effective_port = port or settings.qdrant_http_port
            effective_api_key = (
                api_key if api_key is not None else settings.qdrant_api_key
            ).strip() or None
            self.client = QdrantClient(
                host=effective_host,
                port=effective_port,
                api_key=effective_api_key,
            )

    def ensure_collection(
        self,
        vector_size: int,
        *,
        allowed_depts_is_int: bool = False,
    ) -> None:
        """Create the collection and mandatory payload indexes if not already present."""
        if not self.client.collection_exists(self.collection_name):
            logger.info(
                "Creating Qdrant collection '%s' (dim=%d, distance=COSINE)",
                self.collection_name,
                vector_size,
            )
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
            )
        else:
            info = self.client.get_collection(self.collection_name)
            existing_vectors = info.config.params.vectors
            existing_size = getattr(existing_vectors, "size", None)
            if existing_size is not None and existing_size != vector_size:
                raise ValueError(
                    f"Qdrant collection '{self.collection_name}' expects vector dimension "
                    f"{existing_size}, but received embeddings of dimension {vector_size}."
                )

        # Ensure payload indexes on server Qdrant for Pre-filtering & doc lifecycle ops
        if not self._is_local:
            dept_schema = (
                PayloadSchemaType.INTEGER if allowed_depts_is_int else PayloadSchemaType.KEYWORD
            )
            self.client.create_payload_index(
                collection_name=self.collection_name,
                field_name="allowed_depts",
                field_schema=dept_schema,
                wait=True,
            )
            self.client.create_payload_index(
                collection_name=self.collection_name,
                field_name="doc_id",
                field_schema=PayloadSchemaType.KEYWORD,
                wait=True,
            )

    def upsert_chunks(
        self,
        chunks: Sequence[TextChunk],
        vectors: Sequence[list[float]],
        *,
        doc_id: str,
        filename: str,
        allowed_depts: Sequence[str | int],
        batch_size: int = 64,
        extra_metadata: dict[str, Any] | None = None,
    ) -> list[str]:
        """Upsert chunk vectors with mandatory permission payload fields into Qdrant."""
        if not chunks:
            return []
        if len(chunks) != len(vectors):
            raise ValueError(
                f"Chunk count ({len(chunks)}) does not match vector count ({len(vectors)})."
            )

        stored_depts = _serialize_allowed_depts(allowed_depts)
        doc_id_str = str(doc_id).strip()
        if not doc_id_str:
            raise ValueError("doc_id must not be empty.")

        self.ensure_collection(
            vector_size=len(vectors[0]),
            allowed_depts_is_int=bool(stored_depts and isinstance(stored_depts[0], int)),
        )

        points: list[PointStruct] = []
        point_ids: list[str] = []
        extra = dict(extra_metadata or {})
        document_title = str(extra.get("document_title") or filename)

        for chunk, vector in zip(chunks, vectors, strict=True):
            point_id = str(
                uuid.uuid5(uuid.NAMESPACE_URL, f"feidoc:{doc_id_str}:{chunk.chunk_index}")
            )
            payload: dict[str, Any] = {
                **extra,
                "doc_id": doc_id_str,
                "filename": filename,
                "document_title": document_title,
                "chunk_index": chunk.chunk_index,
                "text": chunk.text,
                "content": chunk.text,
                "allowed_depts": stored_depts,
                "page_number": chunk.page_number,
                "heading": chunk.heading,
                "heading_path": list(chunk.heading_path),
                "char_count": chunk.char_count,
            }
            points.append(PointStruct(id=point_id, vector=vector, payload=payload))
            point_ids.append(point_id)

        for start in range(0, len(points), batch_size):
            batch = points[start : start + batch_size]
            self.client.upsert(
                collection_name=self.collection_name,
                points=batch,
                wait=True,
            )

        logger.info(
            "Upserted %d chunks for doc_id='%s' (filename='%s', allowed_depts=%s) into '%s'",
            len(points),
            doc_id_str,
            filename,
            stored_depts,
            self.collection_name,
        )
        return point_ids

    def scroll_by_doc_id(self, doc_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """Fetch stored points for a given doc_id, sorted by chunk_index."""
        records: list[dict[str, Any]] = []
        offset = None
        doc_filter = Filter(
            must=[FieldCondition(key="doc_id", match=MatchValue(value=str(doc_id)))]
        )

        while len(records) < limit:
            page_limit = min(limit - len(records), 100)
            batch, next_offset = self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=doc_filter,
                limit=page_limit,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for point in batch:
                records.append({"id": str(point.id), "payload": dict(point.payload or {})})
            if next_offset is None or not batch:
                break
            offset = next_offset

        records.sort(key=lambda item: item["payload"].get("chunk_index", 0))
        return records

    def count_by_filter(
        self,
        *,
        doc_id: str | None = None,
        allowed_depts: Sequence[str | int] | None = None,
    ) -> int:
        """Count matching chunks in Qdrant with optional doc_id and allowed_depts filters."""
        must_conditions: list[FieldCondition] = []
        if doc_id is not None:
            must_conditions.append(
                FieldCondition(key="doc_id", match=MatchValue(value=str(doc_id)))
            )
        if allowed_depts is not None:
            depts = [str(d).strip() for d in allowed_depts if str(d).strip()]
            if not depts:
                return 0
            must_conditions.append(
                FieldCondition(key="allowed_depts", match=MatchAny(any=depts))
            )

        count_filter = Filter(must=must_conditions) if must_conditions else None
        result = self.client.count(
            collection_name=self.collection_name,
            count_filter=count_filter,
            exact=True,
        )
        return int(result.count)

    def search(
        self,
        query_vector: list[float],
        *,
        user_dept_ids: Sequence[str | int],
        top_k: int = 5,
        doc_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Perform dense vector search with mandatory Pre-filtering on allowed_depts."""
        depts = [str(d).strip() for d in user_dept_ids if str(d).strip()]
        if not depts:
            # Red-line security rule: users without department membership get zero results
            return []

        must_conditions: list[FieldCondition] = [
            FieldCondition(key="allowed_depts", match=MatchAny(any=depts))
        ]
        if doc_id is not None:
            must_conditions.append(
                FieldCondition(key="doc_id", match=MatchValue(value=str(doc_id)))
            )

        response = self.client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=Filter(must=must_conditions),
            limit=top_k,
            with_payload=True,
        )
        return [
            {
                "id": str(point.id),
                "score": float(point.score),
                "payload": dict(point.payload or {}),
            }
            for point in response.points
        ]

    def delete_by_doc_id(self, doc_id: str) -> None:
        """Delete all vectors belonging to a document."""
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=Filter(
                must=[FieldCondition(key="doc_id", match=MatchValue(value=str(doc_id)))]
            ),
            wait=True,
        )

    def update_allowed_depts(
        self,
        doc_id: str,
        allowed_depts: Sequence[str | int],
        *,
        permission_version: int | None = None,
    ) -> None:
        """Synchronize allowed_depts payload for all chunks of a document."""
        stored_depts = _serialize_allowed_depts(allowed_depts)
        payload: dict[str, Any] = {"allowed_depts": stored_depts}
        if permission_version is not None:
            payload["permission_version"] = permission_version
        self.client.set_payload(
            collection_name=self.collection_name,
            payload=payload,
            points=Filter(
                must=[FieldCondition(key="doc_id", match=MatchValue(value=str(doc_id)))]
            ),
            wait=True,
        )
