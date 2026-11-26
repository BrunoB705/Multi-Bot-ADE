from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.core.security import generate_uuidv7
from app.domain.enums import (
    ConversationType,
    MessageSenderType,
    MessageType,
    ParticipantType,
    RunStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Conversation,
    ConversationParticipant,
    ExecutionEvent,
    IdempotencyRecord,
    Message,
    User,
)
from app.infrastructure.queue.postgres_queue import enqueue_job
from app.orchestration.policies import ParticipantAgentInfo, resolve_turn_targets

router = APIRouter(prefix="/api/v1/projects/{project_id}/conversations", tags=["conversations"])


class ConversationCreate(BaseModel):
    type: ConversationType = ConversationType.DIRECT
    title: str = Field(min_length=1, max_length=200)
    agent_ids: list[str] = Field(min_length=1)
    coordinator_agent_id: str | None = None
    allow_agent_to_agent: bool = False
    max_agent_hops: int = Field(default=16, ge=2, le=30)


class ConversationOut(BaseModel):
    id: str
    project_id: str
    type: str
    title: str
    coordinator_agent_id: str | None
    allow_agent_to_agent: bool = False
    max_agent_hops: int = 16
    participant_agent_ids: list[str] = Field(default_factory=list)
    summary_text: str | None = None
    summary_through_message_id: str | None = None
    created_at: datetime


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=16000)


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    sender_type: str
    sender_id: str | None
    message_type: str
    content: str
    metadata_json: dict[str, Any]
    created_at: datetime


class PostMessageResult(BaseModel):
    message: MessageOut
    enqueued_run_ids: list[str]
    routing_reason: str = "no_target"
    mentioned_slugs: list[str] = Field(default_factory=list)
    ignored_mentions: list[str] = Field(default_factory=list)


