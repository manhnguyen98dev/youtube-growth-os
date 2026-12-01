"""Application settings (Pydantic Settings). Values come from environment / .env.

Secrets are never logged; see app.logging_setup.SecretRedactingFilter.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(BACKEND_DIR.parent / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", description="development | test | production")
    # SQLite for dev/test, PostgreSQL for production, e.g.
    # postgresql+psycopg://growth_os:password@127.0.0.1:5432/growth_os
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'data' / 'growth_os.db').as_posix()}"
    data_dir: Path = BACKEND_DIR / "data"
    log_dir: Path = BACKEND_DIR / "logs"
    log_level: str = "INFO"

    api_host: str = "127.0.0.1"  # Never bind beyond localhost without auth + HTTPS.
    api_port: int = 8765
    # Required on every write request as header X-Local-Token. Desktop app sends it.
    local_api_token: SecretStr = SecretStr("dev-local-token-change-me")
    cors_origins: list[str] = [
        "http://localhost:1420",
        "http://127.0.0.1:1420",
        "tauri://localhost",
        "http://tauri.localhost",
    ]

    # YouTube: "mock" works with no credentials. "google" needs OAuth client (not yet verified).
    # YouTube publishing: auto = real Google OAuth when a client id/secret is configured, else mock fixtures.
    youtube_provider: str = "auto"
    youtube_api_key: SecretStr | None = None
    # Public-data research (Milestone 2): auto = real API when YOUTUBE_API_KEY is set, else mock.
    youtube_data_provider: str = Field(default="auto", pattern=r"^(auto|real|mock)$")
    # Google Cloud project quota (units/day, resets midnight Pacific). Default project = 10,000.
    youtube_daily_quota_units: int = 10_000
    youtube_quota_reserve_units: int = 1_000  # kept free for retries / diagnostics
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None

    # Optional providers (not used in Milestone 1; shown as status only).
    anthropic_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    vidiq_api_key: SecretStr | None = None
    elevenlabs_api_key: SecretStr | None = None

    report_timezone: str = "Asia/Ho_Chi_Minh"
    report_time: str = "07:00"
    monthly_ai_budget_vnd: int = 500_000
    daily_youtube_search_budget: int = 80  # search.list calls/day across all workspaces
    scheduler_enabled: bool = True         # background competitor refresh (APScheduler)
    scheduler_max_concurrent_jobs: int = 2  # global concurrency ceiling

    # Production (Milestone 5). Media lives under media_dir/ws<id>/p<id>/{inbox,assets,renders}.
    media_dir: Path | None = None           # default: data_dir / "media"
    ffmpeg_path: str = "ffmpeg"             # bundled with the Windows installer in M8
    ffprobe_path: str = "ffprobe"
    # Voice-over: manual (task card) | espeak (local draft TTS, for timing only) | auto (espeak if installed)
    voice_provider: str = Field(default="auto", pattern=r"^(auto|manual|espeak|elevenlabs)$")
    espeak_path: str = "espeak-ng"
    inbox_scan_seconds: int = 60

    @property
    def media_root(self) -> Path:
        return self.media_dir or (self.data_dir / "media")

    def secret_values(self) -> list[str]:
        vals = []
        for name, value in self:
            if isinstance(value, SecretStr):
                v = value.get_secret_value()
                if v:
                    vals.append(v)
        return vals


@lru_cache
def get_settings() -> Settings:
    return Settings()
