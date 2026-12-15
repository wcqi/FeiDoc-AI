"""Vector storage and department-isolated retrieval."""

from app.rag.retriever.qdrant_store import QdrantVectorStore, normalize_allowed_depts

__all__ = ["QdrantVectorStore", "normalize_allowed_depts"]
