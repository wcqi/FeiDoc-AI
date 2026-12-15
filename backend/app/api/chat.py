"""Streaming chat endpoint with server-resolved department permissions."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import AliasChoices, BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.services.rag.retriever import RetrievedChunk

router = APIRouter(prefix="/api/chat", tags=["chat"])
NO_RESULTS_MESSAGE = "未找到相关资料或您无权查看"


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8000, validation_alias=AliasChoices("question", "query"))


class AuthenticatedUser(BaseModel):
    """Identity and departments populated by trusted authentication middleware."""

    id: int
    dept_ids: list[int] = Field(default_factory=list)


async def get_current_user(request: Request) -> AuthenticatedUser:
    """Read user identity from trusted server state; never from the chat body."""
    user: Any = getattr(request.state, "user", None)
    if user is None:
        resolver = getattr(request.app.state, "auth_resolver", None)
        if resolver is not None:
            user = resolver(request)
            if hasattr(user, "__await__"):
                user = await user
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        if isinstance(user, Mapping):
            user_id = user.get("id", user.get("user_id"))
            dept_ids = user.get("dept_ids", user.get("user_dept_ids", []))
        else:
            user_id = getattr(user, "id", getattr(user, "user_id", None))
            dept_ids = getattr(user, "dept_ids", getattr(user, "user_dept_ids", []))
        return AuthenticatedUser(id=int(user_id), dept_ids=[int(value) for value in (dept_ids or [])])
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid authenticated user context") from exc


def _event(event: str, payload: Any) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {data}\n\n"


@router.post("/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
) -> StreamingResponse:
    retriever = getattr(request.app.state, "retriever", None)
    llm = getattr(request.app.state, "llm", None)
    if retriever is None or llm is None:
        raise HTTPException(status_code=503, detail="Chat services are not configured")

    async def events() -> AsyncIterator[str]:
        try:
            chunks: list[RetrievedChunk] = await run_in_threadpool(
                retriever.retrieve,
                body.question,
                user.dept_ids,
                5,
            )
            if not chunks:
                yield _event("token", {"text": NO_RESULTS_MESSAGE})
                yield _event("done", {"sources": []})
                return

            async for text in llm.stream_answer(body.question, chunks):
                yield _event("token", {"text": text})

            source_names = list(dict.fromkeys(chunk.document_title for chunk in chunks))
            citation = "\n\n引用文档：" + "、".join(source_names)
            yield _event("token", {"text": citation})
            yield _event("done", {"sources": source_names})
        except Exception:
            # Do not leak backend details (or turn an error into a fabricated answer).
            yield _event("error", {"message": "问答服务暂时不可用，请稍后重试"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
