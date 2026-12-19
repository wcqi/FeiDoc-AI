"""FastAPI application factory for FeiDoc AI (RBAC management, ingestion, & hybrid QA APIs)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from qdrant_client import QdrantClient

from app.api.chat import router as chat_router
from app.api.deps import jwt_chat_auth_resolver
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import setup_logging, trace_id_ctx
from app.db.session import get_async_session_factory
from app.services.llm import OpenAIChatStreamer
from app.services.rag.embeddings import OpenAIQueryEmbedder
from app.services.rag.retriever import HybridRetriever


def create_app(
    *,
    retriever: Any = None,
    llm: Any = None,
    auth_resolver: Any = None,
    db_session_factory: Any = None,
    lifespan: Any = None,
) -> FastAPI:
    """Create the FastAPI app mounting management v1 APIs and streaming QA routes.

    auth_resolver must validate the session/token and load current department
    memberships from the authoritative user/department store. The chat route
    fails closed when no trusted identity is available.
    """
    settings = get_settings()
    setup_logging(debug=settings.app_debug)

    application = FastAPI(
        title=settings.app_name,
        debug=settings.app_debug,
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.retriever = retriever
    application.state.llm = llm
    application.state.auth_resolver = auth_resolver
    application.state.db_session_factory = db_session_factory

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def attach_trace_id(request: Request, call_next: Any) -> Response:
        req_trace = request.headers.get("X-Trace-Id") or uuid.uuid4().hex[:16]
        token = trace_id_ctx.set(req_trace)
        try:
            response: Response = await call_next(request)
            response.headers["X-Trace-Id"] = req_trace
            return response
        finally:
            trace_id_ctx.reset(token)

    register_exception_handlers(application)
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

    return create_app(
        auth_resolver=jwt_chat_auth_resolver,
        db_session_factory=get_async_session_factory(),
        lifespan=lifespan,
    )


app = create_default_app()
