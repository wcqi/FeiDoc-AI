from __future__ import annotations

import itertools
from pathlib import Path
from unittest.mock import MagicMock, patch

import pymupdf
import pytest
from docx import Document
from fastapi.testclient import TestClient

from app.main import app
from app.rag.chunker.text_splitter import SmartTextChunker
from app.rag.embedder.openai_embedder import MockHashEmbedder
from app.rag.ingest import DocumentIngestionPipeline
from app.rag.parser.factory import parse_document
from app.rag.retriever.qdrant_store import QdrantVectorStore, normalize_allowed_depts


def _create_sample_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "System Architecture Overview", fontsize=18)
    page1.insert_text(
        (72, 110),
        "FeiDoc AI isolates department documents before vector retrieval. "
        "Every chunk carries allowed_depts metadata in Qdrant. " * 8,
        fontsize=11,
    )

    page2 = doc.new_page()
    page2.insert_text((72, 72), "Deployment Guidelines", fontsize=18)
    page2.insert_text(
        (72, 110),
        "Celery workers parse uploaded PDFs asynchronously and write vectors in batches. "
        "Version v1.12.5 of Qdrant supports fast keyword payload filtering. " * 8,
        fontsize=11,
    )

    doc.set_toc(
        [
            [1, "System Architecture Overview", 1],
            [1, "Deployment Guidelines", 2],
        ]
    )
    doc.save(str(path))
    doc.close()
    return path


