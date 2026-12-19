from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.db.base import Base
from app.feishu.message_handler import FeishuMessageService, extract_question_text
from app.models import Department, Document, QALog, User, UserDepartment
from app.rag.chunker.text_splitter import SmartTextChunker
from app.rag.embedder.openai_embedder import MockHashEmbedder
from app.rag.ingest import DocumentIngestionPipeline
from app.rag.retriever.qdrant_store import QdrantVectorStore
from app.services.rag.retriever import HybridRetriever, RetrievedChunk
from app.worker.tasks.document_tasks import ingest_document_task
from app.worker.tasks.permission_tasks import sync_document_permissions_task


class StubFeishuLLM:
    model = "stub-qwen"

    def __init__(self) -> None:
        self.calls: int = 0

    async def stream_answer(self, question: str, chunks: list[RetrievedChunk]):
        self.calls += 1
        yield f"已根据研发部文档回答「{question}」[1]"


def _setup_sync_db() -> sessionmaker[Session]:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, expire_on_commit=False)


def test_extract_question_text_strips_mentions() -> None:
    raw = json.dumps({"text": "@_user_1  报销流程是什么？ "}, ensure_ascii=False)
    assert extract_question_text(raw) == "报销流程是什么？"


def test_feishu_service_enforces_dept_isolation_and_deduplication(tmp_path: Path) -> None:
    factory = _setup_sync_db()
    with factory() as db:
        rd = Department(name="研发部", code="RD", path="/1/")
        hr = Department(name="人力部", code="HR", path="/2/")
        alice = User(
            username="alice",
            password_hash=hash_password("Pass@123"),
            full_name="Alice",
            role="member",
            feishu_open_id="ou_alice",
            is_active=True,
        )
        bob = User(
            username="bob",
            password_hash=hash_password("Pass@123"),
            full_name="Bob",
            role="member",
            feishu_open_id="ou_bob",
            is_active=True,
        )
        db.add_all([rd, hr, alice, bob])
        db.flush()
        db.add(UserDepartment(user_id=alice.id, department_id=rd.id, is_primary=True))
        db.add(UserDepartment(user_id=bob.id, department_id=hr.id, is_primary=True))
        db.commit()
        rd_id, hr_id = rd.id, hr.id

    store = QdrantVectorStore(collection_name="feishu_test", in_memory=True)
    embedder = MockHashEmbedder(dimensions=64)
    doc_file = tmp_path / "rd_arch.md"
    doc_file.write_text("# 研发部发布手册\n\n灰度发布必须先部署到预发环境。", encoding="utf-8")

    DocumentIngestionPipeline(
        chunker=SmartTextChunker(chunk_size=300, chunk_overlap=50),
        embedder=embedder,
        vector_store=store,
    ).ingest_file(
        file_path=doc_file,
        allowed_depts=[rd_id],
        doc_id="101",
        filename="rd_arch.md",
        extra_metadata={"document_title": "研发部发布手册"},
    )

    retriever = HybridRetriever(
        client=store.client,
        embed_query=embedder.embed_query,
        collection_name="feishu_test",
    )
    llm = StubFeishuLLM()
    service = FeishuMessageService(retriever=retriever, llm=llm, session_factory=factory)

    # 1. Unbound Feishu user -> denied without calling LLM
    unbound = service.handle_text_message(
        open_id="ou_unknown",
        chat_id="oc_1",
        message_id="om_1",
        raw_content=json.dumps({"text": "灰度发布流程"}),
    )
    assert unbound.status == "unauthorized"
    assert "ou_unknown" in unbound.card_json
    assert llm.calls == 0

    # 2. HR user -> pre-filtered out, zero hits, LLM not called
    hr_res = service.handle_text_message(
        open_id="ou_bob",
        chat_id="oc_1",
        message_id="om_2",
        raw_content=json.dumps({"text": "灰度发布流程"}),
    )
    assert hr_res.status == "no_hit"
    assert "未找到相关资料或您无权查看" in hr_res.card_json
    assert llm.calls == 0

    # 3. RD user -> hits RD doc, returns card with citation
    rd_res = service.handle_text_message(
        open_id="ou_alice",
        chat_id="oc_1",
        message_id="om_3",
        raw_content=json.dumps({"text": "@_user_1 灰度发布流程"}),
    )
    assert rd_res.status == "success"
    assert rd_res.sources == ["研发部发布手册"]
    assert "研发部发布手册" in rd_res.card_json
    assert llm.calls == 1

    # 4. Duplicate message_id -> skipped without re-running LLM
    dup = service.handle_text_message(
        open_id="ou_alice",
        chat_id="oc_1",
        message_id="om_3",
        raw_content=json.dumps({"text": "@_user_1 灰度发布流程"}),
    )
    assert dup.skipped is True
    assert dup.status == "duplicate"
    assert llm.calls == 1

    # 5. Permission sync task grants HR access -> Bob can now retrieve it
    with patch("app.worker.tasks.permission_tasks.QdrantVectorStore", return_value=store):
        sync_res = sync_document_permissions_task.run(
            doc_id="101",
            allowed_depts=[rd_id, hr_id],
            permission_version=2,
        )
    assert sync_res["permission_version"] == 2

    hr_after = service.handle_text_message(
        open_id="ou_bob",
        chat_id="oc_1",
        message_id="om_4",
        raw_content=json.dumps({"text": "灰度发布流程"}),
    )
    assert hr_after.status == "success"
    assert hr_after.sources == ["研发部发布手册"]

    # Verify audit logs recorded in DB
    with factory() as db:
        logs = list(db.scalars(select(QALog)).all())
        assert len(logs) == 4
        assert all(log.source == "feishu" for log in logs)


def test_ingest_document_task_updates_db_document_status(tmp_path: Path) -> None:
    factory = _setup_sync_db()
    doc_file = tmp_path / "onboarding.md"
    doc_file.write_text("# 新员工入职指引\n\n入职第一天领取电脑并开通飞书。", encoding="utf-8")

    with factory() as db:
        doc = Document(
            title="新员工入职指引",
            file_name="onboarding.md",
            file_ext="md",
            file_size=doc_file.stat().st_size,
            file_hash="b" * 64,
            storage_path=str(doc_file),
            status="pending",
        )
        db.add(doc)
        db.commit()
        doc_db_id = doc.id

    store = QdrantVectorStore(collection_name="task_status_test", in_memory=True)
    embedder = MockHashEmbedder(dimensions=64)

    @contextmanager
    def _fake_sync_db():
        with factory() as s:
            yield s

    def _make_pipeline(*, chunker=None):
        return DocumentIngestionPipeline(chunker=chunker, embedder=embedder, vector_store=store)

    with (
        patch("app.worker.tasks.document_tasks.get_sync_db", side_effect=_fake_sync_db),
        patch("app.worker.tasks.document_tasks.DocumentIngestionPipeline", side_effect=_make_pipeline),
    ):
        result = ingest_document_task.run(
            doc_id=str(doc_db_id),
            file_path=str(doc_file),
            filename="onboarding.md",
            allowed_depts=[1],
            document_db_id=doc_db_id,
            document_title="新员工入职指引",
        )

    assert result["status"] == "completed"
    with factory() as db:
        refreshed = db.scalar(select(Document).where(Document.id == doc_db_id))
        assert refreshed is not None
        assert refreshed.status == "completed"
        assert refreshed.chunk_count == result["chunk_count"]
        assert refreshed.error_message is None
