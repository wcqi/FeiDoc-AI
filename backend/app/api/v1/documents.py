from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from pathlib import Path
from typing import Annotated

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.db.session import get_db
from app.models import Department, Document, DocumentDepartment, User
from app.rag.parser.factory import SUPPORTED_EXTENSIONS
from app.rag.retriever.qdrant_store import normalize_allowed_depts
from app.schemas.auth import DepartmentBrief
from app.schemas.common import MessageResponse, PaginatedResponse
from app.schemas.document import (
    DocumentItemResponse,
    DocumentPermissionsResponse,
    DocumentPermissionsUpdate,
    DocumentTaskStatusResponse,
    DocumentUploadResponse,
)
from app.worker.celery_app import celery_app
from app.worker.tasks.document_tasks import ingest_document_task
from app.worker.tasks.permission_tasks import (
    delete_document_vectors_task,
    sync_document_permissions_task,
)

logger = logging.getLogger(__name__)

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


def _parse_int_dept_ids(raw_value: str) -> list[int]:
    items = _parse_allowed_depts_form(raw_value)
    try:
        return sorted({int(item) for item in items})
    except ValueError as exc:
        raise BadRequestError("department_ids 必须为整数部门 ID 列表") from exc


def _sanitize_filename(filename: str) -> str:
    base_name = Path(filename).name
    sanitized = _SAFE_FILENAME_RE.sub("_", base_name).strip("._")
    return sanitized or "document"


