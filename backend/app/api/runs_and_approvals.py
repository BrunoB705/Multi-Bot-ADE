from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.core.security import generate_uuidv7
from app.domain.enums import ApprovalStatus, PermissionPolicy, RunStatus, RunTriggerType
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Approval,
    ExecutionEvent,
    ToolExecution,
    ToolPermission,
    User,
)
from app.infrastructure.queue.postgres_queue import enqueue_job

router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["runs-approvals"])


class RunOut(BaseModel):
    id: str
    project_id: str
    agent_id: str
    conversation_id: str | None
    parent_run_id: str | None
    correlation_id: str
    depth: int
    status: str
    trigger_type: str
    step_count: int
    result_text: str | None
    error_message: str | None
    input_tokens: int
    output_tokens: int
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class ExecutionEventOut(BaseModel):
    id: str
    project_id: str
    run_id: str
    event_type: str
    payload_json: dict[str, Any]
    created_at: datetime


class PermissionUpsert(BaseModel):
    tool_name: str = Field(min_length=1, max_length=120)
    action_name: str = Field(min_length=1, max_length=120)
    policy: PermissionPolicy
    constraints_json: dict[str, Any] = Field(default_factory=dict)


class PermissionOut(BaseModel):
    id: str
    project_id: str
    agent_id: str
    tool_name: str
    action_name: str
    policy: str
    constraints_json: dict[str, Any]


class ApprovalOut(BaseModel):
    id: str
    project_id: str
    run_id: str
    tool_execution_id: str
    agent_id: str
    tool_name: str
    action_name: str
    risk_level: str
    args_sha256: str
    redacted_args_json: dict[str, Any]
    status: str
    decision_note: str | None
    decided_at: datetime | None
    consumed_at: datetime | None
    created_at: datetime


class ApprovalDecisionRequest(BaseModel):
    decision: ApprovalStatus = Field(description="approved o rejected")
    decision_note: str | None = None
    expected_args_sha256: str | None = None


class ToolExecutionOut(BaseModel):
    id: str
    run_id: str
    agent_id: str
    tool_name: str
    action_name: str
    risk_level: str
    status: str
    redacted_args_json: dict[str, Any]
    result_json: dict[str, Any] | None
    error_message: str | None
    duration_ms: int | None
    created_at: datetime


