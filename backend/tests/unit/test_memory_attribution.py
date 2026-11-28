from __future__ import annotations

from typing import Any

from app.domain.enums import MessageSenderType, MessageType
from app.infrastructure.db.models import Message
from app.infrastructure.llm.gateway import ModelResponse
from app.runtime.memory import build_extractive_summary, compact_conversation_history


class CapturingGateway:
    def __init__(self) -> None:
        self.last_messages: list[dict[str, Any]] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.last_messages = messages
        return ModelResponse(
            content="Decisiones: @backend definió Postgres (#2), @frontend pidió JSON (#3).",
            model_id=model_id,
        )


def test_extractive_summary_preserves_agent_slug_and_sequence() -> None:
    msgs = [
        Message(
            conversation_id="c1",
            sequence=1,
            sender_type=MessageSenderType.USER.value,
            message_type=MessageType.CHAT.value,
            content="Definamos el stack",
        ),
        Message(
            conversation_id="c1",
            sequence=2,
            sender_type=MessageSenderType.AGENT.value,
            sender_id="id_be",
            message_type=MessageType.RESULT.value,
            content="Uso PostgreSQL 18 con psycopg",
        ),
        Message(
            conversation_id="c1",
            sequence=3,
            sender_type=MessageSenderType.AGENT.value,
            sender_id="id_fe",
            message_type=MessageType.RESULT.value,
            content="Consumo SSE para deltas en vivo",
        ),
    ]
    summary = build_extractive_summary(
        None,
        msgs,
        max_chars=1000,
        sender_labels={"id_be": "backend", "id_fe": "frontend"},
    )
    assert "[#1 usuario]: Definamos el stack" in summary
    assert "[#2 @backend]: Uso PostgreSQL 18 con psycopg" in summary
    assert "[#3 @frontend]: Consumo SSE para deltas en vivo" in summary
    assert "[agente]" not in summary


async def test_llm_compaction_passes_slug_attribution_to_model() -> None:
    msgs = [
        Message(
            conversation_id="c1",
            sequence=2,
            sender_type=MessageSenderType.AGENT.value,
            sender_id="id_be",
            message_type=MessageType.RESULT.value,
            content="Defino tabla conversation_memories",
        ),
    ]
    gw = CapturingGateway()
    summary = await compact_conversation_history(
        previous_summary=None,
        messages=msgs,
        gateway=gw,
        model_id="fast-mini",
        extra_headers=None,
        max_chars=1000,
        timeout_seconds=10.0,
        sender_labels={"id_be": "backend"},
    )
    assert "@backend" in summary
    assert "[#2 @backend]: Defino tabla conversation_memories" in gw.last_messages[1]["content"]
