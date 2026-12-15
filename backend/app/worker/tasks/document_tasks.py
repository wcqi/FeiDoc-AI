from __future__ import annotations

import logging
from typing import Any

from app.core.config import get_settings
from app.rag.chunker.text_splitter import SmartTextChunker
from app.rag.ingest import DocumentIngestionPipeline
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="feidoc.ingest_document",
    bind=True,
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def ingest_document_task(
    self: Any,
    *,
    doc_id: str,
    file_path: str,
    filename: str,
    allowed_depts: list[str],
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    file_hash: str | None = None,
) -> dict[str, Any]:
    """Celery task: asynchronously parse, chunk, embed, and upsert a document into Qdrant."""
    settings = get_settings()
    if getattr(self, "request", None) and getattr(self.request, "id", None):
        self.update_state(
            state="PROCESSING",
            meta={"doc_id": doc_id, "filename": filename, "stage": "ingesting"},
        )

    chunker = SmartTextChunker(
        chunk_size=chunk_size or settings.chunk_size,
        chunk_overlap=chunk_overlap if chunk_overlap is not None else settings.chunk_overlap,
    )
    pipeline = DocumentIngestionPipeline(chunker=chunker)

    extra_metadata: dict[str, Any] = {}
    if file_hash:
        extra_metadata["file_hash"] = file_hash

    logger.info(
        "Worker processing document task: doc_id='%s', filename='%s', allowed_depts=%s",
        doc_id,
        filename,
        allowed_depts,
    )
    result = pipeline.ingest_file(
        file_path=file_path,
        allowed_depts=allowed_depts,
        doc_id=doc_id,
        filename=filename,
        extra_metadata=extra_metadata or None,
    )

    return {
        "status": "completed",
        "doc_id": result.doc_id,
        "filename": result.filename,
        "file_ext": result.file_ext,
        "total_pages": result.total_pages,
        "chunk_count": result.chunk_count,
        "vector_dim": result.vector_dim,
        "allowed_depts": result.allowed_depts,
        "collection_name": result.collection_name,
        "elapsed_ms": result.elapsed_ms,
    }
