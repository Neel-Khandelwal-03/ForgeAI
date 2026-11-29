"""Application configuration.

All runtime behaviour is driven by environment variables (or a local ``.env``
file) so the same code runs locally (Ollama, SQLite, filesystem) and in the
cloud (hosted LLM, Supabase Postgres, Supabase Storage) without code changes.
Configuration is validated once at startup by :func:`get_settings`.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hard ceiling from the assignment. Configuration may lower it, never raise it.
MAX_OPTIMIZATION_ITERATIONS = 3


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- application -------------------------------------------------------
    APP_ENV: Literal["local", "production", "test"] = "local"
    LOG_LEVEL: str = "INFO"

    # ---- LLM ---------------------------------------------------------------
    LLM_PROVIDER: Literal["ollama", "openai_compat"] = "ollama"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    LLM_BASE_URL: str = "https://api.groq.com/openai/v1"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "llama3.1:8b"
    # Optional separate judge model (mitigates self-preference bias).
    JUDGE_MODEL: str = ""
    LLM_TIMEOUT_S: float = 120.0
    LLM_MAX_RETRIES: int = 4
    LLM_MAX_CONCURRENCY: int = 2
    LLM_NUM_CTX: int = 8192  # Ollama context window
    # Reasoning models (e.g. openai/gpt-oss-*) spend output tokens on hidden reasoning:
    LLM_REASONING_EFFORT: str = ""  # "low" | "medium" | "high"; empty = do not send
    LLM_MIN_COMPLETION_TOKENS: int = 0  # floor for max_tokens on every call (e.g. 1024 for reasoning models)

    # ---- embeddings / retrieval -------------------------------------------
    EMBEDDING_PROVIDER: Literal["sentence_transformers", "fastembed", "ollama", "openai_compat", "hashing"] = (
        "sentence_transformers"
    )
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
    EMBEDDING_BASE_URL: str = ""
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_BATCH_SIZE: int = 32
    EMBEDDING_THREADS: int = 0  # 0 = library default; 1 on small hosts to cap memory
    VECTOR_BACKEND: Literal["memory", "chroma", "pgvector"] = "memory"

    # ---- persistence ---------------------------------------------------------
    DATABASE_URL: str = "sqlite:///./storage/forgeai.db"
    STORAGE_BACKEND: Literal["local", "supabase"] = "local"
    LOCAL_STORAGE_DIR: str = "./storage/files"
    SUPABASE_URL: str = ""
    SUPABASE_KEY: str = ""
    SUPABASE_STORAGE_BUCKET: str = "forgeai"

    # ---- web -----------------------------------------------------------------
    BACKEND_URL: str = "http://localhost:8000"
    FRONTEND_URL: str = "http://localhost:8501"
    ALLOWED_ORIGINS: str = "http://localhost:8501"
    PORT: int = 8000
    REQUEST_TIMEOUT_S: float = 60.0
    ADMIN_API_KEY: str = ""
    AUTO_IMPORT_DEMOS: bool = True  # load committed demo artifacts into the public workspace at startup

    # ---- limits (free-tier friendly) ---------------------------------------
    MAX_UPLOAD_MB: float = 10.0
    MAX_FILES_PER_UPLOAD: int = 20
    MAX_BRIEF_CHARS: int = 4000
    EVAL_CONCURRENCY: int = 2
    BACKGROUND_WORKERS: int = 2

    # ---- factory behaviour ---------------------------------------------------
    MAX_OPT_ITERATIONS: int = Field(default=3, ge=0)
    ACCEPTANCE_PASS_RATE: float = Field(default=0.85, ge=0.0, le=1.0)
    MIN_EVAL_CASES: int = Field(default=20, ge=1)
    TARGET_EVAL_CASES: int = Field(default=24, ge=1)
    RUN_TOKEN_BUDGET: int = Field(default=0, ge=0)  # 0 = unlimited
    MIN_ITERATION_GAIN: float = 0.0  # early stop when an iteration gains less than this

    @field_validator("MAX_OPT_ITERATIONS")
    @classmethod
    def _cap_iterations(cls, v: int) -> int:
        return min(v, MAX_OPTIMIZATION_ITERATIONS)

    @property
    def allowed_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def judge_model(self) -> str:
        return self.JUDGE_MODEL or self.LLM_MODEL

    @property
    def max_upload_bytes(self) -> int:
        return int(self.MAX_UPLOAD_MB * 1024 * 1024)

    @model_validator(mode="after")
    def _validate_environment(self) -> "Settings":
        errors: list[str] = []
        if self.LLM_PROVIDER == "openai_compat":
            if not self.LLM_BASE_URL:
                errors.append("LLM_BASE_URL is required when LLM_PROVIDER=openai_compat")
            if self.APP_ENV == "production" and not self.LLM_API_KEY:
                errors.append("LLM_API_KEY is required for the hosted LLM provider in production")
        if self.STORAGE_BACKEND == "supabase" and not (self.SUPABASE_URL and self.SUPABASE_KEY):
            errors.append("SUPABASE_URL and SUPABASE_KEY are required when STORAGE_BACKEND=supabase")
        if self.VECTOR_BACKEND == "pgvector" and not self.DATABASE_URL.startswith("postgres"):
            errors.append("VECTOR_BACKEND=pgvector requires a PostgreSQL DATABASE_URL")
        if self.APP_ENV == "production":
            if "*" in self.allowed_origins:
                errors.append("ALLOWED_ORIGINS must list explicit origins in production (no '*')")
            if self.LLM_PROVIDER == "ollama" and _is_localhost(self.OLLAMA_BASE_URL):
                errors.append("A localhost Ollama cannot be used in production; use LLM_PROVIDER=openai_compat")
            if self.STORAGE_BACKEND == "local":
                errors.append("STORAGE_BACKEND=local is not persistent on cloud hosts; use supabase")
            if self.DATABASE_URL.startswith("sqlite"):
                errors.append("SQLite is not persistent on cloud hosts; set DATABASE_URL to Postgres")
        if errors:
            raise ValueError("Invalid configuration:\n  - " + "\n  - ".join(errors))
        return self


def _is_localhost(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
