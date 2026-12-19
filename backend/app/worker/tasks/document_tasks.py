from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import get_sync_db
from app.models import Document
from app.rag.chunker.text_splitter import SmartTextChunker
from app.rag.ingest import DocumentIngestionPipeline
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


def _update_document_status(
    document_db_id: int | None,
    *,
    status: str,
    chunk_count: int | None = None,
    error_message: str | None = None,
) -> None:
    if document_db_id is None:
        return
    try:
        with get_sync_db() as db:
            doc = db.scalar(select(Document).where(Document.id == document_db_id))
            if doc is None:
                return
            doc.status = status
            if chunk_count is not None:
                doc.chunk_count = chunk_count
            doc.error_message = error_message
            db.commit()
    except Exception as exc:
        logger.warning(
            "Failed to sync Document(id=%s) status='%s' to PostgreSQL: %s",
            document_db_id,
            status,
            exc,
        )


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
    allowed_depts: list[str] | list[int],
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    file_hash: str | None = None,
    document_db_id: int | None = None,
    document_title: str | None = None,
) -> dict[str, Any]:
    """Celery task: asynchronously parse, chunk, embed, and upsert a document into Qdrant."""
    settings = get_settings()
    if getattr(self, "request", None) and getattr(self.request, "id", None):
        self.update_state(
            state="PROCESSING",
            meta={"doc_id": doc_id, "filename": filename, "stage": "ingesting"},
        )

    _update_document_status(document_db_id, status="processing", error_message=None)

    chunker = SmartTextChunker(
        chunk_size=chunk_size or settings.chunk_size,
        chunk_overlap=chunk_overlap if chunk_overlap is not None else settings.chunk_overlap,
    )
    pipeline = DocumentIngestionPipeline(chunker=chunker)

    extra_metadata: dict[str, Any] = {}
    if file_hash:
        extra_metadata["file_hash"] = file_hash
    if document_title:
        extra_metadata["document_title"] = document_title
    if document_db_id is not None:
        extra_metadata["document_id"] = document_db_id

    logger.info(
        "Worker processing document task: doc_id='%s', filename='%s', allowed_depts=%s",
        doc_id,
        filename,
        allowed_depts,
    )
    try:
        result = pipeline.ingest_file(
            file_path=file_path,
            allowed_depts=allowed_depts,
            doc_id=doc_id,
            filename=filename,
            extra_metadata=extra_metadata or None,
        )
    except Exception as exc:
        _update_document_status(
            document_db_id,
            status="failed",
            error_message=str(exc)[:2000],
        )
        raise

    _update_document_status(
        document_db_id,
        status="completed",
        chunk_count=result.chunk_count,
        error_message=None,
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
