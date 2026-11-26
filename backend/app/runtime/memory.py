from __future__ import annotations

from collections.abc import Sequence

from app.domain.enums import MessageSenderType, MessageType
from app.infrastructure.db.models import AgentMemoryEntry, Message
from app.infrastructure.llm.gateway import (
    DeterministicMockAdapter,
    ModelGateway,
    ModelGatewayError,
    OpenAICompatibleAdapter,
)


def format_approved_memory_block(
    entries: Sequence[AgentMemoryEntry],
    *,
    max_chars: int,
) -> str:
    """Formatea entradas de memoria aprobadas respetando el tope sin cortar líneas."""
    if max_chars <= 0 or not entries:
        return ""
    lines: list[str] = []
    used = 0
    for entry in entries:
        line = f"- {entry.key}: {entry.content}"
        sep = 1 if lines else 0
        if used + sep + len(line) <= max_chars:
            lines.append(line)
            used += sep + len(line)
        elif not lines:
            lines.append(line[:max_chars])
            break
        else:
            break
    return "\n".join(lines)


def build_extractive_summary(
    previous_summary: str | None,
    messages: Sequence[Message],
    *,
    max_chars: int,
) -> str:
    """Genera una compactación extractiva determinista de respaldo."""
    if max_chars <= 0:
        return ""

    lines: list[str] = []
    if previous_summary and previous_summary.strip():
        lines.extend(line.strip() for line in previous_summary.splitlines() if line.strip())

    for msg in messages:
        if msg.message_type == MessageType.PROGRESS_ACK.value:
            continue
        role_label = "usuario" if msg.sender_type == MessageSenderType.USER.value else "agente"
        compact_text = " ".join(msg.content.split())
        if len(compact_text) > 220:
            compact_text = f"{compact_text[:217]}..."
        lines.append(f"[{role_label}]: {compact_text}")

    if not lines:
        return ""

    kept: list[str] = []
    used = 0
    for line in reversed(lines):
        sep = 1 if kept else 0
        if used + sep + len(line) <= max_chars:
            kept.append(line)
            used += sep + len(line)
        elif not kept:
            kept.append(line[:max_chars])
            break
        else:
            break
    kept.reverse()
    return "\n".join(kept)


async def compact_conversation_history(
    *,
    previous_summary: str | None,
    messages: Sequence[Message],
    gateway: ModelGateway | None,
    model_id: str,
    extra_headers: dict[str, str] | None,
    max_chars: int,
    timeout_seconds: float,
) -> str:
    """Compacta mensajes antiguos en un resumen breve, con fallback extractivo seguro."""
    if not messages:
        return (previous_summary or "")[:max_chars]

    if gateway is None or isinstance(gateway, DeterministicMockAdapter):
        return build_extractive_summary(previous_summary, messages, max_chars=max_chars)

    transcript_lines: list[str] = []
    for msg in messages:
        if msg.message_type == MessageType.PROGRESS_ACK.value:
            continue
        role_label = "usuario" if msg.sender_type == MessageSenderType.USER.value else "agente"
        transcript_lines.append(f"[{role_label}]: {msg.content.strip()}")

    if not transcript_lines:
        return (previous_summary or "")[:max_chars]

    parts: list[str] = []
    if previous_summary and previous_summary.strip():
        parts.append(f"Resumen previo:\n{previous_summary.strip()}")
    parts.append("Mensajes a compactar:\n" + "\n".join(transcript_lines))
    prompt = "\n\n".join(parts)

    compact_messages = [
        {
            "role": "system",
            "content": (
                "Compactá el historial previo de la conversación en un resumen factual "
                f"y conciso en español (máximo {max_chars} caracteres). Conservá "
                "decisiones tomadas, restricciones, nombres clave y pendientes abiertos. "
                "No inventes datos."
            ),
        },
        {"role": "user", "content": prompt},
    ]

    try:
        if isinstance(gateway, OpenAICompatibleAdapter):
            resp = await gateway.complete(
                model_id=model_id,
                messages=compact_messages,
                tools=None,
                timeout_seconds=min(timeout_seconds, 20.0),
                extra_headers=extra_headers,
                max_tokens=600,
            )
        else:
            resp = await gateway.complete(
                model_id=model_id,
                messages=compact_messages,
                tools=None,
                timeout_seconds=min(timeout_seconds, 20.0),
                extra_headers=extra_headers,
            )
        summary = resp.content.strip()
        if summary:
            return summary[:max_chars]
    except ModelGatewayError:
        pass

    return build_extractive_summary(previous_summary, messages, max_chars=max_chars)
