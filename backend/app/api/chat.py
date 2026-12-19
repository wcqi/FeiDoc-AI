"""Streaming chat endpoint with server-resolved department permissions and QA audit logging."""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import AliasChoices, BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.models import QALog
from app.services.rag.retriever import RetrievedChunk

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["chat"])
NO_RESULTS_MESSAGE = "未找到相关资料或您无权查看"


class ChatRequest(BaseModel):
    question: str = Field(
        min_length=1,
        max_length=8000,
        validation_alias=AliasChoices("question", "query"),
    )
    top_k: int = Field(default=5, ge=1, le=10)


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
        return AuthenticatedUser(
            id=int(user_id),
            dept_ids=[int(value) for value in (dept_ids or [])],
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid authenticated user context") from exc


def _event(event: str, payload: Any) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {data}\n\n"


def _serialize_chunks(chunks: list[RetrievedChunk]) -> list[dict[str, Any]]:
    return [
        {
            "chunk_id": chunk.id,
            "doc_id": chunk.payload.get("doc_id") or chunk.payload.get("document_id"),
            "title": chunk.document_title,
            "score": round(float(chunk.score), 4),
            "page_number": chunk.payload.get("page_number"),
            "allowed_depts": chunk.payload.get("allowed_depts") or [],
            "snippet": chunk.content[:200],
        }
        for chunk in chunks
    ]


async def _persist_qa_log(
    session_factory: Any,
    *,
    trace_id: str,
    user_id: int,
    question: str,
    answer: str | None,
    dept_ids: list[int],
    chunks: list[RetrievedChunk],
    model_name: str,
    latency_ms: int,
    status: str,
    error_message: str | None = None,
) -> int | None:
    if session_factory is None:
        return None
    try:
        async with session_factory() as db:
            record = QALog(
                trace_id=trace_id,
                user_id=user_id,
                source="web",
                question=question,
                answer=answer,
                queried_dept_ids=list(dept_ids),
                retrieved_chunks=_serialize_chunks(chunks),
                model_name=model_name,
                latency_ms=latency_ms,
                status=status,
                error_message=error_message,
            )
            db.add(record)
            await db.commit()
            await db.refresh(record)
            return record.id
    except Exception as exc:
        logger.warning("Failed to persist QA audit log (trace=%s): %s", trace_id, exc)
        return None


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

    session_factory = getattr(request.app.state, "db_session_factory", None)
    model_name = str(getattr(llm, "model", "") or "")
    trace_id = uuid.uuid4().hex

    async def events() -> AsyncIterator[str]:
        started = time.perf_counter()
        chunks: list[RetrievedChunk] = []
        answer_parts: list[str] = []
        try:
            chunks = await run_in_threadpool(
                retriever.retrieve,
                body.question,
                user.dept_ids,
                body.top_k,
            )
            if not chunks:
                latency_ms = int((time.perf_counter() - started) * 1000)
                qa_status = "unauthorized" if not user.dept_ids else "no_hit"
                log_id = await _persist_qa_log(
                    session_factory,
                    trace_id=trace_id,
                    user_id=user.id,
                    question=body.question,
                    answer=NO_RESULTS_MESSAGE,
                    dept_ids=user.dept_ids,
                    chunks=[],
                    model_name=model_name,
                    latency_ms=latency_ms,
                    status=qa_status,
                )
                yield _event("token", {"text": NO_RESULTS_MESSAGE})
                yield _event("done", {"sources": [], "trace_id": trace_id, "log_id": log_id})
                return

            async for text in llm.stream_answer(body.question, chunks):
                answer_parts.append(text)
                yield _event("token", {"text": text})

            source_names = list(dict.fromkeys(chunk.document_title for chunk in chunks))
            citation = "\n\n引用文档：" + "、".join(source_names)
            answer_parts.append(citation)
            yield _event("token", {"text": citation})

            latency_ms = int((time.perf_counter() - started) * 1000)
            log_id = await _persist_qa_log(
                session_factory,
                trace_id=trace_id,
                user_id=user.id,
                question=body.question,
                answer="".join(answer_parts),
                dept_ids=user.dept_ids,
                chunks=chunks,
                model_name=model_name,
                latency_ms=latency_ms,
                status="success",
            )
            yield _event(
                "done",
                {
                    "sources": source_names,
                    "chunks": _serialize_chunks(chunks),
                    "trace_id": trace_id,
                    "log_id": log_id,
                },
            )
        except Exception as exc:
            logger.exception("Chat streaming failed (trace=%s)", trace_id)
            latency_ms = int((time.perf_counter() - started) * 1000)
            await _persist_qa_log(
                session_factory,
                trace_id=trace_id,
                user_id=user.id,
                question=body.question,
                answer="".join(answer_parts) or None,
                dept_ids=user.dept_ids,
                chunks=chunks,
                model_name=model_name,
                latency_ms=latency_ms,
                status="error",
                error_message=str(exc),
            )
            # Do not leak backend details (or turn an error into a fabricated answer).
            yield _event("error", {"message": "问答服务暂时不可用，请稍后重试", "trace_id": trace_id})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
