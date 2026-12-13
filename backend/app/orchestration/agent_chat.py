from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from app.domain.enums import ConversationType, MessageType
from app.orchestration.mentions import extract_mentions
from app.orchestration.policies import ParticipantAgentInfo

_WORD_RE = re.compile(r"[a-z0-9áéíóúüñ]+", re.IGNORECASE)

HandoffRoute = Literal["stop", "direct_mention", "consult_director"]


@dataclass(slots=True)
class AgentHandoffDecision:
    """Decisión determinista híbrida para continuar o detener una charla entre agentes."""

    route: HandoffRoute
    target_agent_ids: list[str] = field(default_factory=list)
    target_slugs: list[str] = field(default_factory=list)
    candidate_agent_ids: list[str] = field(default_factory=list)
    ignored_mentions: list[str] = field(default_factory=list)
    reason: str = "no_eligible_targets"
    should_notify_user: bool = False
    remaining_hops: int = 0

    @property
    def allowed(self) -> bool:
        return self.route == "direct_mention"


def normalize_for_loop_check(text: str) -> str:
    """Normaliza texto para detectar repeticiones exactas o casi exactas."""
    tokens = _WORD_RE.findall(text.lower())
    return " ".join(tokens)


def token_jaccard_similarity(text_a: str, text_b: str) -> float:
    """Similitud Jaccard sobre el conjunto de tokens de dos mensajes."""
    tokens_a = set(_WORD_RE.findall(text_a.lower()))
    tokens_b = set(_WORD_RE.findall(text_b.lower()))
    if not tokens_a or not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    return len(tokens_a & tokens_b) / len(union)


def _is_repetitive_message(
    content: str,
    recent_sender_messages: list[str],
    *,
    similarity_threshold: float,
) -> bool:
    """Detecta estancamiento comparando solo contra los últimos 2 mensajes del mismo agente."""
    current_norm = normalize_for_loop_check(content)
    if not current_norm:
        return False
    current_tokens = set(_WORD_RE.findall(content.lower()))
    for prev in recent_sender_messages[-2:]:
        prev_norm = normalize_for_loop_check(prev)
        if not prev_norm:
            continue
        if current_norm == prev_norm:
            return True
        prev_tokens = set(_WORD_RE.findall(prev.lower()))
        if len(current_tokens) >= 6 and len(prev_tokens) >= 6:
            if token_jaccard_similarity(content, prev) >= similarity_threshold:
                return True
    return False


def evaluate_agent_handoff(
    *,
    conversation_type: ConversationType,
    allow_agent_to_agent: bool,
    message_type: MessageType,
    content: str,
    sender_agent_id: str,
    sender_agent_slug: str,
    participants: list[ParticipantAgentInfo],
    source_depth: int,
    max_agent_hops: int,
    max_agent_hops_hard_limit: int,
    active_agent_ids: set[str],
    chain_cancelled: bool,
    previous_sender_messages: list[str],
    max_targets_per_message: int = 1,
    similarity_threshold: float = 0.85,
) -> AgentHandoffDecision:
    """Evalúa el siguiente paso en el modelo híbrido de diálogo entre agentes.

    Rutas posibles:
    - `direct_mention`: el agente arrobó explícitamente a un compañero elegible (0 LLM extra).
    - `consult_director`: no hubo @mención elegible, pero hay compañeros disponibles y presupuesto
      para consultar al Turn Director liviano si la charla debe continuar.
    - `stop`: la sala no habilita diálogo, la cadena fue cancelada, alcanzó `max_agent_hops` o
      se detectó repetición/estancamiento.
    """
    if conversation_type != ConversationType.GROUP or not allow_agent_to_agent:
        return AgentHandoffDecision(
            route="stop",
            reason="agent_to_agent_disabled",
            should_notify_user=False,
        )

    if message_type != MessageType.RESULT:
        return AgentHandoffDecision(
            route="stop",
            reason="non_result_message",
            should_notify_user=False,
        )

    if chain_cancelled:
        return AgentHandoffDecision(
            route="stop",
            reason="chain_cancelled",
            should_notify_user=False,
        )

    other_candidates = [
        p
        for p in participants
        if p.is_enabled and p.id != sender_agent_id and p.id not in active_agent_ids
    ]
    if not other_candidates:
        return AgentHandoffDecision(
            route="stop",
            reason="no_available_candidates",
            should_notify_user=False,
        )

    effective_max_hops = max(1, min(max_agent_hops, max_agent_hops_hard_limit))
    next_depth = source_depth + 1
    if next_depth > effective_max_hops:
        return AgentHandoffDecision(
            route="stop",
            reason="max_hops_exceeded",
            should_notify_user=True,
            remaining_hops=0,
        )

    if _is_repetitive_message(
        content,
        previous_sender_messages,
        similarity_threshold=similarity_threshold,
    ):
        return AgentHandoffDecision(
            route="stop",
            reason="repetitive_loop_detected",
            should_notify_user=True,
            remaining_hops=max(0, effective_max_hops - next_depth),
        )

    # Vía rápida: @menciones explícitas (ignorando bloques de código y auto-mención)
    mentions = extract_mentions(content, ignore_code_blocks=True)
    sender_slug_norm = sender_agent_slug.strip().lower()
    candidates_by_slug = {p.slug.lower(): p for p in other_candidates}

    selected: list[ParticipantAgentInfo] = []
    ignored: list[str] = []
    fanout_cap = max(1, max_targets_per_message)

    for slug in mentions:
        if slug == sender_slug_norm:
            ignored.append(slug)
            continue
        candidate = candidates_by_slug.get(slug)
        if candidate is None:
            ignored.append(slug)
            continue
        if len(selected) >= fanout_cap:
            ignored.append(slug)
            continue
        selected.append(candidate)

    remaining_after_next = max(0, effective_max_hops - next_depth)

    if selected:
        return AgentHandoffDecision(
            route="direct_mention",
            target_agent_ids=[c.id for c in selected],
            target_slugs=[c.slug for c in selected],
            candidate_agent_ids=[c.id for c in other_candidates],
            ignored_mentions=ignored,
            reason="agent_mention_handoff",
            should_notify_user=False,
            remaining_hops=remaining_after_next,
        )

    # Vía natural: consultar al Turn Director liviano con los compañeros disponibles
    return AgentHandoffDecision(
        route="consult_director",
        candidate_agent_ids=[c.id for c in other_candidates],
        ignored_mentions=ignored,
        reason="consult_turn_director",
        should_notify_user=False,
        remaining_hops=remaining_after_next,
    )