async def _get_participant_agent_ids(
    session: AsyncSession,
    conversation_id: str,
) -> list[str]:
    stmt = (
        select(ConversationParticipant.participant_id)
        .where(
            ConversationParticipant.conversation_id == conversation_id,
            ConversationParticipant.participant_type == ParticipantType.AGENT.value,
        )
        .order_by(ConversationParticipant.joined_at.asc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def _serialize_conversation(
    session: AsyncSession,
    conv: Conversation,
) -> ConversationOut:
    agent_ids = await _get_participant_agent_ids(session, conv.id)
    return ConversationOut(
        id=conv.id,
        project_id=conv.project_id,
        type=conv.type,
        title=conv.title,
        coordinator_agent_id=conv.coordinator_agent_id,
        allow_agent_to_agent=conv.allow_agent_to_agent,
        max_agent_hops=conv.max_agent_hops,
        participant_agent_ids=agent_ids,
        summary_text=conv.summary_text,
        summary_through_message_id=conv.summary_through_message_id,
        created_at=conv.created_at,
    )


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    project_id: str,
    payload: ConversationCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ConversationOut:
    await get_owned_project(project_id, current_user, session)

    unique_agent_ids = list(dict.fromkeys(payload.agent_ids))
    if payload.type == ConversationType.GROUP and len(unique_agent_ids) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Una conversación grupal requiere al menos 2 agentes",
        )
    if payload.type != ConversationType.GROUP and payload.allow_agent_to_agent:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El diálogo entre agentes solo está disponible en salas grupales",
        )
    if payload.coordinator_agent_id and payload.coordinator_agent_id not in unique_agent_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El coordinador debe ser uno de los agentes participantes",
        )

    agents = (
        await session.execute(
            select(AgentProfile).where(
                AgentProfile.project_id == project_id,
                AgentProfile.id.in_(unique_agent_ids),
            )
        )
    ).scalars().all()
    if len(agents) != len(unique_agent_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uno o más agentes no pertenecen a este proyecto",
        )

    agents_by_id = {a.id: a for a in agents}
    conv = Conversation(
        project_id=project_id,
        type=payload.type.value,
        title=payload.title.strip(),
        coordinator_agent_id=payload.coordinator_agent_id,
        allow_agent_to_agent=payload.allow_agent_to_agent,
        max_agent_hops=payload.max_agent_hops,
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
    for aid in unique_agent_ids:
        session.add(
            ConversationParticipant(
                conversation_id=conv.id,
                participant_type=ParticipantType.AGENT.value,
                participant_id=agents_by_id[aid].id,
            )
        )

    await session.commit()
    await session.refresh(conv)
    return await _serialize_conversation(session, conv)


@router.get("", response_model=list[ConversationOut])
async def list_conversations(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ConversationOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = (
        select(Conversation)
        .where(Conversation.project_id == project_id)
        .order_by(Conversation.updated_at.desc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [await _serialize_conversation(session, r) for r in rows]


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    allow_agent_to_agent: bool | None = None
    max_agent_hops: int | None = Field(default=None, ge=2, le=30)


class ConversationParticipantsAdd(BaseModel):
    agent_ids: list[str] = Field(min_length=1)


class StopChainOut(BaseModel):
    conversation_id: str
    cancelled_run_ids: list[str]


async def _cancel_active_conversation_runs(
    session: AsyncSession,
    *,
    project_id: str,
    conversation_id: str,
    reason: str,
) -> list[str]:
    """Cancela corridas activas o encoladas de una conversación (interrupción o freno)."""
    active_runs = (
        await session.execute(
            select(AgentRun).where(
                AgentRun.conversation_id == conversation_id,
                AgentRun.status.in_((RunStatus.QUEUED.value, RunStatus.RUNNING.value)),
            )
        )
    ).scalars().all()

    now = utcnow()
    cancelled_ids: list[str] = []
    for run in active_runs:
        run.cancel_requested_at = run.cancel_requested_at or now
        if run.status == RunStatus.QUEUED.value:
            run.status = RunStatus.CANCELLED.value
            run.finished_at = now
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=run.id,
                event_type="run_cancelled",
                payload_json={"reason": reason, "conversation_id": conversation_id},
            )
        )
        cancelled_ids.append(run.id)
    return cancelled_ids


@router.patch("/{conversation_id}", response_model=ConversationOut)
async def update_conversation(
    project_id: str,
    conversation_id: str,
    payload: ConversationUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ConversationOut:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    if payload.allow_agent_to_agent is True and conv.type != ConversationType.GROUP.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El diálogo entre agentes solo está disponible en salas grupales",
        )
    if payload.title is not None:
        conv.title = payload.title.strip()
    if payload.allow_agent_to_agent is not None:
        conv.allow_agent_to_agent = payload.allow_agent_to_agent
    if payload.max_agent_hops is not None:
        conv.max_agent_hops = payload.max_agent_hops
    await session.commit()
    await session.refresh(conv)
    return await _serialize_conversation(session, conv)


@router.post("/{conversation_id}/stop-chain", response_model=StopChainOut)
async def stop_conversation_chain(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> StopChainOut:
    """Detiene inmediatamente una charla activa entre agentes en la conversación."""
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )

    cancelled_ids = await _cancel_active_conversation_runs(
        session,
        project_id=project_id,
        conversation_id=conversation_id,
        reason="user_stopped_chain",
    )
    if cancelled_ids:
        session.add(
            Message(
                conversation_id=conversation_id,
                sender_type=MessageSenderType.SYSTEM.value,
                sender_id=None,
                message_type=MessageType.CHAT.value,
                content="Charla entre agentes detenida por el usuario.",
                metadata_json={
                    "system_notice": "agent_chain_stopped",
                    "cancelled_run_ids": cancelled_ids,
                },
            )
        )
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=cancelled_ids[0],
                event_type="agent_chain_stopped",
                payload_json={
                    "conversation_id": conversation_id,
                    "cancelled_run_ids": cancelled_ids,
                },
            )
        )
        await session.commit()

    return StopChainOut(conversation_id=conversation_id, cancelled_run_ids=cancelled_ids)


@router.post("/{conversation_id}/participants", response_model=ConversationOut)
async def add_conversation_participants(
    project_id: str,
    conversation_id: str,
    payload: ConversationParticipantsAdd,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ConversationOut:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    if conv.type != ConversationType.GROUP.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Solo se pueden añadir participantes a una sala grupal",
        )

    unique_agent_ids = list(dict.fromkeys(payload.agent_ids))
    agents = (
        await session.execute(
            select(AgentProfile).where(
                AgentProfile.project_id == project_id,
                AgentProfile.id.in_(unique_agent_ids),
            )
        )
    ).scalars().all()
    if len(agents) != len(unique_agent_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uno o más agentes no pertenecen a este proyecto",
        )

    existing_ids = set(await _get_participant_agent_ids(session, conv.id))
    added = False
    for aid in unique_agent_ids:
        if aid not in existing_ids:
            session.add(
                ConversationParticipant(
                    conversation_id=conv.id,
                    participant_type=ParticipantType.AGENT.value,
                    participant_id=aid,
                )
            )
            added = True

    if added:
        await session.commit()
        await session.refresh(conv)
    return await _serialize_conversation(session, conv)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    await session.delete(conv)
    await session.commit()


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[MessageOut]:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc(), Message.id.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [MessageOut.model_validate(r, from_attributes=True) for r in rows]


