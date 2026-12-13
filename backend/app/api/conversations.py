from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session, get_secret_vault
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.core.security import SecretVault, generate_uuidv7
from app.domain.enums import (
    ConversationChatMode,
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
    ConversationMemory,
    ConversationParticipant,
    ExecutionEvent,
    IdempotencyRecord,
    Message,
    ProviderSession,
    User,
)
from app.infrastructure.queue.postgres_queue import enqueue_job
from app.orchestration.policies import ParticipantAgentInfo
from app.runtime.entry_router import route_user_message
from app.runtime.memory import estimate_model_context_window, run_background_compaction

router = APIRouter(prefix="/api/v1/projects/{project_id}/conversations", tags=["conversations"])


class ConversationCreate(BaseModel):
    type: ConversationType = ConversationType.DIRECT
    title: str = Field(min_length=1, max_length=200)
    instructions: str = Field(default="", max_length=4000)
    chat_mode: ConversationChatMode = ConversationChatMode.NATURAL
    agent_ids: list[str] = Field(min_length=1)
    coordinator_agent_id: str | None = None
    allow_agent_to_agent: bool = False
    max_agent_hops: int = Field(default=6, ge=2, le=30)
    source_conversation_id: str | None = None


class ImportContextRequest(BaseModel):
    source_conversation_id: str


class ConversationOut(BaseModel):
    id: str
    project_id: str
    type: str
    title: str
    instructions: str = ""
    chat_mode: str = ConversationChatMode.NATURAL.value
    coordinator_agent_id: str | None
    allow_agent_to_agent: bool = False
    max_agent_hops: int = 6
    participant_agent_ids: list[str] = Field(default_factory=list)
    summary_text: str | None = None
    summary_through_message_id: str | None = None
    summary_version: int = 0
    summary_through_sequence: int = 0
    created_at: datetime


class AttachmentRef(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    name: str = Field(min_length=1, max_length=256)
    size_bytes: int = Field(default=0, ge=0)
    mime_type: str = Field(default="", max_length=120)


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=16000)
    reply_to_message_id: str | None = None
    attachments: list[AttachmentRef] = Field(default_factory=list, max_length=10)


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    sequence: int = 0
    reply_to_message_id: str | None = None
    sender_type: str
    sender_id: str | None
    message_type: str
    content: str
    metadata_json: dict[str, Any]
    created_at: datetime


class ConversationMemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=500)


class ConversationMemoryOut(BaseModel):
    id: str
    conversation_id: str
    content: str
    author_type: str
    author_id: str | None
    created_at: datetime
    updated_at: datetime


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


async def _next_message_sequence(session: AsyncSession, conversation_id: str) -> int:
    current_max = (
        await session.execute(
            select(func.coalesce(func.max(Message.sequence), 0)).where(
                Message.conversation_id == conversation_id
            )
        )
    ).scalar_one()
    return int(current_max) + 1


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
        instructions=conv.instructions or "",
        chat_mode=conv.chat_mode or ConversationChatMode.NATURAL.value,
        coordinator_agent_id=conv.coordinator_agent_id,
        allow_agent_to_agent=conv.allow_agent_to_agent,
        max_agent_hops=conv.max_agent_hops,
        participant_agent_ids=agent_ids,
        summary_text=conv.summary_text,
        summary_through_message_id=conv.summary_through_message_id,
        summary_version=conv.summary_version or 0,
        summary_through_sequence=conv.summary_through_sequence or 0,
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
        (
            await session.execute(
                select(AgentProfile).where(
                    AgentProfile.project_id == project_id,
                    AgentProfile.id.in_(unique_agent_ids),
                )
            )
        )
        .scalars()
        .all()
    )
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
        instructions=payload.instructions.strip(),
        chat_mode=payload.chat_mode.value,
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

    if payload.source_conversation_id:
        source_conv = await session.get(Conversation, payload.source_conversation_id)
        if source_conv is not None and source_conv.project_id == project_id:
            await _import_context_between_rooms(
                session,
                source_conv=source_conv,
                target_conv=conv,
                author_user_id=current_user.id,
            )

    await session.commit()
    await session.refresh(conv)
    return await _serialize_conversation(session, conv)


