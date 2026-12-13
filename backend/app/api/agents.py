from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session, get_secret_vault
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import (
    CLI_PROVIDER_TYPES,
    AgentObservableStatus,
    MemoryEntrySource,
    MemoryEntryStatus,
    PermissionPolicy,
    RunStatus,
    derive_agent_status,
)
from app.infrastructure.db.models import (
    AgentEpisodicNote,
    AgentMemoryEntry,
    AgentProfile,
    AgentRun,
    ProviderConnection,
    ToolPermission,
    User,
    VoiceSession,
)
from app.infrastructure.git.worktree_service import ensure_active_agent_worktree
from app.presets import list_agent_presets
from app.runtime.memory import consolidate_episodic_memory_for_agent

router = APIRouter(prefix="/api/v1/projects/{project_id}/agents", tags=["agents"])

SLUG_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,62}$"
AvatarShapeLiteral = Literal["circle", "rounded", "hexagon", "shield", "diamond"]
VALID_AVATAR_SHAPES: frozenset[str] = frozenset(
    {"circle", "rounded", "hexagon", "shield", "diamond"}
)

DEFAULT_SAFE_TEAM_TOOLS: tuple[tuple[str, str, PermissionPolicy], ...] = (
    ("task", "list", PermissionPolicy.ALLOW_AUTO),
    ("task", "create", PermissionPolicy.ALLOW_AUTO),
    ("task", "complete", PermissionPolicy.ALLOW_AUTO),
    ("task", "request_human_input", PermissionPolicy.ALLOW_AUTO),
    ("board", "list_notes", PermissionPolicy.ALLOW_AUTO),
    ("board", "post_note", PermissionPolicy.ALLOW_AUTO),
    ("memory", "propose_fact", PermissionPolicy.ALLOW_AUTO),
    ("sandbox", "read_file", PermissionPolicy.ALLOW_AUTO),
    ("sandbox", "list_files", PermissionPolicy.ALLOW_AUTO),
    ("sandbox", "search_text", PermissionPolicy.ALLOW_AUTO),
    ("sandbox", "write_report", PermissionPolicy.ALLOW_AUTO),
    ("git", "status", PermissionPolicy.ALLOW_AUTO),
    ("git", "diff", PermissionPolicy.ALLOW_AUTO),
    ("git", "log", PermissionPolicy.ALLOW_AUTO),
)

