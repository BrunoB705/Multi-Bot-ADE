from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.domain.enums import (
    BoardNoteKind,
    RunStatus,
    TaskPriority,
    TaskStatus,
    TaskType,
    ToolExecutionStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentRun,
    BoardNote,
    ExecutionEvent,
    Task,
    ToolExecution,
    User,
)
from app.infrastructure.queue.postgres_queue import enqueue_job

router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["workspace"])


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    priority: TaskPriority = TaskPriority.MEDIUM
    assigned_agent_id: str | None = None
    requires_human: bool = False


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None


class TaskRespondRequest(BaseModel):
    response_text: str = Field(min_length=1, max_length=8000)


class TaskOut(BaseModel):
    id: str
    project_id: str
    title: str
    description: str
    task_type: str
    status: str
    priority: str
    assigned_agent_id: str | None
    run_id: str | None
    conversation_id: str | None
    created_by_type: str
    created_by_id: str | None
    requires_human: bool
    question_prompt: str | None
    human_response: str | None
    responded_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BoardNoteCreate(BaseModel):
    kind: BoardNoteKind = BoardNoteKind.PROGRESS
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=12000)
    run_id: str | None = None
    task_id: str | None = None
    conversation_id: str | None = None


class BoardNoteOut(BaseModel):
    id: str
    project_id: str
    kind: str
    title: str
    content: str
    author_type: str
    author_id: str | None
    run_id: str | None
    task_id: str | None
    conversation_id: str | None
    created_at: datetime
    updated_at: datetime


class ActivityRunSummary(BaseModel):
    id: str
    agent_id: str
    conversation_id: str | None
    parent_run_id: str | None
    correlation_id: str
    depth: int
    status: str
    trigger_type: str
    fast_mode: bool = False
    step_count: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    ttft_ms: int | None = None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    tool_executions: list[dict[str, Any]]


_ARG_PREVIEW_KEYS: tuple[str, ...] = (
    "url",
    "command",
    "relative_path",
    "path",
    "relative_dir",
    "query",
    "element",
    "ref",
    "text",
    "title",
    "repo",
    "slug",
    "name",
    "target_agent_slug",
)


def _summarize_tool_args(args: dict[str, Any] | None) -> str | None:
    if not isinstance(args, dict) or not args:
        return None
    for key in _ARG_PREVIEW_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            clean = " ".join(val.split())
            return clean[:97] + "..." if len(clean) > 100 else clean
    for key, val in args.items():
        if isinstance(val, (str, int, float, bool)) and str(val).strip():
            clean = f"{key}: {' '.join(str(val).split())}"
            return clean[:97] + "..." if len(clean) > 100 else clean
    return None


class ProjectMetricsOut(BaseModel):
    total_runs: int
    completed_runs: int
    failed_runs: int
    cancelled_runs: int
    awaiting_human_runs: int
    delegated_runs: int
    succeeded_tool_calls: int
    permission_denied_tool_calls: int
    failed_tool_calls: int
    total_input_tokens: int
    total_output_tokens: int
    total_cached_input_tokens: int = 0
    total_reasoning_tokens: int = 0
    cache_hit_ratio: float = 0.0
    avg_duration_ms: float | None
    avg_ttft_ms: float | None = None


# --- TASKS ---


