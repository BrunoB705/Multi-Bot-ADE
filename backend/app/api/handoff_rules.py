from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.domain.enums import HandoffConditionType
from app.infrastructure.db.models import AgentProfile, Conversation, HandoffRule, User

router = APIRouter(prefix="/api/v1/projects/{project_id}/handoff-rules", tags=["handoff-rules"])


class HandoffRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    conversation_id: str | None = None
    source_agent_id: str
    target_agent_id: str
    condition_type: HandoffConditionType = HandoffConditionType.ALWAYS
    condition_value: str = Field(default="", max_length=256)
    prompt_template: str = Field(default="", max_length=2000)
    requires_approval: bool = False
    is_enabled: bool = True
    priority: int = Field(default=100, ge=1, le=1000)


class HandoffRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    condition_type: HandoffConditionType | None = None
    condition_value: str | None = Field(default=None, max_length=256)
    prompt_template: str | None = Field(default=None, max_length=2000)
    requires_approval: bool | None = None
    is_enabled: bool | None = None
    priority: int | None = Field(default=None, ge=1, le=1000)


class HandoffRuleOut(BaseModel):
    id: str
    project_id: str
    conversation_id: str | None
    name: str
    source_agent_id: str
    target_agent_id: str
    condition_type: str
    condition_value: str
    prompt_template: str
    requires_approval: bool
    is_enabled: bool
    priority: int
    created_at: datetime
    updated_at: datetime


@router.get("", response_model=list[HandoffRuleOut])
async def list_handoff_rules(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[HandoffRuleOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        await session.execute(
            select(HandoffRule)
            .where(HandoffRule.project_id == project_id)
            .order_by(HandoffRule.priority.asc(), HandoffRule.created_at.asc())
        )
    ).scalars().all()
    return [HandoffRuleOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("", response_model=HandoffRuleOut, status_code=status.HTTP_201_CREATED)
async def create_handoff_rule(
    project_id: str,
    payload: HandoffRuleCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> HandoffRuleOut:
    await get_owned_project(project_id, current_user, session)
    if payload.source_agent_id == payload.target_agent_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El agente origen y destino no pueden ser el mismo",
        )
    src = await session.get(AgentProfile, payload.source_agent_id)
    dst = await session.get(AgentProfile, payload.target_agent_id)
    if not src or src.project_id != project_id or not dst or dst.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Los agentes deben pertenecer al proyecto",
        )
    if payload.conversation_id:
        conv = await session.get(Conversation, payload.conversation_id)
        if not conv or conv.project_id != project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Conversación inválida para este proyecto",
            )
    rule = HandoffRule(
        project_id=project_id,
        conversation_id=payload.conversation_id,
        name=payload.name.strip(),
        source_agent_id=payload.source_agent_id,
        target_agent_id=payload.target_agent_id,
        condition_type=payload.condition_type.value,
        condition_value=payload.condition_value.strip(),
        prompt_template=payload.prompt_template.strip(),
        requires_approval=payload.requires_approval,
        is_enabled=payload.is_enabled,
        priority=payload.priority,
    )
    session.add(rule)
    await session.commit()
    await session.refresh(rule)
    return HandoffRuleOut.model_validate(rule, from_attributes=True)


@router.patch("/{rule_id}", response_model=HandoffRuleOut)
async def update_handoff_rule(
    project_id: str,
    rule_id: str,
    payload: HandoffRuleUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> HandoffRuleOut:
    await get_owned_project(project_id, current_user, session)
    rule = await session.get(HandoffRule, rule_id)
    if rule is None or rule.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Regla no encontrada")
    if payload.name is not None:
        rule.name = payload.name.strip()
    if payload.condition_type is not None:
        rule.condition_type = payload.condition_type.value
    if payload.condition_value is not None:
        rule.condition_value = payload.condition_value.strip()
    if payload.prompt_template is not None:
        rule.prompt_template = payload.prompt_template.strip()
    if payload.requires_approval is not None:
        rule.requires_approval = payload.requires_approval
    if payload.is_enabled is not None:
        rule.is_enabled = payload.is_enabled
    if payload.priority is not None:
        rule.priority = payload.priority
    await session.commit()
    await session.refresh(rule)
    return HandoffRuleOut.model_validate(rule, from_attributes=True)


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_handoff_rule(
    project_id: str,
    rule_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    rule = await session.get(HandoffRule, rule_id)
    if rule is None or rule.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Regla no encontrada")
    await session.delete(rule)
    await session.commit()
