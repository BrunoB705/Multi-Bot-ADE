from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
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
    Message,
    User,
    VoiceSession,
)
from app.infrastructure.queue.postgres_queue import enqueue_job, notify_channel
from app.infrastructure.voice.livekit_tokens import create_livekit_jwt
from app.orchestration.policies import ParticipantAgentInfo, resolve_turn_targets

router = APIRouter(prefix="/api/v1/projects/{project_id}/voice", tags=["voice"])


class VoiceSessionCreate(BaseModel):
    conversation_id: str


class VoiceSessionOut(BaseModel):
    id: str
    project_id: str
    conversation_id: str
    room_name: str
    status: str
    participant_agent_ids: list[str]
    active_speaker_agent_id: str | None
    livekit_url: str
    access_token: str | None = None
    mode: str = "livekit"
    started_at: datetime
    ended_at: datetime | None


class VoiceUtteranceRequest(BaseModel):
    transcript: str = Field(min_length=1, max_length=8000)
    interrupt_active: bool = True


class VoiceUtteranceResult(BaseModel):
    message_id: str
    interrupted_run_ids: list[str]
    enqueued_run_ids: list[str]
    active_speaker_agent_id: str | None
    routing_reason: str


def _serialize_voice_session(
    vs: VoiceSession,
    *,
    settings: Settings,
    access_token: str | None = None,
) -> VoiceSessionOut:
    mode = "livekit" if (settings.livekit_api_key and settings.livekit_api_secret) else "local_sim"
    return VoiceSessionOut(
        id=vs.id,
        project_id=vs.project_id,
        conversation_id=vs.conversation_id,
        room_name=vs.room_name,
        status=vs.status,
        participant_agent_ids=list(vs.participant_agent_ids_json or []),
        active_speaker_agent_id=vs.active_speaker_agent_id,
        livekit_url=settings.livekit_url,
        access_token=access_token,
        mode=mode,
        started_at=vs.started_at,
        ended_at=vs.ended_at,
    )


@router.post("/sessions", response_model=VoiceSessionOut, status_code=status.HTTP_201_CREATED)
async def start_voice_session(
    project_id: str,
    payload: VoiceSessionCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> VoiceSessionOut:
    await get_owned_project(project_id, current_user, session)
    conv = await session.get(Conversation, payload.conversation_id)
    if not conv or conv.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )

    part_ids = list(
        (
            await session.execute(
                select(ConversationParticipant.participant_id).where(
                    ConversationParticipant.conversation_id == conv.id,
                    ConversationParticipant.participant_type == ParticipantType.AGENT.value,
                )
            )
        )
        .scalars()
        .all()
    )
    room_name = f"ade-room-{generate_uuidv7()[:12]}"
    vs = VoiceSession(
        project_id=project_id,
        conversation_id=conv.id,
        room_name=room_name,
        status="active",
        participant_agent_ids_json=part_ids,
    )
    session.add(vs)
    await session.commit()
    await session.refresh(vs)

    token: str | None = None
    if settings.livekit_api_key and settings.livekit_api_secret:
        token = create_livekit_jwt(
            api_key=settings.livekit_api_key,
            api_secret=settings.livekit_api_secret,
            room_name=vs.room_name,
            identity=f"user-{current_user.id}",
            name=current_user.display_name,
        )

    return _serialize_voice_session(vs, settings=settings, access_token=token)


