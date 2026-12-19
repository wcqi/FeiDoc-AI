from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user
from app.core.exceptions import ForbiddenError, NotFoundError
from app.db.session import get_db
from app.models import Department, Document, QALog, User
from app.schemas.chat import QALogFeedbackRequest, QALogItem
from app.schemas.common import DashboardStatsResponse, PaginatedResponse, RecentQALogItem

router = APIRouter(tags=["qa-logs"])


@router.get("/qa-logs", response_model=PaginatedResponse[QALogItem], summary="查询问答审计日志")
async def list_qa_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    source: str | None = Query(default=None, description="渠道：web / feishu"),
    status: str | None = Query(default=None, description="状态：success / no_hit / unauthorized / error"),
    keyword: str | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[QALogItem]:
    stmt = select(QALog, User.username).outerjoin(User, User.id == QALog.user_id)
    if current_user.role != "super_admin":
        stmt = stmt.where(QALog.user_id == current_user.id)
    if source:
        stmt = stmt.where(QALog.source == source)
    if status:
        stmt = stmt.where(QALog.status == status)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(QALog.question.ilike(kw), QALog.answer.ilike(kw)))

    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    rows = (
        await db.execute(
            stmt.order_by(QALog.created_at.desc(), QALog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    items = [
        QALogItem(
            id=log.id,
            trace_id=log.trace_id,
            user_id=log.user_id,
            username=username,
            source=log.source,
            feishu_chat_id=log.feishu_chat_id,
            feishu_message_id=log.feishu_message_id,
            question=log.question,
            answer=log.answer,
            queried_dept_ids=list(log.queried_dept_ids or []),
            retrieved_chunks=list(log.retrieved_chunks or []),
            model_name=log.model_name,
            prompt_tokens=log.prompt_tokens,
            completion_tokens=log.completion_tokens,
            latency_ms=log.latency_ms,
            status=log.status,
            error_message=log.error_message,
            feedback=log.feedback,
            created_at=log.created_at,
        )
        for log, username in rows
    ]
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size)


@router.post("/qa-logs/{log_id}/feedback", response_model=QALogItem, summary="提交问答赞/踩反馈")
async def submit_qa_feedback(
    log_id: int,
    body: QALogFeedbackRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> QALogItem:
    log = await db.scalar(select(QALog).where(QALog.id == log_id))
    if log is None:
        raise NotFoundError("问答日志不存在")
    if current_user.role != "super_admin" and log.user_id != current_user.id:
        raise ForbiddenError("只能对自己的问答记录提交反馈")

    log.feedback = body.feedback
    await db.commit()
    await db.refresh(log)
    username = (
        await db.scalar(select(User.username).where(User.id == log.user_id))
        if log.user_id
        else None
    )
    return QALogItem(
        id=log.id,
        trace_id=log.trace_id,
        user_id=log.user_id,
        username=username,
        source=log.source,
        feishu_chat_id=log.feishu_chat_id,
        feishu_message_id=log.feishu_message_id,
        question=log.question,
        answer=log.answer,
        queried_dept_ids=list(log.queried_dept_ids or []),
        retrieved_chunks=list(log.retrieved_chunks or []),
        model_name=log.model_name,
        prompt_tokens=log.prompt_tokens,
        completion_tokens=log.completion_tokens,
        latency_ms=log.latency_ms,
        status=log.status,
        error_message=log.error_message,
        feedback=log.feedback,
        created_at=log.created_at,
    )


@router.get("/dashboard/stats", response_model=DashboardStatsResponse, summary="管理台统计概览")
async def get_dashboard_stats(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DashboardStatsResponse:
    base_doc = select(func.count(Document.id)).where(Document.is_deleted.is_(False))
    total_documents = int((await db.scalar(base_doc)) or 0)
    completed_documents = int(
        (await db.scalar(base_doc.where(Document.status == "completed"))) or 0
    )
    processing_documents = int(
        (await db.scalar(base_doc.where(Document.status.in_(["pending", "processing"])))) or 0
    )
    failed_documents = int((await db.scalar(base_doc.where(Document.status == "failed"))) or 0)

    total_departments = int(
        (await db.scalar(select(func.count(Department.id)).where(Department.is_active.is_(True))))
        or 0
    )
    total_users = int(
        (await db.scalar(select(func.count(User.id)).where(User.is_active.is_(True)))) or 0
    )

    qa_filter = [] if current_user.role == "super_admin" else [QALog.user_id == current_user.id]
    total_qa_logs = int((await db.scalar(select(func.count(QALog.id)).where(*qa_filter))) or 0)
    web_qa_count = int(
        (await db.scalar(select(func.count(QALog.id)).where(*qa_filter, QALog.source == "web")))
        or 0
    )
    feishu_qa_count = int(
        (
            await db.scalar(
                select(func.count(QALog.id)).where(*qa_filter, QALog.source == "feishu")
            )
        )
        or 0
    )

    recent_rows = (
        await db.execute(
            select(QALog, User.username)
            .outerjoin(User, User.id == QALog.user_id)
            .where(*qa_filter)
            .order_by(QALog.created_at.desc(), QALog.id.desc())
            .limit(8)
        )
    ).all()

    recent_logs = [
        RecentQALogItem(
            id=log.id,
            trace_id=log.trace_id,
            user_id=log.user_id,
            username=username,
            source=log.source,
            question=log.question,
            status=log.status,
            latency_ms=log.latency_ms,
            created_at=log.created_at,
        )
        for log, username in recent_rows
    ]

    return DashboardStatsResponse(
        total_documents=total_documents,
        completed_documents=completed_documents,
        processing_documents=processing_documents,
        failed_documents=failed_documents,
        total_departments=total_departments,
        total_users=total_users,
        total_qa_logs=total_qa_logs,
        web_qa_count=web_qa_count,
        feishu_qa_count=feishu_qa_count,
        recent_qa_logs=recent_logs,
    )