def _serialize_document(doc: Document, uploader_name: str | None = None) -> DocumentItemResponse:
    depts = [
        DepartmentBrief(
            id=link.department.id,
            name=link.department.name,
            code=link.department.code,
        )
        for link in doc.department_links
        if link.department is not None
    ]
    depts.sort(key=lambda d: d.id)
    dept_ids = sorted({int(link.department_id) for link in doc.department_links})
    return DocumentItemResponse(
        id=doc.id,
        title=doc.title,
        file_name=doc.file_name,
        file_ext=doc.file_ext,
        file_size=doc.file_size,
        file_hash=doc.file_hash,
        uploader_id=doc.uploader_id,
        uploader_name=uploader_name,
        status=doc.status,
        celery_task_id=doc.celery_task_id,
        chunk_count=doc.chunk_count,
        error_message=doc.error_message,
        qdrant_collection=doc.qdrant_collection,
        permission_version=doc.permission_version,
        departments=depts,
        allowed_dept_ids=dept_ids,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


async def _save_upload_file(file: UploadFile, prefix: str) -> tuple[str, str, int, str, Path]:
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

    upload_dir = settings.resolved_upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_filename(original_filename)
    storage_path = upload_dir / f"{prefix}_{safe_name}"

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

    return original_filename, file_ext, total_size, hasher.hexdigest(), storage_path


def _check_doc_write_scope(current_user: CurrentUser, target_dept_ids: list[int]) -> None:
    if current_user.role == "super_admin":
        return
    if not set(target_dept_ids).issubset(set(current_user.dept_ids)):
        raise ForbiddenError("部门管理员只能为自己所属的部门授权文档")


async def _validate_departments_exist(db: AsyncSession, dept_ids: list[int]) -> list[int]:
    unique_ids = sorted({int(d) for d in dept_ids})
    if not unique_ids:
        raise BadRequestError("文档至少需要授权一个部门")
    existing = set(
        (
            await db.scalars(
                select(Department.id).where(
                    Department.id.in_(unique_ids), Department.is_active.is_(True)
                )
            )
        ).all()
    )
    missing = set(unique_ids) - existing
    if missing:
        raise BadRequestError(f"部门不存在或已停用: {sorted(missing)}")
    return unique_ids


@router.get("", response_model=PaginatedResponse[DocumentItemResponse], summary="分页查询文档列表")
async def list_documents(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: str | None = Query(default=None),
    doc_status: str | None = Query(default=None, alias="status"),
    department_id: int | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[DocumentItemResponse]:
    stmt = (
        select(Document, User.username)
        .outerjoin(User, User.id == Document.uploader_id)
        .where(Document.is_deleted.is_(False))
    )

    if current_user.role != "super_admin":
        if not current_user.dept_ids:
            return PaginatedResponse(items=[], total=0, page=page, page_size=page_size)
        allowed_subq = select(DocumentDepartment.document_id).where(
            DocumentDepartment.department_id.in_(current_user.dept_ids)
        )
        stmt = stmt.where(Document.id.in_(allowed_subq))

    if department_id is not None:
        dept_subq = select(DocumentDepartment.document_id).where(
            DocumentDepartment.department_id == department_id
        )
        stmt = stmt.where(Document.id.in_(dept_subq))

    if doc_status:
        stmt = stmt.where(Document.status == doc_status)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(Document.title.ilike(kw), Document.file_name.ilike(kw)))

    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    rows = (
        await db.execute(
            stmt.order_by(Document.created_at.desc(), Document.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    return PaginatedResponse(
        items=[_serialize_document(doc, uname) for doc, uname in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=DocumentItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="上传文档并持久化权限后触发异步向量化入库",
)
async def create_document(
    file: Annotated[UploadFile, File(description="Document file (.pdf, .docx, .md, .txt)")],
    department_ids: Annotated[
        str,
        Form(description="Authorized department IDs as JSON array (e.g. '[1, 2]') or CSV '1,2'"),
    ],
    title: Annotated[str | None, Form(description="Optional display title")] = None,
    current_user: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> DocumentItemResponse:
    dept_ids = _parse_int_dept_ids(department_ids)
    valid_dept_ids = await _validate_departments_exist(db, dept_ids)
    _check_doc_write_scope(current_user, valid_dept_ids)

    prefix = f"doc_{uuid.uuid4().hex[:10]}"
    original_filename, file_ext, total_size, file_hash, storage_path = await _save_upload_file(
        file, prefix=prefix
    )
    settings = get_settings()

    doc = Document(
        title=(title or Path(original_filename).stem).strip() or original_filename,
        file_name=original_filename,
        file_ext=file_ext.lstrip("."),
        file_size=total_size,
        file_hash=file_hash,
        storage_path=str(storage_path),
        uploader_id=current_user.id,
        status="pending",
        qdrant_collection=settings.qdrant_collection,
        permission_version=1,
    )
    db.add(doc)
    await db.flush()

    for dept_id in valid_dept_ids:
        db.add(
            DocumentDepartment(
                document_id=doc.id,
                department_id=dept_id,
                granted_by=current_user.id,
            )
        )

    try:
        async_result = ingest_document_task.delay(
            doc_id=str(doc.id),
            file_path=str(storage_path),
            filename=original_filename,
            allowed_depts=valid_dept_ids,
            file_hash=file_hash,
            document_db_id=doc.id,
            document_title=doc.title,
        )
        doc.celery_task_id = str(async_result.id)
    except Exception as exc:
        logger.warning("Failed to dispatch Celery ingestion task for doc %s: %s", doc.id, exc)
        doc.status = "failed"
        doc.error_message = f"任务投递失败: {exc}"

    await db.commit()
    await db.refresh(doc)
    return _serialize_document(doc, current_user.username)


@router.get("/{doc_id}", response_model=DocumentItemResponse, summary="获取文档详情")
async def get_document_detail(
    doc_id: int,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentItemResponse:
    row = (
        await db.execute(
            select(Document, User.username)
            .outerjoin(User, User.id == Document.uploader_id)
            .where(Document.id == doc_id, Document.is_deleted.is_(False))
        )
    ).first()
    if row is None:
        raise NotFoundError("文档不存在")

    doc, uploader_name = row
    if current_user.role != "super_admin":
        doc_depts = {int(link.department_id) for link in doc.department_links}
        if not doc_depts.intersection(current_user.dept_ids):
            raise ForbiddenError("无权查看该文档")

    return _serialize_document(doc, uploader_name)


@router.put(
    "/{doc_id}/permissions",
    response_model=DocumentPermissionsResponse,
    summary="更新文档部门可见权限并异步同步 Qdrant Payload",
)
async def update_document_permissions(
    doc_id: int,
    body: DocumentPermissionsUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> DocumentPermissionsResponse:
    doc = await db.scalar(
        select(Document).where(Document.id == doc_id, Document.is_deleted.is_(False))
    )
    if doc is None:
        raise NotFoundError("文档不存在")

    valid_dept_ids = await _validate_departments_exist(db, body.department_ids)
    _check_doc_write_scope(current_user, valid_dept_ids)

    doc.department_links.clear()
    await db.flush()
    for dept_id in valid_dept_ids:
        doc.department_links.append(
            DocumentDepartment(
                document_id=doc.id,
                department_id=dept_id,
                granted_by=current_user.id,
            )
        )
    doc.permission_version += 1
    await db.commit()
    await db.refresh(doc)

    sync_task_id: str | None = None
    try:
        res = sync_document_permissions_task.delay(
            doc_id=str(doc.id),
            allowed_depts=valid_dept_ids,
            permission_version=doc.permission_version,
        )
        sync_task_id = str(res.id)
    except Exception as exc:
        logger.warning("Failed to dispatch permission sync task for doc %s: %s", doc.id, exc)

    return DocumentPermissionsResponse(
        document_id=doc.id,
        permission_version=doc.permission_version,
        allowed_dept_ids=valid_dept_ids,
        sync_task_id=sync_task_id,
    )


@router.delete("/{doc_id}", response_model=MessageResponse, summary="软删除文档并清理向量库数据")
async def delete_document(
    doc_id: int,
    current_user: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    doc = await db.scalar(
        select(Document).where(Document.id == doc_id, Document.is_deleted.is_(False))
    )
    if doc is None:
        raise NotFoundError("文档不存在")

    if current_user.role != "super_admin":
        doc_depts = {int(link.department_id) for link in doc.department_links}
        if not doc_depts.issubset(set(current_user.dept_ids)):
            raise ForbiddenError("无权删除跨部门文档")

    doc.is_deleted = True
    await db.commit()

    try:
        delete_document_vectors_task.delay(doc_id=str(doc.id))
    except Exception as exc:
        logger.warning("Failed to dispatch Qdrant delete task for doc %s: %s", doc.id, exc)

    return MessageResponse(message="文档已删除")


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
    try:
        normalized_depts = _parse_allowed_depts_form(allowed_depts)
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid allowed_depts: {exc}",
        ) from exc

    resolved_doc_id = (doc_id or f"doc_{uuid.uuid4().hex[:12]}").strip()
    original_filename, file_ext, total_size, file_hash, storage_path = await _save_upload_file(
        file, prefix=resolved_doc_id
    )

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