async def _build_room_context_export(
    session: AsyncSession,
    conv: Conversation,
) -> dict[str, Any]:
    mems = (
        (
            await session.execute(
                select(ConversationMemory)
                .where(ConversationMemory.conversation_id == conv.id)
                .order_by(ConversationMemory.created_at.asc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    recent_msgs = list(
        (
            await session.execute(
                select(Message)
                .where(
                    Message.conversation_id == conv.id,
                    Message.message_type != MessageType.PROGRESS_ACK.value,
                    Message.sender_type != MessageSenderType.SYSTEM.value,
                )
                .order_by(Message.sequence.desc(), Message.created_at.desc())
                .limit(6)
            )
        )
        .scalars()
        .all()
    )
    recent_msgs.reverse()

    parts: list[str] = [f"Contexto importado de la sala '{conv.title}':"]
    if conv.instructions and conv.instructions.strip():
        parts.append(f"Propósito: {conv.instructions.strip()[:400]}")
    if conv.summary_text and conv.summary_text.strip():
        parts.append(f"Resumen:\n{conv.summary_text.strip()[:1200]}")
    if mems:
        parts.append("Memorias clave:\n" + "\n".join(f"- {m.content}" for m in mems[:10]))
    if not conv.summary_text and recent_msgs:
        snippets = [
            f"- [{m.sender_type}]: {m.content.strip()[:220]}"
            for m in recent_msgs
            if m.content.strip()
        ]
        if snippets:
            parts.append("Últimos puntos tratados:\n" + "\n".join(snippets))
    export_text = "\n\n".join(parts)[:2500]
    return {
        "source_conversation_id": conv.id,
        "source_title": conv.title,
        "summary_text": conv.summary_text,
        "memories": [m.content for m in mems],
        "export_text": export_text,
    }


async def _import_context_between_rooms(
    session: AsyncSession,
    *,
    source_conv: Conversation,
    target_conv: Conversation,
    author_user_id: str,
) -> dict[str, Any]:
    exported = await _build_room_context_export(session, source_conv)
    summary_snippet = exported["export_text"][:500]
    session.add(
        ConversationMemory(
            conversation_id=target_conv.id,
            content=summary_snippet,
            author_type="user",
            author_id=author_user_id,
        )
    )
    # También importar hasta 5 memorias puntuales de la sala origen
    for mem_text in exported["memories"][:5]:
        session.add(
            ConversationMemory(
                conversation_id=target_conv.id,
                content=f"[De {source_conv.title}] {mem_text}"[:500],
                author_type="user",
                author_id=author_user_id,
            )
        )
    if not target_conv.summary_text and exported["summary_text"]:
        target_conv.summary_text = (
            f"[Contexto previo de '{source_conv.title}']\n{exported['summary_text']}"
        )[:4000]
    return exported


@router.get("/{conversation_id}/context-export")
async def export_conversation_context(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    return await _build_room_context_export(session, conv)


@router.post("/{conversation_id}/import-context")
async def import_conversation_context(
    project_id: str,
    conversation_id: str,
    payload: ImportContextRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await get_owned_project(project_id, current_user, session)
    target_conv = await session.get(Conversation, conversation_id)
    source_conv = await session.get(Conversation, payload.source_conversation_id)
    if not target_conv or target_conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación destino no encontrada"
        )
    if not source_conv or source_conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación origen no encontrada"
        )
    if source_conv.id == target_conv.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No podés importar contexto de la misma sala",
        )
    exported = await _import_context_between_rooms(
        session,
        source_conv=source_conv,
        target_conv=target_conv,
        author_user_id=current_user.id,
    )
    await session.commit()
    return {"imported": True, **exported}


@router.get("/{conversation_id}/cli-sessions")
async def list_conversation_cli_sessions(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """Lista las sesiones persistentes nativas (ej. opencode_cli) activas en esta sala."""
    await get_owned_project(project_id, current_user, session)
    rows = (
        (
            await session.execute(
                select(ProviderSession).where(
                    ProviderSession.project_id == project_id,
                    ProviderSession.conversation_id == conversation_id,
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": r.id,
            "agent_id": r.agent_id,
            "provider_type": r.provider_type,
            "external_session_id": r.external_session_id,
            "through_sequence": r.through_sequence,
            "model_id": r.model_id,
            "workspace_path": r.workspace_path,
            "status": r.status,
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


@router.delete("/{conversation_id}/cli-sessions/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def reset_conversation_cli_session(
    project_id: str,
    conversation_id: str,
    agent_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Resetea la sesión CLI nativa de un agente en la sala para que arranque limpia."""
    await get_owned_project(project_id, current_user, session)
    rows = (
        (
            await session.execute(
                select(ProviderSession).where(
                    ProviderSession.project_id == project_id,
                    ProviderSession.conversation_id == conversation_id,
                    ProviderSession.agent_id == agent_id,
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        await session.delete(row)
    await session.commit()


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
    instructions: str | None = Field(default=None, max_length=4000)
    chat_mode: ConversationChatMode | None = None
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
        (
            await session.execute(
                select(AgentRun).where(
                    AgentRun.conversation_id == conversation_id,
                    AgentRun.status.in_((RunStatus.QUEUED.value, RunStatus.RUNNING.value)),
                )
            )
        )
        .scalars()
        .all()
    )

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
    if payload.instructions is not None:
        conv.instructions = payload.instructions.strip()
    if payload.chat_mode is not None:
        conv.chat_mode = payload.chat_mode.value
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
        (
            await session.execute(
                select(AgentProfile).where(
                    AgentProfile.project_id == project_id,
                    AgentProfile.id.in_(unique_agent_ids),
                )
            )
        )
        .scalars()
        .all()
    )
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


@router.get("/{conversation_id}/memories", response_model=list[ConversationMemoryOut])
async def list_conversation_memories(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ConversationMemoryOut]:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    rows = (
        (
            await session.execute(
                select(ConversationMemory)
                .where(ConversationMemory.conversation_id == conversation_id)
                .order_by(ConversationMemory.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [ConversationMemoryOut.model_validate(r, from_attributes=True) for r in rows]


@router.post(
    "/{conversation_id}/memories",
    response_model=ConversationMemoryOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation_memory(
    project_id: str,
    conversation_id: str,
    payload: ConversationMemoryCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> ConversationMemoryOut:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    count = (
        await session.execute(
            select(func.count(ConversationMemory.id)).where(
                ConversationMemory.conversation_id == conversation_id
            )
        )
    ).scalar_one()
    if int(count) >= settings.conversation_memory_max_entries:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Límite de memorias compartidas de sala alcanzado",
        )
    mem = ConversationMemory(
        conversation_id=conversation_id,
        content=payload.content.strip()[: settings.conversation_memory_max_chars],
        author_type="user",
        author_id=current_user.id,
    )
    session.add(mem)
    await session.commit()
    await session.refresh(mem)
    return ConversationMemoryOut.model_validate(mem, from_attributes=True)


@router.delete("/{conversation_id}/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation_memory(
    project_id: str,
    conversation_id: str,
    memory_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )
    mem = await session.get(ConversationMemory, memory_id)
    if not mem or mem.conversation_id != conversation_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memoria no encontrada")
    await session.delete(mem)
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
        .order_by(Message.sequence.asc(), Message.created_at.asc(), Message.id.asc())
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
    request: Request,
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

    reply_to_id: str | None = None
    if payload.reply_to_message_id:
        ref = await session.get(Message, payload.reply_to_message_id)
        if ref is not None and ref.conversation_id == conversation_id:
            reply_to_id = ref.id

    participant_agent_ids = await _get_participant_agent_ids(session, conversation_id)
    participant_agents: list[ParticipantAgentInfo] = []
    agents_by_id: dict[str, AgentProfile] = {}
    if participant_agent_ids:
        db_agents = (
            (
                await session.execute(
                    select(AgentProfile).where(AgentProfile.id.in_(participant_agent_ids))
                )
            )
            .scalars()
            .all()
        )
        agents_by_id = {a.id: a for a in db_agents}
        for aid in participant_agent_ids:
            ag = agents_by_id.get(aid)
            if ag is not None:
                participant_agents.append(
                    ParticipantAgentInfo(id=ag.id, slug=ag.slug, is_enabled=ag.is_enabled)
                )

    secret_vault = getattr(request.app.state, "secret_vault", None)
    routing = await route_user_message(
        session,
        conv=conv,
        content=payload.content.strip(),
        reply_to_message_id=reply_to_id,
        participants=participant_agents,
        agents_by_id=agents_by_id,
        settings=settings,
        secret_vault=secret_vault,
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
    next_seq = await _next_message_sequence(session, conversation_id)
    msg_meta: dict[str, Any] = {
        "correlation_id": turn_correlation_id,
        "routing_reason": routing.routing_reason,
        "mentioned_slugs": routing.mentioned_slugs,
        "ignored_mentions": routing.ignored_mentions,
    }
    if payload.attachments:
        msg_meta["attachments"] = [a.model_dump() for a in payload.attachments]
    msg = Message(
        conversation_id=conversation_id,
        sequence=next_seq,
        reply_to_message_id=reply_to_id,
        sender_type=MessageSenderType.USER.value,
        sender_id=current_user.id,
        message_type=MessageType.CHAT.value,
        content=payload.content.strip(),
        metadata_json=msg_meta,
    )
    session.add(msg)
    await session.flush()

    valid_targets: list[AgentProfile] = [
        agents_by_id[tid]
        for tid in routing.target_agent_ids
        if tid in agents_by_id and agents_by_id[tid].is_enabled
    ]

    # Pre-generar IDs para etiquetar `sibling_run_ids` cuando varios agentes responden en paralelo
    planned_runs: list[tuple[AgentProfile, str]] = [(ag, generate_uuidv7()) for ag in valid_targets]
    enqueued_run_ids: list[str] = []
    for agent, planned_id in planned_runs:
        sibling_ids = [rid for other_ag, rid in planned_runs if other_ag.id != agent.id]
        sibling_slugs = [other_ag.slug for other_ag, _ in planned_runs if other_ag.id != agent.id]
        run = AgentRun(
            id=planned_id,
            project_id=project_id,
            agent_id=agent.id,
            conversation_id=conversation_id,
            correlation_id=turn_correlation_id,
            status=RunStatus.QUEUED.value,
            trigger_type=routing.trigger_type.value,
            input_json={
                "message_id": msg.id,
                "routing_reason": routing.routing_reason,
                "sibling_run_ids": sibling_ids,
                "sibling_agent_slugs": sibling_slugs,
            },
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


class ConversationContextStatusOut(BaseModel):
    conversation_id: str
    estimated_tokens: int
    context_window_tokens: int
    usage_percent: float
    unsummarized_messages: int
    summary_version: int
    has_cli_session: bool


class ConversationCompactOut(BaseModel):
    compacted: bool
    summary_version: int
    rotated_cli_sessions: int


@router.get("/{conversation_id}/context-status", response_model=ConversationContextStatusOut)
async def get_conversation_context_status(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ConversationContextStatusOut:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )

    msgs = (
        (
            await session.execute(
                select(Message).where(
                    Message.conversation_id == conversation_id,
                    Message.message_type != MessageType.PROGRESS_ACK.value,
                    Message.sender_type != MessageSenderType.SYSTEM.value,
                    Message.sequence > conv.summary_through_sequence,
                )
            )
        )
        .scalars()
        .all()
    )
    unsummarized_chars = sum(len(m.content) + 24 for m in msgs) + len(conv.summary_text or "")
    char_estimated_tokens = max(0, unsummarized_chars // 4 + (350 if msgs else 0))

    last_input_tokens = (
        await session.execute(
            select(AgentRun.input_tokens)
            .where(
                AgentRun.conversation_id == conversation_id,
                AgentRun.status == RunStatus.COMPLETED.value,
                AgentRun.input_tokens > 0,
            )
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    estimated_tokens = max(char_estimated_tokens, int(last_input_tokens or 0))

    agents = (
        (
            await session.execute(
                select(AgentProfile)
                .join(
                    ConversationParticipant,
                    ConversationParticipant.participant_id == AgentProfile.id,
                )
                .where(
                    ConversationParticipant.conversation_id == conversation_id,
                    ConversationParticipant.participant_type == ParticipantType.AGENT.value,
                )
            )
        )
        .scalars()
        .all()
    )
    if agents:
        context_window = min(
            estimate_model_context_window(a.model_id, a.context_window_tokens) for a in agents
        )
    else:
        context_window = 128_000

    has_cli_session = (
        await session.execute(
            select(ProviderSession.id)
            .where(
                ProviderSession.conversation_id == conversation_id,
                ProviderSession.status == "active",
            )
            .limit(1)
        )
    ).scalar_one_or_none() is not None

    usage_percent = round(min(100.0, (estimated_tokens / max(1, context_window)) * 100.0), 1)
    return ConversationContextStatusOut(
        conversation_id=conversation_id,
        estimated_tokens=estimated_tokens,
        context_window_tokens=context_window,
        usage_percent=usage_percent,
        unsummarized_messages=len(msgs),
        summary_version=conv.summary_version,
        has_cli_session=has_cli_session,
    )


@router.post("/{conversation_id}/compact", response_model=ConversationCompactOut)
async def compact_conversation_now(
    project_id: str,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    vault: SecretVault = Depends(get_secret_vault),
) -> ConversationCompactOut:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )

    compacted = await run_background_compaction(
        session,
        conversation_id=conversation_id,
        settings=settings,
        secret_vault=vault,
        force=True,
    )
    active_cli = (
        (
            await session.execute(
                select(ProviderSession).where(
                    ProviderSession.conversation_id == conversation_id,
                    ProviderSession.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    rotated = 0
    for ps in active_cli:
        ps.status = "rotated"
        rotated += 1
    if rotated:
        await session.commit()
    await session.refresh(conv)
    return ConversationCompactOut(
        compacted=compacted,
        summary_version=conv.summary_version,
        rotated_cli_sessions=rotated,
    )
