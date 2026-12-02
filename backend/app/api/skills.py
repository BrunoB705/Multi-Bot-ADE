"""API REST para biblioteca de Skills dinámicas y asignación a agentes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.infrastructure.db.models import AgentProfile, AgentSkillLink, SkillPack, User
from app.skills.manager import (
    SkillImportError,
    fetch_skill_from_url,
    load_skill_from_sandbox,
    normalize_skill_slug,
    parse_skill_markdown,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["skills"])


class SkillCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    content_md: str = Field(min_length=1, max_length=131_072)
    is_global: bool = False


class SkillImportRequest(BaseModel):
    url: str | None = Field(default=None, max_length=512)
    sandbox_path: str | None = Field(default=None, max_length=512)
    markdown: str | None = Field(default=None, max_length=131_072)
    slug: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    is_global: bool = False


class SkillUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    content_md: str | None = Field(default=None, min_length=1, max_length=131_072)
    is_enabled: bool | None = None


class SkillOut(BaseModel):
    id: str
    project_id: str | None
    slug: str
    name: str
    description: str
    source_type: str
    source_url: str | None
    content_md: str
    metadata_json: dict[str, Any]
    is_enabled: bool
    created_at: datetime
    updated_at: datetime


class AgentSkillLinkUpsert(BaseModel):
    load_mode: Literal["always", "on_demand"] = "on_demand"


class AgentSkillLinkOut(BaseModel):
    id: str
    agent_id: str
    skill_id: str
    load_mode: str
    slug: str
    name: str
    description: str
    source_type: str
    is_enabled: bool


async def _ensure_unique_skill_slug(
    session: AsyncSession, *, project_id: str | None, slug: str
) -> None:
    stmt = select(SkillPack.id).where(SkillPack.slug == slug)
    if project_id is None:
        stmt = stmt.where(SkillPack.project_id.is_(None))
    else:
        stmt = stmt.where(SkillPack.project_id == project_id)
    if (await session.execute(stmt)).scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe una skill '{slug}' en ese ámbito",
        )


@router.get("/skills", response_model=list[SkillOut])
async def list_skills(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[SkillOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        (
            await session.execute(
                select(SkillPack)
                .where(or_(SkillPack.project_id == project_id, SkillPack.project_id.is_(None)))
                .order_by(SkillPack.slug.asc(), SkillPack.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [SkillOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/skills", response_model=SkillOut, status_code=status.HTTP_201_CREATED)
async def create_skill(
    project_id: str,
    payload: SkillCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> SkillOut:
    await get_owned_project(project_id, current_user, session)
    try:
        slug = normalize_skill_slug(payload.slug)
    except SkillImportError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    target_pid = None if payload.is_global else project_id
    await _ensure_unique_skill_slug(session, project_id=target_pid, slug=slug)

    skill = SkillPack(
        project_id=target_pid,
        slug=slug,
        name=payload.name.strip(),
        description=payload.description.strip(),
        source_type="custom",
        content_md=payload.content_md.strip(),
    )
    session.add(skill)
    await session.commit()
    await session.refresh(skill)
    return SkillOut.model_validate(skill, from_attributes=True)


@router.post("/skills/import", response_model=SkillOut, status_code=status.HTTP_201_CREATED)
async def import_skill(
    project_id: str,
    payload: SkillImportRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> SkillOut:
    await get_owned_project(project_id, current_user, session)
    transport = getattr(request.app.state, "provider_http_transport", None)
    try:
        source_url: str | None = None
        fallback_slug: str | None = None
        if payload.url and payload.url.strip():
            source_type = "github" if "github.com" in payload.url.lower() else "url"
            source_url, raw_md = await fetch_skill_from_url(payload.url, http_transport=transport)
            fallback_slug = payload.slug or source_url.rstrip("/").split("/")[-1].removesuffix(
                ".md"
            )
        elif payload.sandbox_path and payload.sandbox_path.strip():
            source_type = "local"
            source_url = payload.sandbox_path.strip()
            raw_md = load_skill_from_sandbox(settings.sandbox_root, source_url)
            fallback_slug = payload.slug or source_url.split("/")[-1].removesuffix(".md")
        elif payload.markdown and payload.markdown.strip():
            source_type = "custom"
            raw_md = payload.markdown
            fallback_slug = payload.slug
        else:
            raise SkillImportError("Indicá `url`, `sandbox_path` o `markdown` para importar.")

        parsed = parse_skill_markdown(
            raw_md, fallback_slug=fallback_slug, fallback_name=payload.name
        )
        slug = normalize_skill_slug(payload.slug) if payload.slug else parsed.slug
    except SkillImportError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    target_pid = None if payload.is_global else project_id
    await _ensure_unique_skill_slug(session, project_id=target_pid, slug=slug)
    skill = SkillPack(
        project_id=target_pid,
        slug=slug,
        name=(payload.name or parsed.name).strip()[:160],
        description=(
            payload.description if payload.description is not None else parsed.description
        ).strip(),
        source_type=source_type,
        source_url=source_url,
        content_md=parsed.content_md,
        metadata_json=parsed.metadata,
    )
    session.add(skill)
    await session.commit()
    await session.refresh(skill)
    return SkillOut.model_validate(skill, from_attributes=True)


async def _get_accessible_skill(
    session: AsyncSession, *, project_id: str, skill_id: str
) -> SkillPack:
    skill = await session.get(SkillPack, skill_id)
    if skill is None or (skill.project_id is not None and skill.project_id != project_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Skill no encontrada")
    return skill


@router.patch("/skills/{skill_id}", response_model=SkillOut)
async def update_skill(
    project_id: str,
    skill_id: str,
    payload: SkillUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> SkillOut:
    await get_owned_project(project_id, current_user, session)
    skill = await _get_accessible_skill(session, project_id=project_id, skill_id=skill_id)
    if payload.name is not None:
        skill.name = payload.name.strip()
    if payload.description is not None:
        skill.description = payload.description.strip()
    if payload.content_md is not None:
        skill.content_md = payload.content_md.strip()
    if payload.is_enabled is not None:
        skill.is_enabled = payload.is_enabled
    await session.commit()
    await session.refresh(skill)
    return SkillOut.model_validate(skill, from_attributes=True)


@router.delete("/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(
    project_id: str,
    skill_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    skill = await _get_accessible_skill(session, project_id=project_id, skill_id=skill_id)
    await session.delete(skill)
    await session.commit()


@router.get("/agents/{agent_id}/skills", response_model=list[AgentSkillLinkOut])
async def list_agent_skills(
    project_id: str,
    agent_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[AgentSkillLinkOut]:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if agent is None or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")

    rows = (
        await session.execute(
            select(AgentSkillLink, SkillPack)
            .join(SkillPack, AgentSkillLink.skill_id == SkillPack.id)
            .where(AgentSkillLink.agent_id == agent_id)
            .order_by(SkillPack.slug.asc())
        )
    ).all()
    return [
        AgentSkillLinkOut(
            id=link.id,
            agent_id=link.agent_id,
            skill_id=link.skill_id,
            load_mode=link.load_mode,
            slug=skill.slug,
            name=skill.name,
            description=skill.description,
            source_type=skill.source_type,
            is_enabled=skill.is_enabled,
        )
        for link, skill in rows
    ]


@router.put("/agents/{agent_id}/skills/{skill_id}", response_model=AgentSkillLinkOut)
async def link_agent_skill(
    project_id: str,
    agent_id: str,
    skill_id: str,
    payload: AgentSkillLinkUpsert,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> AgentSkillLinkOut:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if agent is None or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    skill = await _get_accessible_skill(session, project_id=project_id, skill_id=skill_id)

    existing = (
        await session.execute(
            select(AgentSkillLink).where(
                AgentSkillLink.agent_id == agent_id,
                AgentSkillLink.skill_id == skill_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = AgentSkillLink(agent_id=agent_id, skill_id=skill_id, load_mode=payload.load_mode)
        session.add(existing)
    else:
        existing.load_mode = payload.load_mode
    await session.commit()
    await session.refresh(existing)
    return AgentSkillLinkOut(
        id=existing.id,
        agent_id=existing.agent_id,
        skill_id=existing.skill_id,
        load_mode=existing.load_mode,
        slug=skill.slug,
        name=skill.name,
        description=skill.description,
        source_type=skill.source_type,
        is_enabled=skill.is_enabled,
    )


@router.delete("/agents/{agent_id}/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_agent_skill(
    project_id: str,
    agent_id: str,
    skill_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if agent is None or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")
    existing = (
        await session.execute(
            select(AgentSkillLink).where(
                AgentSkillLink.agent_id == agent_id,
                AgentSkillLink.skill_id == skill_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        await session.delete(existing)
        await session.commit()
