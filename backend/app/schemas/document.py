from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class DocumentUploadResponse(BaseModel):
    doc_id: str = Field(..., description="Unique document identifier")
    filename: str = Field(..., description="Original uploaded filename")
    file_ext: str = Field(..., description="File extension")
    file_size: int = Field(..., description="Uploaded file size in bytes")
    file_hash: str = Field(..., description="SHA-256 digest of file content")
    allowed_depts: list[str] = Field(..., description="Authorized department IDs")
    status: str = Field(default="pending", description="Async ingestion status")
    task_id: str = Field(..., description="Celery task ID for polling ingestion progress")
    storage_path: str = Field(..., description="Stored file path on disk")


class DocumentTaskStatusResponse(BaseModel):
    task_id: str
    status: str
    result: dict[str, Any] | None = None
    error: str | None = None
