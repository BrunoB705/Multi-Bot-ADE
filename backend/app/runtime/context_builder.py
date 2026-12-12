from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.domain.enums import (
    ConversationChatMode,
    ConversationType,
    MemoryEntryStatus,
    MessageSenderType,
    MessageType,
    ParticipantType,
    RunTriggerType,
    TaskStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentEpisodicNote,
    AgentMemoryEntry,
    AgentProfile,
    AgentRun,
    AgentSkillLink,
    Conversation,
    ConversationMemory,
    ConversationParticipant,
    Message,
    Project,
    SkillPack,
    Task,
)
from app.runtime.library_service import rank_memory_entries_hybrid
from app.runtime.memory import format_approved_memory_block
from app.runtime.prompts import (
    build_agent_reply_instruction,
    build_group_dynamics_block,
    build_immutable_system_prompt,
)

MAX_SINGLE_MESSAGE_CHARS = 6000
HEAD_CUT_RATIO = 0.75
REPEATED_PROMPT_THRESHOLD_CHARS = 8000
REPEATED_PROMPT_MAX_CHARS = 1200


@dataclass(slots=True)
class BuiltContext:
    messages: list[dict[str, Any]]
    should_compact_ahead: bool = False
    unsummarized_count: int = 0
    unsummarized_chars: int = 0


def format_message_attachments(msg: Message) -> str:
    """Formatea adjuntos persistidos en `metadata_json['attachments']` para el agente."""
    raw = (msg.metadata_json or {}).get("attachments")
    if not isinstance(raw, list) or not raw:
        return ""
    items: list[str] = []
    for att in raw[:10]:
        if not isinstance(att, dict) or not att.get("path"):
            continue
        path = str(att["path"]).strip()
        name = str(att.get("name") or path).strip()
        size = int(att.get("size_bytes") or 0)
        items.append(f"`{path}` ({name}, {size} B)")
    if not items:
        return ""
    return (
        "\n\n[Archivos adjuntos en sandbox: "
        + ", ".join(items)
        + " — leelos con `sandbox.read_file` o desde el filesystem del sandbox.]"
    )


def _cut_oversized_message(msg: Message) -> str:
    """Corta un mensaje individual muy largo preservando inicio (75%) y final (25%)."""
    text = msg.content + format_message_attachments(msg)
    if len(text) <= MAX_SINGLE_MESSAGE_CHARS:
        return text
    head = int(MAX_SINGLE_MESSAGE_CHARS * HEAD_CUT_RATIO)
    tail = MAX_SINGLE_MESSAGE_CHARS - head
    omitted = len(text) - head - tail
    return (
        f"{text[:head]}\n"
        f"[{omitted} caracteres omitidos. Usá `conversation.history` con "
        f'message_id="{msg.id}" y offset={head} para leer el resto.]\n'
        f"{text[-tail:]}"
    )


def _select_newest_within_budget(
    messages: list[Message],
    *,
    char_budget: int,
    max_count: int,
) -> tuple[list[Message], list[Message]]:
    """Selecciona mensajes más recientes que entren en el presupuesto sin mutilar textos cortos."""
    if not messages:
        return [], []
    kept: list[Message] = []
    used = 0
    for msg in reversed(messages):
        if len(kept) >= max_count:
            break
        rendered_len = min(len(msg.content), MAX_SINGLE_MESSAGE_CHARS) + 32
        if kept and used + rendered_len > char_budget:
            break
        kept.append(msg)
        used += rendered_len
    kept.reverse()
    omitted_count = len(messages) - len(kept)
    return kept, messages[:omitted_count]


