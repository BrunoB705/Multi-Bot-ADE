from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    GlobalRoutine,
    Routine,
    RoutineExecution,
    User,
)
from app.runtime.scheduler import (
    compute_next_run_at,
    preview_cron_runs,
    trigger_routine,
    validate_cron_expression,
    validate_timezone,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/routines", tags=["routines"])
global_router = APIRouter(prefix="/api/v1/routines/global", tags=["routines"])


ScheduleTypeLiteral = Literal["interval", "cron", "once"]


class RoutineCreate(BaseModel):
    agent_id: str
    conversation_id: str | None = None
    name: str = Field(min_length=1, max_length=160)
    instruction: str = Field(min_length=3, max_length=4000)
    schedule_type: ScheduleTypeLiteral = "interval"
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    cron_expression: str | None = Field(default=None, max_length=120)
    timezone: str = Field(default="UTC", max_length=64)
    run_at: datetime | None = None
    disable_after_run: bool = False
    fast_mode: bool = False
    max_consecutive_failures: int = Field(default=3, ge=1, le=20)
    start_immediately: bool = False


class RoutineUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    instruction: str | None = Field(default=None, min_length=3, max_length=4000)
    schedule_type: ScheduleTypeLiteral | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    cron_expression: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    run_at: datetime | None = None
    disable_after_run: bool | None = None
    fast_mode: bool | None = None
    is_enabled: bool | None = None


class RoutineOut(BaseModel):
    id: str
    project_id: str
    agent_id: str
    conversation_id: str | None
    name: str
    instruction: str
    schedule_type: str = "interval"
    interval_minutes: int
    cron_expression: str | None = None
    timezone: str = "UTC"
    run_at: datetime | None = None
    disable_after_run: bool = False
    fast_mode: bool = False
    is_enabled: bool
    max_consecutive_failures: int
    consecutive_failures: int
    execution_count: int = 0
    next_run_at: datetime
    last_run_at: datetime | None
    last_status: str | None
    created_at: datetime


class CronPreviewRequest(BaseModel):
    cron_expression: str = Field(min_length=1, max_length=120)
    timezone: str = Field(default="UTC", max_length=64)
    count: int = Field(default=3, ge=1, le=10)


class CronPreviewOut(BaseModel):
    valid: bool
    cron_expression: str
    timezone: str
    next_runs: list[str]


def _validate_schedule_fields(
    *,
    schedule_type: str,
    cron_expression: str | None,
    timezone: str,
    run_at: datetime | None,
) -> tuple[str | None, str]:
    try:
        validate_timezone(timezone)
        clean_tz = (timezone or "UTC").strip() or "UTC"
        clean_cron = (
            validate_cron_expression(cron_expression)
            if schedule_type == "cron"
            else (cron_expression.strip() if cron_expression else None)
        )
        if schedule_type == "once" and run_at is None:
            raise ValueError("Las rutinas de un solo disparo ('once') requieren `run_at`.")
        return clean_cron, clean_tz
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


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

    clean_cron, clean_tz = _validate_schedule_fields(
        schedule_type=payload.schedule_type,
        cron_expression=payload.cron_expression,
        timezone=payload.timezone,
        run_at=payload.run_at,
    )
    now = utcnow()
    next_at = (
        now
        if payload.start_immediately
        else compute_next_run_at(
            schedule_type=payload.schedule_type,
            interval_minutes=payload.interval_minutes,
            cron_expression=clean_cron,
            timezone_name=clean_tz,
            run_at=payload.run_at,
            now=now,
        )
    )
    routine = Routine(
        project_id=project_id,
        agent_id=payload.agent_id,
        conversation_id=payload.conversation_id,
        name=payload.name.strip(),
        instruction=payload.instruction.strip(),
        schedule_type=payload.schedule_type,
        interval_minutes=payload.interval_minutes,
        cron_expression=clean_cron,
        timezone=clean_tz,
        run_at=payload.run_at,
        disable_after_run=payload.disable_after_run or payload.schedule_type == "once",
        fast_mode=payload.fast_mode,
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
        (
            await session.execute(
                select(Routine)
                .where(Routine.project_id == project_id)
                .order_by(Routine.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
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
    clean_cron, clean_tz = _validate_schedule_fields(
        schedule_type=routine.schedule_type,
        cron_expression=routine.cron_expression,
        timezone=routine.timezone,
        run_at=routine.run_at,
    )
    routine.cron_expression = clean_cron
    routine.timezone = clean_tz
    if any(
        field in payload.model_fields_set
        for field in ("schedule_type", "interval_minutes", "cron_expression", "timezone", "run_at")
    ):
        routine.next_run_at = compute_next_run_at(
            schedule_type=routine.schedule_type,
            interval_minutes=routine.interval_minutes,
            cron_expression=routine.cron_expression,
            timezone_name=routine.timezone,
            run_at=routine.run_at,
        )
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
        (
            await session.execute(
                select(RoutineExecution)
                .where(RoutineExecution.routine_id == routine_id)
                .order_by(RoutineExecution.started_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    return [RoutineExecutionOut.model_validate(r, from_attributes=True) for r in rows]


class GlobalRoutineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    instruction: str = Field(min_length=3, max_length=4000)
    schedule_type: Literal["interval", "cron"] = "interval"
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    cron_expression: str | None = Field(default=None, max_length=120)
    timezone: str = Field(default="UTC", max_length=64)
    max_consecutive_failures: int = Field(default=3, ge=1, le=20)
    fast_mode: bool = False


class GlobalRoutineUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    instruction: str | None = Field(default=None, min_length=3, max_length=4000)
    schedule_type: Literal["interval", "cron"] | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    cron_expression: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    fast_mode: bool | None = None


class GlobalRoutineOut(BaseModel):
    id: str
    name: str
    instruction: str
    schedule_type: str = "interval"
    interval_minutes: int
    cron_expression: str | None = None
    timezone: str = "UTC"
    max_consecutive_failures: int
    fast_mode: bool = False
    created_at: datetime
    updated_at: datetime


class ActivateGlobalRoutineRequest(BaseModel):
    agent_id: str
    conversation_id: str | None = None
    start_immediately: bool = False
    fast_mode: bool | None = None


@router.post(
    "/from-global/{global_routine_id}",
    response_model=RoutineOut,
    status_code=status.HTTP_201_CREATED,
)
async def activate_global_routine_in_project(
    project_id: str,
    global_routine_id: str,
    payload: ActivateGlobalRoutineRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RoutineOut:
    """Instancia una rutina global en el proyecto asignándola a un bot específico."""
    await get_owned_project(project_id, current_user, session)
    gr = await session.get(GlobalRoutine, global_routine_id)
    if not gr or gr.owner_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Rutina global no encontrada"
        )
    agent = await session.get(AgentProfile, payload.agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")

    now = utcnow()
    next_at = (
        now
        if payload.start_immediately
        else compute_next_run_at(
            schedule_type=gr.schedule_type,
            interval_minutes=gr.interval_minutes,
            cron_expression=gr.cron_expression,
            timezone_name=gr.timezone,
            run_at=None,
            now=now,
        )
    )
    routine = Routine(
        project_id=project_id,
        agent_id=payload.agent_id,
        conversation_id=payload.conversation_id,
        name=gr.name,
        instruction=gr.instruction,
        schedule_type=gr.schedule_type,
        interval_minutes=gr.interval_minutes,
        cron_expression=gr.cron_expression,
        timezone=gr.timezone,
        max_consecutive_failures=gr.max_consecutive_failures,
        fast_mode=payload.fast_mode if payload.fast_mode is not None else gr.fast_mode,
        next_run_at=next_at,
    )
    session.add(routine)
    await session.flush()
    exec_count = 0
    if payload.start_immediately:
        await trigger_routine(session, routine)
        exec_count = 1
    await session.commit()
    await session.refresh(routine)
    return _serialize_routine(routine, execution_count=exec_count)


@global_router.get("", response_model=list[GlobalRoutineOut])
async def list_global_routines(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[GlobalRoutineOut]:
    rows = (
        (
            await session.execute(
                select(GlobalRoutine)
                .where(GlobalRoutine.owner_user_id == current_user.id)
                .order_by(GlobalRoutine.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [GlobalRoutineOut.model_validate(r, from_attributes=True) for r in rows]


@global_router.post("/preview-cron", response_model=CronPreviewOut)
async def preview_cron_schedule(
    payload: CronPreviewRequest,
    current_user: User = Depends(get_current_user),
) -> CronPreviewOut:
    del current_user
    clean_cron, clean_tz = _validate_schedule_fields(
        schedule_type="cron",
        cron_expression=payload.cron_expression,
        timezone=payload.timezone,
        run_at=None,
    )
    assert clean_cron is not None
    next_runs = preview_cron_runs(clean_cron, clean_tz, count=payload.count)
    return CronPreviewOut(
        valid=True,
        cron_expression=clean_cron,
        timezone=clean_tz,
        next_runs=next_runs,
    )


@global_router.post("", response_model=GlobalRoutineOut, status_code=status.HTTP_201_CREATED)
async def create_global_routine(
    payload: GlobalRoutineCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> GlobalRoutineOut:
    clean_cron, clean_tz = _validate_schedule_fields(
        schedule_type=payload.schedule_type,
        cron_expression=payload.cron_expression,
        timezone=payload.timezone,
        run_at=None,
    )
    gr = GlobalRoutine(
        owner_user_id=current_user.id,
        name=payload.name.strip(),
        instruction=payload.instruction.strip(),
        schedule_type=payload.schedule_type,
        interval_minutes=payload.interval_minutes,
        cron_expression=clean_cron,
        timezone=clean_tz,
        max_consecutive_failures=payload.max_consecutive_failures,
        fast_mode=payload.fast_mode,
    )
    session.add(gr)
    await session.commit()
    await session.refresh(gr)
    return GlobalRoutineOut.model_validate(gr, from_attributes=True)


@global_router.patch("/{global_routine_id}", response_model=GlobalRoutineOut)
async def update_global_routine(
    global_routine_id: str,
    payload: GlobalRoutineUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> GlobalRoutineOut:
    gr = await session.get(GlobalRoutine, global_routine_id)
    if not gr or gr.owner_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Rutina global no encontrada"
        )
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(gr, k, v.strip() if isinstance(v, str) else v)
    clean_cron, clean_tz = _validate_schedule_fields(
        schedule_type=gr.schedule_type,
        cron_expression=gr.cron_expression,
        timezone=gr.timezone,
        run_at=None,
    )
    gr.cron_expression = clean_cron
    gr.timezone = clean_tz
    await session.commit()
    await session.refresh(gr)
    return GlobalRoutineOut.model_validate(gr, from_attributes=True)


@global_router.delete("/{global_routine_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_global_routine(
    global_routine_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    gr = await session.get(GlobalRoutine, global_routine_id)
    if not gr or gr.owner_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Rutina global no encontrada"
        )
    await session.delete(gr)
    await session.commit()
