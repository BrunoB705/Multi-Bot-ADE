from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import (
    canonical_args_sha256,
    generate_uuidv7,
    redact_structure,
    redact_text,
)
from app.domain.enums import (
    ACP_PROVIDER_TYPES,
    ANTIGRAVITY_ACP_PROVIDER_TYPE,
    CLAUDE_CODE_CLI_PROVIDER_TYPE,
    CLI_PROVIDER_TYPES,
    CODEX_CLI_PROVIDER_TYPE,
    GEMINI_ACP_PROVIDER_TYPE,
    ApprovalStatus,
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
    Approval,
    Message,
    Project,
    ProviderConnection,
    ProviderSession,
    ToolExecution,
)
from app.infrastructure.git.repo_manager import inspect_worktree_diff, summarize_worktree_changes
from app.infrastructure.git.worktree_service import (
    ensure_active_agent_worktree,
    get_active_agent_worktree,
)
from app.infrastructure.llm.claude_code_cli import ClaudeCodeCliAdapter
from app.infrastructure.llm.codex_cli import CodexCliAdapter
from app.infrastructure.llm.gemini_acp import AcpPermissionRequest, GeminiAcpAdapter
from app.infrastructure.llm.opencode_cli import (
    OpenCodeCliAdapter,
    OpenCodeCliCancelledError,
    OpenCodeCliError,
    OpenCodeToolEvent,
    compact_cli_output,
)
from app.infrastructure.notifications.push import notify_project_owner_push
from app.infrastructure.realtime.bus import RealtimeBus
from app.runtime.acp_permissions import (
    AcpPermissionDecision,
    decide_acp_permission,
    decide_sandbox_acp_permission,
    resolve_acp_permission_mode,
)
from app.runtime.context_builder import build_agent_context, format_message_attachments
from app.runtime.delta_buffer import DeltaBuffer
from app.runtime.scheduler import finalize_routine_execution

logger = logging.getLogger(__name__)


async def _resolve_cli_workspace(
    session: AsyncSession,
    *,
    project_id: str,
    agent: AgentProfile,
    conversation_id: str | None,
    default_sandbox_root: Path,
) -> tuple[Path, AgentWorktree | None]:
    project = await session.get(Project, project_id)
    active_wt = await ensure_active_agent_worktree(
        session,
        project=project,
        agent=agent,
        sandbox_root=default_sandbox_root,
        conversation_id=conversation_id,
        only_for_coding_roles=True,
    )
    if active_wt is not None and Path(active_wt.worktree_path).exists():
        return Path(active_wt.worktree_path), active_wt

    if project is not None and project.git_local_path and Path(project.git_local_path).exists():
        return Path(project.git_local_path), None

    return default_sandbox_root.resolve(), None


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

    if run.trigger_type == RunTriggerType.SCHEDULED_ROUTINE.value:
        reports_dir = (settings.sandbox_root / "reports").resolve()
        sections.append(
            "[DIRECTORIO DE REPORTES]\n"
            "Si esta rutina genera un reporte o archivo (.md, .html, .json, .txt, etc.), "
            f"guardalo dentro de: {reports_dir}"
        )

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
    reports_dir: Path | None = None,
) -> tuple[str, int]:
    """Construye el prompt incremental con solo los mensajes posteriores a `through_sequence`."""
    if not run.conversation_id:
        user_text = str((run.input_json or {}).get("instruction") or "Continuá la tarea.")
        return compact_cli_output(user_text, max_chars=max_total_chars), through_sequence

    input_json = run.input_json or {}
    sibling_run_ids = set(input_json.get("sibling_run_ids") or [])
    agents = (
        (
            await session.execute(
                select(AgentProfile).where(AgentProfile.project_id == run.project_id)
            )
        )
        .scalars()
        .all()
    )
    slug_by_id = {a.id: a.slug for a in agents}

    new_msgs = (
        (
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
        )
        .scalars()
        .all()
    )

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
            m.content.strip() + format_message_attachments(m),
            max_chars=per_msg_cap,
            max_block_chars=1200,
        )
        if m.sender_type == MessageSenderType.USER.value:
            lines.append(f"[usuario #{m.sequence}]: {msg_body}")
        else:
            peer_slug = slug_by_id.get(m.sender_id or "", "agente")
            lines.append(f"[@{peer_slug} #{m.sequence}]: {msg_body}")

    handoff_inst = str(input_json.get("handoff_instruction") or "").strip()
    if handoff_inst:
        lines.append(f"\nInstrucción del flujo automático:\n{handoff_inst}")

    if run.trigger_type in (
        RunTriggerType.SCHEDULED_ROUTINE.value,
        RunTriggerType.WORKFLOW_NODE.value,
    ):
        inst = str(input_json.get("instruction") or "").strip()
        if run.trigger_type == RunTriggerType.WORKFLOW_NODE.value:
            wf_name = str(input_json.get("workflow_name") or "Flujo de trabajo")
            if inst:
                lines.append(f"[Paso de flujo de trabajo: {wf_name}]\n{inst}")
        else:
            routine_name = str(input_json.get("routine_name") or "Rutina")
            if inst:
                lines.append(f"[Rutina programada: {routine_name}]\n{inst}")
        if reports_dir is not None:
            lines.append(
                "Si esta ejecución genera un reporte o archivo (.md, .html, etc.), "
                f"guardalo en: {reports_dir}"
            )

    if len(lines) == 1:
        lines.append("Respondé al último pedido del usuario en la sala.")

    joined = "\n\n".join(lines)
    if len(joined) > max_total_chars:
        joined = compact_cli_output(joined, max_chars=max_total_chars, max_block_chars=1200)
    return joined, max_seq


