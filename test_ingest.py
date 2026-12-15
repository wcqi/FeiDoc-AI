#!/usr/bin/env python3
"""Standalone local ingestion verification script for FeiDoc AI (Stage 1).

Usage examples:
  # 1. Real Qdrant + OpenAI-compatible Embedding API (configured in `.env`)
  python test_ingest.py ./sample.pdf --allowed-depts dept_rd

  # 2. Multiple allowed departments + custom doc_id + retrieval check
  python test_ingest.py ./sample.pdf --allowed-depts dept_rd dept_arch --doc-id demo_001 --verify-query "架构规范"

  # 3. Offline local smoke test without external API key or Docker Qdrant
  python test_ingest.py ./sample.pdf --allowed-depts dept_rd --mock-embedding --in-memory-qdrant
"""

from __future__ import annotations

import argparse
import io
import sys
from collections.abc import Sequence
from pathlib import Path

# Ensure UTF-8 console output on Windows terminals
if isinstance(sys.stdout, io.TextIOWrapper):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if isinstance(sys.stderr, io.TextIOWrapper):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Make `backend/app` importable when running from repository root
REPO_ROOT = Path(__file__).resolve().parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.rag.chunker.text_splitter import SmartTextChunker
from app.rag.embedder.openai_embedder import (
    BaseEmbedder,
    MockHashEmbedder,
    OpenAIEmbedder,
)
from app.rag.ingest import DocumentIngestionPipeline, IngestResult
from app.rag.retriever.qdrant_store import QdrantVectorStore

REQUIRED_PAYLOAD_KEYS = ("doc_id", "filename", "chunk_index", "text", "allowed_depts")


def _mask_secret(secret: str) -> str:
    s = secret.strip()
    if not s:
        return "<empty>"
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


def _flatten_depts(raw_depts: Sequence[str]) -> list[str]:
    depts: list[str] = []
    for item in raw_depts:
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in depts:
                depts.append(cleaned)
    return depts