@router.get("/sessions", response_model=list[VoiceSessionOut])
async def list_voice_sessions(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> list[VoiceSessionOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        await session.execute(
            select(VoiceSession)
            .where(VoiceSession.project_id == project_id)
            .order_by(VoiceSession.started_at.desc())
            .limit(30)
        )
    ).scalars().all()
    return [_serialize_voice_session(r, settings=settings) for r in rows]


@router.post("/sessions/{session_id}/utterance", response_model=VoiceUtteranceResult)
async def submit_voice_utterance(
    project_id: str,
    session_id: str,
    payload: VoiceUtteranceRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> VoiceUtteranceResult:
    """Procesa un turno hablado (STT), aplica barge-in si corresponde y enruta al agente."""
    await get_owned_project(project_id, current_user, session)
    vs = await session.get(VoiceSession, session_id)
    if not vs or vs.project_id != project_id or vs.status != "active":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Sesión de voz activa no encontrada"
        )

    conv = await session.get(Conversation, vs.conversation_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversación no encontrada"
        )

    # 1. Barge-in cooperativo: cancelar corridas activas de la misma conversación
    interrupted_run_ids: list[str] = []
    if payload.interrupt_active:
        active_runs = (
            await session.execute(
                select(AgentRun).where(
                    AgentRun.conversation_id == conv.id,
                    AgentRun.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value]),
                )
            )
        ).scalars().all()
        now = utcnow()
        for active_run in active_runs:
            active_run.cancel_requested_at = now
            if active_run.status == RunStatus.QUEUED.value:
                active_run.status = RunStatus.CANCELLED.value
                active_run.finished_at = now
                session.add(
                    ExecutionEvent(
                        project_id=project_id,
                        run_id=active_run.id,
                        event_type="run_cancelled",
                        payload_json={"reason": "voice_barge_in", "voice_session_id": vs.id},
                    )
                )
            await notify_channel(session, "ade_cancel", active_run.id)
            interrupted_run_ids.append(active_run.id)

    # 2. Enrutar con el mismo Orchestrator determinista
    part_ids = list(vs.participant_agent_ids_json or [])
    db_agents = (
        await session.execute(select(AgentProfile).where(AgentProfile.id.in_(part_ids)))
    ).scalars().all()
    agents_by_id = {a.id: a for a in db_agents}
    participants = [
        ParticipantAgentInfo(id=a.id, slug=a.slug, is_enabled=a.is_enabled)
        for aid in part_ids
        if (a := agents_by_id.get(aid)) is not None
    ]

    routing = resolve_turn_targets(
        conversation_type=ConversationType(conv.type),
        sender_type=MessageSenderType.USER,
        content=payload.transcript.strip(),
        participants=participants,
        coordinator_agent_id=conv.coordinator_agent_id,
        max_mentions_per_message=settings.max_mentions_per_message,
    )

    msg = Message(
        conversation_id=conv.id,
        sender_type=MessageSenderType.USER.value,
        sender_id=current_user.id,
        message_type=MessageType.CHAT.value,
        content=payload.transcript.strip(),
        metadata_json={
            "modality": "voice",
            "voice_session_id": vs.id,
            "routing_reason": routing.routing_reason,
        },
    )
    session.add(msg)
    await session.flush()

    enqueued_run_ids: list[str] = []
    for target_id in routing.target_agent_ids:
        agent = agents_by_id.get(target_id)
        if not agent or not agent.is_enabled:
            continue
        run = AgentRun(
            project_id=project_id,
            agent_id=agent.id,
            conversation_id=conv.id,
            status=RunStatus.QUEUED.value,
            trigger_type=routing.trigger_type.value,
            input_json={
                "message_id": msg.id,
                "modality": "voice",
                "voice_session_id": vs.id,
            },
        )
        session.add(run)
        await session.flush()
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=run.id,
                event_type="run_queued",
                payload_json={"modality": "voice", "voice_session_id": vs.id},
            )
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": run.id})
        enqueued_run_ids.append(run.id)

    vs.active_speaker_agent_id = routing.target_agent_ids[0] if routing.target_agent_ids else None
    await session.commit()

    return VoiceUtteranceResult(
        message_id=msg.id,
        interrupted_run_ids=interrupted_run_ids,
        enqueued_run_ids=enqueued_run_ids,
        active_speaker_agent_id=vs.active_speaker_agent_id,
        routing_reason=routing.routing_reason,
    )


@router.post("/sessions/{session_id}/end", response_model=VoiceSessionOut)
async def end_voice_session(
    project_id: str,
    session_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> VoiceSessionOut:
    await get_owned_project(project_id, current_user, session)
    vs = await session.get(VoiceSession, session_id)
    if not vs or vs.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Sesión de voz no encontrada"
        )
    vs.status = "ended"
    vs.active_speaker_agent_id = None
    vs.ended_at = utcnow()
    await session.commit()
    await session.refresh(vs)
    return _serialize_voice_session(vs, settings=settings)
