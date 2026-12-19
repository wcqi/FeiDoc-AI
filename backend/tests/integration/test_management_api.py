from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import jwt_chat_auth_resolver
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models import Department, User, UserDepartment
from app.rag.chunker.text_splitter import SmartTextChunker
from app.rag.embedder.openai_embedder import MockHashEmbedder
from app.rag.ingest import DocumentIngestionPipeline
from app.rag.retriever.qdrant_store import QdrantVectorStore
from app.services.rag.retriever import HybridRetriever, RetrievedChunk


class StubLLM:
    model = "stub-deepseek"

    async def stream_answer(self, question: str, chunks: list[RetrievedChunk]):
        yield f"根据文档，回答关于「{question}」的内容。[1]"


@pytest.mark.asyncio
async def test_full_rbac_org_documents_and_jwt_isolated_chat(tmp_path: Path) -> None:
    db_file = tmp_path / "test_feidoc.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    # Seed initial super_admin + HQ department
    async with session_factory() as db:
        hq = Department(name="总部", code="HQ", path="/1/")
        admin = User(
            username="admin",
            email="admin@feidoc.local",
            password_hash=hash_password("Admin@123456"),
            full_name="超级管理员",
            role="super_admin",
            is_active=True,
        )
        db.add_all([hq, admin])
        await db.flush()
        hq.path = f"/{hq.id}/"
        db.add(UserDepartment(user_id=admin.id, department_id=hq.id, is_primary=True))
        await db.commit()
        hq_id = hq.id

    # Set up in-memory Qdrant + MockHashEmbedder shared between ingestion and HybridRetriever
    store = QdrantVectorStore(collection_name="test_e2e_chunks", in_memory=True)
    embedder = MockHashEmbedder(dimensions=64)
    retriever = HybridRetriever(
        client=store.client,
        embed_query=embedder.embed_query,
        collection_name="test_e2e_chunks",
    )

    test_app = create_app(
        retriever=retriever,
        llm=StubLLM(),
        auth_resolver=jwt_chat_auth_resolver,
        db_session_factory=session_factory,
    )

    async def override_get_db():
        async with session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Admin login & /me
        login_resp = await client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "Admin@123456"}
        )
        assert login_resp.status_code == 200
        admin_token = login_resp.json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        me_resp = await client.get("/api/v1/auth/me", headers=admin_headers)
        assert me_resp.status_code == 200
        assert me_resp.json()["role"] == "super_admin"

        # 2. Create RD and HR departments under HQ
        rd_resp = await client.post(
            "/api/v1/departments",
            headers=admin_headers,
            json={"name": "研发部", "code": "RD", "parent_id": hq_id},
        )
        hr_resp = await client.post(
            "/api/v1/departments",
            headers=admin_headers,
            json={"name": "人力部", "code": "HR", "parent_id": hq_id},
        )
        assert rd_resp.status_code == 201 and hr_resp.status_code == 201
        rd_id = rd_resp.json()["id"]
        hr_id = hr_resp.json()["id"]

        tree_resp = await client.get("/api/v1/departments?tree=true", headers=admin_headers)
        assert tree_resp.status_code == 200
        assert len(tree_resp.json()[0]["children"]) == 2

        # 3. Create RD member & HR member with Feishu open_id
        u_rd = await client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={
                "username": "alice_rd",
                "password": "User@123456",
                "full_name": "Alice",
                "role": "member",
                "feishu_open_id": "ou_alice_rd",
                "department_ids": [rd_id],
            },
        )
        u_hr = await client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={
                "username": "bob_hr",
                "password": "User@123456",
                "full_name": "Bob",
                "role": "member",
                "feishu_open_id": "ou_bob_hr",
                "department_ids": [hr_id],
            },
        )
        assert u_rd.status_code == 201 and u_hr.status_code == 201

        # Member login & RBAC guard check
        rd_token = (
            await client.post(
                "/api/v1/auth/login", json={"username": "alice_rd", "password": "User@123456"}
            )
        ).json()["access_token"]
        hr_token = (
            await client.post(
                "/api/v1/auth/login", json={"username": "bob_hr", "password": "User@123456"}
            )
        ).json()["access_token"]

        forbidden_resp = await client.get(
            "/api/v1/users", headers={"Authorization": f"Bearer {rd_token}"}
        )
        assert forbidden_resp.status_code == 403

        # 4. Upload RD-only document via authenticated endpoint
        md_content = (
            "# 研发部灰度发布规范\n\n"
            "所有核心微服务发布必须先经过金丝雀集群 10% 流量验证，再全量放量。"
        ).encode()
        mock_task = MagicMock(id="task-doc-1")
        with (
            patch(
                "app.api.v1.documents.ingest_document_task.delay", return_value=mock_task
            ) as mock_delay,
            patch("app.core.config.Settings.resolved_upload_dir", new=tmp_path / "uploads"),
        ):
            doc_resp = await client.post(
                "/api/v1/documents",
                headers=admin_headers,
                files={"file": ("canary_release.md", md_content, "text/markdown")},
                data={"department_ids": f"[{rd_id}]", "title": "研发部灰度发布规范"},
            )
        assert doc_resp.status_code == 201
        doc_data = doc_resp.json()
        doc_id = doc_data["id"]
        assert doc_data["allowed_dept_ids"] == [rd_id]
        mock_delay.assert_called_once()

        # RD member sees the doc; HR member does NOT see the doc
        rd_docs = await client.get(
            "/api/v1/documents", headers={"Authorization": f"Bearer {rd_token}"}
        )
        hr_docs = await client.get(
            "/api/v1/documents", headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert rd_docs.json()["total"] == 1
        assert hr_docs.json()["total"] == 0

        # 5. Run real ingestion into in-memory Qdrant with integer allowed_depts=[rd_id]
        saved_file = tmp_path / "canary_release.md"
        saved_file.write_bytes(md_content)
        pipeline = DocumentIngestionPipeline(
            chunker=SmartTextChunker(chunk_size=300, chunk_overlap=50),
            embedder=embedder,
            vector_store=store,
        )
        pipeline.ingest_file(
            file_path=saved_file,
            allowed_depts=[rd_id],
            doc_id=str(doc_id),
            filename="canary_release.md",
            extra_metadata={"document_title": "研发部灰度发布规范"},
        )

        # 6. Chat SSE via JWT: RD member gets answer + citation; HR member gets blocked/no-hit
        rd_chat = await client.post(
            "/api/chat/stream",
            headers={"Authorization": f"Bearer {rd_token}"},
            json={"question": "金丝雀发布流量比例是多少？"},
        )
        assert rd_chat.status_code == 200
        assert "研发部灰度发布规范" in rd_chat.text

        hr_chat = await client.post(
            "/api/chat/stream",
            headers={"Authorization": f"Bearer {hr_token}"},
            json={"question": "金丝雀发布流量比例是多少？"},
        )
        assert hr_chat.status_code == 200
        assert "未找到相关资料或您无权查看" in hr_chat.text
        assert "研发部灰度发布规范" not in hr_chat.text

        # 7. QA Logs audit & feedback & dashboard stats
        logs_resp = await client.get("/api/v1/qa-logs", headers=admin_headers)
        assert logs_resp.status_code == 200
        logs_items = logs_resp.json()["items"]
        assert len(logs_items) == 2
        rd_log = next(item for item in logs_items if item["status"] == "success")
        assert rd_log["queried_dept_ids"] == [rd_id]

        fb_resp = await client.post(
            f"/api/v1/qa-logs/{rd_log['id']}/feedback",
            headers=admin_headers,
            json={"feedback": 1},
        )
        assert fb_resp.status_code == 200
        assert fb_resp.json()["feedback"] == 1

        # 8. Update permissions (add HR) & verify permission_version increments and sync task dispatches
        with patch(
            "app.api.v1.documents.sync_document_permissions_task.delay",
            return_value=MagicMock(id="sync-1"),
        ) as mock_sync:
            perm_resp = await client.put(
                f"/api/v1/documents/{doc_id}/permissions",
                headers=admin_headers,
                json={"department_ids": [rd_id, hr_id]},
            )
        assert perm_resp.status_code == 200
        assert perm_resp.json()["permission_version"] == 2
        assert perm_resp.json()["allowed_dept_ids"] == sorted([rd_id, hr_id])
        mock_sync.assert_called_once()

        # Dashboard overview
        stats_resp = await client.get("/api/v1/dashboard/stats", headers=admin_headers)
        assert stats_resp.status_code == 200
        stats = stats_resp.json()
        assert stats["total_documents"] == 1
        assert stats["total_departments"] == 3
        assert stats["total_qa_logs"] == 2

    await engine.dispose()
