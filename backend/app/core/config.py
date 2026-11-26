from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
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
    # Obligatoria a propósito: con un default generado, cada proceso (api y worker)
    # arrancaría con una clave distinta y los secretos cifrados quedarían ilegibles.
    master_key: str = Field(
        min_length=16,
        description="Clave de cifrado de secretos; debe ser la misma en api y worker.",
    )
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
    # Diálogo fluido entre agentes (Enfoque híbrido: @mención directa + Turn Director liviano)
    default_max_agent_hops: int = 16
    max_agent_hops_hard_limit: int = 30
    max_agent_mentions_per_agent_message: int = 1
    agent_chat_similarity_threshold: float = 0.85
    turn_director_timeout_seconds: float = 12.0
    turn_director_history_window: int = 10
    turn_director_max_output_tokens: int = 800
    # Techos de tokens de salida (incluyen tokens de razonamiento en modelos thinking)
    default_max_output_tokens: int = 4096
    agent_chat_max_output_tokens: int = 2500
    # Techo de tools de riesgo medio (board.post_note, task.request_human_input,
    # orchestrator.delegate_task) por corrida; el contrato exige cuota para ese nivel.
    max_medium_tool_calls_per_run: int = 10
    # Vigencia de una aprobación humana; vencida no se puede consumir ni decidir.
    approval_ttl_seconds: int = 3600

    # Continuidad de conversación y memoria controlada por agente
    conversation_recent_messages_limit: int = 12
    conversation_summary_batch_size: int = 6
    conversation_summary_max_chars: int = 2500
    conversation_history_max_chars: int = 12000
    agent_memory_max_chars: int = 4000
    agent_memory_max_pending_proposals: int = 20

    @field_validator("master_key")
    @classmethod
    def _reject_placeholder_master_key(cls, value: str) -> str:
        if "REPLACE" in value.upper():
            raise ValueError(
                "ADE_MASTER_KEY conserva el valor de ejemplo; generá una clave real con "
                'python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"'
            )
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    # master_key llega por ADE_MASTER_KEY: mypy no ve el cargador de pydantic-settings.
    return Settings()  # type: ignore[call-arg]