def _create_sample_docx(path: Path) -> Path:
    doc = Document()
    doc.add_heading("R&D Engineering Handbook", level=1)
    doc.add_paragraph("All services must enforce strict department-level pre-filtering.")
    doc.add_heading("1.1 API Security", level=2)
    doc.add_paragraph("Tokens expire after 24 hours. Never bypass permission filters.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Department"
    table.cell(0, 1).text = "Code"
    table.cell(1, 0).text = "R&D"
    table.cell(1, 1).text = "dept_rd"
    doc.add_page_break()
    doc.add_heading("2. Release Process", level=1)
    doc.add_paragraph("Run automated tests before merging any pull request.")
    doc.save(str(path))
    return path


def test_pdf_parser_extracts_pages_and_headings(tmp_path: Path) -> None:
    pdf_path = _create_sample_pdf(tmp_path / "arch.pdf")
    parsed = parse_document(pdf_path)

    assert parsed.filename == "arch.pdf"
    assert parsed.file_ext == ".pdf"
    assert parsed.total_pages == 2
    assert len(parsed.blocks) == 2
    assert parsed.blocks[0].page_number == 1
    assert parsed.blocks[0].heading == "System Architecture Overview"
    assert parsed.blocks[1].page_number == 2
    assert parsed.blocks[1].heading == "Deployment Guidelines"
    assert "allowed_depts" in parsed.blocks[0].text


def test_docx_parser_extracts_headings_tables_and_pages(tmp_path: Path) -> None:
    docx_path = _create_sample_docx(tmp_path / "handbook.docx")
    parsed = parse_document(docx_path)

    assert parsed.file_ext == ".docx"
    assert parsed.total_pages == 2
    headings = [b.heading for b in parsed.blocks]
    assert "R&D Engineering Handbook" in headings
    assert "1.1 API Security" in headings
    assert "2. Release Process" in headings
    assert "dept_rd" in parsed.full_text
    assert any(b.page_number == 2 for b in parsed.blocks)


def test_markdown_parser_tracks_heading_hierarchy_and_ignores_code_comments(tmp_path: Path) -> None:
    md_path = tmp_path / "guide.md"
    md_path.write_text(
        """---
title: RAG 指南
---
# 第一章 概述

这是**核心**介绍内容，包含[文档链接](https://example.com)。

```python
# 这不是标题，只是代码注释
print("hello")
```

## 1.1 权限过滤

必须在检索前使用 allowed_depts 过滤。
""",
        encoding="utf-8",
    )
    parsed = parse_document(md_path)

    assert parsed.file_ext == ".md"
    assert parsed.metadata["title"] == "RAG 指南"
    assert len(parsed.blocks) == 2
    assert parsed.blocks[0].heading == "第一章 概述"
    assert parsed.blocks[0].heading_path == ["第一章 概述"]
    assert "# 这不是标题，只是代码注释" in parsed.blocks[0].text
    assert parsed.blocks[1].heading == "1.1 权限过滤"
    assert parsed.blocks[1].heading_path == ["第一章 概述", "1.1 权限过滤"]


def test_txt_parser_detects_sections_and_reads_gbk(tmp_path: Path) -> None:
    txt_path = tmp_path / "policy.txt"
    content = (
        "第一章 考勤制度\n\n"
        "研发部门实行弹性工作制，核心工作时间为上午十点至下午五点。\n\n"
        "第二章 报销规范\n\n"
        "差旅报销需要在出差结束后七个工作日内提交电子发票。"
    )
    txt_path.write_bytes(content.encode("gbk"))

    parsed = parse_document(txt_path)
    assert parsed.file_ext == ".txt"
    assert len(parsed.blocks) == 2
    assert parsed.blocks[0].heading == "第一章 考勤制度"
    assert parsed.blocks[1].heading == "第二章 报销规范"


def test_chunker_respects_boundaries_and_overlap() -> None:
    paragraphs = [
        f"第{i}段内容：企业级知识库必须严格执行部门级权限隔离，所有向量检索都需要在检索前完成过滤。版本号为 v1.12.5。"
        for i in range(1, 25)
    ]
    text = "\n\n".join(paragraphs)

    chunker = SmartTextChunker(chunk_size=500, chunk_overlap=100)
    chunks = chunker.split_text(text)

    assert len(chunks) >= 3
    for chunk in chunks:
        assert len(chunk) <= 500
    # Chunks (except possibly the last) should break cleanly at paragraph or sentence endings
    for chunk in chunks[:-1]:
        assert chunk.endswith(("。", "！", "？", "\n"))
    # Consecutive chunks should share overlapping content
    for prev, curr in itertools.pairwise(chunks):
        overlap_probe = prev[-40:]
        assert any(overlap_probe[i : i + 12] in curr for i in range(0, 28, 4))


def test_ingestion_pipeline_writes_required_payload_and_enforces_dept_isolation(
    tmp_path: Path,
) -> None:
    pdf_path = _create_sample_pdf(tmp_path / "rd_spec.pdf")
    store = QdrantVectorStore(collection_name="test_feidoc_chunks", in_memory=True)
    embedder = MockHashEmbedder(dimensions=128)
    pipeline = DocumentIngestionPipeline(
        chunker=SmartTextChunker(chunk_size=300, chunk_overlap=60),
        embedder=embedder,
        vector_store=store,
    )

    result = pipeline.ingest_file(
        file_path=pdf_path,
        allowed_depts=["dept_rd"],
        doc_id="doc_rd_001",
    )

    assert result.doc_id == "doc_rd_001"
    assert result.chunk_count >= 2
    assert result.allowed_depts == ["dept_rd"]

    stored = store.scroll_by_doc_id("doc_rd_001")
    assert len(stored) == result.chunk_count
    for idx, item in enumerate(stored):
        payload = item["payload"]
        assert payload["doc_id"] == "doc_rd_001"
        assert payload["filename"] == "rd_spec.pdf"
        assert payload["chunk_index"] == idx
        assert payload["allowed_depts"] == ["dept_rd"]
        assert isinstance(payload["text"], str) and len(payload["text"]) > 0
        assert payload["page_number"] in (1, 2)
        assert payload["heading"] in ("System Architecture Overview", "Deployment Guidelines")

    # Authorized search hits vs unauthorized search returns 0
    query_vec = embedder.embed_query("Qdrant allowed_depts vector retrieval")
    rd_hits = store.search(query_vec, user_dept_ids=["dept_rd"], top_k=5)
    hr_hits = store.search(query_vec, user_dept_ids=["dept_hr"], top_k=5)
    empty_hits = store.search(query_vec, user_dept_ids=[], top_k=5)

    assert len(rd_hits) > 0
    assert len(hr_hits) == 0
    assert len(empty_hits) == 0


def test_empty_allowed_depts_is_rejected() -> None:
    with pytest.raises(ValueError, match="allowed_depts"):
        normalize_allowed_depts([])
    with pytest.raises(ValueError, match="allowed_depts"):
        normalize_allowed_depts(["   "])


def test_upload_endpoint_saves_file_and_dispatches_celery_task(tmp_path: Path) -> None:
    pdf_path = _create_sample_pdf(tmp_path / "upload_test.pdf")
    mock_async = MagicMock(id="celery-task-123")

    with (
        patch("app.api.v1.documents.ingest_document_task.delay", return_value=mock_async) as mock_delay,
        patch("app.core.config.Settings.resolved_upload_dir", new=tmp_path / "uploads"),
    ):
        client = TestClient(app)
        with pdf_path.open("rb") as f:
            resp = client.post(
                "/api/v1/documents/upload",
                files={"file": ("upload_test.pdf", f, "application/pdf")},
                data={"allowed_depts": '["dept_rd", "dept_arch"]', "doc_id": "doc_up_01"},
            )

    assert resp.status_code == 202
    body = resp.json()
    assert body["doc_id"] == "doc_up_01"
    assert body["filename"] == "upload_test.pdf"
    assert body["allowed_depts"] == ["dept_rd", "dept_arch"]
    assert body["task_id"] == "celery-task-123"
    assert body["status"] == "pending"
    assert Path(body["storage_path"]).exists()
    mock_delay.assert_called_once()
