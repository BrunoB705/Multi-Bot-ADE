from __future__ import annotations

from typing import Any

from app.infrastructure.llm.gateway import ModelGatewayError, ModelResponse
from app.runtime.turn_director import (
    DirectorCandidate,
    DirectorHistoryItem,
    parse_director_json,
    select_next_speaker,
)


def _candidates() -> list[DirectorCandidate]:
    return [
        DirectorCandidate(id="a2", slug="frontend", name="Frontend", description="UI y React"),
        DirectorCandidate(id="a3", slug="qa", name="QA", description="Pruebas y edge cases"),
    ]


def test_parse_director_json_valid_continue_and_close() -> None:
    cont = parse_director_json(
        '{"should_continue": true, "next_agent_slug": "@frontend", '
        '"reason": "Debe responder sobre props", "conversation_state": "ongoing"}',
        candidates=_candidates(),
        last_speaker_slug="coder",
    )
    assert cont.should_continue is True
    assert cont.next_agent_id == "a2"
    assert cont.next_agent_slug == "frontend"
    assert cont.used_fallback is False

    closed = parse_director_json(
        '{"should_continue": false, "next_agent_slug": null, '
        '"reason": "Acuerdo cerrado", "conversation_state": "resolved"}',
        candidates=_candidates(),
        last_speaker_slug="coder",
    )
    assert closed.should_continue is False
    assert closed.conversation_state == "resolved"
    assert closed.used_fallback is False


def test_parse_director_json_rejects_self_unknown_and_invalid() -> None:
    self_pick = parse_director_json(
        '{"should_continue": true, "next_agent_slug": "coder", "conversation_state": "ongoing"}',
        candidates=_candidates(),
        last_speaker_slug="coder",
    )
    assert self_pick.should_continue is False
    assert self_pick.used_fallback is True

    unknown = parse_director_json(
        '{"should_continue": true, "next_agent_slug": "devops", "conversation_state": "ongoing"}',
        candidates=_candidates(),
        last_speaker_slug="coder",
    )
    assert unknown.should_continue is False
    assert unknown.used_fallback is True

    broken = parse_director_json(
        "no es json",
        candidates=_candidates(),
        last_speaker_slug="coder",
    )
    assert broken.should_continue is False
    assert broken.used_fallback is True


async def test_select_next_speaker_handles_gateway_error_gracefully() -> None:
    class FailingGateway:
        async def complete(
            self,
            *,
            model_id: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            timeout_seconds: float = 60.0,
            extra_headers: dict[str, str] | None = None,
        ) -> ModelResponse:
            raise ModelGatewayError("timeout simulado")

    decision = await select_next_speaker(
        gateway=FailingGateway(),
        model_id="fast-mini",
        candidates=_candidates(),
        last_speaker_slug="coder",
        history=[DirectorHistoryItem(speaker="@coder", content="¿Qué opinan del esquema?")],
        current_hop=1,
        max_hops=16,
    )
    assert decision.should_continue is False
    assert decision.used_fallback is True
    assert "director_error" in decision.reason