@router.post("/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(
    project_id: str,
    payload: TaskCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> TaskOut:
    await get_owned_project(project_id, current_user, session)
    task = Task(
        project_id=project_id,
        title=payload.title.strip(),
        description=payload.description.strip(),
        task_type=TaskType.NORMAL.value,
        status=TaskStatus.PENDING.value,
        priority=payload.priority.value,
        assigned_agent_id=payload.assigned_agent_id,
        created_by_type="user",
        created_by_id=current_user.id,
        requires_human=payload.requires_human,
    )
    session.add(task)
    await session.commit()
    await session.refresh(task)
    return TaskOut.model_validate(task, from_attributes=True)


@router.get("/tasks", response_model=list[TaskOut])
async def list_tasks(
    project_id: str,
    requires_human: bool | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[TaskOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(Task).where(Task.project_id == project_id)
    if requires_human is not None:
        stmt = stmt.where(Task.requires_human.is_(requires_human))
    if status_filter:
        stmt = stmt.where(Task.status == status_filter)
    stmt = stmt.order_by(Task.created_at.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [TaskOut.model_validate(r, from_attributes=True) for r in rows]


@router.patch("/tasks/{task_id}", response_model=TaskOut)
async def update_task(
    project_id: str,
    task_id: str,
    payload: TaskUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> TaskOut:
    await get_owned_project(project_id, current_user, session)
    task = await session.get(Task, task_id)
    if not task or task.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tarea no encontrada")
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        if k in ("status", "priority") and v is not None:
            setattr(task, k, v.value)
        else:
            setattr(task, k, v)
    if payload.status == TaskStatus.DONE and task.completed_at is None:
        task.completed_at = utcnow()
    await session.commit()
    await session.refresh(task)
    return TaskOut.model_validate(task, from_attributes=True)


@router.post("/tasks/{task_id}/respond", response_model=TaskOut)
async def respond_human_input_task(
    project_id: str,
    task_id: str,
    payload: TaskRespondRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> TaskOut:
    """Responde una solicitud de información humana y reanuda el AgentRun pausado."""
    await get_owned_project(project_id, current_user, session)
    task = await session.get(Task, task_id)
    if not task or task.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tarea no encontrada")
    if task.status != TaskStatus.AWAITING_INPUT.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"La tarea no está esperando respuesta humana ({task.status})",
        )

    now = utcnow()
    task.human_response = payload.response_text.strip()
    task.responded_by_user_id = current_user.id
    task.responded_at = now
    task.completed_at = now
    task.status = TaskStatus.DONE.value

    if task.run_id:
        run = await session.get(AgentRun, task.run_id)
        if run and run.status == RunStatus.AWAITING_INPUT.value:
            cp = dict(run.checkpoint_json or {})
            pending = cp.pop("pending_human_input", None)
            if pending:
                cp["resolved_human_input"] = {
                    "tool_call_id": pending["tool_call_id"],
                    "task_id": task.id,
                    "human_response": task.human_response,
                }
            run.checkpoint_json = cp
            run.status = RunStatus.QUEUED.value
            session.add(
                ExecutionEvent(
                    project_id=project_id,
                    run_id=run.id,
                    event_type="input_received",
                    payload_json={"task_id": task.id},
                )
            )
            await enqueue_job(session, job_type="resume_run", payload={"run_id": run.id})

    await session.commit()
    await session.refresh(task)
    return TaskOut.model_validate(task, from_attributes=True)


# --- BOARD NOTES (estrictamente pasivas, nunca disparan ejecuciones) ---


@router.post("/board/notes", response_model=BoardNoteOut, status_code=status.HTTP_201_CREATED)
async def create_board_note(
    project_id: str,
    payload: BoardNoteCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> BoardNoteOut:
    await get_owned_project(project_id, current_user, session)
    note = BoardNote(
        project_id=project_id,
        kind=payload.kind.value,
        title=payload.title.strip(),
        content=payload.content.strip(),
        author_type="user",
        author_id=current_user.id,
        run_id=payload.run_id,
        task_id=payload.task_id,
        conversation_id=payload.conversation_id,
    )
    session.add(note)
    await session.commit()
    await session.refresh(note)
    return BoardNoteOut.model_validate(note, from_attributes=True)


@router.get("/board/notes", response_model=list[BoardNoteOut])
async def list_board_notes(
    project_id: str,
    kind: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[BoardNoteOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(BoardNote).where(BoardNote.project_id == project_id)
    if kind:
        stmt = stmt.where(BoardNote.kind == kind)
    stmt = stmt.order_by(BoardNote.created_at.desc()).limit(100)
    rows = (await session.execute(stmt)).scalars().all()
    return [BoardNoteOut.model_validate(r, from_attributes=True) for r in rows]


@router.delete("/board/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_board_note(
    project_id: str,
    note_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    note = await session.get(BoardNote, note_id)
    if not note or note.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nota no encontrada")
    await session.delete(note)
    await session.commit()


# --- ACTIVITY FEED & METRICS ---


@router.get("/activity", response_model=list[ActivityRunSummary])
async def get_project_activity(
    project_id: str,
    limit: int = Query(default=40, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ActivityRunSummary]:
    await get_owned_project(project_id, current_user, session)
    runs = (
        await session.execute(
            select(AgentRun)
            .where(AgentRun.project_id == project_id)
            .order_by(AgentRun.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()

    run_ids = [r.id for r in runs]
    tool_map: dict[str, list[dict[str, Any]]] = {rid: [] for rid in run_ids}
    if run_ids:
        execs = (
            await session.execute(
                select(ToolExecution)
                .where(ToolExecution.run_id.in_(run_ids))
                .order_by(ToolExecution.created_at.asc())
            )
        ).scalars().all()
        for ex in execs:
            tool_map[ex.run_id].append(
                {
                    "id": ex.id,
                    "tool": f"{ex.tool_name}.{ex.action_name}",
                    "risk_level": ex.risk_level,
                    "status": ex.status,
                    "duration_ms": ex.duration_ms,
                    "error_message": ex.error_message,
                    "args_preview": _summarize_tool_args(ex.redacted_args_json),
                }
            )

    return [
        ActivityRunSummary(
            id=r.id,
            agent_id=r.agent_id,
            conversation_id=r.conversation_id,
            parent_run_id=r.parent_run_id,
            correlation_id=r.correlation_id,
            depth=r.depth,
            status=r.status,
            trigger_type=r.trigger_type,
            fast_mode=bool((r.input_json or {}).get("fast_mode", False)),
            step_count=r.step_count,
            input_tokens=r.input_tokens,
            output_tokens=r.output_tokens,
            cached_input_tokens=r.cached_input_tokens,
            reasoning_tokens=r.reasoning_tokens,
            ttft_ms=r.ttft_ms,
            error_message=r.error_message,
            started_at=r.started_at,
            finished_at=r.finished_at,
            created_at=r.created_at,
            tool_executions=tool_map.get(r.id, []),
        )
        for r in runs
    ]


@router.get("/metrics", response_model=ProjectMetricsOut)
async def get_project_metrics(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectMetricsOut:
    await get_owned_project(project_id, current_user, session)
    runs = (
        await session.execute(select(AgentRun).where(AgentRun.project_id == project_id))
    ).scalars().all()
    execs = (
        await session.execute(select(ToolExecution).where(ToolExecution.project_id == project_id))
    ).scalars().all()

    durations_ms: list[float] = []
    ttfts_ms: list[int] = []
    for r in runs:
        if r.started_at and r.finished_at:
            durations_ms.append((r.finished_at - r.started_at).total_seconds() * 1000.0)
        if r.ttft_ms is not None:
            ttfts_ms.append(r.ttft_ms)

    total_in = sum(r.input_tokens for r in runs)
    total_cached = sum(r.cached_input_tokens for r in runs)
    cache_ratio = round(total_cached / total_in, 4) if total_in > 0 else 0.0

    return ProjectMetricsOut(
        total_runs=len(runs),
        completed_runs=sum(1 for r in runs if r.status == RunStatus.COMPLETED.value),
        failed_runs=sum(1 for r in runs if r.status == RunStatus.FAILED.value),
        cancelled_runs=sum(1 for r in runs if r.status == RunStatus.CANCELLED.value),
        awaiting_human_runs=sum(
            1
            for r in runs
            if r.status in (RunStatus.AWAITING_APPROVAL.value, RunStatus.AWAITING_INPUT.value)
        ),
        delegated_runs=sum(1 for r in runs if r.parent_run_id is not None),
        succeeded_tool_calls=sum(
            1 for e in execs if e.status == ToolExecutionStatus.SUCCEEDED.value
        ),
        permission_denied_tool_calls=sum(
            1 for e in execs if e.status == ToolExecutionStatus.PERMISSION_DENIED.value
        ),
        failed_tool_calls=sum(1 for e in execs if e.status == ToolExecutionStatus.FAILED.value),
        total_input_tokens=total_in,
        total_output_tokens=sum(r.output_tokens for r in runs),
        total_cached_input_tokens=total_cached,
        total_reasoning_tokens=sum(r.reasoning_tokens for r in runs),
        cache_hit_ratio=cache_ratio,
        avg_duration_ms=(
            round(sum(durations_ms) / len(durations_ms), 2) if durations_ms else None
        ),
        avg_ttft_ms=(round(sum(ttfts_ms) / len(ttfts_ms), 2) if ttfts_ms else None),
    )