async def _is_run_cancel_requested(session: AsyncSession, run_id: str) -> bool:
    """Consulta en BD si el usuario solicitó cancelar o detener esta corrida."""
    # En SQLite una transacción abierta mantiene un snapshot de lectura; si no hay
    # cambios pendientes en la sesión, commit() refresca la vista sin efectos secundarios.
    if not session.new and not session.dirty and not session.deleted:
        await session.commit()
    row = (
        await session.execute(
            select(AgentRun.cancel_requested_at, AgentRun.status).where(AgentRun.id == run_id)
        )
    ).one_or_none()
    if row is None:
        return False
    cancel_at, run_status = row
    return cancel_at is not None or run_status == RunStatus.CANCELLED.value


async def execute_cli_provider_run(
    session: AsyncSession,
    *,
    run: AgentRun,
    agent: AgentProfile,
    provider: ProviderConnection,
    api_key: str | None,
    settings: Settings,
    realtime_bus: RealtimeBus | None,
    cli_adapter: Any | None = None,
    gemini_adapter: Any | None = None,
    claude_code_adapter: Any | None = None,
    codex_adapter: Any | None = None,
    emit_event: Any,
    next_sequence_fn: Any,
    notify_parent_fn: Any | None = None,
    workspace_override: Path | None = None,
    model_override: str | None = None,
    reasoning_effort_override: str | None = None,
    prompt_override: str | None = None,
    fallback_prompt_override: str | None = None,
    external_session_id_override: str | None = None,
    auto_approve_in_workspace: bool = False,
    on_live_tool_step: Callable[[OpenCodeToolEvent], Awaitable[None]] | None = None,
    on_live_text_delta: Callable[[str], Awaitable[None]] | None = None,
) -> AgentRun:
    """Ejecuta un `AgentRun` con un motor CLI persistente (OpenCode, Gemini, Claude o Codex)."""
    provider_type = (
        provider.provider_type if provider.provider_type in CLI_PROVIDER_TYPES else "opencode_cli"
    )
    is_acp = provider_type in ACP_PROVIDER_TYPES
    is_antigravity = provider_type == ANTIGRAVITY_ACP_PROVIDER_TYPE
    is_claude_code = provider_type == CLAUDE_CODE_CLI_PROVIDER_TYPE
    is_codex = provider_type == CODEX_CLI_PROVIDER_TYPE
    if is_antigravity:
        provider_label = "Antigravity CLI"
    elif provider_type == GEMINI_ACP_PROVIDER_TYPE:
        provider_label = "Gemini CLI"
    elif is_claude_code:
        provider_label = "Claude Code CLI"
    elif is_codex:
        provider_label = "Codex CLI"
    else:
        provider_label = "OpenCode CLI"
    adapter: Any
    if is_antigravity:
        adapter = gemini_adapter or GeminiAcpAdapter(
            binary_path=settings.antigravity_cli_binary or None,
            acp_flag=settings.antigravity_acp_subcommand,
            cli_model_flag=False,
            set_model_via_rpc=True,
            provider_label=provider_label,
        )
    elif is_acp:
        adapter = gemini_adapter or GeminiAcpAdapter(
            binary_path=settings.gemini_cli_binary or None,
            acp_flag=settings.gemini_acp_flag,
        )
    elif is_claude_code:
        adapter = claude_code_adapter or ClaudeCodeCliAdapter(
            binary_path=settings.claude_code_cli_binary or None,
        )
    elif is_codex:
        adapter = codex_adapter or CodexCliAdapter(
            binary_path=settings.codex_cli_binary or None,
        )
    else:
        adapter = cli_adapter or OpenCodeCliAdapter()
    if workspace_override is not None:
        workspace_path = workspace_override.resolve()
        active_wt = None
    else:
        workspace_path, active_wt = await _resolve_cli_workspace(
            session,
            project_id=run.project_id,
            agent=agent,
            conversation_id=run.conversation_id,
            default_sandbox_root=settings.sandbox_root,
        )
    raw_model_override = (
        model_override
        if model_override is not None
        else (run.input_json or {}).get("model_override")
    )
    selected_model = (
        raw_model_override.strip()
        if isinstance(raw_model_override, str) and raw_model_override.strip()
        else (agent.model_id or "default")
    )
    raw_effort = (
        reasoning_effort_override
        if reasoning_effort_override is not None
        else (run.input_json or {}).get("reasoning_effort")
        or (agent.config_json or {}).get("reasoning_effort")
    )
    reasoning_effort: str | None = None
    if isinstance(raw_effort, str):
        cleaned_effort = raw_effort.strip().lower()
        if cleaned_effort and cleaned_effort != "default":
            reasoning_effort = cleaned_effort

    if await _is_run_cancel_requested(session, run.id):
        run.status = RunStatus.CANCELLED.value
        run.finished_at = utcnow()
        await emit_event(
            session,
            run,
            "run_cancelled",
            {"provider_name": provider_type, "stage": "before_cli_start"},
        )
        await finalize_routine_execution(session, run)
        if notify_parent_fn is not None:
            await notify_parent_fn(session, run, agent.slug)
        await session.commit()
        return run

    prov_session: ProviderSession | None = None
    if prompt_override is not None:
        prompt = prompt_override
        latest_seq = 0
        ext_sid = (
            external_session_id_override.strip()
            if isinstance(external_session_id_override, str)
            and external_session_id_override.strip()
            else None
        )
    else:
        if run.conversation_id:
            prov_session = (
                await session.execute(
                    select(ProviderSession).where(
                        ProviderSession.conversation_id == run.conversation_id,
                        ProviderSession.agent_id == agent.id,
                        ProviderSession.provider_type == provider_type,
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
                reports_dir=(settings.sandbox_root / "reports").resolve(),
            )
            ext_sid = prov_session.external_session_id
        else:
            prompt, latest_seq = await _build_initial_cli_prompt(
                session, agent=agent, run=run, settings=settings
            )
            ext_sid = None

    # Confirmar worktree recién creado (si corresponde) y cerrar lectura antes de lanzar el CLI
    await session.commit()

    stream_msg_id = generate_uuidv7()
    delta_buffer: DeltaBuffer | None = None
    if (
        realtime_bus is not None
        and run.conversation_id
        and run.trigger_type != RunTriggerType.DELEGATION.value
    ):
        delta_buffer = DeltaBuffer(
            bus=realtime_bus,
            project_id=run.project_id,
            conversation_id=run.conversation_id,
            run_id=run.id,
            message_id=stream_msg_id,
            agent_id=agent.id,
            flush_interval_ms=settings.delta_flush_interval_ms,
            persist_interval_ms=settings.delta_persist_interval_ms,
        )

    async def _on_delta(chunk: str) -> None:
        if delta_buffer is not None:
            await delta_buffer.push(chunk)
        if on_live_text_delta is not None and chunk:
            await on_live_text_delta(chunk)

    persisted_tool_count = 0

    async def _persist_tool_event(tev: OpenCodeToolEvent) -> None:
        nonlocal persisted_tool_count
        persisted_tool_count += 1
        idx = persisted_tool_count
        tool_status = (
            ToolExecutionStatus.SUCCEEDED.value
            if tev.status in ("completed", "succeeded", "ok")
            else ToolExecutionStatus.FAILED.value
        )
        safe_args = redact_structure(tev.arguments)
        safe_out = redact_text(tev.output[: settings.opencode_cli_max_tool_output_chars])
        te = ToolExecution(
            project_id=run.project_id,
            run_id=run.id,
            agent_id=agent.id,
            tool_name=provider_type,
            action_name=tev.tool_name[:120],
            idempotency_key=f"{run.id}:cli:{idx}:{tev.tool_name[:40]}",
            risk_level=RiskLevel.MEDIUM.value,
            status=tool_status,
            redacted_args_json=safe_args if isinstance(safe_args, dict) else {},
            result_json={"output": safe_out},
            duration_ms=tev.duration_ms,
        )
        session.add(te)
        await session.flush()

        from app.infrastructure.observability import emit_tool_completed

        emit_tool_completed(
            session_id=str(run.conversation_id or run.id),
            tool_name=tev.tool_name,
            status="ok" if tool_status == ToolExecutionStatus.SUCCEEDED.value else "error",
            duration_ms=tev.duration_ms,
            agent=agent.name,
        )
        await emit_event(
            session,
            run,
            "tool_call_completed",
            {
                "tool_execution_id": te.id,
                "tool": f"{provider_type}.{tev.tool_name[:120]}",
                "status": tool_status,
                "duration_ms": tev.duration_ms,
            },
        )
        if on_live_tool_step is not None:
            await on_live_tool_step(tev)
        await session.commit()

    async def _should_cancel() -> bool:
        return await _is_run_cancel_requested(session, run.id)

    permission_mode = resolve_acp_permission_mode(agent.config_json)

    async def _handle_acp_permission(req: AcpPermissionRequest) -> str:
        if auto_approve_in_workspace:
            decision, risk, reason = decide_sandbox_acp_permission(
                req, workspace_root=workspace_path
            )
            effective_mode = "sandbox_auto"
        else:
            decision, risk, reason = decide_acp_permission(
                req, workspace_root=workspace_path, mode=permission_mode
            )
            effective_mode = permission_mode
        await emit_event(
            session,
            run,
            "acp_permission_evaluated",
            {
                "kind": req.kind,
                "title": req.title[:200],
                "decision": decision.value,
                "risk_level": risk.value,
                "reason": reason,
                "mode": effective_mode,
            },
        )
        if decision != AcpPermissionDecision.ASK:
            await session.commit()
            return "allow" if decision == AcpPermissionDecision.ALLOW else "reject"
        return await _wait_for_inline_approval(
            session,
            run=run,
            agent=agent,
            req=req,
            risk=risk,
            reason=reason,
            settings=settings,
            emit_event=emit_event,
            should_cancel=_should_cancel,
            provider_type=provider_type,
            provider_label=provider_label,
        )

    async def _invoke_cli_turn(
        *,
        turn_prompt: str,
        turn_ext_sid: str | None,
    ) -> Any:
        extra_kwargs: dict[str, Any] = {}
        if is_acp:
            extra_kwargs["permission_handler"] = _handle_acp_permission
            extra_kwargs["timeout_seconds"] = settings.gemini_acp_turn_timeout_seconds
        elif is_claude_code:
            extra_kwargs["permission_mode"] = (
                "acceptEdits"
                if auto_approve_in_workspace
                else ("plan" if permission_mode == "strict" else "acceptEdits")
            )
        elif not is_codex:
            extra_kwargs["timeout_seconds"] = settings.opencode_cli_turn_timeout_seconds
        return await adapter.run_turn(
            prompt=turn_prompt,
            cwd=workspace_path,
            provider_name=provider.name,
            base_url=provider.base_url,
            api_key=api_key,
            model_id=selected_model,
            external_session_id=turn_ext_sid,
            conversation_id=run.conversation_id,
            reasoning_effort=reasoning_effort,
            should_cancel=_should_cancel,
            on_text_delta=(
                _on_delta if (delta_buffer is not None or on_live_text_delta is not None) else None
            ),
            on_tool_event=_persist_tool_event,
            **extra_kwargs,
        )

    try:
        try:
            cli_result = await _invoke_cli_turn(turn_prompt=prompt, turn_ext_sid=ext_sid)
        except OpenCodeCliCancelledError:
            raise
        except OpenCodeCliError:
            if not ext_sid or await _should_cancel():
                raise
            # Si falló el resume de sesión previa, reintentar limpio con contexto completo
            logger.warning("Fallo al reanudar sesión CLI %s; reiniciando sesión nueva", ext_sid)
            if prompt_override is None:
                prompt, latest_seq = await _build_initial_cli_prompt(
                    session, agent=agent, run=run, settings=settings
                )
            elif fallback_prompt_override is not None:
                prompt = fallback_prompt_override
            cli_result = await _invoke_cli_turn(turn_prompt=prompt, turn_ext_sid=None)
    except OpenCodeCliCancelledError:
        if delta_buffer is not None:
            await delta_buffer.close()
        run.status = RunStatus.CANCELLED.value
        run.error_message = None
        run.finished_at = utcnow()
        run.step_count = max(run.step_count, persisted_tool_count)
        run.provider_name = provider_type
        await emit_event(
            session,
            run,
            "run_cancelled",
            {
                "provider_name": provider_type,
                "reason": "user_cancelled",
                "tool_events_recorded": persisted_tool_count,
            },
        )
        await finalize_routine_execution(session, run)
        if notify_parent_fn is not None:
            await notify_parent_fn(session, run, agent.slug)
        await session.commit()
        return run
    except Exception as exc:
        if delta_buffer is not None:
            await delta_buffer.close()
        run.status = RunStatus.FAILED.value
        run.error_message = redact_text(str(exc))[:1000]
        run.finished_at = utcnow()
        run.provider_name = provider_type
        await emit_event(session, run, "run_failed", {"error": run.error_message})
        await finalize_routine_execution(session, run)
        if notify_parent_fn is not None:
            await notify_parent_fn(session, run, agent.slug)
        await session.commit()
        return run

    if delta_buffer is not None:
        await delta_buffer.close()

    # Si un adaptador fake/custom devolvió tool_events sin invocar `on_tool_event`,
    # persistimos los eventos faltantes aquí para mantener paridad en Activity.
    if persisted_tool_count < len(cli_result.tool_events):
        for tev in cli_result.tool_events[persisted_tool_count:]:
            await _persist_tool_event(tev)

    run.step_count = max(1, len(cli_result.tool_events) + 1)
    run.input_tokens += cli_result.input_tokens
    run.output_tokens += cli_result.output_tokens
    run.cached_input_tokens += cli_result.cached_input_tokens
    run.reasoning_tokens += cli_result.reasoning_tokens
    if run.ttft_ms is None and cli_result.ttft_ms is not None:
        run.ttft_ms = cli_result.ttft_ms
    run.model_id = cli_result.model_id or selected_model
    run.provider_name = provider_type

    final_text = compact_cli_output(
        cli_result.content,
        max_chars=settings.opencode_cli_max_chat_chars,
        max_block_chars=settings.opencode_cli_max_diff_block_chars,
    )
    run.result_text = final_text
    run.status = RunStatus.COMPLETED.value
    run.finished_at = utcnow()
    if run.trigger_type == RunTriggerType.WORKFLOW_NODE.value:
        run.checkpoint_json = {
            **(run.checkpoint_json or {}),
            "final_text": final_text,
        }
    if cli_result.external_session_id:
        run.checkpoint_json = {
            **(run.checkpoint_json or {}),
            "external_session_id": cli_result.external_session_id,
        }

    result_msg: Message | None = None
    if final_text and run.conversation_id and run.trigger_type != RunTriggerType.DELEGATION.value:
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
                "provider_name": provider_type,
                "external_session_id": cli_result.external_session_id,
                "reasoning_effort": reasoning_effort,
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
                provider_type=provider_type,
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
            "provider_name": provider_type,
            "external_session_id": cli_result.external_session_id,
            "reasoning_effort": reasoning_effort,
        },
    )
    await finalize_routine_execution(session, run)
    if notify_parent_fn is not None:
        await notify_parent_fn(session, run, agent.slug)
    await session.commit()

    # Resumen automático del worktree si el CLI modificó archivos
    wt_to_inspect = (
        None
        if workspace_override is not None
        else (
            active_wt
            or await get_active_agent_worktree(
                session, project_id=run.project_id, agent_id=agent.id
            )
        )
    )
    if wt_to_inspect is not None and Path(wt_to_inspect.worktree_path).exists():
        diff_info = await inspect_worktree_diff(
            worktree_path=Path(wt_to_inspect.worktree_path),
            branch_name=wt_to_inspect.branch_name,
            base_branch=wt_to_inspect.base_branch,
        )
        if diff_info.has_changes:
            summary_txt = await summarize_worktree_changes(
                diff_info=diff_info,
                agent_slug=agent.slug,
            )
            wt_to_inspect.change_summary = summary_txt
            wt_to_inspect.diff_stat = diff_info.diff_stat
            wt_to_inspect.files_changed_json = diff_info.files_changed
            wt_to_inspect.run_id = run.id
            await emit_event(
                session,
                run,
                "worktree_summary_ready",
                {
                    "worktree_id": wt_to_inspect.id,
                    "branch_name": wt_to_inspect.branch_name,
                    "files_changed": diff_info.files_changed[:20],
                },
            )
            await notify_project_owner_push(
                session,
                project_id=run.project_id,
                title=f"Cambios listos de @{agent.slug} ({provider_label})",
                body=summary_txt[:200],
                data={
                    "type": "worktree_summary",
                    "project_id": run.project_id,
                    "worktree_id": wt_to_inspect.id,
                },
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


# Alias retrocompatible (tests y llamadas existentes).
execute_opencode_cli_run = execute_cli_provider_run


async def _wait_for_inline_approval(
    session: AsyncSession,
    *,
    run: AgentRun,
    agent: AgentProfile,
    req: AcpPermissionRequest,
    risk: RiskLevel,
    reason: str,
    settings: Settings,
    emit_event: Any,
    should_cancel: Any,
    provider_type: str = GEMINI_ACP_PROVIDER_TYPE,
    provider_label: str = "Gemini CLI",
    poll_interval_seconds: float = 1.0,
) -> str:
    """Crea una `Approval` inline y espera la decisión humana sin soltar el proceso ACP.

    A diferencia de las tools nativas (que pausan el run y se reanudan con `resume_run`),
    el proceso ACP queda bloqueado esperando la respuesta, por eso la aprobación
    se marca con `tool_name=provider_type` (`gemini_acp` o `antigravity_acp`) y el
    endpoint de decisión no re-encola el run.
    """
    from app.runtime.acp_permissions import extract_shell_command

    args: dict[str, Any] = {
        "kind": req.kind,
        "title": req.title[:500],
        "reason": reason,
        "locations": req.locations[:20],
    }
    if req.kind == "execute":
        args["command"] = extract_shell_command(req)[:2000]
    elif req.raw_input:
        args["raw_input"] = req.raw_input
    redacted = redact_structure(args)
    redacted_args = redacted if isinstance(redacted, dict) else {}
    action = (req.kind or "other")[:120]
    te = ToolExecution(
        project_id=run.project_id,
        run_id=run.id,
        agent_id=agent.id,
        tool_name=provider_type,
        action_name=action,
        idempotency_key=f"{run.id}:acp-perm:{req.tool_call_id or generate_uuidv7()}"[:200],
        risk_level=risk.value,
        status=ToolExecutionStatus.PENDING_APPROVAL.value,
        redacted_args_json=redacted_args,
    )
    session.add(te)
    await session.flush()
    appr = Approval(
        project_id=run.project_id,
        run_id=run.id,
        tool_execution_id=te.id,
        agent_id=agent.id,
        tool_name=provider_type,
        action_name=action,
        risk_level=risk.value,
        args_sha256=canonical_args_sha256(provider_type, action, args),
        redacted_args_json=redacted_args,
        status=ApprovalStatus.PENDING.value,
        expires_at=utcnow() + timedelta(seconds=settings.approval_ttl_seconds),
    )
    session.add(appr)
    run.status = RunStatus.AWAITING_APPROVAL.value
    await session.flush()
    await emit_event(
        session,
        run,
        "approval_requested",
        {"approval_id": appr.id, "tool": f"{provider_type}.{action}", "inline": True},
    )
    await notify_project_owner_push(
        session,
        project_id=run.project_id,
        title=f"@{agent.slug} pide aprobación ({provider_label})",
        body=(args.get("command") or req.title or reason)[:200],
        data={"type": "approval", "project_id": run.project_id, "approval_id": appr.id},
    )
    await session.commit()

    deadline = time.monotonic() + settings.approval_ttl_seconds
    final_status = ApprovalStatus.EXPIRED.value
    while time.monotonic() < deadline:
        await asyncio.sleep(poll_interval_seconds)
        await session.refresh(appr)
        if appr.status != ApprovalStatus.PENDING.value:
            final_status = appr.status
            break
        if await should_cancel():
            final_status = ApprovalStatus.REJECTED.value
            appr.status = ApprovalStatus.REJECTED.value
            appr.decision_note = "Run cancelado mientras esperaba aprobación"
            break
    else:
        appr.status = ApprovalStatus.EXPIRED.value

    approved = final_status == ApprovalStatus.APPROVED.value
    te.status = (
        ToolExecutionStatus.RUNNING.value if approved else ToolExecutionStatus.REJECTED.value
    )
    await session.refresh(run)
    if run.status == RunStatus.AWAITING_APPROVAL.value:
        run.status = RunStatus.RUNNING.value
    await emit_event(
        session,
        run,
        "approval_resolved",
        {"approval_id": appr.id, "decision": final_status, "inline": True},
    )
    await session.commit()
    return "allow" if approved else "reject"
