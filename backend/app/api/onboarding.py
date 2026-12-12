from __future__ import annotations

import shutil
from typing import Literal, TypedDict

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.agents import _grant_default_safe_tools
from app.api.deps import get_app_settings, get_current_user, get_db_session, get_secret_vault
from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import (
    ANTIGRAVITY_ACP_PROVIDER_TYPE,
    CLAUDE_CODE_CLI_PROVIDER_TYPE,
    CLI_PROVIDER_TYPES,
    CODEX_CLI_PROVIDER_TYPE,
    GEMINI_ACP_PROVIDER_TYPE,
    ConversationChatMode,
    ConversationType,
    ParticipantType,
)
from app.infrastructure.db.models import (
    AgentProfile,
    Conversation,
    ConversationParticipant,
    Project,
    ProviderConnection,
    SecretCredential,
    User,
)
from app.infrastructure.git.worktree_service import ensure_active_agent_worktree
from app.infrastructure.llm.claude_code_cli import find_claude_code_binary
from app.infrastructure.llm.codex_cli import find_codex_binary
from app.infrastructure.llm.gemini_acp import resolve_antigravity_binary
from app.presets import list_agent_presets

router = APIRouter(prefix="/api/v1/workspace", tags=["onboarding"])

class _TeamPresetMeta(TypedDict):
    name: str
    description: str
    slugs: tuple[str, ...]


_TEAM_PRESETS: dict[str, _TeamPresetMeta] = {
    "dev_team": {
        "name": "Equipo de Desarrollo",
        "description": (
            "Coordinator, Coder, Reviewer y QA listos para planificar, programar y verificar."
        ),
        "slugs": ("coordinator", "coder", "reviewer", "qa"),
    },
    "fullstack_team": {
        "name": "Equipo Full-Stack",
        "description": "Coordinator, Backend, Frontend y QA para aplicaciones completas.",
        "slugs": ("coordinator", "backend", "frontend", "qa"),
    },
    "research_team": {
        "name": "Investigación y Análisis",
        "description": "Coordinator, Researcher y Reviewer para análisis técnico, docs y reportes.",
        "slugs": ("coordinator", "researcher", "reviewer"),
    },
    "solo_coder": {
        "name": "Coder Individual",
        "description": "Un agente programador directo para tareas rápidas en tu repositorio.",
        "slugs": ("coder",),
    },
}

_ROLE_COLORS: dict[str, str] = {
    "coordinator": "#38bdf8",
    "coder": "#10b981",
    "backend": "#6366f1",
    "frontend": "#ec4899",
    "reviewer": "#f59e0b",
    "qa": "#8b5cf6",
    "researcher": "#06b6d4",
    "instructor": "#14b8a6",
    "monitor": "#64748b",
}

_CLI_DEFAULT_URLS: dict[str, str] = {
    GEMINI_ACP_PROVIDER_TYPE: "acp://gemini-cli",
    ANTIGRAVITY_ACP_PROVIDER_TYPE: "acp://antigravity-cli",
    CLAUDE_CODE_CLI_PROVIDER_TYPE: "cli://claude-code",
    CODEX_CLI_PROVIDER_TYPE: "cli://codex",
    "opencode_cli": "https://opencode.ai/zen/go/v1",
}


class DetectedCliOut(BaseModel):
    provider_type: str
    label: str
    binary: str
    detected: bool
    default_base_url: str
    default_model: str


class OnboardingTeamPresetOut(BaseModel):
    id: str
    name: str
    description: str
    slugs: list[str]


class OnboardingStatusOut(BaseModel):
    needs_onboarding: bool
    projects_count: int
    providers_count: int
    agents_count: int
    detected_clis: list[DetectedCliOut]
    team_presets: list[OnboardingTeamPresetOut]


class OnboardingBootstrapIn(BaseModel):
    project_name: str = Field(min_length=1, max_length=160)
    project_description: str = ""
    git_local_path: str | None = Field(default=None, max_length=512)
    team_preset: Literal["dev_team", "fullstack_team", "research_team", "solo_coder"] = "dev_team"
    provider_mode: Literal["create", "existing", "demo"] = "create"
    existing_provider_id: str | None = None
    provider_name: str = Field(default="Proveedor Principal", max_length=120)
    provider_type: str = Field(default="openai_compatible", max_length=64)
    provider_base_url: str = Field(default="", max_length=512)
    api_key: str | None = Field(default=None, max_length=4096)
    model_id: str = Field(default="mock-default", min_length=1, max_length=160)


