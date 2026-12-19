from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.auth import DepartmentBrief


class DocumentUploadResponse(BaseModel):
    """Response returned when a document upload is accepted for async ingestion."""

    doc_id: str = Field(..., description="Unique document identifier")
    filename: str = Field(..., description="Original uploaded filename")
    file_ext: str = Field(..., description="Normalized lowercase file extension")
    file_size: int = Field(..., ge=0, description="File size in bytes")
    file_hash: str = Field(..., description="SHA-256 hex digest of the uploaded file")
    allowed_depts: list[str] = Field(
        ..., min_length=1, description="Authorized department IDs written to every chunk"
    )
    status: str = Field(default="pending", description="Initial ingestion status")
    task_id: str = Field(..., description="Celery async task identifier")
    storage_path: str = Field(..., description="Local storage path where the file is saved")


class DocumentTaskStatusResponse(BaseModel):
    """Status snapshot for an asynchronous document ingestion Celery task."""

    task_id: str
    status: str
    result: dict[str, Any] | None = None
    error: str | None = None


class DocumentItemResponse(BaseModel):
    id: int
    title: str
    file_name: str
    file_ext: str
    file_size: int
    file_hash: str
    uploader_id: int | None = None
    uploader_name: str | None = None
    status: str
    celery_task_id: str | None = None
    chunk_count: int
    error_message: str | None = None
    qdrant_collection: str
    permission_version: int
    departments: list[DepartmentBrief] = Field(default_factory=list)
    allowed_dept_ids: list[int] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class DocumentPermissionsUpdate(BaseModel):
    department_ids: list[int] = Field(min_length=1, description="至少授权一个部门")


class DocumentPermissionsResponse(BaseModel):
    document_id: int
    permission_version: int
    allowed_dept_ids: list[int]
    sync_task_id: str | None = None
