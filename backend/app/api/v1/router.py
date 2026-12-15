from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.documents import router as documents_router

api_router = APIRouter()


@api_router.get("/health", tags=["health"])
async def health_check() -> dict[str, str]:
    return {"status": "ok"}


api_router.include_router(documents_router)