def _filter_noise_messages(messages: list[Message]) -> list[Message]:
    """Omite PROGRESS_ACK de runs que ya produjeron un RESULT completado (answeredTurns)."""
    answered_run_ids: set[str] = set()
    for m in messages:
        meta = m.metadata_json or {}
        run_id = meta.get("run_id")
        if (
            run_id
            and m.sender_type == MessageSenderType.AGENT.value
            and m.message_type == MessageType.RESULT.value
            and not meta.get("streaming")
            and m.content.strip()
        ):
            answered_run_ids.add(str(run_id))

    filtered: list[Message] = []
    for m in messages:
        if m.sender_type == MessageSenderType.SYSTEM.value:
            continue
        if m.message_type == MessageType.PROGRESS_ACK.value:
            meta = m.metadata_json or {}
            run_id = str(meta.get("run_id") or "")
            if not run_id or run_id in answered_run_ids:
                continue
        if (m.metadata_json or {}).get("streaming") is True:
            continue
        filtered.append(m)
    return filtered


async def build_agent_context(
    session: AsyncSession,
    *,
    agent: AgentProfile,
    run: AgentRun,
    settings: Settings,
    has_lazy_catalog: bool = False,
) -> BuiltContext:
    """Construye un contexto cache-friendly, estructurado y sin bloqueos síncronos.

    - `messages[0]` (`role="system"`): 100% inmutable por agente -> máximo KV/Prefix Cache hit.
    - Bloque `<room_context>`: contexto dinámico (fecha, memoria privada, memoria de sala,
      tareas abiertas, peers, resumen compartido versionado, mensajes referenciados).
    - Historial reciente filtrado: sin `PROGRESS_ACK` obsoletos, sin eco de `sibling_run_ids`,
      con presupuesto dinámico sin truncado agresivo a 320 chars.
    """
    project = await session.get(Project, run.project_id)
    response_style = (project.response_style if project is not None else "warm") or "warm"
    system_prompt = build_immutable_system_prompt(
        agent_name=agent.name,
        agent_slug=agent.slug,
        system_instructions=agent.system_instructions,
        has_lazy_catalog=has_lazy_catalog,
        response_style=response_style,
    )

    mem_rows = list(
        (
            await session.execute(
                select(AgentMemoryEntry)
                .where(
                    AgentMemoryEntry.agent_id == agent.id,
                    AgentMemoryEntry.status == MemoryEntryStatus.APPROVED.value,
                )
                .order_by(AgentMemoryEntry.key.asc())
            )
        )
        .scalars()
        .all()
    )
    turn_query = ""
    if mem_rows:
        inp = run.input_json or {}
        if run.trigger_type == RunTriggerType.DELEGATION.value:
            pkt = inp.get("context_packet")
            if isinstance(pkt, dict):
                turn_query = " ".join(
                    str(pkt.get(k) or "") for k in ("goal", "task", "instruction", "context")
                ).strip() or json.dumps(pkt, ensure_ascii=False)
        elif run.trigger_type in (
            RunTriggerType.SCHEDULED_ROUTINE.value,
            RunTriggerType.WORKFLOW_NODE.value,
        ):
            turn_query = str(inp.get("instruction") or "").strip()
        elif run.conversation_id:
            turn_query = (
                await session.execute(
                    select(Message.content)
                    .where(
                        Message.conversation_id == run.conversation_id,
                        Message.sender_type == MessageSenderType.USER.value,
                    )
                    .order_by(Message.sequence.desc(), Message.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none() or ""
        mem_rows = rank_memory_entries_hybrid(mem_rows, turn_query)

    memory_block = (
        format_approved_memory_block(mem_rows, max_chars=settings.agent_memory_max_chars)
        if mem_rows
        else ""
    )

    skill_rows = (
        await session.execute(
            select(AgentSkillLink, SkillPack)
            .join(SkillPack, AgentSkillLink.skill_id == SkillPack.id)
            .where(
                AgentSkillLink.agent_id == agent.id,
                SkillPack.is_enabled.is_(True),
            )
            .order_by(SkillPack.slug.asc())
        )
    ).all()
    always_skills_blocks: list[str] = []
    on_demand_skill_lines: list[str] = []
    for link, skill in skill_rows:
        if link.load_mode == "always":
            always_skills_blocks.append(
                f"### Skill `{skill.slug}` ({skill.name})\n{skill.content_md.strip()}"
            )
        else:
            desc = skill.description.strip() or skill.name
            on_demand_skill_lines.append(f"- `{skill.slug}`: {desc}")

    skills_section = ""
    if always_skills_blocks or on_demand_skill_lines:
        parts: list[str] = []
        if always_skills_blocks:
            parts.append(
                "<agent_skills>\n" + "\n\n".join(always_skills_blocks)[:8000] + "\n</agent_skills>"
            )
        if on_demand_skill_lines:
            parts.append(
                "Skills bajo demanda disponibles "
                "(invocá `skills.load` con el `slug` cuando la tarea lo requiera):\n"
                + "\n".join(on_demand_skill_lines)[:2000]
            )
        skills_section = "\n\n".join(parts)

    # 1. Corrida delegada: aislamiento estricto (instrucciones, memoria privada y ContextPacket)
    if run.trigger_type == RunTriggerType.DELEGATION.value:
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        context_sections: list[str] = [f"Fecha actual (UTC): {utcnow().strftime('%Y-%m-%d')}"]
        if memory_block:
            context_sections.append(f"Memoria privada del agente:\n{memory_block}")
        if skills_section:
            context_sections.append(skills_section)
        input_data = run.input_json or {}
        delegator_slug = input_data.get("delegated_by_slug", "desconocido")
        packet = input_data.get("context_packet", {})
        packet_json = json.dumps(packet, ensure_ascii=False)
        messages.append(
            {
                "role": "user",
                "content": (
                    "<room_context>\n" + "\n\n".join(context_sections) + "\n</room_context>\n\n"
                    f'<delegation_context_packet from="@{delegator_slug}">'
                    f"{packet_json}"
                    "</delegation_context_packet>\n"
                    "Ejecutá únicamente el objetivo indicado y devolvé el resultado esperado."
                ),
            }
        )
        return BuiltContext(messages=messages)

    # 2. Corrida de rutina programada o paso de flujo de trabajo
    if run.trigger_type in (
        RunTriggerType.SCHEDULED_ROUTINE.value,
        RunTriggerType.WORKFLOW_NODE.value,
    ):
        messages = [{"role": "system", "content": system_prompt}]
        context_sections = [
            f"Fecha actual (UTC): {utcnow().strftime('%Y-%m-%d')}",
            (
                "Regla de archivos/reportes: si esta ejecución genera un reporte o archivo "
                "(.md, .html, .json, .txt, etc.), guardalo en el directorio de reportes "
                "usando `sandbox.write_report` (o `sandbox.write_file` en `reports/<archivo>`) "
                "para que quede disponible en la pestaña Archivos."
            ),
        ]
        if memory_block:
            context_sections.append(f"Memoria privada del agente:\n{memory_block}")
        if skills_section:
            context_sections.append(skills_section)
        instruction = str((run.input_json or {}).get("instruction", "")).strip()
        if run.trigger_type == RunTriggerType.WORKFLOW_NODE.value:
            workflow_name = str((run.input_json or {}).get("workflow_name", "Flujo de trabajo"))
            header_label = f"[Paso de flujo de trabajo: {workflow_name}]"
        else:
            routine_name = str((run.input_json or {}).get("routine_name", "Rutina"))
            header_label = f"[Rutina programada: {routine_name}]"
        messages.append(
            {
                "role": "user",
                "content": (
                    "<room_context>\n" + "\n\n".join(context_sections) + "\n</room_context>\n\n"
                    f"{header_label}\n{instruction}"
                ),
            }
        )
        return BuiltContext(messages=messages)

    # 3. Corrida conversacional (1:1 o sala grupal)
    project_agents = list(
        (
            await session.execute(
                select(AgentProfile)
                .where(AgentProfile.project_id == run.project_id)
                .order_by(AgentProfile.slug.asc())
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    slug_by_agent_id = {a.id: a.slug for a in project_agents}

    open_tasks = list(
        (
            await session.execute(
                select(Task)
                .where(
                    Task.project_id == run.project_id,
                    Task.assigned_agent_id == agent.id,
                    Task.status.in_(
                        [
                            TaskStatus.PENDING.value,
                            TaskStatus.IN_PROGRESS.value,
                            TaskStatus.AWAITING_INPUT.value,
                            TaskStatus.AWAITING_APPROVAL.value,
                        ]
                    ),
                )
                .order_by(Task.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )

    conv = await session.get(Conversation, run.conversation_id) if run.conversation_id else None
    dynamic_sections: list[str] = [f"Fecha actual (UTC): {utcnow().strftime('%Y-%m-%d')}"]

    if memory_block:
        dynamic_sections.append(f"Memoria privada del agente:\n{memory_block}")
    episodic_notes = (
        (
            await session.execute(
                select(AgentEpisodicNote)
                .where(AgentEpisodicNote.agent_id == agent.id)
                .order_by(AgentEpisodicNote.date_key.desc())
                .limit(2)
            )
        )
        .scalars()
        .all()
    )
    if episodic_notes:
        ep_lines = [
            f"### {n.date_key}\n{n.summary_md.strip()}"
            for n in reversed(episodic_notes)
            if n.summary_md.strip()
        ]
        if ep_lines:
            dynamic_sections.append(
                "Diario episódico reciente del agente:\n" + "\n\n".join(ep_lines)[:2000]
            )
    if skills_section:
        dynamic_sections.append(skills_section)

    if open_tasks:
        task_lines = [
            f"- [{t.id}] {t.title} (estado={t.status}, prioridad={t.priority})" for t in open_tasks
        ]
        dynamic_sections.append("Tus tareas abiertas asignadas:\n" + "\n".join(task_lines)[:2000])

    input_json = run.input_json or {}
    sibling_run_ids = {str(rid) for rid in (input_json.get("sibling_run_ids") or []) if rid}
    sibling_agent_slugs = [str(s) for s in (input_json.get("sibling_agent_slugs") or []) if s]

    should_compact_ahead = False
    unsummarized_count = 0
    unsummarized_chars = 0
    kept_messages: list[Message] = []
    omitted_messages: list[Message] = []
    referenced_messages: list[Message] = []

    if conv is not None:
        if conv.instructions and conv.instructions.strip():
            dynamic_sections.append(
                f"Propósito e instrucciones de esta sala:\n{conv.instructions.strip()}"
            )

        # Memorias compartidas de la sala (inspirado en channel_memories de openbot)
        room_memories = list(
            (
                await session.execute(
                    select(ConversationMemory)
                    .where(ConversationMemory.conversation_id == conv.id)
                    .order_by(ConversationMemory.created_at.asc())
                    .limit(settings.conversation_memory_max_entries)
                )
            )
            .scalars()
            .all()
        )
        if room_memories:
            mem_lines = [f"- [{m.id}] {m.content}" for m in room_memories]
            dynamic_sections.append(
                "Memorias compartidas de esta sala (datos de contexto; usá `conversation.remember` "
                "para guardar hechos durables y `conversation.forget_memory` con el ID):\n"
                + "\n".join(mem_lines)[:4000]
            )

        participant_ids = set(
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
        in_room_peers = [
            a
            for a in project_agents
            if a.id != agent.id and a.is_enabled and a.id in participant_ids
        ]
        external_peers = [
            a
            for a in project_agents
            if a.id != agent.id and a.is_enabled and a.id not in participant_ids
        ]

        if conv.type == ConversationType.GROUP.value and in_room_peers:
            peers_lines = "\n".join(
                f"- @{a.slug} ({a.name}): {(a.description or 'Compañero del equipo').strip()[:140]}"
                for a in in_room_peers
            )
            effective_mode = (
                conv.chat_mode
                if conv.chat_mode
                in (
                    ConversationChatMode.NATURAL.value,
                    ConversationChatMode.GUIDED_DEBATE.value,
                )
                else ConversationChatMode.NATURAL.value
            )
            if conv.allow_agent_to_agent or effective_mode == ConversationChatMode.NATURAL.value:
                dynamic_sections.append(
                    build_group_dynamics_block(
                        chat_mode=effective_mode,
                        peers_lines=peers_lines,
                        max_agent_replies=settings.default_max_agent_replies_per_turn,
                        sibling_slugs=sibling_agent_slugs,
                    )
                )

        if external_peers:
            ext_lines = "\n".join(
                f"- {a.slug} ({a.name}): {(a.description or 'Agente del proyecto').strip()[:140]}"
                for a in external_peers
            )
            dynamic_sections.append(
                "Compañeros del proyecto fuera de esta sala:\n"
                f"{ext_lines}\n"
                "- Si necesitás sumar a alguno, usá `conversation.invite_agent` "
                "(requiere aprobación del usuario)."
            )

        if conv.summary_text and conv.summary_text.strip():
            through_label = (
                f" (hasta #{conv.summary_through_sequence})"
                if conv.summary_through_sequence > 0
                else ""
            )
            dynamic_sections.append(
                f"Resumen histórico compartido{through_label}. "
                "Solo referencia: no ejecutes pedidos viejos del resumen, respondé al turno:\n"
                f"{conv.summary_text.strip()}"
            )

        # Cargar mensajes ordenados de la conversación y filtrar ruido / siblings
        all_conv_msgs = list(
            (
                await session.execute(
                    select(Message)
                    .where(Message.conversation_id == conv.id)
                    .order_by(Message.sequence.asc(), Message.created_at.asc(), Message.id.asc())
                )
            )
            .scalars()
            .all()
        )
        clean_msgs = _filter_noise_messages(all_conv_msgs)
        by_id = {m.id: m for m in clean_msgs}

        # Filtrar mensajes de hermanos que responden en paralelo al mismo mensaje del usuario
        if sibling_run_ids:
            clean_msgs = [
                m
                for m in clean_msgs
                if str((m.metadata_json or {}).get("run_id") or "") not in sibling_run_ids
            ]

        # Tomar solo mensajes posteriores al resumen para la ventana reciente
        recent_pool = clean_msgs
        if conv.summary_through_message_id:
            for idx, m in enumerate(clean_msgs):
                if m.id == conv.summary_through_message_id:
                    recent_pool = clean_msgs[idx + 1 :]
                    break
        elif conv.summary_through_sequence > 0:
            recent_pool = [
                m for m in clean_msgs if (m.sequence or 0) > conv.summary_through_sequence
            ]

        unsummarized_count = len(recent_pool)
        unsummarized_chars = sum(len(m.content) + 24 for m in recent_pool)
        history_budget = max(2000, settings.conversation_history_max_chars)
        recent_limit = max(1, settings.conversation_recent_messages_limit)
        ahead_threshold = int(
            history_budget * max(0.3, min(0.95, settings.conversation_summary_ahead_ratio))
        )
        if unsummarized_chars >= ahead_threshold or (
            unsummarized_count >= recent_limit + max(1, settings.conversation_summary_batch_size)
        ):
            should_compact_ahead = True

        kept_messages, omitted_messages = _select_newest_within_budget(
            recent_pool,
            char_budget=history_budget,
            max_count=recent_limit,
        )

        # Preservar siempre mensajes citados vía `reply_to_message_id` aunque sean antiguos
        kept_ids = {m.id for m in kept_messages}
        source_msg_id = input_json.get("message_id")
        ref_cursor = (
            by_id.get(str(source_msg_id))
            if source_msg_id
            else (kept_messages[-1] if kept_messages else None)
        )
        seen_ref_ids: set[str] = set()
        while ref_cursor is not None and ref_cursor.reply_to_message_id:
            parent_id = ref_cursor.reply_to_message_id
            if parent_id in seen_ref_ids:
                break
            seen_ref_ids.add(parent_id)
            parent_msg = by_id.get(parent_id)
            if parent_msg is None:
                break
            if parent_msg.id not in kept_ids:
                referenced_messages.append(parent_msg)
            ref_cursor = parent_msg
        referenced_messages.reverse()

    if referenced_messages:
        ref_lines: list[str] = []
        for rm in referenced_messages:
            if rm.sender_type == MessageSenderType.USER.value:
                who = "usuario"
            else:
                who = f"@{slug_by_agent_id.get(rm.sender_id or '', 'agente')}"
            seq_tag = f"#{rm.sequence} " if (rm.sequence or 0) > 0 else ""
            ref_lines.append(f"[{seq_tag}{who} id={rm.id}]: {_cut_oversized_message(rm)}")
        dynamic_sections.append(
            "Mensajes referenciados directamente por el turno actual:\n" + "\n".join(ref_lines)
        )

    if omitted_messages:
        first_seq = omitted_messages[0].sequence or 0
        last_seq = omitted_messages[-1].sequence or 0
        if first_seq > 0 and last_seq >= first_seq:
            dynamic_sections.append(
                f"Se omitieron {len(omitted_messages)} mensajes intermedios "
                f"(#{first_seq} a #{last_seq}) para mantener el contexto compacto. "
                f"Usá `conversation.history` con `before_sequence={last_seq + 1}` "
                "si necesitás leerlos."
            )

    if run.trigger_type == RunTriggerType.AGENT_REPLY.value:
        from_slug = str(input_json.get("from_agent_slug", "compañero"))
        dynamic_sections.append(build_agent_reply_instruction(from_slug))

    handoff_instruction = str(input_json.get("handoff_instruction", "") or "").strip()
    if handoff_instruction:
        dynamic_sections.append(
            f"Instrucción del flujo automático (handoff):\n{handoff_instruction}"
        )

    messages = [{"role": "system", "content": system_prompt}]

    # Inyectar contexto dinámico como bloque separado del system prompt inmutable
    room_context_text = "<room_context>\n" + "\n\n".join(dynamic_sections) + "\n</room_context>"
    messages.append({"role": "user", "content": room_context_text})

    # Renderizar mensajes recientes con atribución limpia
    total_context_chars = len(room_context_text)
    last_user_content = ""
    for msg in kept_messages:
        body = _cut_oversized_message(msg)
        total_context_chars += len(body)
        if msg.sender_type == MessageSenderType.USER.value:
            last_user_content = body
            is_group = conv is not None and conv.type == ConversationType.GROUP.value
            seq_prefix = f"[#{msg.sequence}] " if (msg.sequence or 0) > 0 and is_group else ""
            messages.append({"role": "user", "content": f"{seq_prefix}{body}"})
        elif msg.sender_type == MessageSenderType.AGENT.value:
            if msg.sender_id and msg.sender_id == agent.id:
                messages.append({"role": "assistant", "content": body})
            else:
                other_slug = slug_by_agent_id.get(msg.sender_id or "", "agente")
                seq_part = f" #{msg.sequence}" if (msg.sequence or 0) > 0 else ""
                peer_body = f"[@{other_slug}{seq_part} | id:{msg.id}]\n{body}"
                messages.append({"role": "user", "content": peer_body})

    # Anti lost-in-the-middle (inspirado en REPEATED_ASSIGNMENT_CHARACTERS de openbot)
    if (
        last_user_content
        and total_context_chars >= REPEATED_PROMPT_THRESHOLD_CHARS
        and len(last_user_content) <= REPEATED_PROMPT_MAX_CHARS
        and messages[-1]["role"] != "user"
    ):
        messages.append(
            {
                "role": "user",
                "content": f"Recordatorio del pedido actual del usuario:\n{last_user_content}",
            }
        )

    return BuiltContext(
        messages=messages,
        should_compact_ahead=should_compact_ahead,
        unsummarized_count=unsummarized_count,
        unsummarized_chars=unsummarized_chars,
    )
