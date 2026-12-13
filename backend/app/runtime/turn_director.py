from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from app.infrastructure.llm.gateway import (
    ModelGateway,
    ModelGatewayError,
    OpenAICompatibleAdapter,
)

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


@dataclass(frozen=True, slots=True)
class DirectorCandidate:
    id: str
    slug: str
    name: str
    description: str


@dataclass(frozen=True, slots=True)
class DirectorHistoryItem:
    speaker: str
    content: str


@dataclass(slots=True)
class TurnDirectorDecision:
    should_continue: bool
    next_agent_id: str | None = None
    next_agent_slug: str | None = None
    reason: str = ""
    conversation_state: str = "resolved"
    used_fallback: bool = False


def parse_director_json(
    raw_content: str,
    *,
    candidates: list[DirectorCandidate],
    last_speaker_slug: str,
) -> TurnDirectorDecision:
    """Parsea y valida la respuesta JSON del Turn Director de forma estricta."""
    text = (raw_content or "").strip()
    if not text:
        return TurnDirectorDecision(
            should_continue=False,
            reason="director_empty_response",
            conversation_state="resolved",
            used_fallback=True,
        )

    match = _JSON_BLOCK_RE.search(text)
    if not match:
        return TurnDirectorDecision(
            should_continue=False,
            reason="director_non_json_response",
            conversation_state="resolved",
            used_fallback=True,
        )

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return TurnDirectorDecision(
            should_continue=False,
            reason="director_invalid_json",
            conversation_state="resolved",
            used_fallback=True,
        )

    if not isinstance(data, dict):
        return TurnDirectorDecision(
            should_continue=False,
            reason="director_invalid_payload",
            conversation_state="resolved",
            used_fallback=True,
        )

    should_continue = bool(data.get("should_continue", False))
    default_state = "ongoing" if should_continue else "resolved"
    state = str(data.get("conversation_state", default_state)).strip().lower()
    if state not in ("ongoing", "resolved", "needs_user"):
        state = "ongoing" if should_continue else "resolved"
    reason = str(data.get("reason", "")).strip()[:300]

    if not should_continue or state in ("resolved", "needs_user"):
        return TurnDirectorDecision(
            should_continue=False,
            reason=reason or state,
            conversation_state=state,
            used_fallback=False,
        )

    raw_slug = data.get("next_agent_slug")
    if not isinstance(raw_slug, str) or not raw_slug.strip():
        return TurnDirectorDecision(
            should_continue=False,
            reason="director_missing_next_slug",
            conversation_state="resolved",
            used_fallback=True,
        )

    normalized_slug = raw_slug.strip().lstrip("@").lower()
    if normalized_slug == last_speaker_slug.strip().lower():
        return TurnDirectorDecision(
            should_continue=False,
            reason="director_self_selection_blocked",
            conversation_state="resolved",
            used_fallback=True,
        )

    by_slug = {c.slug.lower(): c for c in candidates}
    chosen = by_slug.get(normalized_slug)
    if chosen is None:
        return TurnDirectorDecision(
            should_continue=False,
            reason=f"director_unknown_candidate:{normalized_slug}",
            conversation_state="resolved",
            used_fallback=True,
        )

    return TurnDirectorDecision(
        should_continue=True,
        next_agent_id=chosen.id,
        next_agent_slug=chosen.slug,
        reason=reason or f"Turno asignado a @{chosen.slug}",
        conversation_state="ongoing",
        used_fallback=False,
    )


async def select_next_speaker(
    *,
    gateway: ModelGateway,
    model_id: str,
    candidates: list[DirectorCandidate],
    last_speaker_slug: str,
    history: list[DirectorHistoryItem],
    current_hop: int,
    max_hops: int,
    timeout_seconds: float = 12.0,
    extra_headers: dict[str, str] | None = None,
    max_tokens: int = 180,
) -> TurnDirectorDecision:
    """Consulta al modelo rápido Turn Director para elegir el próximo hablante o cerrar."""
    if not candidates:
        return TurnDirectorDecision(
            should_continue=False,
            reason="no_candidates",
            conversation_state="resolved",
        )

    roster_lines = [
        f"- {c.slug} ({c.name}): {(c.description or 'Agente del equipo').strip()[:160]}"
        for c in candidates
    ]
    transcript_lines = [
        f"[{item.speaker}]: {item.content.strip()[:500]}"
        for item in history
        if item.content and item.content.strip()
    ]

    system_prompt = (
        "Sos el Director de Turnos de un canal de equipo en modo debate guiado.\n"
        "Tu trabajo es leer los últimos mensajes y decidir si OTRO agente de la sala "
        "tiene algo NUEVO y concreto que aportar, o si la conversación ya debería cerrar.\n\n"
        "Reglas (favorecé cerrar para evitar charlas largas o repetitivas):\n"
        "1. Elegí `should_continue: false` por defecto cuando:\n"
        "   - El punto ya está respondido o acordado (`resolved`).\n"
        "   - Se necesita decisión, aprobación o información del usuario humano (`needs_user`).\n"
        "   - Los agentes repiten ideas, agradecen o coinciden sin aportar datos nuevos.\n"
        "2. Elegí `should_continue: true` y un `next_agent_slug` de la lista SOLO cuando:\n"
        "   - Quedó una pregunta técnica abierta o un hueco real que requiere otro rol.\n"
        "   - Hay un conflicto técnico concreto que todavía no convergió.\n"
        "3. NUNCA elijas al último hablante (`last_speaker`).\n"
        "4. Respondé ÚNICAMENTE con un objeto JSON válido, sin texto adicional ni markdown:\n"
        '{"should_continue": true|false, "next_agent_slug": "slug"|null, '
        '"reason": "motivo breve", "conversation_state": "ongoing"|"resolved"|"needs_user"}'
    )

    user_prompt = (
        f"Último hablante: {last_speaker_slug}\n"
        f"Progreso de la charla: turno {current_hop} de {max_hops}\n\n"
        "Candidatos elegibles para hablar ahora:\n"
        + "\n".join(roster_lines)
        + "\n\nConversación reciente:\n"
        + "\n".join(transcript_lines)
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        if isinstance(gateway, OpenAICompatibleAdapter):
            response = await gateway.complete(
                model_id=model_id,
                messages=messages,
                tools=None,
                timeout_seconds=timeout_seconds,
                extra_headers=extra_headers,
                max_tokens=max_tokens,
            )
        else:
            response = await gateway.complete(
                model_id=model_id,
                messages=messages,
                tools=None,
                timeout_seconds=timeout_seconds,
                extra_headers=extra_headers,
            )
    except (ModelGatewayError, TimeoutError, Exception) as exc:
        return TurnDirectorDecision(
            should_continue=False,
            reason=f"director_error:{type(exc).__name__}",
            conversation_state="resolved",
            used_fallback=True,
        )

    return parse_director_json(
        response.content,
        candidates=candidates,
        last_speaker_slug=last_speaker_slug,
    )
