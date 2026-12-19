from __future__ import annotations

import logging
from typing import Any

from app.rag.retriever.qdrant_store import QdrantVectorStore
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="feidoc.sync_document_permissions",
    bind=True,
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def sync_document_permissions_task(
    self: Any,
    *,
    doc_id: str,
    allowed_depts: list[int],
    permission_version: int,
) -> dict[str, Any]:
    """Synchronize Qdrant chunk payloads after document department permissions change."""
    store = QdrantVectorStore()
    store.update_allowed_depts(
        doc_id=str(doc_id),
        allowed_depts=allowed_depts,
        permission_version=permission_version,
    )
    logger.info(
        "Synced Qdrant permissions for doc_id='%s' (version=%s, allowed_depts=%s)",
        doc_id,
        permission_version,
        allowed_depts,
    )
    return {
        "status": "completed",
        "doc_id": str(doc_id),
        "allowed_depts": allowed_depts,
        "permission_version": permission_version,
    }


@celery_app.task(
    name="feidoc.delete_document_vectors",
    bind=True,
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def delete_document_vectors_task(
    self: Any,
    *,
    doc_id: str,
) -> dict[str, Any]:
    """Remove all vectors belonging to a soft-deleted document from Qdrant."""
    store = QdrantVectorStore()
    store.delete_by_doc_id(str(doc_id))
    logger.info("Deleted Qdrant vectors for doc_id='%s'", doc_id)
    return {"status": "deleted", "doc_id": str(doc_id)}
