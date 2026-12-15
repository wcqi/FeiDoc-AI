"""FastAPI application factory for the FeiDoc AI core chat API."""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI
from qdrant_client import QdrantClient

from app.api.chat import router as chat_router
from app.services.llm import OpenAIChatStreamer
from app.services.rag.embeddings import OpenAIQueryEmbedder
from app.services.rag.retriever import HybridRetriever


def create_app(*, retriever: Any = None, llm: Any = None, auth_resolver: Any = None) -> FastAPI:
    """Create the API and inject production or test service implementations.

    auth_resolver must validate the session/token and load current department
    memberships from the authoritative user/department store. The route fails
    closed when no trusted identity is available.
    """
    app = FastAPI(title="FeiDoc AI API")
    app.state.retriever = retriever
    app.state.llm = llm
    app.state.auth_resolver = auth_resolver
    app.include_router(chat_router)
    return app


def create_default_app() -> FastAPI:
    """Build the standard Qdrant and OpenAI-compatible service clients from env."""
    host = os.getenv("QDRANT_HOST", "localhost")
    port = os.getenv("QDRANT_HTTP_PORT", "6333")
    qdrant = QdrantClient(
        url=f"http://{host}:{port}",
        api_key=os.getenv("QDRANT_API_KEY") or None,
    )
    retriever = HybridRetriever(
        client=qdrant,
        embed_query=OpenAIQueryEmbedder(),
        collection_name=os.getenv("QDRANT_COLLECTION", "feidoc_chunks"),
    )
    # Authentication must be provided by the session/JWT middleware and
    # should resolve current department membership from the authoritative store.
    return create_app(retriever=retriever, llm=OpenAIChatStreamer())


app = create_default_app()
