from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import AgentProfile, Routine, RoutineExecution, User
from app.runtime.scheduler import trigger_routine

router = APIRouter(prefix="/api/v1/projects/{project_id}/routines", tags=["routines"])


class RoutineCreate(BaseModel):
    agent_id: str
    conversation_id: str | None = None
    name: str = Field(min_length=1, max_length=160)
    instruction: str = Field(min_length=3, max_length=4000)
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    max_consecutive_failures: int = Field(default=3, ge=1, le=20)
    start_immediately: bool = False


class RoutineUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    instruction: str | None = Field(default=None, min_length=3, max_length=4000)
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    is_enabled: bool | None = None


class RoutineOut(BaseModel):
    id: str
    project_id: str
    agent_id: str
    conversation_id: str | None
    name: str
    instruction: str
    interval_minutes: int
    is_enabled: bool
    max_consecutive_failures: int
    consecutive_failures: int
    execution_count: int = 0
    next_run_at: datetime
    last_run_at: datetime | None
    last_status: str | None
    created_at: datetime


def _serialize_routine(routine: Routine, execution_count: int = 0) -> RoutineOut:
    data = RoutineOut.model_validate(routine, from_attributes=True)
    return data.model_copy(update={"execution_count": execution_count})


class RoutineExecutionOut(BaseModel):
    id: str
    routine_id: str
    run_id: str | None
    status: str
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None


@router.post("", response_model=RoutineOut, status_code=status.HTTP_201_CREATED)
async def create_routine(
    project_id: str,
    payload: RoutineCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RoutineOut:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, payload.agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")

    now = utcnow()
    next_at = (
        now if payload.start_immediately else now + timedelta(minutes=payload.interval_minutes)
    )
    routine = Routine(
        project_id=project_id,
        agent_id=payload.agent_id,
        conversation_id=payload.conversation_id,
        name=payload.name.strip(),
        instruction=payload.instruction.strip(),
        interval_minutes=payload.interval_minutes,
        max_consecutive_failures=payload.max_consecutive_failures,
        next_run_at=next_at,
    )
    session.add(routine)
    await session.commit()
    await session.refresh(routine)
    return _serialize_routine(routine, execution_count=0)


@router.get("", response_model=list[RoutineOut])
async def list_routines(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[RoutineOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        await session.execute(
            select(Routine)
            .where(Routine.project_id == project_id)
            .order_by(Routine.created_at.desc())
        )
    ).scalars().all()
    if not rows:
        return []
    routine_ids = [r.id for r in rows]
    counts_rows = (
        await session.execute(
            select(RoutineExecution.routine_id, func.count(RoutineExecution.id))
            .where(RoutineExecution.routine_id.in_(routine_ids))
            .group_by(RoutineExecution.routine_id)
        )
    ).all()
    counts_by_id = {str(rid): int(cnt) for rid, cnt in counts_rows}
    return [_serialize_routine(r, execution_count=counts_by_id.get(r.id, 0)) for r in rows]


@router.patch("/{routine_id}", response_model=RoutineOut)
async def update_routine(
    project_id: str,
    routine_id: str,
    payload: RoutineUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RoutineOut:
    await get_owned_project(project_id, current_user, session)
    routine = await session.get(Routine, routine_id)
    if not routine or routine.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rutina no encontrada")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(routine, k, v)
    if payload.is_enabled is True:
        routine.consecutive_failures = 0
    await session.commit()
    await session.refresh(routine)
    exec_count = int(
        (
            await session.execute(
                select(func.count(RoutineExecution.id)).where(
                    RoutineExecution.routine_id == routine.id
                )
            )
        ).scalar_one()
    )
    return _serialize_routine(routine, execution_count=exec_count)


@router.delete("/{routine_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_routine(
    project_id: str,
    routine_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    routine = await session.get(Routine, routine_id)
    if not routine or routine.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rutina no encontrada")
    await session.delete(routine)
    await session.commit()


@router.post("/{routine_id}/trigger", response_model=RoutineExecutionOut)
async def manual_trigger_routine(
    project_id: str,
    routine_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RoutineExecutionOut:
    await get_owned_project(project_id, current_user, session)
    routine = await session.get(Routine, routine_id)
    if not routine or routine.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rutina no encontrada")
    _, re = await trigger_routine(session, routine)
    await session.commit()
    await session.refresh(re)
    return RoutineExecutionOut.model_validate(re, from_attributes=True)


@router.get("/{routine_id}/executions", response_model=list[RoutineExecutionOut])
async def list_routine_executions(
    project_id: str,
    routine_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[RoutineExecutionOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        await session.execute(
            select(RoutineExecution)
            .where(RoutineExecution.routine_id == routine_id)
            .order_by(RoutineExecution.started_at.desc())
            .limit(50)
        )
    ).scalars().all()
    return [RoutineExecutionOut.model_validate(r, from_attributes=True) for r in rows]