@router.post(
    "/{conversation_id}/messages",
    response_model=PostMessageResult,
    status_code=status.HTTP_201_CREATED,
)
async def post_message(
    project_id: str,
    conversation_id: str,
    payload: MessageCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> PostMessageResult:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )

    scope = f"post_message:{conversation_id}"
    if idempotency_key:
        existing_idem = (
            await session.execute(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.scope == scope,
                    IdempotencyRecord.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing_idem:
            response.status_code = existing_idem.status_code
            return PostMessageResult.model_validate(existing_idem.response_json)

    participant_agent_ids = await _get_participant_agent_ids(session, conversation_id)
    participant_agents: list[ParticipantAgentInfo] = []
    agents_by_id: dict[str, AgentProfile] = {}
    if participant_agent_ids:
        db_agents = (
            await session.execute(
                select(AgentProfile).where(AgentProfile.id.in_(participant_agent_ids))
            )
        ).scalars().all()
        agents_by_id = {a.id: a for a in db_agents}
        for aid in participant_agent_ids:
            ag = agents_by_id.get(aid)
            if ag is not None:
                participant_agents.append(
                    ParticipantAgentInfo(id=ag.id, slug=ag.slug, is_enabled=ag.is_enabled)
                )

    routing = resolve_turn_targets(
        conversation_type=ConversationType(conv.type),
        sender_type=MessageSenderType.USER,
        content=payload.content.strip(),
        participants=participant_agents,
        coordinator_agent_id=conv.coordinator_agent_id,
        max_mentions_per_message=settings.max_mentions_per_message,
    )

    # Interrupción limpia: si había una charla activa entre agentes en esta sala, se frena
    # para que los agentes atiendan el nuevo mensaje del usuario.
    await _cancel_active_conversation_runs(
        session,
        project_id=project_id,
        conversation_id=conversation_id,
        reason="user_interrupted_chain",
    )

    turn_correlation_id = generate_uuidv7()
    msg = Message(
        conversation_id=conversation_id,
        sender_type=MessageSenderType.USER.value,
        sender_id=current_user.id,
        message_type=MessageType.CHAT.value,
        content=payload.content.strip(),
        metadata_json={
            "correlation_id": turn_correlation_id,
            "routing_reason": routing.routing_reason,
            "mentioned_slugs": routing.mentioned_slugs,
            "ignored_mentions": routing.ignored_mentions,
        },
    )
    session.add(msg)
    await session.flush()

    enqueued_run_ids: list[str] = []
    for target_agent_id in routing.target_agent_ids:
        agent = agents_by_id.get(target_agent_id)
        if not agent or not agent.is_enabled:
            continue
        run = AgentRun(
            project_id=project_id,
            agent_id=agent.id,
            conversation_id=conversation_id,
            correlation_id=turn_correlation_id,
            status=RunStatus.QUEUED.value,
            trigger_type=routing.trigger_type.value,
            input_json={"message_id": msg.id, "routing_reason": routing.routing_reason},
        )
        session.add(run)
        await session.flush()
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=run.id,
                event_type="run_queued",
                payload_json={
                    "message_id": msg.id,
                    "agent_slug": agent.slug,
                    "trigger_type": routing.trigger_type.value,
                },
            )
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": run.id})
        enqueued_run_ids.append(run.id)

    result = PostMessageResult(
        message=MessageOut.model_validate(msg, from_attributes=True),
        enqueued_run_ids=enqueued_run_ids,
        routing_reason=routing.routing_reason,
        mentioned_slugs=routing.mentioned_slugs,
        ignored_mentions=routing.ignored_mentions,
    )

    if idempotency_key:
        session.add(
            IdempotencyRecord(
                scope=scope,
                idempotency_key=idempotency_key,
                status_code=status.HTTP_201_CREATED,
                response_json=result.model_dump(mode="json"),
            )
        )

    await session.commit()
    return result
