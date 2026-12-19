from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.chat import NO_RESULTS_MESSAGE, _serialize_chunks
from app.db.session import get_sync_session_factory
from app.feishu.card_builder import (
    build_answer_card,
    build_no_access_card,
    build_unbound_user_card,
)
from app.feishu.user_resolver import resolve_feishu_user
from app.models import QALog
from app.services.rag.retriever import RetrievedChunk

logger = logging.getLogger(__name__)

_MENTION_TAG_RE = re.compile(r"@_user_\d+\s*")


def extract_question_text(raw_content: str) -> str:
    """Extract plain user question from Feishu text message JSON and strip @mention placeholders."""
    text = raw_content or ""
    try:
        parsed = json.loads(raw_content)
        if isinstance(parsed, dict):
            text = str(parsed.get("text") or "")
    except (TypeError, json.JSONDecodeError):
        pass
    return _MENTION_TAG_RE.sub("", text).strip()


@dataclass(slots=True)
class FeishuReplyResult:
    skipped: bool
    status: str
    card_json: str = ""
    trace_id: str = ""
    sources: list[str] | None = None


class FeishuMessageService:
    """Handle incoming Feishu messages with strict department Pre-filtering and QA audit logging."""

    def __init__(
        self,
        *,
        retriever: Any,
        llm: Any,
        session_factory: sessionmaker[Session] | None = None,
        top_k: int = 5,
    ) -> None:
        self.retriever = retriever
        self.llm = llm
        self.session_factory = session_factory or get_sync_session_factory()
        self.top_k = top_k
        self._seen_messages: set[str] = set()

    def _is_duplicate_message(self, message_id: str) -> bool:
        if not message_id:
            return False
        if message_id in self._seen_messages:
            return True
        with self.session_factory() as db:
            exists = db.scalar(
                select(QALog.id).where(QALog.feishu_message_id == message_id).limit(1)
            )
            if exists is not None:
                self._seen_messages.add(message_id)
                return True
        return False

    def _record_log(
        self,
        *,
        trace_id: str,
        user_id: int | None,
        chat_id: str | None,
        message_id: str | None,
        question: str,
        answer: str | None,
        dept_ids: list[int],
        chunks: list[RetrievedChunk],
        latency_ms: int,
        status: str,
        error_message: str | None = None,
    ) -> None:
        model_name = str(getattr(self.llm, "model", "") or "")
        with self.session_factory() as db:
            db.add(
                QALog(
                    trace_id=trace_id,
                    user_id=user_id,
                    source="feishu",
                    feishu_chat_id=chat_id,
                    feishu_message_id=message_id,
                    question=question,
                    answer=answer,
                    queried_dept_ids=list(dept_ids),
                    retrieved_chunks=_serialize_chunks(chunks),
                    model_name=model_name,
                    latency_ms=latency_ms,
                    status=status,
                    error_message=error_message,
                )
            )
            db.commit()

    async def _collect_answer(self, question: str, chunks: list[RetrievedChunk]) -> str:
        parts: list[str] = []
        async for token in self.llm.stream_answer(question, chunks):
            parts.append(token)
        return "".join(parts).strip()

    def handle_text_message(
        self,
        *,
        open_id: str,
        chat_id: str,
        message_id: str,
        raw_content: str,
    ) -> FeishuReplyResult:
        """Process a Feishu message end-to-end and return an interactive card payload."""
        if self._is_duplicate_message(message_id):
            logger.info("Ignoring duplicate Feishu message_id='%s'", message_id)
            return FeishuReplyResult(skipped=True, status="duplicate")

        question = extract_question_text(raw_content)
        if not question:
            return FeishuReplyResult(skipped=True, status="empty")

        if message_id:
            self._seen_messages.add(message_id)

        trace_id = uuid.uuid4().hex
        started = time.perf_counter()

        user = resolve_feishu_user(open_id, session_factory=self.session_factory)
        if user is None:
            latency_ms = int((time.perf_counter() - started) * 1000)
            self._record_log(
                trace_id=trace_id,
                user_id=None,
                chat_id=chat_id,
                message_id=message_id,
                question=question,
                answer="飞书账号未绑定系统权限",
                dept_ids=[],
                chunks=[],
                latency_ms=latency_ms,
                status="unauthorized",
            )
            return FeishuReplyResult(
                skipped=False,
                status="unauthorized",
                card_json=build_unbound_user_card(open_id),
                trace_id=trace_id,
                sources=[],
            )

        if not user.dept_ids:
            latency_ms = int((time.perf_counter() - started) * 1000)
            self._record_log(
                trace_id=trace_id,
                user_id=user.user_id,
                chat_id=chat_id,
                message_id=message_id,
                question=question,
                answer=NO_RESULTS_MESSAGE,
                dept_ids=[],
                chunks=[],
                latency_ms=latency_ms,
                status="unauthorized",
            )
            return FeishuReplyResult(
                skipped=False,
                status="unauthorized",
                card_json=build_no_access_card(dept_names=user.dept_names, trace_id=trace_id),
                trace_id=trace_id,
                sources=[],
            )

        chunks: list[RetrievedChunk] = []
        try:
            # Strict Pre-filtering: only pass authoritative department IDs from PostgreSQL
            chunks = self.retriever.retrieve(question, user.dept_ids, top_k=self.top_k)
            if not chunks:
                latency_ms = int((time.perf_counter() - started) * 1000)
                self._record_log(
                    trace_id=trace_id,
                    user_id=user.user_id,
                    chat_id=chat_id,
                    message_id=message_id,
                    question=question,
                    answer=NO_RESULTS_MESSAGE,
                    dept_ids=user.dept_ids,
                    chunks=[],
                    latency_ms=latency_ms,
                    status="no_hit",
                )
                return FeishuReplyResult(
                    skipped=False,
                    status="no_hit",
                    card_json=build_no_access_card(dept_names=user.dept_names, trace_id=trace_id),
                    trace_id=trace_id,
                    sources=[],
                )

            answer = asyncio.run(self._collect_answer(question, chunks))
            source_names = list(dict.fromkeys(chunk.document_title for chunk in chunks))
            latency_ms = int((time.perf_counter() - started) * 1000)

            self._record_log(
                trace_id=trace_id,
                user_id=user.user_id,
                chat_id=chat_id,
                message_id=message_id,
                question=question,
                answer=answer,
                dept_ids=user.dept_ids,
                chunks=chunks,
                latency_ms=latency_ms,
                status="success",
            )
            return FeishuReplyResult(
                skipped=False,
                status="success",
                card_json=build_answer_card(
                    answer=answer,
                    sources=source_names,
                    dept_names=user.dept_names,
                    trace_id=trace_id,
                ),
                trace_id=trace_id,
                sources=source_names,
            )
        except Exception as exc:
            logger.exception("Feishu QA handling failed (trace=%s)", trace_id)
            latency_ms = int((time.perf_counter() - started) * 1000)
            self._record_log(
                trace_id=trace_id,
                user_id=user.user_id,
                chat_id=chat_id,
                message_id=message_id,
                question=question,
                answer=None,
                dept_ids=user.dept_ids,
                chunks=chunks,
                latency_ms=latency_ms,
                status="error",
                error_message=str(exc)[:2000],
            )
            return FeishuReplyResult(
                skipped=False,
                status="error",
                card_json=build_answer_card(
                    answer="知识库助手处理超时或暂不可用，请稍后重试。",
                    sources=(),
                    dept_names=user.dept_names,
                    trace_id=trace_id,
                    template="red",
                    title="服务暂不可用",
                ),
                trace_id=trace_id,
                sources=[],
            )
