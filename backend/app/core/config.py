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

    # Modo Coder: raíz de repositorios locales del host y timeouts de ejecución
    host_projects_dir: Path | None = None
    coder_bootstrap_timeout_seconds: float = 300.0
    coder_test_timeout_seconds: float = 180.0

    # Voz LiveKit (Fase 5 — opcional hasta configurar credenciales)
    livekit_url: str = "ws://localhost:7880"
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    # Parámetros de ejecución y seguridad por defecto
    default_llm_timeout_seconds: float = 60.0
    default_tool_timeout_seconds: float = 30.0
    worker_lease_seconds: int = 45
    worker_poll_interval_seconds: float = 0.25
    worker_max_concurrency: int = 6
    worker_routine_tick_seconds: float = 10.0
    delta_flush_interval_ms: int = 120
    delta_persist_interval_ms: int = 800
    max_delegation_depth: int = 2
    max_mentions_per_message: int = 3
    max_runs_per_turn: int = 5
    # Dinámica conversacional natural (estilo OpenBot) + modo guided_debate opcional
    default_max_agent_replies_per_turn: int = 2
    default_max_agent_hops: int = 6
    max_agent_hops_hard_limit: int = 30
    max_agent_mentions_per_agent_message: int = 1
    agent_chat_similarity_threshold: float = 0.85
    router_timeout_seconds: float = 12.0
    router_max_output_tokens: int = 400
    turn_director_timeout_seconds: float = 12.0
    turn_director_history_window: int = 10
    turn_director_max_output_tokens: int = 400
    # Techos de tokens de salida equilibrados (con margen para reasoning + tool calls grandes)
    default_max_output_tokens: int = 8192
    agent_chat_max_output_tokens: int = 4096
    agent_reply_max_output_tokens: int = 2048
    # Lazy tool catalog para reducir tokens de input en turnos conversacionales
    enable_lazy_tool_catalog: bool = True
    # Techo de tools de riesgo medio (board.post_note, task.request_human_input,
    # orchestrator.delegate_task, mcp:playwright.*, etc.) por corrida.
    max_medium_tool_calls_per_run: int = 100
    # Vigencia de una aprobación humana; vencida no se puede consumir ni decidir.
    approval_ttl_seconds: int = 3600

    # Continuidad de conversación y memoria controlada por agente
    conversation_recent_messages_limit: int = 30
    conversation_summary_batch_size: int = 6
    conversation_summary_max_chars: int = 4000
    conversation_history_max_chars: int = 16000
    conversation_summary_ahead_ratio: float = 0.75
    conversation_memory_max_entries: int = 30
    conversation_memory_max_chars: int = 500
    agent_memory_max_chars: int = 4000
    agent_memory_max_pending_proposals: int = 20

    # Ahorro de contexto y velocidad para sesiones OpenCode CLI
    opencode_cli_max_chat_chars: int = 8000
    opencode_cli_max_diff_block_chars: int = 2500
    opencode_cli_max_tool_output_chars: int = 800
    opencode_cli_max_delta_prompt_chars: int = 6000
    opencode_cli_turn_timeout_seconds: float = 900.0

    # Gemini CLI vía ACP (`gemini --acp`). Autenticación: OAuth persistido en ~/.gemini
    # (Google AI Pro) o GEMINI_API_KEY asociada al proveedor.
    gemini_cli_binary: str = ""
    gemini_acp_flag: str = "--acp"
    gemini_acp_turn_timeout_seconds: float = 900.0
    # Antigravity CLI vía ACP (`agy acp`). Reutiliza la sesión local autenticada de `agy`.
    antigravity_cli_binary: str = ""
    antigravity_acp_subcommand: str = "acp"
    # Descubrimiento de servidores locales OpenAI-compatible (Ollama / LM Studio)
    local_discovery_timeout_seconds: float = 1.5
    local_discovery_hosts: str = "127.0.0.1,host.docker.internal"

    # MCP stdio allowlist (fail-closed)
    mcp_stdio_allowed_binaries: str = "npx,uvx,node,python,python3"

    # Embeddings para Memoria Híbrida y Library (opcional; fallback automático a FTS/léxico)
    embedding_base_url: str = ""
    embedding_model: str = ""
    embedding_api_key: str = ""

    # Webhooks entrantes en Workflows
    webhook_max_payload_bytes: int = 262144

    # Puentes bidireccionales externos (Discord & Telegram en worker.py)
    enable_channel_bridges: bool = False

    # Claude Code CLI & OpenAI Codex CLI
    claude_code_cli_binary: str = ""
    codex_cli_binary: str = ""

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

    @property
    def mcp_stdio_allowed_binary_set(self) -> set[str]:
        return {b.strip().lower() for b in self.mcp_stdio_allowed_binaries.split(",") if b.strip()}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    # master_key llega por ADE_MASTER_KEY: mypy no ve el cargador de pydantic-settings.
    return Settings()  # type: ignore[call-arg]
