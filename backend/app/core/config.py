from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuración centralizada parametrizada por variables `ADE_*`."""

    model_config = SettingsConfigDict(
        env_prefix="ADE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_display_name: str = "Multi-Bot ADE"
    env: str = "development"

    database_url: str = "sqlite+aiosqlite:///./.data/mb_ade_dev.db"
    master_key: str = Field(default_factory=lambda: Fernet.generate_key().decode("utf-8"))
    session_secret: str = "dev-insecure-session-secret-change-in-env"
    session_cookie_name: str = "mb_ade_session"
    session_max_age_seconds: int = 60 * 60 * 24 * 7  # 7 días

    owner_email: str = "owner@local.ade"
    owner_password: str = "changeme_owner_password"

    cors_origins: str = "http://localhost:3000"
    sandbox_root: Path = Path("./sandbox_workspace")
    github_api_base_url: str = "https://api.github.com"

    # Voz LiveKit (Fase 5 — opcional hasta configurar credenciales)
    livekit_url: str = "ws://localhost:7880"
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    # Parámetros de ejecución y seguridad por defecto
    default_llm_timeout_seconds: float = 60.0
    default_tool_timeout_seconds: float = 30.0
    worker_lease_seconds: int = 45
    worker_poll_interval_seconds: float = 0.5
    max_delegation_depth: int = 2
    max_mentions_per_message: int = 3
    max_runs_per_turn: int = 5

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
