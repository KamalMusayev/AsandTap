"""Centralised, environment-based settings. Branding lives here and nowhere else."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET_NAME = "Factory_A_Industrial_RAG_V3"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Branding (single source of truth; frontend will fetch it from the API)
    APP_NAME: str = "AsandTap"
    APP_TAGLINE: str = "Məlumata asan yol."
    APP_DESCRIPTION: str = (
        "İstehsalat sənədləri üzrə mənbəyə əsaslanan Azərbaycan dilli bilik köməkçisi."
    )

    # Dataset (relative paths are resolved against the project root)
    DATASET_DIR: Path = Path(DEFAULT_DATASET_NAME)

    # LLM (Stage 4). Provider is swappable: "xai" (default) or any OpenAI-compatible endpoint ("openai").
    LLM_PROVIDER: Literal["xai", "openai"] = "xai"
    LLM_TIMEOUT_SECONDS: float = Field(default=120.0, gt=0)
    LLM_MAX_OUTPUT_TOKENS: int = Field(default=8000, ge=256)  # reasoning models spend many hidden tokens
    OPENAI_API_KEY: SecretStr = SecretStr("")
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OPENAI_MODEL: str = "gpt-4o"
    XAI_API_KEY: SecretStr = SecretStr("")
    XAI_BASE_URL: str = "https://api.x.ai/v1"
    XAI_MODEL: str = "grok-4.3"

    # Retrieval / parsing
    EMBEDDING_MODEL: str = "BAAI/bge-m3"
    PARSER_BACKEND: Literal["auto", "pymupdf", "docling"] = "auto"
    ENABLE_OCR: bool = False
    ENABLE_IMAGE_DESCRIPTIONS: bool = False
    RETRIEVAL_TOP_K: int = Field(default=8, ge=1, le=100)

    # Stage 3: embeddings / hybrid ranking
    EMBEDDING_DEVICE: Literal["auto", "mps", "cpu"] = "auto"
    EMBEDDING_BATCH_SIZE: int = Field(default=16, ge=1, le=256)
    EMBEDDING_MAX_SEQ_LENGTH: int = Field(default=512, ge=32, le=8192)
    RRF_K: int = Field(default=30, ge=1)
    DENSE_WEIGHT: float = Field(default=1.0, ge=0)
    BM25_WEIGHT: float = Field(default=0.5, ge=0)
    CANDIDATE_POOL: int = Field(default=60, ge=5, le=1000)
    # Reference "today" for relative dates ("dünən"); historical demo data ends 2026-11-30.
    # Use "today" to resolve relative dates against the current date in TIMEZONE instead.
    REFERENCE_DATE: str = "2026-11-30"
    TIMEZONE: str = "Asia/Baku"

    # Stage 4 agent / analytics
    CONTEXT_MAX_CHUNKS: int = Field(default=16, ge=4, le=40)
    RETRIEVAL_CANDIDATES: int = Field(default=20, ge=5, le=60)
    SQL_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0)
    SQL_MAX_ROWS: int = Field(default=2000, ge=10)
    # Stage 6: accounts / sessions / reports (separate local app DB - never the industrial dataset)
    APP_DB_PATH: Path = Path("data/app/app.sqlite")
    REPORTS_DIR: Path = Path("data/app/reports")
    SESSION_TTL_HOURS: float = Field(default=12.0, gt=0)          # absolute lifetime
    SESSION_IDLE_MINUTES: float = Field(default=180.0, gt=0)      # idle timeout
    DEMO_LOGIN_ENABLED: bool = False                             # LOCAL hackathon demo only: role-picker login for the 4 predefined demo accounts (loopback clients only)
    COOKIE_SECURE: bool = False                                  # set true behind HTTPS
    ALLOW_DEMO_ROLE_HEADER: bool = False                         # TEST-ONLY: trust X-Demo-Role (never enable in normal mode)
    LOGIN_MAX_FAILURES: int = Field(default=5, ge=1)
    LOGIN_LOCKOUT_MINUTES: float = Field(default=10.0, gt=0)
    MIN_PASSWORD_LENGTH: int = Field(default=10, ge=8)
    CONTEXT_MAX_TURNS: int = Field(default=6, ge=0, le=20)
    REPORT_MAX_INCIDENTS: int = Field(default=3, ge=1, le=10)
    REPORT_TIMEOUT_SECONDS: float = Field(default=300.0, gt=0)
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    ENABLE_TEXT_TO_SQL: bool = False  # reserved flag; free-form Text-to-SQL is NOT implemented

    @field_validator("DATASET_DIR")
    @classmethod
    def _resolve_dataset_dir(cls, v: Path) -> Path:
        v = v.expanduser()
        return v if v.is_absolute() else (PROJECT_ROOT / v).resolve()

    def effective_reference_date(self) -> str:
        """Date used for relative expressions ('dünən'). Fixed demo date, or today in TIMEZONE."""
        if self.REFERENCE_DATE.strip().lower() == "today":
            from datetime import datetime
            from zoneinfo import ZoneInfo
            return datetime.now(ZoneInfo(self.TIMEZONE)).date().isoformat()
        return self.REFERENCE_DATE

    @field_validator("APP_DB_PATH", "REPORTS_DIR")
    @classmethod
    def _resolve_app_paths(cls, v: Path) -> Path:
        v = v.expanduser()
        return v if v.is_absolute() else (PROJECT_ROOT / v).resolve()

    @property
    def analytics_db_path(self) -> Path:
        return self.DATASET_DIR / "factory_analytics.sqlite"

    def validate_dataset_dir(self) -> Path:
        if not self.DATASET_DIR.is_dir():
            raise FileNotFoundError(
                f"DATASET_DIR does not exist: {self.DATASET_DIR}. "
                "Set DATASET_DIR in .env to the extracted dataset directory."
            )
        return self.DATASET_DIR

    def safe_dict(self) -> dict:
        """Settings suitable for logging: secrets are never revealed."""
        d = self.model_dump()
        d["XAI_API_KEY"] = "set" if self.XAI_API_KEY.get_secret_value() else "not set"
        d["OPENAI_API_KEY"] = "set" if self.OPENAI_API_KEY.get_secret_value() else "not set"
        d["DATASET_DIR"] = str(self.DATASET_DIR)
        return d


@lru_cache
def get_settings() -> Settings:
    return Settings()
