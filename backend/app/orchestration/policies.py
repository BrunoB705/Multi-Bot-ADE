from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.enums import ConversationType, MessageSenderType, RunTriggerType
from app.orchestration.mentions import extract_mentions


@dataclass(frozen=True, slots=True)
class ParticipantAgentInfo:
    id: str
    slug: str
    is_enabled: bool


@dataclass(slots=True)
class TurnRoutingDecision:
    target_agent_ids: list[str] = field(default_factory=list)
    trigger_type: RunTriggerType = RunTriggerType.USER_MESSAGE
    mentioned_slugs: list[str] = field(default_factory=list)
    ignored_mentions: list[str] = field(default_factory=list)
    routing_reason: str = "no_target"


def resolve_turn_targets(
    *,
    conversation_type: ConversationType,
    sender_type: MessageSenderType,
    content: str,
    participants: list[ParticipantAgentInfo],
    coordinator_agent_id: str | None = None,
    max_mentions_per_message: int = 3,
) -> TurnRoutingDecision:
    """Política determinista de turn-taking para conversaciones 1:1 y grupales.

    Reglas:
    1. Mensajes de agentes/sistema NUNCA disparan otros agentes automáticamente.
    2. En chat directo (1:1), responde el agente participante habilitado.
    3. En chat grupal:
       a) Si el mensaje incluye @menciones, se activan solo los agentes participantes
          habilitados que coincidan (en orden, hasta `max_mentions_per_message`).
       b) Si no incluye @menciones, responde solo `coordinator_agent_id` si existe
          y está habilitado; de lo contrario, ningún agente interviene.
    """
    if sender_type != MessageSenderType.USER:
        return TurnRoutingDecision(routing_reason="non_user_sender_blocked")

    enabled_by_id = {p.id: p for p in participants if p.is_enabled}
    enabled_by_slug = {p.slug.lower(): p for p in participants if p.is_enabled}

    if conversation_type == ConversationType.DIRECT:
        for p in participants:
            if p.is_enabled:
                return TurnRoutingDecision(
                    target_agent_ids=[p.id],
                    trigger_type=RunTriggerType.USER_MESSAGE,
                    routing_reason="direct_participant",
                )
        return TurnRoutingDecision(routing_reason="no_enabled_direct_agent")

    # Conversación grupal
    mentions = extract_mentions(content)
    if mentions:
        targets: list[str] = []
        ignored: list[str] = []
        for slug in mentions:
            agent = enabled_by_slug.get(slug)
            if agent is not None and len(targets) < max_mentions_per_message:
                targets.append(agent.id)
            else:
                ignored.append(slug)
        if targets:
            return TurnRoutingDecision(
                target_agent_ids=targets,
                trigger_type=RunTriggerType.MENTION,
                mentioned_slugs=mentions,
                ignored_mentions=ignored,
                routing_reason="explicit_mention",
            )
        return TurnRoutingDecision(
            mentioned_slugs=mentions,
            ignored_mentions=ignored,
            routing_reason="mentions_not_eligible",
        )

    if coordinator_agent_id and coordinator_agent_id in enabled_by_id:
        return TurnRoutingDecision(
            target_agent_ids=[coordinator_agent_id],
            trigger_type=RunTriggerType.USER_MESSAGE,
            routing_reason="group_coordinator",
        )

    return TurnRoutingDecision(routing_reason="no_mention_or_coordinator")
