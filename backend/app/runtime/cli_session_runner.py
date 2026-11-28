from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import generate_uuidv7
from app.domain.enums import (
    MessageSenderType,
    MessageType,
    RiskLevel,
    RunStatus,
    RunTriggerType,
    ToolExecutionStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    AgentWorktree,
    ExecutionEvent,
    Message,
    Project,
    ProviderConnection,
    ProviderSession,
    ToolExecution,
)
from app.infrastructure.git.repo_manager import inspect_worktree_diff, summarize_worktree_changes
from app.infrastructure.llm.opencode_cli import (
    OpenCodeCliAdapter,
    OpenCodeCliError,
    compact_cli_output,
)
from app.infrastructure.notifications.push import notify_project_owner_push
from app.infrastructure.realtime.bus import RealtimeBus
from app.runtime.context_builder import build_agent_context
from app.runtime.delta_buffer import DeltaBuffer

logger = logging.getLogger(__name__)


async def _resolve_cli_workspace(
    session: AsyncSession,
    *,
    project_id: str,
    agent_id: str,
    default_sandbox_root: Path,
) -> Path:
    active_wt = (
        await session.execute(
            select(AgentWorktree)
            .where(
                AgentWorktree.project_id == project_id,
                AgentWorktree.agent_id == agent_id,
                AgentWorktree.status == "active",
            )
            .order_by(AgentWorktree.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if active_wt is not None and Path(active_wt.worktree_path).exists():
        return Path(active_wt.worktree_path)

    project = await session.get(Project, project_id)
    if project is not None and project.git_local_path and Path(project.git_local_path).exists():
        return Path(project.git_local_path)

    return default_sandbox_root.resolve()


async def _build_initial_cli_prompt(
    session: AsyncSession,
    *,
    agent: AgentProfile,
    run: AgentRun,
    settings: Settings,
) -> tuple[str, int]:
    built = await build_agent_context(
        session, agent=agent, run=run, settings=settings, has_lazy_catalog=False
    )
    sections: list[str] = []
    for msg in built.messages:
        role = str(msg.get("role", "user"))
        content = str(msg.get("content", "")).strip()
        if not content:
            continue
        if role == "system":
            sections.append(f"[INSTRUCCIONES DE IDENTIDAD Y ESTILO]\n{content}")
        elif role == "assistant":
            sections.append(f"[TU MENSAJE ANTERIOR]\n{content}")
        else:
            sections.append(content)

    sections.append(
        "[REGLA DE RESPUESTA CONCISA]\n"
        "Respondé de forma breve y clara en el chat. No pegues archivos completos, logs largos "
        "ni diffs gigantes (el usuario ya puede ver el diff completo en el worktree/Activity)."
    )

    latest_seq = 0
    if run.conversation_id:
        latest_seq = int(
            (
                await session.execute(
                    select(func.coalesce(func.max(Message.sequence), 0)).where(
                        Message.conversation_id == run.conversation_id
                    )
                )
            ).scalar_one()
        )
    return "\n\n".join(sections), latest_seq


async def _build_delta_cli_prompt(
    session: AsyncSession,
    *,
    agent: AgentProfile,
    run: AgentRun,
    through_sequence: int,
    max_total_chars: int = 6000,
) -> tuple[str, int]:
    """Construye el prompt incremental con solo los mensajes posteriores a `through_sequence`."""
    if not run.conversation_id:
        user_text = str((run.input_json or {}).get("instruction") or "Continuá la tarea.")
        return compact_cli_output(user_text, max_chars=max_total_chars), through_sequence

    input_json = run.input_json or {}
    sibling_run_ids = set(input_json.get("sibling_run_ids") or [])
    agents = (
        await session.execute(
            select(AgentProfile).where(AgentProfile.project_id == run.project_id)
        )
    ).scalars().all()
    slug_by_id = {a.id: a.slug for a in agents}

    new_msgs = (
        await session.execute(
            select(Message)
            .where(
                Message.conversation_id == run.conversation_id,
                Message.sequence > through_sequence,
                Message.message_type != MessageType.PROGRESS_ACK.value,
                Message.sender_type != MessageSenderType.SYSTEM.value,
            )
            .order_by(Message.sequence.asc(), Message.created_at.asc())
        )
    ).scalars().all()

    lines: list[str] = ["Mensajes nuevos en la sala desde tu última intervención:"]
    max_seq = through_sequence
    per_msg_cap = max(800, min(2000, max_total_chars // 2))
    for m in new_msgs:
        if (m.sequence or 0) > max_seq:
            max_seq = m.sequence or 0
        m_run_id = (m.metadata_json or {}).get("run_id")
        if m_run_id and m_run_id in sibling_run_ids:
            continue
        if m.sender_type == MessageSenderType.AGENT.value and m.sender_id == agent.id:
            continue
        msg_body = compact_cli_output(
            m.content.strip(), max_chars=per_msg_cap, max_block_chars=1200
        )
        if m.sender_type == MessageSenderType.USER.value:
            lines.append(f"[usuario #{m.sequence}]: {msg_body}")
        else:
            peer_slug = slug_by_id.get(m.sender_id or "", "agente")
            lines.append(f"[@{peer_slug} #{m.sequence}]: {msg_body}")

    handoff_inst = str(input_json.get("handoff_instruction") or "").strip()
    if handoff_inst:
        lines.append(f"\nInstrucción del flujo automático:\n{handoff_inst}")

    if len(lines) == 1:
        lines.append("Respondé al último pedido del usuario en la sala.")

    joined = "\n\n".join(lines)
    if len(joined) > max_total_chars:
        joined = compact_cli_output(joined, max_chars=max_total_chars, max_block_chars=1200)
    return joined, max_seq


async def execute_opencode_cli_run(
    session: AsyncSession,
    *,
    run: AgentRun,
    agent: AgentProfile,
    provider: ProviderConnection,
    api_key: str | None,
    settings: Settings,
    realtime_bus: RealtimeBus | None,
    cli_adapter: OpenCodeCliAdapter | None = None,
    emit_event: Any,
    next_sequence_fn: Any,
) -> AgentRun:
    """Ejecuta un `AgentRun` completo usando una sesión persistente de OpenCode CLI."""
    adapter = cli_adapter or OpenCodeCliAdapter()
    workspace_path = await _resolve_cli_workspace(
        session,
        project_id=run.project_id,
        agent_id=agent.id,
        default_sandbox_root=settings.sandbox_root,
    )
    selected_model = agent.model_id or "default"

    prov_session: ProviderSession | None = None
    if run.conversation_id:
        prov_session = (
            await session.execute(
                select(ProviderSession).where(
                    ProviderSession.conversation_id == run.conversation_id,
                    ProviderSession.agent_id == agent.id,
                    ProviderSession.provider_type == "opencode_cli",
                )
            )
        ).scalar_one_or_none()

    can_resume = bool(
        prov_session is not None
        and prov_session.external_session_id
        and prov_session.status == "active"
        and (prov_session.workspace_path or "") == str(workspace_path)
        and (prov_session.model_id or "") == selected_model
    )

    if can_resume and prov_session is not None:
        prompt, latest_seq = await _build_delta_cli_prompt(
            session,
            agent=agent,
            run=run,
            through_sequence=prov_session.through_sequence,
            max_total_chars=settings.opencode_cli_max_delta_prompt_chars,
        )
        ext_sid = prov_session.external_session_id
    else:
        prompt, latest_seq = await _build_initial_cli_prompt(
            session, agent=agent, run=run, settings=settings
        )
        ext_sid = None

    stream_msg_id = generate_uuidv7()
    delta_buffer: DeltaBuffer | None = None
    if realtime_bus is not None and run.conversation_id:
        delta_buffer = DeltaBuffer(
            bus=realtime_bus,
            project_id=run.project_id,
            conversation_id=run.conversation_id,
            run_id=run.id,
            message_id=stream_msg_id,
            agent_id=agent.id,
            flush_interval_ms=settings.delta_flush_interval_ms,
        )

    async def _on_delta(chunk: str) -> None:
        if delta_buffer is not None:
            await delta_buffer.push(chunk)

    try:
        try:
            cli_result = await adapter.run_turn(
                prompt=prompt,
                cwd=workspace_path,
                provider_name=provider.name,
                base_url=provider.base_url,
                api_key=api_key,
                model_id=selected_model,
                external_session_id=ext_sid,
                conversation_id=run.conversation_id,
                on_text_delta=_on_delta if delta_buffer is not None else None,
            )
        except OpenCodeCliError:
            if not ext_sid:
                raise
            # Si falló el resume de sesión previa, reintentar limpio con contexto completo
            logger.warning("Fallo al reanudar sesión CLI %s; reiniciando sesión nueva", ext_sid)
            prompt, latest_seq = await _build_initial_cli_prompt(
                session, agent=agent, run=run, settings=settings
            )
            cli_result = await adapter.run_turn(
                prompt=prompt,
                cwd=workspace_path,
                provider_name=provider.name,
                base_url=provider.base_url,
                api_key=api_key,
                model_id=selected_model,
                external_session_id=None,
                conversation_id=run.conversation_id,
                on_text_delta=_on_delta if delta_buffer is not None else None,
            )
    except Exception as exc:
        if delta_buffer is not None:
            await delta_buffer.close()
        run.status = RunStatus.FAILED.value
        run.error_message = str(exc)[:1000]
        run.finished_at = utcnow()
        await emit_event(session, run, "run_failed", {"error": run.error_message})
        await session.commit()
        return run

    if delta_buffer is not None:
        await delta_buffer.close()

    run.step_count = max(1, len(cli_result.tool_events) + 1)
    run.input_tokens += cli_result.input_tokens
    run.output_tokens += cli_result.output_tokens
    run.cached_input_tokens += cli_result.cached_input_tokens
    run.reasoning_tokens += cli_result.reasoning_tokens
    if run.ttft_ms is None and cli_result.ttft_ms is not None:
        run.ttft_ms = cli_result.ttft_ms
    run.model_id = cli_result.model_id or selected_model
    run.provider_name = "opencode_cli"

    for idx, tev in enumerate(cli_result.tool_events, start=1):
        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="opencode_cli",
                action_name=tev.tool_name[:120],
                idempotency_key=f"{run.id}:cli:{idx}:{tev.tool_name[:40]}",
                risk_level=RiskLevel.MEDIUM.value,
                status=(
                    ToolExecutionStatus.SUCCEEDED.value
                    if tev.status in ("completed", "succeeded", "ok")
                    else ToolExecutionStatus.FAILED.value
                ),
                redacted_args_json=tev.arguments,
                result_json={"output": tev.output[: settings.opencode_cli_max_tool_output_chars]},
                duration_ms=tev.duration_ms,
            )
        )

    final_text = compact_cli_output(
        cli_result.content,
        max_chars=settings.opencode_cli_max_chat_chars,
        max_block_chars=settings.opencode_cli_max_diff_block_chars,
    )
    run.result_text = final_text
    run.status = RunStatus.COMPLETED.value
    run.finished_at = utcnow()

    result_msg: Message | None = None
    if (
        final_text
        and run.conversation_id
        and run.trigger_type != RunTriggerType.DELEGATION.value
    ):
        msg_seq = await next_sequence_fn(session, run.conversation_id)
        latest_seq = max(latest_seq, msg_seq)
        result_msg = Message(
            id=stream_msg_id,
            conversation_id=run.conversation_id,
            sequence=msg_seq,
            sender_type=MessageSenderType.AGENT.value,
            sender_id=agent.id,
            message_type=MessageType.RESULT.value,
            content=final_text,
            metadata_json={
                "run_id": run.id,
                "model_id": run.model_id,
                "provider_name": "opencode_cli",
                "external_session_id": cli_result.external_session_id,
                "streaming": False,
            },
        )
        session.add(result_msg)
        await session.flush()

    if run.conversation_id:
        if prov_session is None:
            prov_session = ProviderSession(
                project_id=run.project_id,
                conversation_id=run.conversation_id,
                agent_id=agent.id,
                provider_type="opencode_cli",
                external_session_id=cli_result.external_session_id,
                through_sequence=latest_seq,
                model_id=selected_model,
                workspace_path=str(workspace_path),
                status="active",
            )
            session.add(prov_session)
        else:
            prov_session.external_session_id = (
                cli_result.external_session_id or prov_session.external_session_id
            )
            prov_session.through_sequence = max(prov_session.through_sequence, latest_seq)
            prov_session.model_id = selected_model
            prov_session.workspace_path = str(workspace_path)
            prov_session.status = "active"

    await emit_event(
        session,
        run,
        "run_completed",
        {
            "steps": run.step_count,
            "message_id": result_msg.id if result_msg else None,
            "conversation_id": run.conversation_id,
            "provider_name": "opencode_cli",
            "external_session_id": cli_result.external_session_id,
        },
    )
    await session.commit()

    # Resumen automático del worktree si el CLI modificó archivos
    active_wt = (
        await session.execute(
            select(AgentWorktree)
            .where(
                AgentWorktree.project_id == run.project_id,
                AgentWorktree.agent_id == agent.id,
                AgentWorktree.status == "active",
            )
            .order_by(AgentWorktree.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if active_wt is not None and Path(active_wt.worktree_path).exists():
        diff_info = await inspect_worktree_diff(
            worktree_path=Path(active_wt.worktree_path),
            branch_name=active_wt.branch_name,
            base_branch=active_wt.base_branch,
        )
        if diff_info.has_changes:
            summary_txt = await summarize_worktree_changes(
                diff_info=diff_info,
                agent_slug=agent.slug,
            )
            active_wt.change_summary = summary_txt
            active_wt.diff_stat = diff_info.diff_stat
            active_wt.files_changed_json = diff_info.files_changed
            active_wt.run_id = run.id
            session.add(
                ExecutionEvent(
                    project_id=run.project_id,
                    run_id=run.id,
                    event_type="worktree_summary_ready",
                    payload_json={
                        "worktree_id": active_wt.id,
                        "branch_name": active_wt.branch_name,
                        "files_changed": diff_info.files_changed[:20],
                    },
                )
            )
            await notify_project_owner_push(
                session,
                project_id=run.project_id,
                title=f"Cambios listos de @{agent.slug} (OpenCode CLI)",
                body=summary_txt[:200],
                data={"type": "worktree_summary", "project_id": run.project_id},
            )
            await session.commit()

    if result_msg is not None:
        from app.runtime.agent_chat_service import process_agent_message_handoff

        await process_agent_message_handoff(
            session,
            source_run=run,
            source_agent=agent,
            message=result_msg,
            settings=settings,
        )
        await session.commit()

    return run
