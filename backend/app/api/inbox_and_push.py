from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.domain.enums import ApprovalStatus, TaskStatus, WorktreeStatus
from app.infrastructure.db.models import (
    AgentProfile,
    AgentWorktree,
    Approval,
    Project,
    PushDeviceToken,
    Task,
    User,
)

router = APIRouter(prefix="/api/v1", tags=["inbox-push"])


class PushTokenRegister(BaseModel):
    token: str = Field(min_length=8, max_length=256)
    platform: str = Field(default="expo", max_length=32)
    device_name: str = Field(default="", max_length=160)


class PushTokenOut(BaseModel):
    id: str
    token: str
    platform: str
    device_name: str
    is_enabled: bool
    created_at: datetime


@router.post("/push/register", response_model=PushTokenOut, status_code=status.HTTP_201_CREATED)
async def register_push_device(
    payload: PushTokenRegister,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> PushTokenOut:
    """Registra o actualiza un token push (Expo / mobile / web) para el usuario."""
    clean_token = payload.token.strip()
    existing = (
        await session.execute(
            select(PushDeviceToken).where(PushDeviceToken.token == clean_token)
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.user_id = current_user.id
        existing.platform = payload.platform.strip() or "expo"
        existing.device_name = payload.device_name.strip()
        existing.is_enabled = True
        await session.commit()
        await session.refresh(existing)
        return PushTokenOut.model_validate(existing, from_attributes=True)

    row = PushDeviceToken(
        user_id=current_user.id,
        token=clean_token,
        platform=payload.platform.strip() or "expo",
        device_name=payload.device_name.strip(),
        is_enabled=True,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return PushTokenOut.model_validate(row, from_attributes=True)


@router.get("/push/devices", response_model=list[PushTokenOut])
async def list_push_devices(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[PushTokenOut]:
    rows = (
        await session.execute(
            select(PushDeviceToken)
            .where(PushDeviceToken.user_id == current_user.id)
            .order_by(PushDeviceToken.created_at.desc())
        )
    ).scalars().all()
    return [PushTokenOut.model_validate(r, from_attributes=True) for r in rows]


@router.delete("/push/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_push_device(
    device_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    row = await session.get(PushDeviceToken, device_id)
    if row is None or row.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo no encontrado"
        )
    await session.delete(row)
    await session.commit()


@router.get("/inbox")
async def get_active_inbox(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Bandeja activa global: aprobaciones pendientes, preguntas humanas y worktrees listos."""
    projects = (
        await session.execute(
            select(Project).where(Project.owner_user_id == current_user.id)
        )
    ).scalars().all()
    if not projects:
        return {
            "total_pending": 0,
            "approvals": [],
            "human_input_tasks": [],
            "ready_worktrees": [],
        }

    project_ids = [p.id for p in projects]
    project_names = {p.id: p.name for p in projects}
    agents = (
        await session.execute(
            select(AgentProfile).where(AgentProfile.project_id.in_(project_ids))
        )
    ).scalars().all()
    agent_slugs = {a.id: a.slug for a in agents}

    approvals = (
        await session.execute(
            select(Approval)
            .where(
                Approval.project_id.in_(project_ids),
                Approval.status == ApprovalStatus.PENDING.value,
            )
            .order_by(Approval.created_at.desc())
            .limit(50)
        )
    ).scalars().all()

    input_tasks = (
        await session.execute(
            select(Task)
            .where(
                Task.project_id.in_(project_ids),
                Task.requires_human.is_(True),
                Task.status == TaskStatus.AWAITING_INPUT.value,
            )
            .order_by(Task.created_at.desc())
            .limit(50)
        )
    ).scalars().all()

    worktrees = (
        await session.execute(
            select(AgentWorktree)
            .where(
                AgentWorktree.project_id.in_(project_ids),
                AgentWorktree.status == WorktreeStatus.ACTIVE.value,
                AgentWorktree.change_summary.is_not(None),
            )
            .order_by(AgentWorktree.updated_at.desc())
            .limit(20)
        )
    ).scalars().all()

    return {
        "total_pending": len(approvals) + len(input_tasks),
        "approvals": [
            {
                "id": a.id,
                "project_id": a.project_id,
                "project_name": project_names.get(a.project_id, ""),
                "run_id": a.run_id,
                "agent_id": a.agent_id,
                "agent_slug": agent_slugs.get(a.agent_id, "agente"),
                "tool_name": a.tool_name,
                "action_name": a.action_name,
                "risk_level": a.risk_level,
                "args_sha256": a.args_sha256,
                "redacted_args_json": a.redacted_args_json,
                "created_at": a.created_at.isoformat(),
            }
            for a in approvals
        ],
        "human_input_tasks": [
            {
                "id": t.id,
                "project_id": t.project_id,
                "project_name": project_names.get(t.project_id, ""),
                "title": t.title,
                "question_prompt": t.question_prompt or t.description,
                "priority": t.priority,
                "created_at": t.created_at.isoformat(),
            }
            for t in input_tasks
        ],
        "ready_worktrees": [
            {
                "id": w.id,
                "project_id": w.project_id,
                "project_name": project_names.get(w.project_id, ""),
                "agent_id": w.agent_id,
                "agent_slug": agent_slugs.get(w.agent_id, "agente"),
                "branch_name": w.branch_name,
                "change_summary": w.change_summary,
                "files_changed": list(w.files_changed_json or []),
                "updated_at": w.updated_at.isoformat(),
            }
            for w in worktrees
        ],
    }
