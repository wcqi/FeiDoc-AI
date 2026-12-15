from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient
from qdrant_client import models

from app.main import create_app
from app.services.rag.retriever import HybridRetriever, RetrievedChunk


@dataclass
class Point:
    id: str
    payload: dict[str, Any]
    score: float = 1.0


class FakeQdrant:
    """Small Qdrant double that honors MatchAny and records every filter."""

    def __init__(self) -> None:
        self.points = [
            Point("dept-a", {"content": "研发部发布了新版部署流程", "document_title": "A 部门部署规范", "allowed_depts": [10]}),
            Point("dept-b", {"content": "研发部发布了新版部署流程", "document_title": "B 部门部署规范", "allowed_depts": [20]}),
        ]
        self.filters: list[models.Filter] = []

    @staticmethod
    def _allowed(point: Point, query_filter: models.Filter) -> bool:
        condition = query_filter.must[0]
        user_depts = set(condition.match.any)
        return bool(user_depts.intersection(point.payload[condition.key]))

    def query_points(self, *, query_filter: models.Filter, **kwargs: Any) -> Any:
        self.filters.append(query_filter)
        candidates = [point for point in self.points if self._allowed(point, query_filter)]
        return type("QueryResult", (), {"points": candidates})()

    def scroll(self, *, scroll_filter: models.Filter, **kwargs: Any) -> tuple[list[Point], None]:
        self.filters.append(scroll_filter)
        return [point for point in self.points if self._allowed(point, scroll_filter)], None


def test_department_a_search_cannot_return_department_b_only_document() -> None:
    qdrant = FakeQdrant()
    retriever = HybridRetriever(qdrant, embed_query=lambda _: [0.1, 0.2])

    results = retriever.retrieve("新版部署流程", user_dept_ids=[10], top_k=5)

    assert [chunk.id for chunk in results] == ["dept-a"]
    assert all(chunk.payload["allowed_depts"] == [10] for chunk in results)
    # The ACL condition is sent to both the dense path and the BM25 corpus scan.
    assert len(qdrant.filters) == 2
    for condition in qdrant.filters:
        assert condition.must[0].key == "allowed_depts"
        assert condition.must[0].match.any == [10]


def test_empty_department_membership_fails_closed_without_qdrant_calls() -> None:
    qdrant = FakeQdrant()
    retriever = HybridRetriever(qdrant, embed_query=lambda _: [0.1, 0.2])

    assert retriever.retrieve("新版部署流程", user_dept_ids=[], top_k=5) == []
    assert qdrant.filters == []


class EmptyRetriever:
    def retrieve(self, query: str, dept_ids: list[int], top_k: int) -> list[Any]:
        return []


class MustNotRunLLM:
    async def stream_answer(self, question: str, chunks: list[Any]):
        raise AssertionError("LLM must not run when retrieval returns no authorized chunks")
        yield ""


class RecordingLLM:
    def __init__(self) -> None:
        self.seen_chunks: list[str] = []

    async def stream_answer(self, question: str, chunks: list[RetrievedChunk]):
        self.seen_chunks = [chunk.id for chunk in chunks]
        yield "根据资料，部署流程已更新。[1]"


def test_stream_endpoint_returns_no_access_message_without_calling_llm() -> None:
    app = create_app(
        retriever=EmptyRetriever(),
        llm=MustNotRunLLM(),
        auth_resolver=lambda _request: {"id": 7, "dept_ids": [10]},
    )

    response = TestClient(app).post("/api/chat/stream", json={"question": "B 部门的部署流程是什么？"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "未找到相关资料或您无权查看" in response.text


def test_department_a_user_gets_only_a_document_in_streamed_answer() -> None:
    qdrant = FakeQdrant()
    llm = RecordingLLM()
    app = create_app(
        retriever=HybridRetriever(qdrant, embed_query=lambda _: [0.1, 0.2]),
        llm=llm,
        auth_resolver=lambda _request: {"id": 7, "dept_ids": [10]},
    )

    response = TestClient(app).post(
        "/api/chat/stream",
        json={"question": "新版部署流程", "user_dept_ids": [20]},
    )

    assert response.status_code == 200
    assert llm.seen_chunks == ["dept-a"]
    assert "A 部门部署规范" in response.text
    assert "B 部门部署规范" not in response.text
    assert "引用文档" in response.text


def test_reranker_cannot_add_a_document_outside_authorized_candidates() -> None:
    qdrant = FakeQdrant()
    unauthorized = RetrievedChunk(
        id="dept-b",
        content="secret",
        document_title="B 部门部署规范",
        payload={"allowed_depts": [20]},
    )
    retriever = HybridRetriever(
        qdrant,
        embed_query=lambda _: [0.1, 0.2],
        reranker=lambda _query, _chunks: [unauthorized],
    )

    assert retriever.retrieve("新版部署流程", user_dept_ids=[10]) == []