class OnboardingBootstrapOut(BaseModel):
    project_id: str
    project_name: str
    provider_id: str | None
    conversation_id: str
    agent_ids: list[str]
    agent_slugs: list[str]


def _probe_local_clis(settings: Settings) -> list[DetectedCliOut]:
    claude_bin = find_claude_code_binary(settings.claude_code_cli_binary or None)
    codex_bin = find_codex_binary(settings.codex_cli_binary or None)
    opencode_bin = shutil.which("opencode")
    gemini_bin = shutil.which(settings.gemini_cli_binary or "gemini")
    agy_bin = resolve_antigravity_binary(settings.antigravity_cli_binary or None)

    return [
        DetectedCliOut(
            provider_type=CLAUDE_CODE_CLI_PROVIDER_TYPE,
            label="Claude Code CLI",
            binary=claude_bin or "claude",
            detected=bool(claude_bin),
            default_base_url="cli://claude-code",
            default_model="sonnet",
        ),
        DetectedCliOut(
            provider_type=CODEX_CLI_PROVIDER_TYPE,
            label="OpenAI Codex CLI",
            binary=codex_bin or "codex",
            detected=bool(codex_bin),
            default_base_url="cli://codex",
            default_model="gpt-5-codex",
        ),
        DetectedCliOut(
            provider_type="opencode_cli",
            label="OpenCode CLI",
            binary=opencode_bin or "opencode",
            detected=bool(opencode_bin),
            default_base_url="https://opencode.ai/zen/go/v1",
            default_model="anthropic/claude-sonnet-4",
        ),
        DetectedCliOut(
            provider_type=GEMINI_ACP_PROVIDER_TYPE,
            label="Gemini CLI (ACP)",
            binary=gemini_bin or "gemini",
            detected=bool(gemini_bin),
            default_base_url="acp://gemini-cli",
            default_model="gemini-2.5-pro",
        ),
        DetectedCliOut(
            provider_type=ANTIGRAVITY_ACP_PROVIDER_TYPE,
            label="Antigravity CLI (ACP)",
            binary=agy_bin or "agy",
            detected=bool(agy_bin),
            default_base_url="acp://antigravity-cli",
            default_model="gemini-2.5-pro",
        ),
    ]


