from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
STORAGE_DIR = BACKEND_DIR / "storage"


class Settings(BaseSettings):
    """Application settings loaded safely from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AI providers
    ai_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.6-flash"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Speech-to-text (Whisper)
    whisper_provider: str = "local"  # "local" | "openai"
    whisper_model: str = "base"  # tiny | base | small | medium | large-v3
    whisper_device: str = "auto"

    # Official YouTube Data API v3 (optional metadata check)
    youtube_api_key: str = ""

    # Upload & processing limits
    max_upload_size_mb: int = 30720  # 30 GB default for full 1080p YouTube streams
    min_free_disk_mb: int = 500
    temp_file_ttl_hours: int = 24
    target_clips_min: int = 5
    target_clips_max: int = 10

    # Server
    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def uploads_dir(self) -> Path:
        return STORAGE_DIR / "uploads"

    @property
    def audio_dir(self) -> Path:
        return STORAGE_DIR / "audio"

    @property
    def clips_dir(self) -> Path:
        return STORAGE_DIR / "clips"

    @property
    def subtitles_dir(self) -> Path:
        return STORAGE_DIR / "subtitles"

    @property
    def projects_dir(self) -> Path:
        return STORAGE_DIR / "projects"

    @property
    def temp_dir(self) -> Path:
        return STORAGE_DIR / "temp"

    @property
    def stories_dir(self) -> Path:
        return STORAGE_DIR / "stories"

    def ensure_storage_dirs(self) -> None:
        for directory in (
            self.uploads_dir,
            self.audio_dir,
            self.clips_dir,
            self.subtitles_dir,
            self.projects_dir,
            self.temp_dir,
            self.stories_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_storage_dirs()
    return settings