@router.get("/runs", response_model=list[RunOut])
async def list_runs(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[RunOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = (
        select(AgentRun)
        .where(AgentRun.project_id == project_id)
        .order_by(AgentRun.created_at.desc())
        .limit(100)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [RunOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/runs/{run_id}/children", response_model=list[RunOut])
async def list_run_children(
    project_id: str,
    run_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[RunOut]:
    await get_owned_project(project_id, current_user, session)
    parent = await session.get(AgentRun, run_id)
    if not parent or parent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Corrida no encontrada")
    stmt = (
        select(AgentRun)
        .where(AgentRun.project_id == project_id, AgentRun.parent_run_id == run_id)
        .order_by(AgentRun.created_at.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [RunOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/runs/{run_id}/events", response_model=list[ExecutionEventOut])
async def list_run_events(
    project_id: str,
    run_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ExecutionEventOut]:
    await get_owned_project(project_id, current_user, session)
    run = await session.get(AgentRun, run_id)
    if not run or run.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Corrida no encontrada")
    stmt = (
        select(ExecutionEvent)
        .where(ExecutionEvent.run_id == run_id)
        .order_by(ExecutionEvent.id.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [ExecutionEventOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/runs/{run_id}/tool-executions", response_model=list[ToolExecutionOut])
async def list_run_tool_executions(
    project_id: str,
    run_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ToolExecutionOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = (
        select(ToolExecution)
        .where(ToolExecution.project_id == project_id, ToolExecution.run_id == run_id)
        .order_by(ToolExecution.created_at.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [ToolExecutionOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/runs/{run_id}/cancel", response_model=RunOut)
async def cancel_run(
    project_id: str,
    run_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RunOut:
    await get_owned_project(project_id, current_user, session)
    run = await session.get(AgentRun, run_id)
    if not run or run.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Corrida no encontrada")
    if run.status in (
        RunStatus.COMPLETED.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    ):
        return RunOut.model_validate(run, from_attributes=True)

    run.cancel_requested_at = utcnow()
    if run.status in (
        RunStatus.QUEUED.value,
        RunStatus.AWAITING_APPROVAL.value,
        RunStatus.AWAITING_INPUT.value,
        RunStatus.AWAITING_SUBRUN.value,
    ):
        run.status = RunStatus.CANCELLED.value
        run.finished_at = utcnow()
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=run.id,
                event_type="run_cancelled",
                payload_json={"requested_by": current_user.id},
            )
        )
        if run.parent_run_id:
            parent = await session.get(AgentRun, run.parent_run_id)
            if parent and parent.status == RunStatus.AWAITING_SUBRUN.value:
                cp = dict(parent.checkpoint_json or {})
                pending = cp.get("pending_delegation")
                if pending and pending.get("child_run_id") == run.id:
                    cp.pop("pending_delegation", None)
                    cp["resolved_delegation"] = {
                        "tool_call_id": pending["tool_call_id"],
                        "child_run_id": run.id,
                        "target_agent_slug": pending.get("target_agent_slug", "unknown"),
                        "status": RunStatus.CANCELLED.value,
                        "result_text": None,
                        "error_message": "Subtarea cancelada por el usuario",
                    }
                    parent.checkpoint_json = cp
                    parent.status = RunStatus.QUEUED.value
                    session.add(
                        ExecutionEvent(
                            project_id=project_id,
                            run_id=parent.id,
                            event_type="delegation_resolved",
                            payload_json={
                                "child_run_id": run.id,
                                "child_status": RunStatus.CANCELLED.value,
                            },
                        )
                    )
                    await enqueue_job(session, job_type="resume_run", payload={"run_id": parent.id})
    await session.commit()
    await session.refresh(run)
    return RunOut.model_validate(run, from_attributes=True)


@router.put("/agents/{agent_id}/permissions", response_model=PermissionOut)
async def upsert_tool_permission(
    project_id: str,
    agent_id: str,
    payload: PermissionUpsert,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> PermissionOut:
    await get_owned_project(project_id, current_user, session)
    agent = await session.get(AgentProfile, agent_id)
    if not agent or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")

    stmt = select(ToolPermission).where(
        ToolPermission.project_id == project_id,
        ToolPermission.agent_id == agent_id,
        ToolPermission.tool_name == payload.tool_name,
        ToolPermission.action_name == payload.action_name,
    )
    perm = (await session.execute(stmt)).scalar_one_or_none()
    if perm:
        perm.policy = payload.policy.value
        perm.constraints_json = payload.constraints_json
    else:
        perm = ToolPermission(
            project_id=project_id,
            agent_id=agent_id,
            tool_name=payload.tool_name,
            action_name=payload.action_name,
            policy=payload.policy.value,
            constraints_json=payload.constraints_json,
        )
        session.add(perm)
    await session.commit()
    await session.refresh(perm)
    return PermissionOut.model_validate(perm, from_attributes=True)


@router.get("/agents/{agent_id}/permissions", response_model=list[PermissionOut])
async def list_tool_permissions(
    project_id: str,
    agent_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[PermissionOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(ToolPermission).where(
        ToolPermission.project_id == project_id,
        ToolPermission.agent_id == agent_id,
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [PermissionOut.model_validate(r, from_attributes=True) for r in rows]


@router.delete(
    "/agents/{agent_id}/permissions/{permission_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_tool_permission(
    project_id: str,
    agent_id: str,
    permission_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    perm = await session.get(ToolPermission, permission_id)
    if not perm or perm.project_id != project_id or perm.agent_id != agent_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Permiso no encontrado")
    await session.delete(perm)
    await session.commit()


@router.get("/approvals", response_model=list[ApprovalOut])
async def list_approvals(
    project_id: str,
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ApprovalOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(Approval).where(Approval.project_id == project_id)
    if status_filter:
        stmt = stmt.where(Approval.status == status_filter)
    stmt = stmt.order_by(Approval.created_at.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [ApprovalOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/approvals/{approval_id}/decide", response_model=ApprovalOut)
async def decide_approval(
    project_id: str,
    approval_id: str,
    payload: ApprovalDecisionRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApprovalOut:
    await get_owned_project(project_id, current_user, session)
    if payload.decision not in (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La decisión debe ser 'approved' o 'rejected'",
        )

    appr = await session.get(Approval, approval_id)
    if not appr or appr.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Aprobación no encontrada"
        )
    if appr.status != ApprovalStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La aprobación expiró"
            if appr.status == ApprovalStatus.EXPIRED.value
            else f"La aprobación ya fue resuelta ({appr.status})",
        )
    expires_at = appr.expires_at
    if expires_at is not None:
        # SQLite devuelve datetimes naive; Postgres los devuelve con zona.
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if utcnow() >= expires_at:
            appr.status = ApprovalStatus.EXPIRED.value
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="La aprobación expiró"
            )
    if payload.expected_args_sha256 and payload.expected_args_sha256 != appr.args_sha256:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El hash de argumentos no coincide con la operación solicitada",
        )

    appr.status = payload.decision.value
    appr.decision_note = payload.decision_note
    appr.decided_by_user_id = current_user.id
    appr.decided_at = utcnow()

    run = await session.get(AgentRun, appr.run_id)
    if appr.tool_name == "handoff_rule" and payload.decision == ApprovalStatus.APPROVED:
        args = appr.redacted_args_json or {}
        target_agent_id = args.get("target_agent_id")
        conv_id = args.get("conversation_id")
        if isinstance(target_agent_id, str) and isinstance(conv_id, str):
            child_run = AgentRun(
                id=generate_uuidv7(),
                project_id=project_id,
                agent_id=target_agent_id,
                conversation_id=conv_id,
                parent_run_id=appr.run_id,
                correlation_id=str(args.get("correlation_id") or appr.run_id),
                status=RunStatus.QUEUED.value,
                trigger_type=RunTriggerType.AGENT_MENTION.value,
                depth=int(args.get("next_depth") or 1),
                input_json={
                    "message_id": args.get("message_id"),
                    "from_agent_slug": args.get("source_agent_slug"),
                    "handoff_rule_id": args.get("rule_id"),
                    "handoff_rule_name": args.get("rule_name"),
                    "handoff_instruction": args.get("prompt_template") or "",
                    "routing_reason": f"handoff_rule_approved:{args.get('rule_name', '')}",
                },
            )
            session.add(child_run)
            await session.flush()
            session.add(
                ExecutionEvent(
                    project_id=project_id,
                    run_id=appr.run_id,
                    event_type="approval_decided",
                    payload_json={
                        "approval_id": appr.id,
                        "decision": appr.status,
                        "child_run_id": child_run.id,
                    },
                )
            )
            await enqueue_job(session, job_type="execute_run", payload={"run_id": child_run.id})
    elif run and run.status == RunStatus.AWAITING_APPROVAL.value:
        run.status = RunStatus.QUEUED.value
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=run.id,
                event_type="approval_decided",
                payload_json={"approval_id": appr.id, "decision": appr.status},
            )
        )
        await enqueue_job(session, job_type="resume_run", payload={"run_id": run.id})

    await session.commit()
    await session.refresh(appr)
    return ApprovalOut.model_validate(appr, from_attributes=True)


@router.get("/events/stream")
async def stream_project_events(
    project_id: str,
    request: Request,
    once: bool = Query(default=False),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> StreamingResponse:
    """Stream SSE en tiempo real vía PG LISTEN/NOTIFY con replay desde BD por Last-Event-ID."""
    await get_owned_project(project_id, current_user, session)
    session_factory = request.app.state.session_factory
    bus = getattr(request.app.state, "realtime_bus", None)

    async def _fetch_persisted_events(after_id: str | None) -> list[ExecutionEvent]:
        async with session_factory() as poll_session:
            stmt = select(ExecutionEvent).where(ExecutionEvent.project_id == project_id)
            if after_id:
                stmt = stmt.where(ExecutionEvent.id > after_id)
            stmt = stmt.order_by(ExecutionEvent.id.asc()).limit(100)
            return list((await poll_session.execute(stmt)).scalars().all())

    def _format_persisted(ev: ExecutionEvent) -> str:
        data = json.dumps(
            {
                "id": ev.id,
                "run_id": ev.run_id,
                "event_type": ev.event_type,
                "payload": ev.payload_json,
                "created_at": ev.created_at.isoformat(),
            },
            ensure_ascii=False,
        )
        return f"id: {ev.id}\nevent: {ev.event_type}\ndata: {data}\n\n"

    async def event_generator() -> AsyncIterator[str]:
        cursor = last_event_id

        # 1. Replay inicial de eventos persistidos pendientes
        initial_events = await _fetch_persisted_events(cursor)
        for ev in initial_events:
            cursor = ev.id
            yield _format_persisted(ev)

        if once or await request.is_disconnected():
            return

        # 2. Suscripción reactiva (PG LISTEN/NOTIFY en Postgres, pub/sub local en SQLite)
        if bus is None:
            while True:
                if await request.is_disconnected():
                    break
                events = await _fetch_persisted_events(cursor)
                for ev in events:
                    cursor = ev.id
                    yield _format_persisted(ev)
                yield ": ping\n\n"
                await asyncio.sleep(0.25)
            return

        keepalive_timeout = 15.0 if bus.is_postgres else 0.5
        async for notification in bus.subscribe("ade_events", timeout_seconds=keepalive_timeout):
            if await request.is_disconnected():
                break

            if notification is None:
                # Reconciliación periódica + keepalive
                events = await _fetch_persisted_events(cursor)
                for ev in events:
                    cursor = ev.id
                    yield _format_persisted(ev)
                yield ": ping\n\n"
                continue

            if notification.get("project_id") != project_id:
                continue

            ev_type = str(notification.get("event_type", ""))
            if ev_type == "message_delta":
                data = json.dumps(notification, ensure_ascii=False)
                yield f"event: message_delta\ndata: {data}\n\n"
                continue

            # Para eventos persistidos (o cualquier otro aviso), leemos el batch desde `cursor`
            events = await _fetch_persisted_events(cursor)
            for ev in events:
                cursor = ev.id
                yield _format_persisted(ev)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