@router.get("/onboarding-status", response_model=OnboardingStatusOut)
async def get_onboarding_status(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> OnboardingStatusOut:
    """Devuelve si el usuario requiere onboarding inicial, CLIs detectadas y presets de equipo."""
    owned_project_ids = select(Project.id).where(Project.owner_user_id == current_user.id)

    projects_count = int(
        (
            await session.execute(
                select(func.count(Project.id)).where(Project.owner_user_id == current_user.id)
            )
        ).scalar_one()
    )
    providers_count = int(
        (
            await session.execute(
                select(func.count(ProviderConnection.id)).where(
                    (ProviderConnection.project_id.is_(None))
                    | (ProviderConnection.project_id.in_(owned_project_ids))
                )
            )
        ).scalar_one()
    )
    agents_count = int(
        (
            await session.execute(
                select(func.count(AgentProfile.id)).where(
                    AgentProfile.project_id.in_(owned_project_ids)
                )
            )
        ).scalar_one()
    )

    presets_out = [
        OnboardingTeamPresetOut(
            id=preset_id,
            name=meta["name"],
            description=meta["description"],
            slugs=list(meta["slugs"]),
        )
        for preset_id, meta in _TEAM_PRESETS.items()
    ]
    return OnboardingStatusOut(
        needs_onboarding=(projects_count == 0 or agents_count == 0),
        projects_count=projects_count,
        providers_count=providers_count,
        agents_count=agents_count,
        detected_clis=_probe_local_clis(settings),
        team_presets=presets_out,
    )


@router.post(
    "/onboarding/bootstrap",
    response_model=OnboardingBootstrapOut,
    status_code=status.HTTP_201_CREATED,
)
async def bootstrap_onboarding_workspace(
    payload: OnboardingBootstrapIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    vault: SecretVault = Depends(get_secret_vault),
    settings: Settings = Depends(get_app_settings),
) -> OnboardingBootstrapOut:
    """Crea proyecto inicial, proveedor/credencial opcional, equipo preset y sala inicial."""
    clean_project_name = payload.project_name.strip()
    if not clean_project_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="El nombre del proyecto es obligatorio",
        )
    clean_git_path = (payload.git_local_path or "").strip() or None
    preset_meta = _TEAM_PRESETS.get(payload.team_preset)
    if preset_meta is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Preset de equipo inválido",
        )

    project = Project(
        owner_user_id=current_user.id,
        name=clean_project_name,
        description=payload.project_description.strip(),
        git_local_path=clean_git_path,
    )
    session.add(project)
    await session.flush()

    provider: ProviderConnection | None = None
    selected_model = payload.model_id.strip() or "mock-default"

    if payload.provider_mode == "existing":
        if not payload.existing_provider_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Debés seleccionar un proveedor existente",
            )
        existing = await session.get(ProviderConnection, payload.existing_provider_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Proveedor existente no encontrado",
            )
        if existing.project_id is not None:
            owner_proj = await session.get(Project, existing.project_id)
            if owner_proj is None or owner_proj.owner_user_id != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Sin permisos sobre el proveedor seleccionado",
                )
        provider = existing
    elif payload.provider_mode == "create":
        prov_type = payload.provider_type.strip() or "openai_compatible"
        resolved_url = payload.provider_base_url.strip() or _CLI_DEFAULT_URLS.get(prov_type, "")
        if not resolved_url:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="La URL base es obligatoria para proveedores HTTP",
            )

        cred_id: str | None = None
        clean_key = (payload.api_key or "").strip()
        if clean_key:
            secret_name = f"onboarding_{prov_type}".lower()[:120]
            cred = SecretCredential(
                project_id=project.id,
                name=secret_name,
                kind="api_key",
                encrypted_value=vault.encrypt(clean_key),
            )
            session.add(cred)
            await session.flush()
            cred_id = cred.id

        provider = ProviderConnection(
            project_id=project.id,
            name=(payload.provider_name.strip() or "Proveedor Principal")[:120],
            provider_type=prov_type,
            base_url=resolved_url,
            credential_id=cred_id,
            is_enabled=True,
        )
        session.add(provider)
        await session.flush()
    else:
        # Modo demo local: usa el fallback mock-default sin requerir API key ni CLI externa
        selected_model = "mock-default"

    presets_by_slug = {p.slug: p for p in list_agent_presets()}
    target_slugs = preset_meta["slugs"]
    created_agents: list[AgentProfile] = []
    for slug in target_slugs:
        preset = presets_by_slug.get(slug)
        if preset is None:
            continue
        agent = AgentProfile(
            project_id=project.id,
            slug=preset.slug,
            name=preset.name,
            description=preset.description,
            avatar_color=_ROLE_COLORS.get(preset.slug, "#38bdf8"),
            system_instructions=preset.system_instructions,
            provider_connection_id=provider.id if provider is not None else None,
            model_id=selected_model,
            config_json={"avatar_shape": "circle"},
        )
        session.add(agent)
        await session.flush()
        await _grant_default_safe_tools(
            session, project_id=project.id, agent_id=agent.id, agent_slug=agent.slug
        )
        if provider is not None and provider.provider_type in CLI_PROVIDER_TYPES:
            await ensure_active_agent_worktree(
                session,
                project=project,
                agent=agent,
                sandbox_root=settings.sandbox_root,
                only_for_coding_roles=True,
            )
        created_agents.append(agent)

    if not created_agents:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudieron instanciar los agentes del preset elegido",
        )

    is_group = len(created_agents) >= 2
    coordinator = next((ag for ag in created_agents if ag.slug == "coordinator"), None)
    conv = Conversation(
        project_id=project.id,
        type=ConversationType.GROUP.value if is_group else ConversationType.DIRECT.value,
        title="Sala Principal" if is_group else f"Chat con @{created_agents[0].slug}",
        instructions="Sala inicial creada por el asistente de configuración.",
        chat_mode=ConversationChatMode.NATURAL.value,
        coordinator_agent_id=coordinator.id if (is_group and coordinator) else None,
        allow_agent_to_agent=is_group,
        max_agent_hops=4,
    )
    session.add(conv)
    await session.flush()

    session.add(
        ConversationParticipant(
            conversation_id=conv.id,
            participant_type=ParticipantType.USER.value,
            participant_id=current_user.id,
        )
    )
    for ag in created_agents:
        session.add(
            ConversationParticipant(
                conversation_id=conv.id,
                participant_type=ParticipantType.AGENT.value,
                participant_id=ag.id,
            )
        )

    await session.commit()
    return OnboardingBootstrapOut(
        project_id=project.id,
        project_name=project.name,
        provider_id=provider.id if provider is not None else None,
        conversation_id=conv.id,
        agent_ids=[ag.id for ag in created_agents],
        agent_slugs=[ag.slug for ag in created_agents],
    )