ROLE_EXTRA_DEFAULT_TOOLS: dict[str, tuple[tuple[str, str, PermissionPolicy], ...]] = {
    "coder": (
        ("sandbox", "write_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "edit_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "run_command", PermissionPolicy.ALLOW_AUTO),
        ("git", "commit", PermissionPolicy.ALLOW_AUTO),
    ),
    "backend": (
        ("sandbox", "write_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "edit_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "run_command", PermissionPolicy.ALLOW_AUTO),
        ("git", "commit", PermissionPolicy.ALLOW_AUTO),
    ),
    "frontend": (
        ("sandbox", "write_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "edit_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "run_command", PermissionPolicy.ALLOW_AUTO),
        ("git", "commit", PermissionPolicy.ALLOW_AUTO),
    ),
    "qa": (
        ("http", "probe", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "run_command", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "write_draft_report", PermissionPolicy.REQUIRE_APPROVAL),
    ),
    "researcher": (
        ("http", "probe", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "write_draft_report", PermissionPolicy.REQUIRE_APPROVAL),
    ),
    "coordinator": (
        ("orchestrator", "delegate_task", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "write_draft_report", PermissionPolicy.REQUIRE_APPROVAL),
    ),
    "monitor": (
        ("http", "probe", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "write_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "edit_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "write_report", PermissionPolicy.ALLOW_AUTO),
        ("orchestrator", "delegate_task", PermissionPolicy.ALLOW_AUTO),
    ),
    "instructor": (
        ("sandbox", "write_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "edit_file", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "write_report", PermissionPolicy.ALLOW_AUTO),
        ("sandbox", "write_instruction", PermissionPolicy.ALLOW_AUTO),
        ("skills", "list", PermissionPolicy.ALLOW_AUTO),
        ("skills", "load", PermissionPolicy.ALLOW_AUTO),
        ("routines", "list", PermissionPolicy.ALLOW_AUTO),
    ),
}


class AgentCreate(BaseModel):
    slug: str = Field(pattern=SLUG_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    avatar_color: str = Field(default="#38bdf8", max_length=32)
    avatar_shape: AvatarShapeLiteral = "circle"
    system_instructions: str = ""
    provider_connection_id: str | None = None
    model_id: str = Field(default="mock-default", min_length=1, max_length=160)
    talker_model_id: str | None = Field(default=None, max_length=160)
    daily_token_budget: int | None = Field(default=None, ge=100)
    max_steps: int = Field(default=20, ge=1, le=500)
    config_json: dict[str, Any] = Field(default_factory=dict)
    grant_default_tools: bool = False


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    avatar_color: str | None = Field(default=None, max_length=32)
    avatar_shape: AvatarShapeLiteral | None = None
    system_instructions: str | None = None
    provider_connection_id: str | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=160)
    talker_model_id: str | None = Field(default=None, max_length=160)
    daily_token_budget: int | None = Field(default=None, ge=100)
    context_window_tokens: int | None = Field(default=None, ge=1000)
    max_steps: int | None = Field(default=None, ge=1, le=500)
    is_enabled: bool | None = None
    config_json: dict[str, Any] | None = None


class AgentOut(BaseModel):
    id: str
    project_id: str
    slug: str
    name: str
    description: str
    avatar_color: str
    avatar_shape: str = "circle"
    system_instructions: str
    provider_connection_id: str | None
    model_id: str
    talker_model_id: str | None
    daily_token_budget: int | None
    context_window_tokens: int | None = None
    max_steps: int
    is_enabled: bool
    queue_paused: bool = False
    queued_count: int = 0
    observable_status: AgentObservableStatus
    config_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class MemoryEntryUpsert(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class MemoryEntryApprove(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=4000)


class MemoryEntryOut(BaseModel):
    id: str
    agent_id: str
    key: str
    content: str
    status: str
    source: str
    proposed_by_run_id: str | None = None
    updated_at: datetime


class AgentPresetOut(BaseModel):
    slug: str
    name: str
    description: str
    system_instructions: str
    recommended_tools: list[str]
    skill_filename: str


async def _serialize_agent(session: AsyncSession, agent: AgentProfile) -> AgentOut:
    active_statuses_raw = (
        (
            await session.execute(
                select(AgentRun.status).where(
                    AgentRun.agent_id == agent.id,
                    AgentRun.status.in_(
                        [
                            RunStatus.QUEUED.value,
                            RunStatus.RUNNING.value,
                            RunStatus.AWAITING_APPROVAL.value,
                            RunStatus.AWAITING_INPUT.value,
                            RunStatus.AWAITING_SUBRUN.value,
                        ]
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    active_statuses = [RunStatus(s) for s in active_statuses_raw]

    last_run_status = (
        await session.execute(
            select(AgentRun.status)
            .where(AgentRun.agent_id == agent.id)
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    active_voice_sessions = (
        (
            await session.execute(
                select(VoiceSession.participant_agent_ids_json).where(
                    VoiceSession.project_id == agent.project_id,
                    VoiceSession.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    in_call = any(agent.id in (ids or []) for ids in active_voice_sessions)

    obs_status = derive_agent_status(
        is_enabled=agent.is_enabled,
        active_run_statuses=active_statuses,
        last_run_failed=(last_run_status == RunStatus.FAILED.value),
        in_call=in_call,
    )

    raw_shape = str((agent.config_json or {}).get("avatar_shape") or "circle")
    avatar_shape = raw_shape if raw_shape in VALID_AVATAR_SHAPES else "circle"
    queued_count = sum(1 for st in active_statuses if st == RunStatus.QUEUED)

    return AgentOut(
        id=agent.id,
        project_id=agent.project_id,
        slug=agent.slug,
        name=agent.name,
        description=agent.description,
        avatar_color=agent.avatar_color,
        avatar_shape=avatar_shape,
        system_instructions=agent.system_instructions,
        provider_connection_id=agent.provider_connection_id,
        model_id=agent.model_id,
        talker_model_id=agent.talker_model_id,
        daily_token_budget=agent.daily_token_budget,
        context_window_tokens=agent.context_window_tokens,
        max_steps=agent.max_steps,
        is_enabled=agent.is_enabled,
        queue_paused=bool(agent.queue_paused),
        queued_count=queued_count,
        observable_status=obs_status,
        config_json=agent.config_json,
        created_at=agent.created_at,
        updated_at=agent.updated_at,
    )


async def _grant_default_safe_tools(
    session: AsyncSession,
    *,
    project_id: str,
    agent_id: str,
    agent_slug: str = "",
) -> list[str]:
    existing_rows = (
        (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == project_id,
                    ToolPermission.agent_id == agent_id,
                )
            )
        )
        .scalars()
        .all()
    )
    existing_by_key = {(r.tool_name, r.action_name): r for r in existing_rows}
    candidates = list(DEFAULT_SAFE_TEAM_TOOLS)
    candidates.extend(ROLE_EXTRA_DEFAULT_TOOLS.get(agent_slug.strip().lower(), ()))
    granted: list[str] = []
    for tool_name, action_name, policy in candidates:
        current = existing_by_key.get((tool_name, action_name))
        if current is not None:
            if current.policy != policy.value:
                current.policy = policy.value
                granted.append(f"{tool_name}.{action_name}")
            continue
        perm = ToolPermission(
            project_id=project_id,
            agent_id=agent_id,
            tool_name=tool_name,
            action_name=action_name,
            policy=policy.value,
            constraints_json={},
        )
        session.add(perm)
        existing_by_key[(tool_name, action_name)] = perm
        granted.append(f"{tool_name}.{action_name}")
    return granted


@router.post("", response_model=AgentOut, status_code=status.HTTP_201_CREATED)
async def create_agent(
    project_id: str,
    payload: AgentCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> AgentOut:
    project = await get_owned_project(project_id, current_user, session)
    provider: ProviderConnection | None = None
    if payload.provider_connection_id:
        provider = await session.get(ProviderConnection, payload.provider_connection_id)
        if not provider:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Proveedor inválido",
            )
    agent_config = dict(payload.config_json or {})
    agent_config["avatar_shape"] = payload.avatar_shape
    agent = AgentProfile(
        project_id=project_id,
        slug=payload.slug.lower(),
        name=payload.name.strip(),
        description=payload.description.strip(),
        avatar_color=payload.avatar_color,
        system_instructions=payload.system_instructions,
        provider_connection_id=payload.provider_connection_id,
        model_id=payload.model_id,
        talker_model_id=payload.talker_model_id,
        daily_token_budget=payload.daily_token_budget,
        max_steps=payload.max_steps,
        config_json=agent_config,
    )
    session.add(agent)
    try:
        await session.flush()
        if payload.grant_default_tools:
            await _grant_default_safe_tools(
                session, project_id=project_id, agent_id=agent.id, agent_slug=agent.slug
            )
        if provider is not None and provider.provider_type in CLI_PROVIDER_TYPES:
            await ensure_active_agent_worktree(
                session,
                project=project,
                agent=agent,
                sandbox_root=settings.sandbox_root,
                only_for_coding_roles=True,
            )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un agente con slug '@{payload.slug}' en este proyecto",
        ) from exc
    await session.refresh(agent)
    return await _serialize_agent(session, agent)


@router.post("/{agent_id}/enable-default-tools")
async def enable_default_agent_tools(
    project_id: str,
    agent_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Habilita en 1 clic las herramientas base y las específicas del rol del agente."""
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    granted = await _grant_default_safe_tools(
        session, project_id=project_id, agent_id=agent.id, agent_slug=agent.slug
    )
    await session.commit()
    return {"granted_count": len(granted), "tools": granted}


@router.get("", response_model=list[AgentOut])
async def list_agents(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[AgentOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = (
        select(AgentProfile)
        .where(AgentProfile.project_id == project_id)
        .order_by(AgentProfile.created_at.asc())
    )
    agents = (await session.execute(stmt)).scalars().all()
    return [await _serialize_agent(session, agent) for agent in agents]


@router.get("/presets", response_model=list[AgentPresetOut])
async def get_agent_presets(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[AgentPresetOut]:
    await get_owned_project(project_id, current_user, session)
    return [
        AgentPresetOut(
            slug=p.slug,
            name=p.name,
            description=p.description,
            system_instructions=p.system_instructions,
            recommended_tools=list(p.recommended_tools),
            skill_filename=p.skill_filename,
        )
        for p in list_agent_presets()
    ]


@router.get("/memory/pending", response_model=list[MemoryEntryOut])
async def list_pending_project_memory(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[MemoryEntryOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = (
        select(AgentMemoryEntry)
        .join(AgentProfile, AgentMemoryEntry.agent_id == AgentProfile.id)
        .where(
            AgentProfile.project_id == project_id,
            AgentMemoryEntry.status == MemoryEntryStatus.PENDING.value,
        )
        .order_by(AgentMemoryEntry.updated_at.desc(), AgentMemoryEntry.key.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [MemoryEntryOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/{agent_id}", response_model=AgentOut)
async def get_agent(
    project_id: str,
    agent_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> AgentOut:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    return await _serialize_agent(session, agent)


@router.patch("/{agent_id}", response_model=AgentOut)
async def update_agent(
    project_id: str,
    agent_id: str,
    payload: AgentUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> AgentOut:
    project = await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    updates = payload.model_dump(exclude_unset=True)
    if "provider_connection_id" in updates and updates["provider_connection_id"]:
        prov_check = await session.get(ProviderConnection, updates["provider_connection_id"])
        if not prov_check:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Proveedor inválido",
            )
    avatar_shape_update = updates.pop("avatar_shape", None)
    config_update = updates.pop("config_json", None)
    for field_name, value in updates.items():
        setattr(agent, field_name, value)
    if config_update is not None or avatar_shape_update is not None:
        merged_config = dict(agent.config_json or {})
        if config_update is not None:
            merged_config.update(config_update)
        if avatar_shape_update is not None:
            merged_config["avatar_shape"] = avatar_shape_update
        agent.config_json = merged_config
    if agent.provider_connection_id:
        assigned_provider = await session.get(ProviderConnection, agent.provider_connection_id)
        if assigned_provider is not None and assigned_provider.provider_type in CLI_PROVIDER_TYPES:
            await ensure_active_agent_worktree(
                session,
                project=project,
                agent=agent,
                sandbox_root=settings.sandbox_root,
                only_for_coding_roles=True,
            )
    await session.commit()
    await session.refresh(agent)
    return await _serialize_agent(session, agent)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    project_id: str,
    agent_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    await session.delete(agent)
    await session.commit()


@router.put("/{agent_id}/memory/{key}", response_model=MemoryEntryOut)
async def upsert_agent_memory(
    project_id: str,
    agent_id: str,
    key: str,
    payload: MemoryEntryUpsert,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> MemoryEntryOut:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    stmt = select(AgentMemoryEntry).where(
        AgentMemoryEntry.agent_id == agent_id,
        AgentMemoryEntry.key == key,
    )
    entry = (await session.execute(stmt)).scalar_one_or_none()
    if entry:
        entry.content = payload.content
        entry.status = MemoryEntryStatus.APPROVED.value
        entry.source = MemoryEntrySource.MANUAL.value
        entry.proposed_by_run_id = None
    else:
        entry = AgentMemoryEntry(
            agent_id=agent_id,
            key=key,
            content=payload.content,
            status=MemoryEntryStatus.APPROVED.value,
            source=MemoryEntrySource.MANUAL.value,
        )
        session.add(entry)
    await session.commit()
    await session.refresh(entry)
    return MemoryEntryOut.model_validate(entry, from_attributes=True)


@router.get("/{agent_id}/memory", response_model=list[MemoryEntryOut])
async def list_agent_memory(
    project_id: str,
    agent_id: str,
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[MemoryEntryOut]:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    stmt = select(AgentMemoryEntry).where(AgentMemoryEntry.agent_id == agent_id)
    if status_filter is not None:
        stmt = stmt.where(AgentMemoryEntry.status == status_filter)
    stmt = stmt.order_by(AgentMemoryEntry.key.asc())
    rows = (await session.execute(stmt)).scalars().all()
    return [MemoryEntryOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/{agent_id}/memory/{key}/approve", response_model=MemoryEntryOut)
async def approve_agent_memory(
    project_id: str,
    agent_id: str,
    key: str,
    payload: MemoryEntryApprove | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> MemoryEntryOut:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    stmt = select(AgentMemoryEntry).where(
        AgentMemoryEntry.agent_id == agent_id,
        AgentMemoryEntry.key == key,
    )
    entry = (await session.execute(stmt)).scalar_one_or_none()
    if not entry:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Entrada de memoria no encontrada"
        )
    if payload and payload.content is not None:
        cleaned = payload.content.strip()
        if not cleaned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="El contenido de la memoria no puede estar vacío",
            )
        entry.content = cleaned
    entry.status = MemoryEntryStatus.APPROVED.value
    await session.commit()
    await session.refresh(entry)
    return MemoryEntryOut.model_validate(entry, from_attributes=True)


@router.post("/{agent_id}/memory/{key}/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_agent_memory(
    project_id: str,
    agent_id: str,
    key: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    stmt = select(AgentMemoryEntry).where(
        AgentMemoryEntry.agent_id == agent_id,
        AgentMemoryEntry.key == key,
    )
    entry = (await session.execute(stmt)).scalar_one_or_none()
    if not entry:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Entrada de memoria no encontrada"
        )
    if entry.status != MemoryEntryStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden rechazar propuestas pendientes",
        )
    await session.delete(entry)
    await session.commit()


@router.delete("/{agent_id}/memory/{key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_memory(
    project_id: str,
    agent_id: str,
    key: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    stmt = select(AgentMemoryEntry).where(
        AgentMemoryEntry.agent_id == agent_id,
        AgentMemoryEntry.key == key,
    )
    entry = (await session.execute(stmt)).scalar_one_or_none()
    if not entry:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Entrada de memoria no encontrada"
        )
    await session.delete(entry)
    await session.commit()


class EpisodicNoteOut(BaseModel):
    id: str
    project_id: str
    agent_id: str
    date_key: str
    summary_md: str
    source_run_ids_json: list[str]
    created_at: datetime
    updated_at: datetime


class EpisodicNoteUpsert(BaseModel):
    summary_md: str = Field(min_length=1, max_length=8000)


class EpisodicConsolidateRequest(BaseModel):
    date_key: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.get("/{agent_id}/episodic-notes", response_model=list[EpisodicNoteOut])
async def list_agent_episodic_notes(
    project_id: str,
    agent_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[EpisodicNoteOut]:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    rows = (
        (
            await session.execute(
                select(AgentEpisodicNote)
                .where(AgentEpisodicNote.agent_id == agent_id)
                .order_by(AgentEpisodicNote.date_key.desc())
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    return [EpisodicNoteOut.model_validate(r, from_attributes=True) for r in rows]


@router.put("/{agent_id}/episodic-notes/{date_key}", response_model=EpisodicNoteOut)
async def upsert_agent_episodic_note(
    project_id: str,
    agent_id: str,
    date_key: str,
    payload: EpisodicNoteUpsert,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> EpisodicNoteOut:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    note = (
        await session.execute(
            select(AgentEpisodicNote).where(
                AgentEpisodicNote.agent_id == agent_id,
                AgentEpisodicNote.date_key == date_key,
            )
        )
    ).scalar_one_or_none()
    if note is None:
        note = AgentEpisodicNote(
            project_id=project_id,
            agent_id=agent_id,
            date_key=date_key,
            summary_md=payload.summary_md.strip(),
            source_run_ids_json=[],
        )
        session.add(note)
    else:
        note.summary_md = payload.summary_md.strip()
    await session.commit()
    await session.refresh(note)
    return EpisodicNoteOut.model_validate(note, from_attributes=True)


@router.delete("/{agent_id}/episodic-notes/{date_key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_episodic_note(
    project_id: str,
    agent_id: str,
    date_key: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    note = (
        await session.execute(
            select(AgentEpisodicNote).where(
                AgentEpisodicNote.agent_id == agent_id,
                AgentEpisodicNote.date_key == date_key,
            )
        )
    ).scalar_one_or_none()
    if note is not None:
        await session.delete(note)
        await session.commit()


@router.post("/{agent_id}/episodic-notes/consolidate", response_model=EpisodicNoteOut | None)
async def consolidate_agent_episodic_note_now(
    project_id: str,
    agent_id: str,
    payload: EpisodicConsolidateRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    vault: SecretVault = Depends(get_secret_vault),
) -> EpisodicNoteOut | None:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    note = await consolidate_episodic_memory_for_agent(
        session,
        agent=agent,
        project_id=project_id,
        settings=settings,
        secret_vault=vault,
        date_key=payload.date_key if payload else None,
    )
    if note is None:
        return None
    return EpisodicNoteOut.model_validate(note, from_attributes=True)
