from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.domain.enums import (
    ConversationType,
    MessageSenderType,
    MessageType,
    ParticipantType,
    RunStatus,
    RunTriggerType,
)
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

router = APIRouter(prefix="/api/v1/projects/{project_id}/conversations", tags=["conversations"])


class ConversationCreate(BaseModel):
    type: ConversationType = ConversationType.DIRECT
    title: str = Field(min_length=1, max_length=200)
    agent_ids: list[str] = Field(min_length=1)
    coordinator_agent_id: str | None = None


class ConversationOut(BaseModel):
    id: str
    project_id: str
    type: str
    title: str
    coordinator_agent_id: str | None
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


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    project_id: str,
    payload: ConversationCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ConversationOut:
    await get_owned_project(project_id, current_user, session)

    agents = (
        await session.execute(
            select(AgentProfile).where(
                AgentProfile.project_id == project_id,
                AgentProfile.id.in_(payload.agent_ids),
            )
        )
    ).scalars().all()
    if len(agents) != len(set(payload.agent_ids)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uno o más agentes no pertenecen a este proyecto",
        )

    conv = Conversation(
        project_id=project_id,
        type=payload.type.value,
        title=payload.title.strip(),
        coordinator_agent_id=payload.coordinator_agent_id,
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
    for agent in agents:
        session.add(
            ConversationParticipant(
                conversation_id=conv.id,
                participant_type=ParticipantType.AGENT.value,
                participant_id=agent.id,
            )
        )

    await session.commit()
    await session.refresh(conv)
    return ConversationOut.model_validate(conv, from_attributes=True)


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
    return [ConversationOut.model_validate(r, from_attributes=True) for r in rows]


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

    msg = Message(
        conversation_id=conversation_id,
        sender_type=MessageSenderType.USER.value,
        sender_id=current_user.id,
        message_type=MessageType.CHAT.value,
        content=payload.content.strip(),
    )
    session.add(msg)
    await session.flush()

    # Seleccionar agentes objetivo (en 1:1 el agente participante; en grupal el coordinador)
    part_stmt = select(ConversationParticipant.participant_id).where(
        ConversationParticipant.conversation_id == conversation_id,
        ConversationParticipant.participant_type == ParticipantType.AGENT.value,
    )
    participant_agent_ids = list((await session.execute(part_stmt)).scalars().all())
    target_agent_ids: list[str] = []
    if conv.type == ConversationType.DIRECT.value and participant_agent_ids:
        target_agent_ids = [participant_agent_ids[0]]
    elif conv.coordinator_agent_id and conv.coordinator_agent_id in participant_agent_ids:
        target_agent_ids = [conv.coordinator_agent_id]

    enqueued_run_ids: list[str] = []
    for target_agent_id in target_agent_ids:
        agent = await session.get(AgentProfile, target_agent_id)
        if not agent or not agent.is_enabled:
            continue
        run = AgentRun(
            project_id=project_id,
            agent_id=agent.id,
            conversation_id=conversation_id,
            status=RunStatus.QUEUED.value,
            trigger_type=RunTriggerType.USER_MESSAGE.value,
            input_json={"message_id": msg.id},
        )
        session.add(run)
        await session.flush()
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=run.id,
                event_type="run_queued",
                payload_json={"message_id": msg.id, "agent_slug": agent.slug},
            )
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": run.id})
        enqueued_run_ids.append(run.id)

    result = PostMessageResult(
        message=MessageOut.model_validate(msg, from_attributes=True),
        enqueued_run_ids=enqueued_run_ids,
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
