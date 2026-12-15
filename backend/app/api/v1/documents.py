from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Annotated

from celery.result import AsyncResult
from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from app.core.config import get_settings
from app.rag.parser.factory import SUPPORTED_EXTENSIONS
from app.rag.retriever.qdrant_store import normalize_allowed_depts
from app.schemas.document import DocumentTaskStatusResponse, DocumentUploadResponse
from app.worker.celery_app import celery_app
from app.worker.tasks.document_tasks import ingest_document_task

router = APIRouter(prefix="/documents", tags=["documents"])

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+")


def _parse_allowed_depts_form(raw_value: str) -> list[str]:
    """Parse allowed_depts passed as JSON array string or comma-separated values."""
    text = raw_value.strip()
    if not text:
        raise ValueError("allowed_depts must not be empty.")

    if text.startswith("["):
        parsed = json.loads(text)
        if not isinstance(parsed, list):
            raise ValueError("allowed_depts JSON must be a list of department IDs.")
        return normalize_allowed_depts(parsed)

    parts = [item.strip() for item in text.split(",") if item.strip()]
    return normalize_allowed_depts(parts)


def _sanitize_filename(filename: str) -> str:
    base_name = Path(filename).name
    sanitized = _SAFE_FILENAME_RE.sub("_", base_name).strip("._")
    return sanitized or "document"


@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a document and trigger asynchronous Qdrant ingestion",
)
async def upload_document(
    file: Annotated[UploadFile, File(description="Document file (.pdf, .docx, .md, .txt)")],
    allowed_depts: Annotated[
        str,
        Form(
            description='Authorized department IDs as JSON array (e.g. \'["dept_rd"]\') or comma-separated string'
        ),
    ],
    doc_id: Annotated[str | None, Form(description="Optional custom document ID")] = None,
) -> DocumentUploadResponse:
    settings = get_settings()

    original_filename = (file.filename or "").strip()
    if not original_filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must have a filename.",
        )

    file_ext = Path(original_filename).suffix.lower()
    if file_ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{file_ext}'. Supported formats: {supported}",
        )

    try:
        normalized_depts = _parse_allowed_depts_form(allowed_depts)
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid allowed_depts: {exc}",
        ) from exc

    resolved_doc_id = (doc_id or f"doc_{uuid.uuid4().hex[:12]}").strip()
    upload_dir = settings.resolved_upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)

    safe_name = _sanitize_filename(original_filename)
    storage_path = upload_dir / f"{resolved_doc_id}_{safe_name}"

    hasher = hashlib.sha256()
    total_size = 0
    max_bytes = settings.max_upload_size_bytes

    try:
        with storage_path.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                total_size += len(chunk)
                if total_size > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"File exceeds maximum allowed size of {settings.max_upload_size_mb} MB.",
                    )
                hasher.update(chunk)
                out.write(chunk)
    except HTTPException:
        storage_path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    if total_size == 0:
        storage_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    file_hash = hasher.hexdigest()

    async_result = ingest_document_task.delay(
        doc_id=resolved_doc_id,
        file_path=str(storage_path),
        filename=original_filename,
        allowed_depts=normalized_depts,
        file_hash=file_hash,
    )

    return DocumentUploadResponse(
        doc_id=resolved_doc_id,
        filename=original_filename,
        file_ext=file_ext,
        file_size=total_size,
        file_hash=file_hash,
        allowed_depts=normalized_depts,
        status="pending",
        task_id=str(async_result.id),
        storage_path=str(storage_path),
    )


@router.get(
    "/tasks/{task_id}",
    response_model=DocumentTaskStatusResponse,
    summary="Query asynchronous document ingestion task status",
)
async def get_ingestion_task_status(task_id: str) -> DocumentTaskStatusResponse:
    res = AsyncResult(task_id, app=celery_app)
    state = (res.state or "PENDING").lower()

    if res.successful():
        result_data = res.result if isinstance(res.result, dict) else {"value": res.result}
        return DocumentTaskStatusResponse(
            task_id=task_id,
            status="completed",
            result=result_data,
        )
    if res.failed():
        return DocumentTaskStatusResponse(
            task_id=task_id,
            status="failed",
            error=str(res.result),
        )

    meta = res.info if isinstance(res.info, dict) else None
    return DocumentTaskStatusResponse(
        task_id=task_id,
        status=state,
        result=meta,
    )