def run_ingest_test(
    file_path: str | Path,
    allowed_depts: Sequence[str] = ("dept_rd",),
    *,
    doc_id: str | None = None,
    chunk_size: int = 500,
    chunk_overlap: int = 100,
    collection_name: str | None = None,
    mock_embedding: bool = False,
    in_memory_qdrant: bool = False,
    verify_query: str | None = None,
    preview_limit: int = 3,
) -> IngestResult:
    """Run end-to-end document ingestion and verify Qdrant persistence & dept isolation."""
    settings = get_settings()
    target_path = Path(file_path).expanduser().resolve()
    depts = _flatten_depts(list(allowed_depts))

    print("=" * 72)
    print("FeiDoc AI - Stage 1 Document Ingestion Verification")
    print("=" * 72)
    print(f"File          : {target_path}")
    print(f"Allowed Depts : {depts}")
    print(f"Chunk Config  : size={chunk_size}, overlap={chunk_overlap}")
    if mock_embedding:
        print(f"Embedder      : MockHashEmbedder (dim={settings.embedding_dim}) [OFFLINE MODE]")
    else:
        print(
            f"Embedder      : {settings.embedding_model} @ {settings.embedding_base_url} "
            f"(key={_mask_secret(settings.embedding_api_key)}, dim={settings.embedding_dim})"
        )
    effective_collection = collection_name or settings.qdrant_collection
    if in_memory_qdrant:
        print(f"Qdrant        : :memory: / collection='{effective_collection}' [IN-MEMORY MODE]")
    else:
        print(
            f"Qdrant        : http://{settings.qdrant_host}:{settings.qdrant_http_port} "
            f"/ collection='{effective_collection}'"
        )
    print("-" * 72)

    embedder: BaseEmbedder = (
        MockHashEmbedder(dimensions=settings.embedding_dim)
        if mock_embedding
        else OpenAIEmbedder()
    )
    store = QdrantVectorStore(
        collection_name=effective_collection,
        in_memory=in_memory_qdrant,
    )
    chunker = SmartTextChunker(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    pipeline = DocumentIngestionPipeline(
        chunker=chunker,
        embedder=embedder,
        vector_store=store,
    )

    # Step 1: Parse -> Chunk -> Embed -> Upsert
    result = pipeline.ingest_file(
        file_path=target_path,
        allowed_depts=depts,
        doc_id=doc_id,
    )
    print(
        f"[1/3] Ingestion completed in {result.elapsed_ms} ms | "
        f"doc_id={result.doc_id} | pages={result.total_pages} | "
        f"chunks={result.chunk_count} | vector_dim={result.vector_dim}"
    )

    # Step 2: Read back from Qdrant and verify Payload schema
    stored_points = store.scroll_by_doc_id(result.doc_id, limit=max(result.chunk_count + 10, 100))
    if len(stored_points) != result.chunk_count:
        raise AssertionError(
            f"Qdrant verification failed: expected {result.chunk_count} points for "
            f"doc_id='{result.doc_id}', found {len(stored_points)}."
        )

    for point in stored_points:
        payload = point["payload"]
        missing = [key for key in REQUIRED_PAYLOAD_KEYS if key not in payload]
        if missing:
            raise AssertionError(f"Point {point['id']} missing required payload keys: {missing}")
        if payload["doc_id"] != result.doc_id:
            raise AssertionError(f"Unexpected doc_id in payload: {payload['doc_id']}")
        if payload["allowed_depts"] != result.allowed_depts:
            raise AssertionError(
                f"Unexpected allowed_depts in payload: {payload['allowed_depts']}"
            )
        if not str(payload["text"]).strip():
            raise AssertionError(f"Point {point['id']} has empty text payload.")

    print(
        f"[2/3] Qdrant payload verification PASSED ({len(stored_points)} points verified, "
        f"all required fields present: {', '.join(REQUIRED_PAYLOAD_KEYS)})"
    )

    # Step 3: Verify Department Pre-filtering Isolation
    authorized_count = store.count_by_filter(
        doc_id=result.doc_id,
        allowed_depts=result.allowed_depts,
    )
    unauthorized_dept = "__dept_unauthorized__"
    unauthorized_count = store.count_by_filter(
        doc_id=result.doc_id,
        allowed_depts=[unauthorized_dept],
    )
    if authorized_count != result.chunk_count or unauthorized_count != 0:
        raise AssertionError(
            f"Department isolation check failed: authorized_count={authorized_count}, "
            f"unauthorized_count={unauthorized_count}"
        )
    print(
        f"[3/3] Department Pre-filtering verification PASSED | "
        f"authorized({result.allowed_depts})={authorized_count} hits, "
        f"unauthorized(['{unauthorized_dept}'])={unauthorized_count} hits"
    )

    # Print sample chunks
    print("-" * 72)
    print(f"Sample stored chunks (showing up to {min(preview_limit, len(stored_points))}):")
    for point in stored_points[:preview_limit]:
        p = point["payload"]
        snippet = str(p["text"]).replace("\n", " ")[:120]
        print(
            f"  - chunk_index={p['chunk_index']} | page={p.get('page_number')} | "
            f"heading={p.get('heading')!r} | allowed_depts={p['allowed_depts']}"
        )
        print(f"    text: {snippet}{'...' if len(str(p['text'])) > 120 else ''}")

    # Optional vector search verification
    if verify_query:
        print("-" * 72)
        print(f"Optional query check: {verify_query!r}")
        query_vec = embedder.embed_query(verify_query)
        auth_hits = store.search(
            query_vec,
            user_dept_ids=result.allowed_depts,
            top_k=3,
            doc_id=result.doc_id,
        )
        unauth_hits = store.search(
            query_vec,
            user_dept_ids=[unauthorized_dept],
            top_k=3,
            doc_id=result.doc_id,
        )
        print(
            f"  Authorized search hits  : {len(auth_hits)} "
            f"(top score={auth_hits[0]['score']:.4f})"
            if auth_hits
            else "  Authorized search hits  : 0"
        )
        print(f"  Unauthorized search hits: {len(unauth_hits)} (expected 0)")
        if unauth_hits:
            raise AssertionError("Unauthorized department search unexpectedly returned results!")

    print("=" * 72)
    print("SUCCESS: Document ingested and verified in Qdrant.")
    print("=" * 72)
    return result


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="FeiDoc AI standalone local test script for document ingestion into Qdrant."
    )
    parser.add_argument(
        "file_path",
        type=Path,
        help="Path to a local document (.pdf, .docx, .md, .txt)",
    )
    parser.add_argument(
        "--allowed-depts",
        nargs="+",
        default=["dept_rd"],
        help='Authorized department IDs (default: ["dept_rd"]). Example: --allowed-depts dept_rd dept_arch',
    )
    parser.add_argument(
        "--doc-id",
        default=None,
        help="Optional custom doc_id (auto-generated if omitted)",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=500,
        help="Target characters per chunk (default: 500)",
    )
    parser.add_argument(
        "--chunk-overlap",
        type=int,
        default=100,
        help="Overlap characters between consecutive chunks (default: 100)",
    )
    parser.add_argument(
        "--collection",
        default=None,
        help="Override QDRANT_COLLECTION from .env",
    )
    parser.add_argument(
        "--mock-embedding",
        action="store_true",
        help="Use deterministic local mock embeddings instead of calling the Embedding API",
    )
    parser.add_argument(
        "--in-memory-qdrant",
        action="store_true",
        help="Use Qdrant in-memory mode instead of connecting to the Qdrant server",
    )
    parser.add_argument(
        "--verify-query",
        default=None,
        help="Optional query text to verify department-filtered vector search after ingestion",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        run_ingest_test(
            file_path=args.file_path,
            allowed_depts=args.allowed_depts,
            doc_id=args.doc_id,
            chunk_size=args.chunk_size,
            chunk_overlap=args.chunk_overlap,
            collection_name=args.collection,
            mock_embedding=args.mock_embedding,
            in_memory_qdrant=args.in_memory_qdrant,
            verify_query=args.verify_query,
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"\n[ERROR] Ingestion verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
