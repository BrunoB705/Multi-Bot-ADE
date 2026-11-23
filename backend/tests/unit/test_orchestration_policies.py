from __future__ import annotations

from app.domain.enums import ConversationType, MessageSenderType, RunTriggerType
from app.orchestration.mentions import extract_mentions
from app.orchestration.policies import ParticipantAgentInfo, resolve_turn_targets


def test_extract_mentions_ignores_emails_and_deduplicates() -> None:
    text = (
        "Hola @Investigador, revisá owner@local.ade y coordiná con @operador_1 "
        "(sin repetir @investigador) y @qa-bot."
    )
    assert extract_mentions(text) == ["investigador", "operador_1", "qa-bot"]


def test_group_turn_routing_policies() -> None:
    participants = [
        ParticipantAgentInfo(id="a1", slug="investigador", is_enabled=True),
        ParticipantAgentInfo(id="a2", slug="operador", is_enabled=True),
        ParticipantAgentInfo(id="a3", slug="qa", is_enabled=True),
        ParticipantAgentInfo(id="a4", slug="docs", is_enabled=True),
        ParticipantAgentInfo(id="a5", slug="apagado", is_enabled=False),
    ]

    # 1. Mención explícita única -> solo ese agente
    d1 = resolve_turn_targets(
        conversation_type=ConversationType.GROUP,
        sender_type=MessageSenderType.USER,
        content="@investigador analizá el log",
        participants=participants,
    )
    assert d1.target_agent_ids == ["a1"]
    assert d1.trigger_type == RunTriggerType.MENTION
    assert d1.routing_reason == "explicit_mention"

    # 2. Tope máximo de menciones por mensaje (3)
    d2 = resolve_turn_targets(
        conversation_type=ConversationType.GROUP,
        sender_type=MessageSenderType.USER,
        content="@investigador @operador @qa @docs revisen esto",
        participants=participants,
        max_mentions_per_message=3,
    )
    assert d2.target_agent_ids == ["a1", "a2", "a3"]
    assert d2.ignored_mentions == ["docs"]

    # 3. Mención a agente deshabilitado o inexistente -> nadie interviene
    d3 = resolve_turn_targets(
        conversation_type=ConversationType.GROUP,
        sender_type=MessageSenderType.USER,
        content="@apagado @fantasma ayuden",
        participants=participants,
    )
    assert d3.target_agent_ids == []
    assert d3.routing_reason == "mentions_not_eligible"

    # 4. Sin mención y sin coordinador -> silencio determinista
    d4 = resolve_turn_targets(
        conversation_type=ConversationType.GROUP,
        sender_type=MessageSenderType.USER,
        content="Alguien vio el deploy?",
        participants=participants,
        coordinator_agent_id=None,
    )
    assert d4.target_agent_ids == []
    assert d4.routing_reason == "no_mention_or_coordinator"

    # 5. Sin mención pero con coordinador configurado -> solo coordinador
    d5 = resolve_turn_targets(
        conversation_type=ConversationType.GROUP,
        sender_type=MessageSenderType.USER,
        content="Organicemos el sprint",
        participants=participants,
        coordinator_agent_id="a1",
    )
    assert d5.target_agent_ids == ["a1"]
    assert d5.routing_reason == "group_coordinator"

    # 6. Mensaje de un agente NUNCA dispara automáticamente a otros agentes
    d6 = resolve_turn_targets(
        conversation_type=ConversationType.GROUP,
        sender_type=MessageSenderType.AGENT,
        content="@operador hacé esto",
        participants=participants,
        coordinator_agent_id="a1",
    )
    assert d6.target_agent_ids == []
    assert d6.routing_reason == "non_user_sender_blocked"
