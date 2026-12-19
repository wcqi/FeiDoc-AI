from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings loaded from `.env` and environment variables."""

    model_config = SettingsConfigDict(
        env_file=(
            str(PROJECT_ROOT / ".env"),
            str(BACKEND_ROOT / ".env"),
        ),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # App General
    app_name: str = Field(default="FeiDoc AI")
    app_env: str = Field(default="development")
    app_debug: bool = Field(default=True)
    api_v1_prefix: str = Field(default="/api/v1")
    secret_key: str = Field(
        default="dev-only-change-in-production-min-32-chars",
        min_length=16,
    )
    access_token_expire_minutes: int = Field(default=1440)
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173")

    # PostgreSQL 16
    postgres_host: str = Field(default="localhost")
    postgres_port: int = Field(default=5432)
    postgres_db: str = Field(default="feidoc_ai")
    postgres_user: str = Field(default="feidoc")
    postgres_password: str = Field(default="feidoc_pg_password_change_me")
    database_url: str = Field(
        default="postgresql+asyncpg://feidoc:feidoc_pg_password_change_me@localhost:5432/feidoc_ai"
    )
    database_sync_url: str = Field(
        default="postgresql+psycopg://feidoc:feidoc_pg_password_change_me@localhost:5432/feidoc_ai"
    )

    # Qdrant Vector Database
    qdrant_host: str = Field(default="localhost")
    qdrant_http_port: int = Field(default=6333)
    qdrant_grpc_port: int = Field(default=6334)
    qdrant_api_key: str = Field(default="")
    qdrant_collection: str = Field(default="feidoc_chunks")

    # Redis & Celery
    redis_host: str = Field(default="localhost")
    redis_port: int = Field(default=6379)
    redis_password: str = Field(default="")
    redis_db: int = Field(default=0)
    celery_broker_url: str = Field(default="redis://localhost:6379/1")
    celery_result_backend: str = Field(default="redis://localhost:6379/2")
    celery_task_always_eager: bool = Field(default=False)

    # LLM Provider (OpenAI-Compatible API: DeepSeek / Qwen / Ollama)
    llm_provider: Literal["deepseek", "qwen", "ollama", "openai"] = Field(default="deepseek")
    llm_base_url: str = Field(default="https://api.deepseek.com/v1")
    llm_api_key: str = Field(default="")
    llm_model: str = Field(default="deepseek-chat")
    llm_temperature: float = Field(default=0.2)
    llm_max_tokens: int = Field(default=2048)

    # Embedding Model (OpenAI-Compatible API)
    embedding_base_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    embedding_api_key: str = Field(default="")
    embedding_model: str = Field(default="text-embedding-v3")
    embedding_dim: int = Field(default=1024)
    embedding_batch_size: int = Field(default=10)
    embedding_timeout_seconds: float = Field(default=60.0)
    embedding_max_retries: int = Field(default=3)

    # Chunking
    chunk_size: int = Field(default=500)
    chunk_overlap: int = Field(default=100)

    # File Storage
    upload_dir: str = Field(default="./data/uploads")
    max_upload_size_mb: int = Field(default=50)

    # Feishu (Lark) Bot - WebSocket Long Connection
    feishu_app_id: str = Field(default="")
    feishu_app_secret: str = Field(default="")
    feishu_verify_token: str = Field(default="")
    feishu_encrypt_key: str = Field(default="")

    # Initial Admin Seed
    init_admin_username: str = Field(default="admin")
    init_admin_password: str = Field(default="Admin@123456")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def resolved_upload_dir(self) -> Path:
        path = Path(self.upload_dir)
        if not path.is_absolute():
            path = (PROJECT_ROOT / path).resolve()
        return path

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
