"""Application configuration loaded from environment variables / .env files."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent

DEFAULT_DEV_SECRET = "dev-only-insecure-secret-change-me-before-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ------------------------------------------------------------------ app
    app_name: str = "SmartReport AI"
    environment: str = "development"
    api_prefix: str = "/api"
    debug: bool = False

    # ------------------------------------------------------------------ auth
    secret_key: str = DEFAULT_DEV_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24
    cookie_name: str = "smartreport_token"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:8000,http://127.0.0.1:8000"
    )

    # -------------------------------------------------------------- database
    database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:55432/smartreport"

    # ----------------------------------------------------------- file storage
    uploads_dir: Path = PROJECT_ROOT / "uploads"
    temporary_dir: Path = PROJECT_ROOT / "temporary"
    max_upload_size_mb: int = 50
    max_storage_file_size_mb: int = 100
    storage_quota_mb: int = 1024
    max_pdf_pages_for_image: int = 1

    # ------------------------------------------------------------- converter
    libreoffice_path: str | None = None
    libreoffice_timeout_seconds: int = 180
    conversion_stale_minutes: int = 15

    # ------------------------------------------------------------------- OCR
    # auto: prefer PaddleOCR, fall back to RapidOCR (PP-OCR ONNX models)
    # paddle | rapid: force a specific engine
    ocr_engine: str = "auto"
    ocr_languages: str = "en"
    ocr_min_confidence: float = 0.75
    ocr_min_avg_confidence: float = 0.80

    # ------------------------------------------------------------- grammar AI
    # Any OpenAI-compatible chat completions endpoint works:
    # OpenAI, OpenRouter, Groq, Together, or a local Ollama server.
    llm_enabled: bool = True
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "llama3.2:3b"
    llm_timeout_seconds: int = 180
    llm_max_batch_chars: int = 3500
    llm_max_batch_segments: int = 20
    llm_max_total_segments: int = 1200
    llm_max_total_chars: int = 100000

    # ----------------------------------------------------------------- vault
    vault_auto_lock_minutes: int = 15
    vault_min_auto_lock_minutes: int = 1
    vault_max_auto_lock_minutes: int = 120

    # ------------------------------------------------------------ hardening
    rate_limit_enabled: bool = True
    clamav_enabled: bool = False
    clamav_host: str = "127.0.0.1"
    clamav_port: int = 3310

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def max_storage_file_bytes(self) -> int:
        return self.max_storage_file_size_mb * 1024 * 1024

    @property
    def storage_quota_bytes(self) -> int:
        return self.storage_quota_mb * 1024 * 1024

    @property
    def uploads_path(self) -> Path:
        return Path(self.uploads_dir)

    @property
    def temporary_path(self) -> Path:
        return Path(self.temporary_dir)

    @property
    def converter_uploads_dir(self) -> Path:
        return self.uploads_path / "converter_uploads"

    @property
    def converter_outputs_dir(self) -> Path:
        return self.uploads_path / "conversions"

    @property
    def vault_dir(self) -> Path:
        return self.uploads_path / "vault"

    def ensure_directories(self) -> None:
        for path in (
            self.uploads_path,
            self.temporary_path,
            self.converter_uploads_dir,
            self.converter_outputs_dir,
            self.vault_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
