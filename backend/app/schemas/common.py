from __future__ import annotations

from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


class MessageResponse(BaseModel):
    message: str


class RecentQALogItem(BaseModel):
    id: int
    trace_id: str
    user_id: int | None
    username: str | None = None
    source: str
    question: str
    status: str
    latency_ms: int
    created_at: datetime


class DashboardStatsResponse(BaseModel):
    total_documents: int = 0
    completed_documents: int = 0
    processing_documents: int = 0
    failed_documents: int = 0
    total_departments: int = 0
    total_users: int = 0
    total_qa_logs: int = 0
    web_qa_count: int = 0
    feishu_qa_count: int = 0
    recent_qa_logs: list[RecentQALogItem] = Field(default_factory=list)
