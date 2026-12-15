"""FastAPI application factory for FeiDoc AI (ingestion & hybrid QA APIs)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from qdrant_client import QdrantClient

from app.api.chat import router as chat_router
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.services.llm import OpenAIChatStreamer
from app.services.rag.embeddings import OpenAIQueryEmbedder
from app.services.rag.retriever import HybridRetriever

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)


def create_app(
    *,
    retriever: Any = None,
    llm: Any = None,
    auth_resolver: Any = None,
    lifespan: Any = None,
) -> FastAPI:
    """Create the FastAPI app mounting both v1 document ingestion and streaming QA routes.

    auth_resolver must validate the session/token and load current department
    memberships from the authoritative user/department store. The chat route
    fails closed when no trusted identity is available.
    """
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        debug=settings.app_debug,
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.retriever = retriever
    application.state.llm = llm
    application.state.auth_resolver = auth_resolver

    application.include_router(api_router, prefix=settings.api_v1_prefix)
    application.include_router(chat_router)
    return application


def create_default_app() -> FastAPI:
    """Create the default app and lazily initialize Qdrant/LLM clients on startup."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        settings = get_settings()
        if application.state.retriever is None:
            qdrant = QdrantClient(
                url=f"http://{settings.qdrant_host}:{settings.qdrant_http_port}",
                api_key=settings.qdrant_api_key.strip() or None,
            )
            application.state.retriever = HybridRetriever(
                client=qdrant,
                embed_query=OpenAIQueryEmbedder(),
                collection_name=settings.qdrant_collection,
            )
        if application.state.llm is None:
            application.state.llm = OpenAIChatStreamer()
        yield

    # Authentication must be provided by the session/JWT middleware and
    # should resolve current department membership from the authoritative store.
    return create_app(lifespan=lifespan)


app = create_default_app()
