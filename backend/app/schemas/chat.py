from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class QALogItem(BaseModel):
    id: int
    trace_id: str
    user_id: int | None = None
    username: str | None = None
    source: str
    feishu_chat_id: str | None = None
    feishu_message_id: str | None = None
    question: str
    answer: str | None = None
    queried_dept_ids: list[int] = Field(default_factory=list)
    retrieved_chunks: list[dict[str, Any]] = Field(default_factory=list)
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    status: str
    error_message: str | None = None
    feedback: int | None = None
    created_at: datetime


class QALogFeedbackRequest(BaseModel):
    feedback: Literal[1, -1]
