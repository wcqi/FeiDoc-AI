from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.rag.chunker.text_splitter import SmartTextChunker, TextChunk
from app.rag.embedder.openai_embedder import BaseEmbedder, OpenAIEmbedder
from app.rag.parser.factory import parse_document
from app.rag.retriever.qdrant_store import QdrantVectorStore, normalize_allowed_depts

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class IngestResult:
    """Summary returned after ingesting a document into Qdrant."""

    doc_id: str
    filename: str
    file_ext: str
    total_pages: int | None
    chunk_count: int
    vector_dim: int
    allowed_depts: list[str]
    collection_name: str
    point_ids: list[str] = field(default_factory=list)
    elapsed_ms: int = 0


class DocumentIngestionPipeline:
    """End-to-end document ingestion: Parse -> Chunk -> Embed -> Qdrant Upsert."""

    def __init__(
        self,
        *,
        chunker: SmartTextChunker | None = None,
        embedder: BaseEmbedder | None = None,
        vector_store: QdrantVectorStore | None = None,
    ) -> None:
        settings = get_settings()
        self.chunker = chunker or SmartTextChunker(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
        )
        self.embedder = embedder or OpenAIEmbedder()
        self.vector_store = vector_store or QdrantVectorStore()

    def ingest_file(
        self,
        file_path: str | Path,
        allowed_depts: Sequence[str | int],
        *,
        doc_id: str | None = None,
        filename: str | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> IngestResult:
        """Parse, chunk, embed, and write a local document into Qdrant with department metadata."""
        started = time.perf_counter()
        normalized_depts = normalize_allowed_depts(allowed_depts)

        path = Path(file_path).resolve()
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Document file does not exist: {path}")

        resolved_doc_id = (doc_id or f"doc_{uuid.uuid4().hex[:12]}").strip()
        resolved_filename = (filename or path.name).strip()

        logger.info(
            "Starting ingestion for doc_id='%s', file='%s', allowed_depts=%s",
            resolved_doc_id,
            resolved_filename,
            normalized_depts,
        )

        # 1. Parse document into text blocks with page/heading metadata
        parsed_doc = parse_document(path)
        if not parsed_doc.blocks:
            raise ValueError(
                f"No extractable text found in '{resolved_filename}'. "
                "If this is a scanned PDF, OCR preprocessing is required."
            )

        # Override filename if caller passed original uploaded filename
        parsed_doc.filename = resolved_filename

        # 2. Split blocks into overlapping boundary-aware chunks
        chunks: list[TextChunk] = self.chunker.split_document(parsed_doc, doc_id=resolved_doc_id)
        if not chunks:
            raise ValueError(f"Chunker produced zero chunks for '{resolved_filename}'.")

        # 3. Generate embeddings via OpenAI-compatible API
        vectors = self.embedder.embed_texts([chunk.text for chunk in chunks])
        vector_dim = len(vectors[0])

        # 4. Write vectors + permission metadata to Qdrant (preserve int dept IDs when provided)
        point_ids = self.vector_store.upsert_chunks(
            chunks,
            vectors,
            doc_id=resolved_doc_id,
            filename=resolved_filename,
            allowed_depts=allowed_depts,
            extra_metadata=extra_metadata,
        )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return IngestResult(
            doc_id=resolved_doc_id,
            filename=resolved_filename,
            file_ext=parsed_doc.file_ext,
            total_pages=parsed_doc.total_pages,
            chunk_count=len(chunks),
            vector_dim=vector_dim,
            allowed_depts=normalized_depts,
            collection_name=self.vector_store.collection_name,
            point_ids=point_ids,
            elapsed_ms=elapsed_ms,
        )
