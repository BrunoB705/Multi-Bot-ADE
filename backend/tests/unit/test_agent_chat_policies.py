from __future__ import annotations

from app.domain.enums import ConversationType, MessageType
from app.orchestration.agent_chat import evaluate_agent_handoff
from app.orchestration.mentions import extract_mentions
from app.orchestration.policies import ParticipantAgentInfo


def _participants() -> list[ParticipantAgentInfo]:
    return [
        ParticipantAgentInfo(id="a1", slug="coder", is_enabled=True),
        ParticipantAgentInfo(id="a2", slug="frontend", is_enabled=True),
        ParticipantAgentInfo(id="a3", slug="qa", is_enabled=True),
    ]


def test_extract_mentions_ignores_code_blocks() -> None:
    text = (
        "Mirá `@qa` en inline y ```python\n# @qa no debería disparar\n```\n"
        "pero @frontend sí tiene que entrar."
    )
    assert extract_mentions(text, ignore_code_blocks=True) == ["frontend"]


def test_direct_mention_fast_path_and_self_mention_ignored() -> None:
    decision = evaluate_agent_handoff(
        conversation_type=ConversationType.GROUP,
        allow_agent_to_agent=True,
        message_type=MessageType.RESULT,
        content="Como @coder ya dejé el endpoint listo; @frontend ¿podés probarlo?",
        sender_agent_id="a1",
        sender_agent_slug="coder",
        participants=_participants(),
        source_depth=0,
        max_agent_hops=16,
        max_agent_hops_hard_limit=30,
        active_agent_ids=set(),
        chain_cancelled=False,
        previous_sender_messages=[],
    )
    assert decision.route == "direct_mention"
    assert decision.target_slugs == ["frontend"]
    assert "coder" in decision.ignored_mentions
    assert decision.remaining_hops == 15


def test_no_mention_routes_to_turn_director() -> None:
    decision = evaluate_agent_handoff(
        conversation_type=ConversationType.GROUP,
        allow_agent_to_agent=True,
        message_type=MessageType.RESULT,
        content="Dejé el endpoint devolviendo `items` paginados, ¿les sirve ese formato?",
        sender_agent_id="a1",
        sender_agent_slug="coder",
        participants=_participants(),
        source_depth=5,
        max_agent_hops=16,
        max_agent_hops_hard_limit=30,
        active_agent_ids=set(),
        chain_cancelled=False,
        previous_sender_messages=[
            "Primero voy a revisar el esquema de base de datos.",
            "Ya agregué la migración para el campo nuevo.",
        ],
    )
    assert decision.route == "consult_director"
    assert set(decision.candidate_agent_ids) == {"a2", "a3"}
    assert decision.remaining_hops == 10


def test_stops_when_max_hops_exceeded() -> None:
    decision = evaluate_agent_handoff(
        conversation_type=ConversationType.GROUP,
        allow_agent_to_agent=True,
        message_type=MessageType.RESULT,
        content="@frontend seguimos con el siguiente paso",
        sender_agent_id="a1",
        sender_agent_slug="coder",
        participants=_participants(),
        source_depth=16,
        max_agent_hops=16,
        max_agent_hops_hard_limit=30,
        active_agent_ids=set(),
        chain_cancelled=False,
        previous_sender_messages=[],
    )
    assert decision.route == "stop"
    assert decision.reason == "max_hops_exceeded"
    assert decision.should_notify_user is True


def test_stops_on_repetitive_message_or_cancelled_chain() -> None:
    rep = evaluate_agent_handoff(
        conversation_type=ConversationType.GROUP,
        allow_agent_to_agent=True,
        message_type=MessageType.RESULT,
        content="Necesito confirmar el contrato JSON del endpoint de usuarios con vos ahora",
        sender_agent_id="a1",
        sender_agent_slug="coder",
        participants=_participants(),
        source_depth=3,
        max_agent_hops=16,
        max_agent_hops_hard_limit=30,
        active_agent_ids=set(),
        chain_cancelled=False,
        previous_sender_messages=[
            "Necesito confirmar el contrato JSON del endpoint de usuarios con vos",
        ],
    )
    assert rep.route == "stop"
    assert rep.reason == "repetitive_loop_detected"
    assert rep.should_notify_user is True

    cancelled = evaluate_agent_handoff(
        conversation_type=ConversationType.GROUP,
        allow_agent_to_agent=True,
        message_type=MessageType.RESULT,
        content="@frontend ¿cómo venimos?",
        sender_agent_id="a1",
        sender_agent_slug="coder",
        participants=_participants(),
        source_depth=1,
        max_agent_hops=16,
        max_agent_hops_hard_limit=30,
        active_agent_ids=set(),
        chain_cancelled=True,
        previous_sender_messages=[],
    )
    assert cancelled.route == "stop"
    assert cancelled.reason == "chain_cancelled"
    assert cancelled.should_notify_user is False
