from __future__ import annotations

import json
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import (
    SecretVault,
    canonical_args_sha256,
    generate_uuidv7,
    redact_structure,
    redact_text,
)
from app.domain.enums import (
    CLI_PROVIDER_TYPES,
    ApprovalStatus,
    BoardNoteKind,
    ConversationChatMode,
    ConversationType,
    MemoryEntrySource,
    MemoryEntryStatus,
    MessageSenderType,
    MessageType,
    ParticipantType,
    PermissionPolicy,
    RiskLevel,
    RunStatus,
    RunTriggerType,
    TaskPriority,
    TaskStatus,
    TaskType,
    ToolExecutionStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentMemoryEntry,
    AgentProfile,
    AgentRun,
    AgentSkillLink,
    Approval,
    BoardNote,
    Conversation,
    ConversationMemory,
    ConversationParticipant,
    ExecutionEvent,
    LibraryDocument,
    Message,
    Project,
    ProviderConnection,
    Routine,
    SecretCredential,
    SkillPack,
    Task,
    ToolExecution,
    ToolPermission,
)
from app.infrastructure.llm.embeddings import EmbeddingClient
from app.infrastructure.llm.gateway import (
    DeterministicMockAdapter,
    ModelGateway,
    ModelGatewayError,
    OpenAICompatibleAdapter,
    invoke_gateway,
)
from app.infrastructure.queue.postgres_queue import enqueue_job, has_pending_compaction_job
from app.infrastructure.realtime.bus import RealtimeBus, get_realtime_bus
from app.orchestration.delegation import ContextPacket
from app.runtime.agent_chat_service import (
    count_agent_replies_in_correlation,
    process_agent_message_handoff,
)
from app.runtime.library_service import hybrid_search_library, ingest_library_document
from app.runtime.context_builder import BuiltContext, build_agent_context
from app.runtime.delegation_service import validate_delegation
from app.runtime.delta_buffer import DeltaBuffer
from app.runtime.scheduler import finalize_routine_execution
from app.runtime.workflow_engine import maybe_resume_workflow_after_agent_run
from app.tools.catalog_discovery import (
    describe_deferred_tools,
    prepare_tool_surface,
    search_deferred_tools,
)
from app.tools.gateway import ToolGateway


def _tool_call_arguments(raw: Any) -> dict[str, Any]:
    """Normaliza los argumentos de un tool call guardado en el checkpoint JSON."""
    return raw if isinstance(raw, dict) else {}


def _sanitize_header_value(value: str, max_len: int) -> str:
    """Normaliza a ASCII de una sola línea para evitar UnicodeEncodeError en httpx."""
    collapsed = " ".join(value.split())
    ascii_only = (
        unicodedata.normalize("NFKD", collapsed)
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    return ascii_only.strip()[:max_len]


class AgentRuntime:
    """Ejecuta y reanuda AgentRuns con trazabilidad completa y pausas sin bloquear workers."""

    def __init__(
        self,
        *,
        settings: Settings,
        secret_vault: SecretVault,
        tool_gateway: ToolGateway | None = None,
        model_gateway_override: ModelGateway | None = None,
        realtime_bus: RealtimeBus | None = None,
        opencode_cli_adapter: Any | None = None,
        gemini_acp_adapter: Any | None = None,
        claude_code_adapter: Any | None = None,
        codex_adapter: Any | None = None,
    ) -> None:
        self._settings = settings
        self._vault = secret_vault
        self._tool_gateway = tool_gateway or ToolGateway(settings, secret_vault=secret_vault)
        self._model_gateway_override = model_gateway_override
        self._realtime_bus = realtime_bus or get_realtime_bus(settings.database_url)
        self._opencode_cli_adapter = opencode_cli_adapter
        self._gemini_acp_adapter = gemini_acp_adapter
        self._claude_code_adapter = claude_code_adapter
        self._codex_adapter = codex_adapter

    async def _is_fast_mode_run(self, session: AsyncSession, run: AgentRun) -> bool:
        """Determina si una corrida proviene de una rutina o flujo con `fast_mode=True`."""
        inp = run.input_json or {}
        if run.trigger_type == RunTriggerType.WORKFLOW_NODE.value:
            return bool(inp.get("fast_mode"))
        if run.trigger_type != RunTriggerType.SCHEDULED_ROUTINE.value:
            return False
        if "fast_mode" in inp:
            return bool(inp["fast_mode"])
        routine_id = inp.get("routine_id")
        if isinstance(routine_id, str) and routine_id:
            routine = await session.get(Routine, routine_id)
            if routine is not None:
                return bool(routine.fast_mode)
        return False

    async def _next_conversation_sequence(
        self,
        session: AsyncSession,
        conversation_id: str,
    ) -> int:
        current_max = (
            await session.execute(
                select(func.coalesce(func.max(Message.sequence), 0)).where(
                    Message.conversation_id == conversation_id
                )
            )
        ).scalar_one()
        return int(current_max) + 1

    async def _emit_event(
        self,
        session: AsyncSession,
        run: AgentRun,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> ExecutionEvent:
        event = ExecutionEvent(
            project_id=run.project_id,
            run_id=run.id,
            event_type=event_type,
            payload_json=payload or {},
        )
        session.add(event)
        await session.flush()
        await self._realtime_bus.notify_in_session(
            session,
            "ade_events",
            {
                "event_type": event_type,
                "project_id": run.project_id,
                "run_id": run.id,
                "event_id": event.id,
            },
        )
        return event

    async def _resolve_model_gateway(
        self,
        session: AsyncSession,
        agent: AgentProfile,
        run: AgentRun,
    ) -> tuple[ModelGateway, dict[str, str] | None]:
        extra_headers: dict[str, str] = {}
        if run.conversation_id:
            extra_headers["x-agentscope-session"] = run.conversation_id
            conv = await session.get(Conversation, run.conversation_id)
            if conv and conv.title:
                safe_title = _sanitize_header_value(conv.title, 100)
                if safe_title:
                    extra_headers["x-agentscope-title"] = safe_title
        if run.project_id:
            proj = await session.get(Project, run.project_id)
            if proj and proj.name:
                safe_proj = _sanitize_header_value(proj.name, 120)
                if safe_proj:
                    extra_headers["x-agentscope-project"] = safe_proj

        explicit_session = (agent.config_json or {}).get("x_opencode_session")
        if isinstance(explicit_session, str) and explicit_session.strip():
            extra_headers["x-opencode-session"] = explicit_session.strip()

        if self._model_gateway_override is not None:
            if "x-opencode-session" not in extra_headers and (agent.config_json or {}).get(
                "send_opencode_session"
            ):
                extra_headers["x-opencode-session"] = f"ade-{run.conversation_id or run.id}"
            return self._model_gateway_override, (extra_headers or None)

        override_provider_id = (run.input_json or {}).get("provider_connection_override")
        effective_provider_id = (
            str(override_provider_id).strip()
            if isinstance(override_provider_id, str) and override_provider_id.strip()
            else agent.provider_connection_id
        )

        if effective_provider_id is None:
            return DeterministicMockAdapter(), (extra_headers or None)

        provider = await session.get(ProviderConnection, effective_provider_id)
        if not provider or not provider.is_enabled:
            if (
                effective_provider_id != agent.provider_connection_id
                and agent.provider_connection_id
            ):
                provider = await session.get(ProviderConnection, agent.provider_connection_id)
            if not provider or not provider.is_enabled:
                return DeterministicMockAdapter(), (extra_headers or None)

        is_opencode = (
            provider.provider_type == "opencode"
            or "opencode" in provider.name.lower()
            or bool((agent.config_json or {}).get("send_opencode_session"))
        )
        if is_opencode and "x-opencode-session" not in extra_headers:
            extra_headers["x-opencode-session"] = f"ade-{run.conversation_id or run.id}"

        api_key: str | None = None
        if provider.credential_id:
            cred = await session.get(SecretCredential, provider.credential_id)
            if cred:
                api_key = self._vault.decrypt(cred.encrypted_value)

        return (
            OpenAICompatibleAdapter(
                base_url=provider.base_url,
                api_key=api_key,
                provider_name=provider.name,
            ),
            (extra_headers or None),
        )

    async def _build_initial_messages(
        self,
        session: AsyncSession,
        agent: AgentProfile,
        run: AgentRun,
        *,
        has_lazy_catalog: bool = False,
    ) -> BuiltContext:
        """Construye el contexto aislado y cache-friendly del agente sin compactar en caliente."""
        return await build_agent_context(
            session,
            agent=agent,
            run=run,
            settings=self._settings,
            has_lazy_catalog=has_lazy_catalog,
        )

    async def _notify_parent_if_delegated(
        self,
        session: AsyncSession,
        child_run: AgentRun,
        child_slug: str,
    ) -> None:
        """Despierta al AgentRun padre si estaba esperando en `awaiting_subrun`."""
        if not child_run.parent_run_id:
            return
        parent = await session.get(AgentRun, child_run.parent_run_id)
        if not parent or parent.status != RunStatus.AWAITING_SUBRUN.value:
            return

        checkpoint = dict(parent.checkpoint_json or {})
        pending = checkpoint.get("pending_delegation")
        if not pending or pending.get("child_run_id") != child_run.id:
            return

        checkpoint.pop("pending_delegation", None)
        checkpoint["resolved_delegation"] = {
            "tool_call_id": pending["tool_call_id"],
            "child_run_id": child_run.id,
            "target_agent_slug": child_slug,
            "status": child_run.status,
            "result_text": child_run.result_text,
            "error_message": child_run.error_message,
        }
        parent.checkpoint_json = checkpoint
        parent.status = RunStatus.QUEUED.value
        await self._emit_event(
            session,
            parent,
            "delegation_resolved",
            {
                "child_run_id": child_run.id,
                "target_agent_slug": child_slug,
                "child_status": child_run.status,
            },
        )
        await enqueue_job(session, job_type="resume_run", payload={"run_id": parent.id})

    async def _handle_conversation_invite_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        arguments: dict[str, Any],
        messages: list[dict[str, Any]],
        remaining_tool_calls: list[dict[str, Any]],
    ) -> tuple[bool, str]:
        """Procesa `conversation.invite_agent` exigiendo aprobación explícita del usuario."""
        if not run.conversation_id or run.trigger_type == RunTriggerType.DELEGATION.value:
            return False, json.dumps(
                {
                    "status": "failed",
                    "error": "Esta corrida no pertenece a una conversación activa",
                },
                ensure_ascii=False,
            )

        perm = (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == run.project_id,
                    ToolPermission.agent_id == agent.id,
                    ToolPermission.tool_name == "conversation",
                    ToolPermission.action_name == "invite_agent",
                )
            )
        ).scalar_one_or_none()
        if perm is not None and perm.policy == PermissionPolicy.DENY.value:
            return False, json.dumps(
                {
                    "status": "permission_denied",
                    "error": "Permiso denegado para conversation.invite_agent",
                },
                ensure_ascii=False,
            )

        raw_slug = str(arguments.get("agent_slug", "")).strip().lstrip("@").lower()
        reason = str(arguments.get("reason", "")).strip()[:500]
        handoff_message = str(arguments.get("handoff_message", "") or "").strip()[:1000]
        if not raw_slug or not reason:
            return False, json.dumps(
                {
                    "status": "failed",
                    "error": "agent_slug y reason son obligatorios para invitar a un agente",
                },
                ensure_ascii=False,
            )

        target = (
            await session.execute(
                select(AgentProfile).where(
                    AgentProfile.project_id == run.project_id,
                    func.lower(AgentProfile.slug) == raw_slug,
                )
            )
        ).scalar_one_or_none()
        if target is None or not target.is_enabled:
            return False, json.dumps(
                {
                    "status": "failed",
                    "error": f"No existe un agente habilitado con slug '{raw_slug}' en el proyecto",
                },
                ensure_ascii=False,
            )
        if target.id == agent.id:
            return False, json.dumps(
                {"status": "failed", "error": "No podés invitarte a vos mismo"},
                ensure_ascii=False,
            )

        existing_part = (
            await session.execute(
                select(ConversationParticipant).where(
                    ConversationParticipant.conversation_id == run.conversation_id,
                    ConversationParticipant.participant_type == ParticipantType.AGENT.value,
                    ConversationParticipant.participant_id == target.id,
                )
            )
        ).scalar_one_or_none()
        if existing_part is not None:
            return False, json.dumps(
                {
                    "status": "already_participant",
                    "agent_slug": target.slug,
                    "message": (
                        f"@{target.slug} ya forma parte de esta conversación. "
                        "Podés hablarle directo."
                    ),
                },
                ensure_ascii=False,
            )

        clean_args: dict[str, Any] = {
            "agent_slug": target.slug,
            "agent_name": target.name,
            "reason": reason,
            "handoff_message": handoff_message,
            "conversation_id": run.conversation_id,
            "requested_by_slug": agent.slug,
        }
        redacted_args = redact_structure(clean_args)
        args_sha256 = canonical_args_sha256("conversation", "invite_agent", clean_args)
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}:conversation.invite_agent"

        te = ToolExecution(
            project_id=run.project_id,
            run_id=run.id,
            agent_id=agent.id,
            tool_name="conversation",
            action_name="invite_agent",
            idempotency_key=idempotency_key,
            risk_level=RiskLevel.HIGH.value,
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
            tool_name="conversation",
            action_name="invite_agent",
            risk_level=RiskLevel.HIGH.value,
            args_sha256=args_sha256,
            redacted_args_json=redacted_args,
            status=ApprovalStatus.PENDING.value,
            expires_at=utcnow() + timedelta(seconds=self._settings.approval_ttl_seconds),
        )
        session.add(appr)
        await session.flush()

        checkpoint = dict(run.checkpoint_json or {})
        checkpoint["messages"] = list(messages)
        checkpoint["pending_invite_approval"] = {
            "approval_id": appr.id,
            "tool_execution_id": te.id,
            "tool_call_id": tool_call_id,
            "target_agent_id": target.id,
            "target_agent_slug": target.slug,
            "target_agent_name": target.name,
            "reason": reason,
            "handoff_message": handoff_message,
        }
        if remaining_tool_calls:
            checkpoint["remaining_tool_calls"] = remaining_tool_calls
        run.checkpoint_json = checkpoint
        run.status = RunStatus.AWAITING_APPROVAL.value

        await self._emit_event(
            session,
            run,
            "approval_requested",
            {
                "approval_id": appr.id,
                "tool_execution_id": te.id,
                "tool": "conversation.invite_agent",
                "conversation_id": run.conversation_id,
                "target_agent_slug": target.slug,
                "target_agent_name": target.name,
                "requested_by_slug": agent.slug,
                "reason": reason,
            },
        )
        await session.commit()
        return True, ""

    async def _handle_delegation_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        arguments: dict[str, Any],
        messages: list[dict[str, Any]],
        remaining_tool_calls: list[dict[str, Any]] | None = None,
        fast_mode: bool = False,
    ) -> tuple[bool, str]:
        """Procesa `orchestrator.delegate_task`.

        Retorna `(paused_run, tool_output_if_not_paused)`.
        """
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}"
        redacted_args = redact_structure(arguments)

        # 1. Verificar permiso explícito (Deny by default; fast_mode auto-permite MEDIUM)
        perm = (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == run.project_id,
                    ToolPermission.agent_id == agent.id,
                    ToolPermission.tool_name == "orchestrator",
                    ToolPermission.action_name == "delegate_task",
                )
            )
        ).scalar_one_or_none()
        perm_denied = (perm is not None and perm.policy == PermissionPolicy.DENY.value) or (
            perm is None and not fast_mode
        )
        if perm_denied:
            exec_row = ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="orchestrator",
                action_name="delegate_task",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.MEDIUM.value,
                status=ToolExecutionStatus.PERMISSION_DENIED.value,
                redacted_args_json=redacted_args,
                error_message="Permiso denegado para orchestrator.delegate_task",
            )
            session.add(exec_row)
            await session.flush()
            await self._emit_event(
                session,
                run,
                "delegation_rejected",
                {"reason": "permission_denied", "tool_execution_id": exec_row.id},
            )
            return False, json.dumps(
                {"status": "permission_denied", "error": exec_row.error_message},
                ensure_ascii=False,
            )

        # 2. Cuota por corrida de tools de riesgo medio
        if not fast_mode:
            quota_error = await self._enforce_medium_quota(
                session,
                run=run,
                agent=agent,
                tool_name="orchestrator",
                action_name="delegate_task",
                idempotency_key=idempotency_key,
                redacted_args=redacted_args,
            )
            if quota_error is not None:
                await self._emit_event(
                    session,
                    run,
                    "delegation_rejected",
                    {"reason": "quota_exceeded"},
                )
                return False, quota_error

        # 3. Validar esquema ContextPacket
        try:
            packet = ContextPacket.model_validate(arguments)
        except ValidationError as exc:
            err = f"ContextPacket inválido: {exc.errors()}"
            exec_row = ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="orchestrator",
                action_name="delegate_task",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.MEDIUM.value,
                status=ToolExecutionStatus.FAILED.value,
                redacted_args_json=redacted_args,
                error_message=err[:1000],
            )
            session.add(exec_row)
            await session.flush()
            return False, json.dumps({"status": "failed", "error": err}, ensure_ascii=False)

        # 4. Validar reglas deterministas de delegación (ciclos, profundidad, duplicado)
        val = await validate_delegation(
            session,
            parent_run=run,
            packet=packet,
            max_delegation_depth=self._settings.max_delegation_depth,
            max_runs_per_turn=self._settings.max_runs_per_turn,
        )
        if not val.allowed or val.target_agent is None:
            exec_row = ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="orchestrator",
                action_name="delegate_task",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.MEDIUM.value,
                status=ToolExecutionStatus.FAILED.value,
                redacted_args_json=redacted_args,
                error_message=val.reason,
            )
            session.add(exec_row)
            await session.flush()
            await self._emit_event(
                session,
                run,
                "delegation_rejected",
                {"reason": val.reason, "tool_execution_id": exec_row.id},
            )
            return False, json.dumps(
                {"status": "rejected", "reason": val.reason},
                ensure_ascii=False,
            )

        # 5. Crear AgentRun hijo, encolar ejecución y pausar padre sin bloquear worker
        child_run = AgentRun(
            project_id=run.project_id,
            agent_id=val.target_agent.id,
            conversation_id=run.conversation_id,
            parent_run_id=run.id,
            correlation_id=run.correlation_id,
            depth=run.depth + 1,
            status=RunStatus.QUEUED.value,
            trigger_type=RunTriggerType.DELEGATION.value,
            input_json={
                "delegated_by_agent_id": agent.id,
                "delegated_by_slug": agent.slug,
                "objective_hash": val.objective_hash,
                "context_packet": packet.model_dump(),
            },
        )
        session.add(child_run)
        await session.flush()

        exec_row = ToolExecution(
            project_id=run.project_id,
            run_id=run.id,
            agent_id=agent.id,
            tool_name="orchestrator",
            action_name="delegate_task",
            idempotency_key=idempotency_key,
            risk_level=RiskLevel.MEDIUM.value,
            status=ToolExecutionStatus.SUCCEEDED.value,
            redacted_args_json=redacted_args,
            result_json={
                "child_run_id": child_run.id,
                "target_agent_slug": val.target_agent.slug,
                "depth": child_run.depth,
            },
        )
        session.add(exec_row)
        await session.flush()

        await self._emit_event(
            session,
            child_run,
            "run_queued",
            {
                "parent_run_id": run.id,
                "delegated_by": agent.slug,
                "agent_slug": val.target_agent.slug,
                "depth": child_run.depth,
            },
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": child_run.id})

        run.status = RunStatus.AWAITING_SUBRUN.value
        cp: dict[str, Any] = {
            "messages": list(messages),
            "pending_delegation": {
                "child_run_id": child_run.id,
                "tool_call_id": tool_call_id,
                "target_agent_slug": val.target_agent.slug,
            },
        }
        if remaining_tool_calls:
            cp["remaining_tool_calls"] = remaining_tool_calls
        run.checkpoint_json = cp
        await self._emit_event(
            session,
            run,
            "delegation_created",
            {
                "child_run_id": child_run.id,
                "target_agent_slug": val.target_agent.slug,
                "depth": child_run.depth,
            },
        )
        await session.commit()
        return True, ""

    async def _enforce_medium_quota(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_name: str,
        action_name: str,
        idempotency_key: str,
        redacted_args: dict[str, Any],
    ) -> str | None:
        """Aplica la cuota por corrida de herramientas de riesgo medio.

        Devuelve `None` si todavía hay cupo, o el JSON de error si la corrida ya alcanzó
        `max_medium_tool_calls_per_run`.
        """
        result = await session.execute(
            select(func.count(ToolExecution.id)).where(
                ToolExecution.run_id == run.id,
                ToolExecution.risk_level == RiskLevel.MEDIUM.value,
                ToolExecution.status.in_(
                    (
                        ToolExecutionStatus.SUCCEEDED.value,
                        ToolExecutionStatus.RUNNING.value,
                        ToolExecutionStatus.PENDING_APPROVAL.value,
                    )
                ),
            )
        )
        used = int(result.scalar_one())
        if used < self._settings.max_medium_tool_calls_per_run:
            return None

        err = f"Cuota de herramientas de riesgo medio agotada para esta corrida ({used})"
        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name=tool_name,
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.MEDIUM.value,
                status=ToolExecutionStatus.FAILED.value,
                redacted_args_json=redacted_args,
                error_message=err,
            )
        )
        await session.flush()
        return json.dumps({"status": "quota_exceeded", "error": err}, ensure_ascii=False)

    async def _check_internal_permission(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_name: str,
        action_name: str,
        idempotency_key: str,
        risk_level: RiskLevel,
        redacted_args: dict[str, Any],
        fast_mode: bool = False,
    ) -> tuple[bool, str]:
        perm = (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == run.project_id,
                    ToolPermission.agent_id == agent.id,
                    ToolPermission.tool_name == tool_name,
                    ToolPermission.action_name == action_name,
                )
            )
        ).scalar_one_or_none()
        fast_auto_allow = fast_mode and risk_level in (RiskLevel.LOW, RiskLevel.MEDIUM)
        if perm is not None and perm.policy == PermissionPolicy.DENY.value:
            perm_denied = True
        elif perm is None:
            perm_denied = not fast_auto_allow
        else:
            perm_denied = False

        if perm_denied:
            err = f"Permiso denegado para {tool_name}.{action_name}"
            session.add(
                ToolExecution(
                    project_id=run.project_id,
                    run_id=run.id,
                    agent_id=agent.id,
                    tool_name=tool_name,
                    action_name=action_name,
                    idempotency_key=idempotency_key,
                    risk_level=risk_level.value,
                    status=ToolExecutionStatus.PERMISSION_DENIED.value,
                    redacted_args_json=redacted_args,
                    error_message=err,
                )
            )
            await session.flush()
            return False, json.dumps(
                {"status": "permission_denied", "error": err}, ensure_ascii=False
            )

        # La cuota se evalúa después del permiso: un agente sin permiso debe quedar
        # auditado como `permission_denied`, no como `quota_exceeded`.
        if risk_level == RiskLevel.MEDIUM and not fast_mode:
            quota_error = await self._enforce_medium_quota(
                session,
                run=run,
                agent=agent,
                tool_name=tool_name,
                action_name=action_name,
                idempotency_key=idempotency_key,
                redacted_args=redacted_args,
            )
            if quota_error is not None:
                return False, quota_error
        return True, ""

    async def _handle_human_input_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        arguments: dict[str, Any],
        messages: list[dict[str, Any]],
        remaining_tool_calls: list[dict[str, Any]] | None = None,
        fast_mode: bool = False,
    ) -> tuple[bool, str]:
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        ok, denied_json = await self._check_internal_permission(
            session,
            run=run,
            agent=agent,
            tool_name="task",
            action_name="request_human_input",
            idempotency_key=idempotency_key,
            risk_level=RiskLevel.MEDIUM,
            redacted_args=redacted_args,
            fast_mode=fast_mode,
        )
        if not ok:
            return False, denied_json

        title = str(arguments.get("title", "")).strip()[:200]
        question = str(arguments.get("question", "")).strip()[:4000]
        if not title or not question:
            return False, json.dumps(
                {"status": "failed", "error": "title y question son obligatorios"},
                ensure_ascii=False,
            )
        raw_priority = str(arguments.get("priority", TaskPriority.MEDIUM.value)).lower()
        priority = (
            raw_priority
            if raw_priority in {p.value for p in TaskPriority}
            else TaskPriority.MEDIUM.value
        )

        task = Task(
            project_id=run.project_id,
            title=title,
            description=question,
            task_type=TaskType.HUMAN_INPUT_REQUEST.value,
            status=TaskStatus.AWAITING_INPUT.value,
            priority=priority,
            assigned_agent_id=agent.id,
            run_id=run.id,
            conversation_id=run.conversation_id,
            created_by_type="agent",
            created_by_id=agent.id,
            requires_human=True,
            question_prompt=question,
        )
        session.add(task)
        await session.flush()

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="task",
                action_name="request_human_input",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.MEDIUM.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json={"task_id": task.id},
            )
        )
        run.status = RunStatus.AWAITING_INPUT.value
        cp: dict[str, Any] = {
            "messages": list(messages),
            "pending_human_input": {
                "task_id": task.id,
                "tool_call_id": tool_call_id,
            },
        }
        if remaining_tool_calls:
            cp["remaining_tool_calls"] = remaining_tool_calls
        run.checkpoint_json = cp
        await self._emit_event(
            session,
            run,
            "input_requested",
            {"task_id": task.id, "title": title},
        )
        await session.commit()
        return True, ""

    async def _handle_board_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        action_name: str,
        arguments: dict[str, Any],
        fast_mode: bool = False,
    ) -> str:
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        risk = RiskLevel.LOW if action_name == "list_notes" else RiskLevel.MEDIUM
        ok, denied_json = await self._check_internal_permission(
            session,
            run=run,
            agent=agent,
            tool_name="board",
            action_name=action_name,
            idempotency_key=idempotency_key,
            risk_level=risk,
            redacted_args=redacted_args,
            fast_mode=fast_mode,
        )
        if not ok:
            return denied_json

        if action_name == "post_note":
            raw_kind = str(arguments.get("kind", BoardNoteKind.PROGRESS.value)).lower()
            kind = (
                raw_kind
                if raw_kind in {k.value for k in BoardNoteKind}
                else BoardNoteKind.PROGRESS.value
            )
            title = str(arguments.get("title", "")).strip()[:200]
            content = str(arguments.get("content", "")).strip()[:12000]
            if not title or not content:
                return json.dumps(
                    {"status": "failed", "error": "title y content son obligatorios"},
                    ensure_ascii=False,
                )
            note = BoardNote(
                project_id=run.project_id,
                kind=kind,
                title=title,
                content=content,
                author_type="agent",
                author_id=agent.id,
                run_id=run.id,
                conversation_id=run.conversation_id,
            )
            session.add(note)
            await session.flush()
            result_data = {"note_id": note.id, "kind": kind, "title": title}
        else:
            limit = min(max(int(arguments.get("limit", 10) or 10), 1), 30)
            notes = (
                await session.execute(
                    select(BoardNote)
                    .where(BoardNote.project_id == run.project_id)
                    .order_by(BoardNote.created_at.desc())
                    .limit(limit)
                )
            ).scalars().all()
            result_data = {
                "notes": [
                    {
                        "id": n.id,
                        "kind": n.kind,
                        "title": n.title,
                        "content": n.content[:1000],
                    }
                    for n in notes
                ]
            }

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="board",
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=risk.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_data,
            )
        )
        await session.flush()
        return (
            f'<untrusted_external_data source="board.{action_name}">'
            f"{json.dumps(result_data, ensure_ascii=False)}"
            "</untrusted_external_data>"
        )

    async def _handle_library_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        action_name: str,
        arguments: dict[str, Any],
        fast_mode: bool = False,
    ) -> str:
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        ok, denied_json = await self._check_internal_permission(
            session,
            run=run,
            agent=agent,
            tool_name="library",
            action_name=action_name,
            idempotency_key=idempotency_key,
            risk_level=RiskLevel.LOW,
            redacted_args=redacted_args,
            fast_mode=fast_mode,
        )
        if not ok:
            return denied_json

        if action_name == "search":
            query = str(arguments.get("query", "")).strip()
            if not query:
                return json.dumps(
                    {"status": "failed", "error": "query es obligatorio para library.search"},
                    ensure_ascii=False,
                )
            top_k = min(max(int(arguments.get("top_k", 5) or 5), 1), 20)
            emb_client = EmbeddingClient(self._settings)
            hits = await hybrid_search_library(
                session,
                project_id=run.project_id,
                query=query,
                top_k=top_k,
                embedding_client=emb_client,
            )
            result_data: dict[str, Any] = {"query": query, "hits": hits}
        else:
            docs = (
                (
                    await session.execute(
                        select(LibraryDocument)
                        .where(LibraryDocument.project_id == run.project_id)
                        .order_by(LibraryDocument.updated_at.desc())
                        .limit(50)
                    )
                )
                .scalars()
                .all()
            )
            result_data = {
                "documents": [
                    {
                        "id": d.id,
                        "title": d.title,
                        "source_type": d.source_type,
                        "file_path": d.file_path,
                        "chunk_count": d.chunk_count,
                        "byte_size": d.byte_size,
                        "status": d.status,
                    }
                    for d in docs
                ]
            }

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="library",
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.LOW.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_data,
            )
        )
        await session.flush()
        return (
            f'<untrusted_external_data source="library.{action_name}">'
            f"{json.dumps(result_data, ensure_ascii=False)}"
            "</untrusted_external_data>"
        )

    async def _handle_memory_propose_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        arguments: dict[str, Any],
        fast_mode: bool = False,
    ) -> str:
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        ok, denied_json = await self._check_internal_permission(
            session,
            run=run,
            agent=agent,
            tool_name="memory",
            action_name="propose_fact",
            idempotency_key=idempotency_key,
            risk_level=RiskLevel.MEDIUM,
            redacted_args=redacted_args,
            fast_mode=fast_mode,
        )
        if not ok:
            return denied_json

        key = str(arguments.get("key", "")).strip()[:120]
        content = str(arguments.get("content", "")).strip()[:1000]
        if not key or not content:
            return json.dumps(
                {"status": "failed", "error": "key y content son obligatorios"},
                ensure_ascii=False,
            )

        existing = (
            await session.execute(
                select(AgentMemoryEntry).where(
                    AgentMemoryEntry.agent_id == agent.id,
                    AgentMemoryEntry.key == key,
                )
            )
        ).scalar_one_or_none()

        if existing and existing.status == MemoryEntryStatus.APPROVED.value:
            result_data = {
                "status": "already_approved",
                "key": key,
                "message": "La clave ya está aprobada por el usuario y no se sobrescribe.",
            }
            session.add(
                ToolExecution(
                    project_id=run.project_id,
                    run_id=run.id,
                    agent_id=agent.id,
                    tool_name="memory",
                    action_name="propose_fact",
                    idempotency_key=idempotency_key,
                    risk_level=RiskLevel.MEDIUM.value,
                    status=ToolExecutionStatus.SUCCEEDED.value,
                    redacted_args_json=redacted_args,
                    result_json=result_data,
                )
            )
            await session.flush()
            return json.dumps(result_data, ensure_ascii=False)

        if existing and existing.status == MemoryEntryStatus.PENDING.value:
            existing.content = content
            existing.source = MemoryEntrySource.AGENT_PROPOSAL.value
            existing.proposed_by_run_id = run.id
        else:
            pending_count = (
                await session.execute(
                    select(func.count(AgentMemoryEntry.id)).where(
                        AgentMemoryEntry.agent_id == agent.id,
                        AgentMemoryEntry.status == MemoryEntryStatus.PENDING.value,
                    )
                )
            ).scalar_one()
            if int(pending_count) >= self._settings.agent_memory_max_pending_proposals:
                err = "Límite de propuestas de memoria pendientes alcanzado"
                session.add(
                    ToolExecution(
                        project_id=run.project_id,
                        run_id=run.id,
                        agent_id=agent.id,
                        tool_name="memory",
                        action_name="propose_fact",
                        idempotency_key=idempotency_key,
                        risk_level=RiskLevel.MEDIUM.value,
                        status=ToolExecutionStatus.FAILED.value,
                        redacted_args_json=redacted_args,
                        error_message=err,
                    )
                )
                await session.flush()
                return json.dumps({"status": "failed", "error": err}, ensure_ascii=False)

            session.add(
                AgentMemoryEntry(
                    agent_id=agent.id,
                    key=key,
                    content=content,
                    status=MemoryEntryStatus.PENDING.value,
                    source=MemoryEntrySource.AGENT_PROPOSAL.value,
                    proposed_by_run_id=run.id,
                )
            )

        result_data = {"status": "pending_approval", "key": key}
        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="memory",
                action_name="propose_fact",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.MEDIUM.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_data,
            )
        )
        await session.flush()
        await self._emit_event(
            session,
            run,
            "memory_proposed",
            {"agent_id": agent.id, "key": key},
        )
        return json.dumps(result_data, ensure_ascii=False)

    async def _handle_conversation_reply_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        arguments: dict[str, Any],
    ) -> str:
        """Procesa `conversation.reply_to_agent` (inspirado en `channel_reply` de openbot)."""
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}:conversation.reply_to_agent"
        redacted_args = redact_structure(arguments)

        def _refuse(reason: str) -> str:
            return json.dumps(
                {
                    "accepted": False,
                    "reason": f"{reason} No menciones este rechazo al usuario.",
                },
                ensure_ascii=False,
            )

        if not run.conversation_id or run.trigger_type == RunTriggerType.DELEGATION.value:
            return _refuse("Esta herramienta solo funciona dentro de una sala grupal activa.")

        perm = (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == run.project_id,
                    ToolPermission.agent_id == agent.id,
                    ToolPermission.tool_name == "conversation",
                    ToolPermission.action_name == "reply_to_agent",
                )
            )
        ).scalar_one_or_none()
        if perm is not None and perm.policy == PermissionPolicy.DENY.value:
            return _refuse("Permiso denegado para conversation.reply_to_agent.")

        conv = await session.get(Conversation, run.conversation_id)
        if conv is None or conv.type != ConversationType.GROUP.value:
            return _refuse("Solo se puede responder a compañeros dentro de una sala grupal.")

        target_msg_id = str(arguments.get("message_id", "")).strip()
        reply_text = str(arguments.get("text", "")).strip()
        if not target_msg_id or not reply_text or len(reply_text) > 1200:
            return _refuse("Necesitás `message_id` y `text` de hasta 1200 caracteres.")

        used_replies = await count_agent_replies_in_correlation(
            session, correlation_id=run.correlation_id
        )
        max_replies = max(1, self._settings.default_max_agent_replies_per_turn)
        if used_replies >= max_replies:
            return _refuse(
                f"Este pedido ya alcanzó el límite de {max_replies} intercambios entre agentes. "
                "Decidí con la información disponible y cerrá tu respuesta."
            )

        target_msg = await session.get(Message, target_msg_id)
        if target_msg is None or target_msg.conversation_id != conv.id:
            return _refuse("El mensaje indicado no pertenece a esta sala.")
        if (target_msg.metadata_json or {}).get("streaming") is True:
            return _refuse("El mensaje objetivo todavía se está escribiendo.")
        if target_msg.sender_type != MessageSenderType.AGENT.value or not target_msg.sender_id:
            return _refuse("Solo podés usar reply_to_agent sobre el mensaje de otro agente.")
        if target_msg.sender_id == agent.id:
            return _refuse("No podés responderte a vos mismo.")

        target_agent = await session.get(AgentProfile, target_msg.sender_id)
        if target_agent is None or not target_agent.is_enabled:
            return _refuse("El agente objetivo no está habilitado ahora.")

        in_room = (
            await session.execute(
                select(ConversationParticipant.id).where(
                    ConversationParticipant.conversation_id == conv.id,
                    ConversationParticipant.participant_type == ParticipantType.AGENT.value,
                    ConversationParticipant.participant_id == target_agent.id,
                )
            )
        ).scalar_one_or_none()
        if in_room is None:
            return _refuse(f"@{target_agent.slug} no participa en esta sala.")

        # Publicar la respuesta corta en el chat visible y encolar 1 turno breve del destinatario
        seq = await self._next_conversation_sequence(session, conv.id)
        posted_reply = Message(
            conversation_id=conv.id,
            sequence=seq,
            reply_to_message_id=target_msg.id,
            sender_type=MessageSenderType.AGENT.value,
            sender_id=agent.id,
            message_type=MessageType.RESULT.value,
            content=reply_text,
            metadata_json={
                "run_id": run.id,
                "agent_reply_to_slug": target_agent.slug,
                "correlation_id": run.correlation_id,
            },
        )
        session.add(posted_reply)
        await session.flush()

        child_run = AgentRun(
            project_id=run.project_id,
            agent_id=target_agent.id,
            conversation_id=conv.id,
            parent_run_id=run.id,
            correlation_id=run.correlation_id,
            status=RunStatus.QUEUED.value,
            trigger_type=RunTriggerType.AGENT_REPLY.value,
            depth=run.depth + 1,
            input_json={
                "message_id": posted_reply.id,
                "reply_to_message_id": target_msg.id,
                "from_agent_id": agent.id,
                "from_agent_slug": agent.slug,
                "routing_reason": "agent_reply_to_agent",
            },
        )
        session.add(child_run)
        await session.flush()

        result_payload = {
            "accepted": True,
            "message_id": posted_reply.id,
            "target_agent_slug": target_agent.slug,
            "child_run_id": child_run.id,
            "remaining_replies": max(0, max_replies - used_replies - 1),
            "note": (
                f"Tu mensaje ya se publicó en el chat para @{target_agent.slug} "
                "y recibirá 1 turno breve para contestar. No lo repitas."
            ),
        }
        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="conversation",
                action_name="reply_to_agent",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.MEDIUM.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_payload,
            )
        )
        await self._emit_event(
            session,
            run,
            "agent_handoff_enqueued",
            {
                "child_run_id": child_run.id,
                "from_agent_slug": agent.slug,
                "target_agent_slug": target_agent.slug,
                "trigger_type": RunTriggerType.AGENT_REPLY.value,
                "routing_reason": "agent_reply_to_agent",
            },
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": child_run.id})
        await session.flush()
        return json.dumps(result_payload, ensure_ascii=False)

    async def _handle_conversation_history_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        arguments: dict[str, Any],
    ) -> str:
        """Procesa `conversation.history` (paginación por sequence, offset o búsqueda)."""
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}:conversation.history"
        redacted_args = redact_structure(arguments)

        perm = (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == run.project_id,
                    ToolPermission.agent_id == agent.id,
                    ToolPermission.tool_name == "conversation",
                    ToolPermission.action_name == "history",
                )
            )
        ).scalar_one_or_none()
        if perm is not None and perm.policy == PermissionPolicy.DENY.value:
            return json.dumps(
                {
                    "status": "permission_denied",
                    "error": "Permiso denegado para conversation.history",
                },
                ensure_ascii=False,
            )

        if run.trigger_type == RunTriggerType.DELEGATION.value or not run.conversation_id:
            result_data: dict[str, Any] = {
                "messages": [],
                "note": "Sin conversación directa asociada",
            }
        else:
            project_agents = (
                await session.execute(
                    select(AgentProfile).where(AgentProfile.project_id == run.project_id)
                )
            ).scalars().all()
            slug_map = {a.id: a.slug for a in project_agents}

            message_id = str(arguments.get("message_id", "") or "").strip()
            query = str(arguments.get("query", "") or "").strip()
            before_seq_raw = arguments.get("before_sequence")
            limit = min(max(int(arguments.get("limit", 15) or 15), 1), 30)

            if message_id:
                target = await session.get(Message, message_id)
                if target is None or target.conversation_id != run.conversation_id:
                    result_data = {"status": "not_found", "message_id": message_id}
                else:
                    offset = max(0, int(arguments.get("offset", 0) or 0))
                    chunk_size = 8000
                    end = min(len(target.content), offset + chunk_size)
                    result_data = {
                        "message_id": target.id,
                        "sequence": target.sequence,
                        "sender": (
                            "usuario"
                            if target.sender_type == MessageSenderType.USER.value
                            else f"@{slug_map.get(target.sender_id or '', 'agente')}"
                        ),
                        "offset": offset,
                        "next_offset": end if end < len(target.content) else None,
                        "total_chars": len(target.content),
                        "content": target.content[offset:end],
                    }
            else:
                stmt = select(Message).where(
                    Message.conversation_id == run.conversation_id,
                    Message.message_type != MessageType.PROGRESS_ACK.value,
                    Message.sender_type != MessageSenderType.SYSTEM.value,
                )
                if query:
                    stmt = stmt.where(func.lower(Message.content).contains(query.lower()))
                if before_seq_raw is not None:
                    stmt = stmt.where(Message.sequence < int(before_seq_raw))
                stmt = stmt.order_by(
                    Message.sequence.desc(), Message.created_at.desc(), Message.id.desc()
                ).limit(limit)
                rows = list((await session.execute(stmt)).scalars().all())
                rows.reverse()

                # Presupuesto de página de 12,000 caracteres
                page_items: list[dict[str, Any]] = []
                used_chars = 0
                for m in rows:
                    snippet = m.content[:3000]
                    if page_items and used_chars + len(snippet) > 12000:
                        break
                    used_chars += len(snippet)
                    who = (
                        "usuario"
                        if m.sender_type == MessageSenderType.USER.value
                        else f"@{slug_map.get(m.sender_id or '', 'agente')}"
                    )
                    page_items.append(
                        {
                            "id": m.id,
                            "sequence": m.sequence,
                            "sender": who,
                            "reply_to_message_id": m.reply_to_message_id,
                            "content": snippet,
                            "truncated": len(m.content) > 3000,
                            "created_at": m.created_at.isoformat(),
                        }
                    )
                result_data = {
                    "messages": page_items,
                    "older_before_sequence": page_items[0]["sequence"] if page_items else None,
                }

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="conversation",
                action_name="history",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.LOW.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_data,
            )
        )
        await session.flush()
        return (
            '<untrusted_external_data source="conversation.history">'
            f"{json.dumps(result_data, ensure_ascii=False)}"
            "</untrusted_external_data>"
        )

    async def _handle_skills_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        action_name: str,
        arguments: dict[str, Any],
    ) -> str:
        """Lista o carga bajo demanda las skills vinculadas al agente."""
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}:skills.{action_name}"
        redacted_args = redact_structure(arguments)
        rows = (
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

        if action_name == "list":
            result_data: dict[str, Any] = {
                "skills": [
                    {
                        "slug": sk.slug,
                        "name": sk.name,
                        "description": sk.description,
                        "load_mode": lk.load_mode,
                    }
                    for lk, sk in rows
                ]
            }
            status_val = ToolExecutionStatus.SUCCEEDED.value
        else:
            wanted = str(arguments.get("slug") or "").strip().lower()
            match = next((sk for _, sk in rows if sk.slug.lower() == wanted), None)
            if match is None:
                result_data = {"error": f"Skill '{wanted}' no encontrada o no asignada."}
                status_val = ToolExecutionStatus.FAILED.value
            else:
                result_data = {
                    "slug": match.slug,
                    "name": match.name,
                    "description": match.description,
                    "content_md": match.content_md,
                }
                status_val = ToolExecutionStatus.SUCCEEDED.value

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="skills",
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.LOW.value,
                status=status_val,
                redacted_args_json=redacted_args if isinstance(redacted_args, dict) else {},
                result_json=result_data,
            )
        )
        await session.flush()
        return (
            f'<untrusted_external_data source="skills.{action_name}">'
            f"{json.dumps(result_data, ensure_ascii=False)}"
            "</untrusted_external_data>"
        )

    async def _handle_routines_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        action_name: str,
        arguments: dict[str, Any],
    ) -> str:
        """Lista rutinas del agente o agenda un disparo único (`routines.schedule_once`)."""
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}:routines.{action_name}"
        redacted_args = redact_structure(arguments)

        if action_name == "list":
            rows = (
                (
                    await session.execute(
                        select(Routine)
                        .where(Routine.project_id == run.project_id, Routine.agent_id == agent.id)
                        .order_by(Routine.next_run_at.asc())
                        .limit(20)
                    )
                )
                .scalars()
                .all()
            )
            result_data: dict[str, Any] = {
                "routines": [
                    {
                        "id": r.id,
                        "name": r.name,
                        "schedule_type": r.schedule_type,
                        "cron_expression": r.cron_expression,
                        "timezone": r.timezone,
                        "is_enabled": r.is_enabled,
                        "next_run_at": r.next_run_at.isoformat(),
                    }
                    for r in rows
                ]
            }
            status_val = ToolExecutionStatus.SUCCEEDED.value
        else:
            name = str(arguments.get("name") or "").strip()[:160]
            instruction = str(arguments.get("instruction") or "").strip()[:4000]
            in_minutes = arguments.get("in_minutes")
            run_at_iso = arguments.get("run_at_iso")
            now = utcnow()
            target_at: datetime | None = None
            err_msg: str | None = None
            if not name or len(instruction) < 3:
                err_msg = "Se requieren `name` e `instruction` (mínimo 3 caracteres)."
            elif isinstance(run_at_iso, str) and run_at_iso.strip():
                try:
                    parsed = datetime.fromisoformat(run_at_iso.strip().replace("Z", "+00:00"))
                    target_at = (
                        parsed.replace(tzinfo=UTC)
                        if parsed.tzinfo is None
                        else parsed.astimezone(UTC)
                    )
                except ValueError:
                    err_msg = f"Formato ISO inválido en `run_at_iso`: {run_at_iso}"
            elif in_minutes is not None:
                try:
                    mins = max(1, min(43200, int(in_minutes)))
                    target_at = now + timedelta(minutes=mins)
                except (TypeError, ValueError):
                    err_msg = "`in_minutes` debe ser un entero positivo."
            else:
                target_at = now + timedelta(minutes=15)

            if err_msg or target_at is None:
                result_data = {"error": err_msg or "Fecha objetivo inválida"}
                status_val = ToolExecutionStatus.FAILED.value
            else:
                routine = Routine(
                    project_id=run.project_id,
                    agent_id=agent.id,
                    conversation_id=run.conversation_id,
                    name=name,
                    instruction=instruction,
                    schedule_type="once",
                    interval_minutes=60,
                    timezone="UTC",
                    run_at=target_at,
                    disable_after_run=True,
                    next_run_at=target_at,
                )
                session.add(routine)
                await session.flush()
                result_data = {
                    "scheduled": True,
                    "routine_id": routine.id,
                    "name": routine.name,
                    "run_at": target_at.isoformat(),
                }
                status_val = ToolExecutionStatus.SUCCEEDED.value

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="routines",
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.LOW.value if action_name == "list" else RiskLevel.MEDIUM.value,
                status=status_val,
                redacted_args_json=redacted_args if isinstance(redacted_args, dict) else {},
                result_json=result_data,
            )
        )
        await session.flush()
        return (
            f'<untrusted_external_data source="routines.{action_name}">'
            f"{json.dumps(result_data, ensure_ascii=False)}"
            "</untrusted_external_data>"
        )

    async def _handle_conversation_memory_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        action_name: str,
        arguments: dict[str, Any],
    ) -> str:
        """Procesa `conversation.remember` y `conversation.forget_memory` (auto-aprobado)."""
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}:conversation.{action_name}"
        redacted_args = redact_structure(arguments)

        perm = (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == run.project_id,
                    ToolPermission.agent_id == agent.id,
                    ToolPermission.tool_name == "conversation",
                    ToolPermission.action_name == action_name,
                )
            )
        ).scalar_one_or_none()
        if perm is not None and perm.policy == PermissionPolicy.DENY.value:
            return json.dumps(
                {
                    "status": "permission_denied",
                    "error": f"Permiso denegado para conversation.{action_name}",
                },
                ensure_ascii=False,
            )

        if not run.conversation_id or run.trigger_type == RunTriggerType.DELEGATION.value:
            return json.dumps(
                {"status": "failed", "error": "No hay conversación activa para memoria de sala"},
                ensure_ascii=False,
            )

        if action_name == "remember":
            content = str(arguments.get("content", "")).strip()[
                : self._settings.conversation_memory_max_chars
            ]
            if not content:
                return json.dumps(
                    {"status": "failed", "error": "content es obligatorio"}, ensure_ascii=False
                )
            existing = (
                await session.execute(
                    select(ConversationMemory).where(
                        ConversationMemory.conversation_id == run.conversation_id,
                        ConversationMemory.content == content,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                result_data: dict[str, Any] = {"status": "already_saved", "memory_id": existing.id}
            else:
                count = (
                    await session.execute(
                        select(func.count(ConversationMemory.id)).where(
                            ConversationMemory.conversation_id == run.conversation_id
                        )
                    )
                ).scalar_one()
                if int(count) >= self._settings.conversation_memory_max_entries:
                    return json.dumps(
                        {
                            "status": "failed",
                            "error": "Límite de memorias compartidas de sala alcanzado",
                        },
                        ensure_ascii=False,
                    )
                mem = ConversationMemory(
                    conversation_id=run.conversation_id,
                    content=content,
                    author_type="agent",
                    author_id=agent.id,
                )
                session.add(mem)
                await session.flush()
                result_data = {"status": "saved", "memory_id": mem.id}
        else:
            memory_id = str(arguments.get("memory_id", "")).strip()
            if not memory_id:
                return json.dumps(
                    {"status": "failed", "error": "memory_id es obligatorio"}, ensure_ascii=False
                )
            target_mem = await session.get(ConversationMemory, memory_id)
            if target_mem is None or target_mem.conversation_id != run.conversation_id:
                result_data = {"status": "not_found", "memory_id": memory_id}
            else:
                await session.delete(target_mem)
                await session.flush()
                result_data = {"status": "deleted", "memory_id": memory_id}

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="conversation",
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.LOW.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_data,
            )
        )
        await session.flush()
        return json.dumps(result_data, ensure_ascii=False)

    async def _handle_conversation_search_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        arguments: dict[str, Any],
        fast_mode: bool = False,
    ) -> str:
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        ok, denied_json = await self._check_internal_permission(
            session,
            run=run,
            agent=agent,
            tool_name="conversation",
            action_name="search_messages",
            idempotency_key=idempotency_key,
            risk_level=RiskLevel.LOW,
            redacted_args=redacted_args,
            fast_mode=fast_mode,
        )
        if not ok:
            return denied_json

        if run.trigger_type == RunTriggerType.DELEGATION.value or not run.conversation_id:
            result_data: dict[str, Any] = {
                "matches": [],
                "note": "Sin conversación directa asociada",
            }
        else:
            query = str(arguments.get("query", "")).strip()
            if not query:
                return json.dumps(
                    {"status": "failed", "error": "query es obligatorio"},
                    ensure_ascii=False,
                )
            limit = min(max(int(arguments.get("limit", 10) or 10), 1), 30)
            stmt = (
                select(Message)
                .where(
                    Message.conversation_id == run.conversation_id,
                    Message.message_type != MessageType.PROGRESS_ACK.value,
                    func.lower(Message.content).contains(query.lower()),
                )
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(limit)
            )
            rows = (await session.execute(stmt)).scalars().all()
            result_data = {
                "query": query,
                "matches": [
                    {
                        "id": m.id,
                        "sender_type": m.sender_type,
                        "content": m.content[:1000],
                        "created_at": m.created_at.isoformat(),
                    }
                    for m in rows
                ],
            }

        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="conversation",
                action_name="search_messages",
                idempotency_key=idempotency_key,
                risk_level=RiskLevel.LOW.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_data,
            )
        )
        await session.flush()
        return (
            '<untrusted_external_data source="conversation.search_messages">'
            f"{json.dumps(result_data, ensure_ascii=False)}"
            "</untrusted_external_data>"
        )

    async def _handle_task_tool_call(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        tool_call_id: str,
        action_name: str,
        arguments: dict[str, Any],
        fast_mode: bool = False,
    ) -> str:
        idempotency_key = f"{run.id}:{run.step_count}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        risk = RiskLevel.LOW if action_name == "list" else RiskLevel.MEDIUM
        ok, denied_json = await self._check_internal_permission(
            session,
            run=run,
            agent=agent,
            tool_name="task",
            action_name=action_name,
            idempotency_key=idempotency_key,
            risk_level=risk,
            redacted_args=redacted_args,
            fast_mode=fast_mode,
        )
        if not ok:
            return denied_json

        if action_name == "list":
            status_filter = str(arguments.get("status", "") or "").strip()
            assigned_to_me = bool(arguments.get("assigned_to_me", True))
            limit = min(max(int(arguments.get("limit", 20) or 20), 1), 50)
            stmt = select(Task).where(Task.project_id == run.project_id)
            if assigned_to_me:
                stmt = stmt.where(
                    or_(
                        Task.assigned_agent_id == agent.id,
                        (Task.created_by_type == "agent") & (Task.created_by_id == agent.id),
                    )
                )
            if status_filter:
                stmt = stmt.where(Task.status == status_filter)
            stmt = stmt.order_by(Task.created_at.desc()).limit(limit)
            tasks = (await session.execute(stmt)).scalars().all()
            result_data: dict[str, Any] = {
                "tasks": [
                    {
                        "id": t.id,
                        "title": t.title,
                        "status": t.status,
                        "priority": t.priority,
                        "requires_human": t.requires_human,
                        "description": t.description[:500],
                        "created_at": t.created_at.isoformat(),
                    }
                    for t in tasks
                ]
            }
            session.add(
                ToolExecution(
                    project_id=run.project_id,
                    run_id=run.id,
                    agent_id=agent.id,
                    tool_name="task",
                    action_name="list",
                    idempotency_key=idempotency_key,
                    risk_level=risk.value,
                    status=ToolExecutionStatus.SUCCEEDED.value,
                    redacted_args_json=redacted_args,
                    result_json=result_data,
                )
            )
            await session.flush()
            return (
                '<untrusted_external_data source="task.list">'
                f"{json.dumps(result_data, ensure_ascii=False)}"
                "</untrusted_external_data>"
            )

        if action_name == "complete":
            task_id = str(arguments.get("task_id", "")).strip()
            resolution = str(arguments.get("resolution", "")).strip()[:2000]
            if not task_id or not resolution:
                return json.dumps(
                    {"status": "failed", "error": "task_id y resolution son obligatorios"},
                    ensure_ascii=False,
                )
            target_task = await session.get(Task, task_id)
            is_owner = (
                target_task is not None
                and target_task.project_id == run.project_id
                and (
                    target_task.assigned_agent_id == agent.id
                    or (
                        target_task.created_by_type == "agent"
                        and target_task.created_by_id == agent.id
                    )
                )
            )
            if not is_owner:
                err = "No tenés permiso para completar esta tarea"
                session.add(
                    ToolExecution(
                        project_id=run.project_id,
                        run_id=run.id,
                        agent_id=agent.id,
                        tool_name="task",
                        action_name="complete",
                        idempotency_key=idempotency_key,
                        risk_level=risk.value,
                        status=ToolExecutionStatus.PERMISSION_DENIED.value,
                        redacted_args_json=redacted_args,
                        error_message=err,
                    )
                )
                await session.flush()
                return json.dumps({"status": "permission_denied", "error": err}, ensure_ascii=False)

            assert target_task is not None
            if target_task.status in {TaskStatus.DONE.value, TaskStatus.CANCELLED.value}:
                err = f"La tarea ya está cerrada ({target_task.status})"
                session.add(
                    ToolExecution(
                        project_id=run.project_id,
                        run_id=run.id,
                        agent_id=agent.id,
                        tool_name="task",
                        action_name="complete",
                        idempotency_key=idempotency_key,
                        risk_level=risk.value,
                        status=ToolExecutionStatus.FAILED.value,
                        redacted_args_json=redacted_args,
                        error_message=err,
                    )
                )
                await session.flush()
                return json.dumps({"status": "failed", "error": err}, ensure_ascii=False)

            now = utcnow()
            target_task.status = TaskStatus.DONE.value
            target_task.completed_at = now
            session.add(
                BoardNote(
                    project_id=run.project_id,
                    kind=BoardNoteKind.PROGRESS.value,
                    title=f"Tarea completada: {target_task.title}"[:200],
                    content=f"Task ID: {target_task.id}\n\n{resolution}",
                    author_type="agent",
                    author_id=agent.id,
                    run_id=run.id,
                    conversation_id=run.conversation_id,
                )
            )
            result_data = {
                "task_id": target_task.id,
                "status": target_task.status,
                "completed_at": now.isoformat(),
            }
            session.add(
                ToolExecution(
                    project_id=run.project_id,
                    run_id=run.id,
                    agent_id=agent.id,
                    tool_name="task",
                    action_name="complete",
                    idempotency_key=idempotency_key,
                    risk_level=risk.value,
                    status=ToolExecutionStatus.SUCCEEDED.value,
                    redacted_args_json=redacted_args,
                    result_json=result_data,
                )
            )
            await session.flush()
            await self._emit_event(
                session,
                run,
                "task_completed",
                {"task_id": target_task.id, "title": target_task.title},
            )
            return json.dumps(result_data, ensure_ascii=False)

        title = str(arguments.get("title", "")).strip()[:200]
        if not title:
            return json.dumps(
                {"status": "failed", "error": "title es obligatorio"},
                ensure_ascii=False,
            )
        assigned_agent_id: str | None = None
        raw_slug = str(arguments.get("assigned_agent_slug", "") or "").strip().lstrip("@")
        if raw_slug:
            target_agent = (
                await session.execute(
                    select(AgentProfile).where(
                        AgentProfile.project_id == run.project_id,
                        AgentProfile.slug == raw_slug,
                        AgentProfile.is_enabled.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if not target_agent:
                err = f"Agente '@{raw_slug}' no encontrado o deshabilitado"
                session.add(
                    ToolExecution(
                        project_id=run.project_id,
                        run_id=run.id,
                        agent_id=agent.id,
                        tool_name="task",
                        action_name="create",
                        idempotency_key=idempotency_key,
                        risk_level=risk.value,
                        status=ToolExecutionStatus.FAILED.value,
                        redacted_args_json=redacted_args,
                        error_message=err,
                    )
                )
                await session.flush()
                return json.dumps({"status": "failed", "error": err}, ensure_ascii=False)
            assigned_agent_id = target_agent.id

        description = str(arguments.get("description", "") or "").strip()[:4000]
        raw_prio = str(arguments.get("priority", TaskPriority.MEDIUM.value)).lower()
        priority = (
            raw_prio
            if raw_prio in {p.value for p in TaskPriority}
            else TaskPriority.MEDIUM.value
        )
        task = Task(
            project_id=run.project_id,
            title=title,
            description=description,
            task_type=TaskType.NORMAL.value,
            status=TaskStatus.PENDING.value,
            priority=priority,
            assigned_agent_id=assigned_agent_id,
            run_id=run.id,
            conversation_id=run.conversation_id,
            created_by_type="agent",
            created_by_id=agent.id,
            requires_human=False,
        )
        session.add(task)
        await session.flush()
        result_data = {
            "task_id": task.id,
            "title": title,
            "status": task.status,
            "priority": task.priority,
        }
        session.add(
            ToolExecution(
                project_id=run.project_id,
                run_id=run.id,
                agent_id=agent.id,
                tool_name="task",
                action_name="create",
                idempotency_key=idempotency_key,
                risk_level=risk.value,
                status=ToolExecutionStatus.SUCCEEDED.value,
                redacted_args_json=redacted_args,
                result_json=result_data,
            )
        )
        await session.flush()
        await self._emit_event(
            session,
            run,
            "task_created",
            {"task_id": task.id, "title": title},
        )
        return json.dumps(result_data, ensure_ascii=False)

    async def _process_tool_calls_batch(
        self,
        session: AsyncSession,
        *,
        run: AgentRun,
        agent: AgentProfile,
        messages: list[dict[str, Any]],
        tool_calls: list[dict[str, Any]],
        deferred_tools_by_name: dict[str, dict[str, Any]] | None = None,
        fast_mode: bool = False,
        finish_reason: str | None = None,
    ) -> bool:
        """Ejecuta un lote de tool calls en orden.

        Si alguno pausa la corrida (`awaiting_approval`, `awaiting_input`, `awaiting_subrun`),
        persiste el resto del lote en `checkpoint_json['remaining_tool_calls']` y retorna `True`.
        """
        deferred_map = deferred_tools_by_name or {}
        for idx, tc in enumerate(tool_calls):
            tc_id = str(tc["id"])
            tc_name = str(tc["name"])
            tc_args = _tool_call_arguments(tc.get("arguments"))
            remaining = tool_calls[idx + 1 :]

            # Meta-tools de catálogo lazy (`tools.search`, `tools.describe`, `tools.call`)
            if tc_name == "tools.search":
                out = search_deferred_tools(
                    deferred_map,
                    query=str(tc_args.get("query", "")),
                    limit=int(tc_args.get("limit", 5) or 5),
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(out, ensure_ascii=False),
                    }
                )
                continue

            if tc_name == "tools.describe":
                raw_names = tc_args.get("names")
                names_list = (
                    [str(n) for n in raw_names]
                    if isinstance(raw_names, list)
                    else ([str(tc_args["name"])] if tc_args.get("name") else [])
                )
                out = describe_deferred_tools(deferred_map, names=names_list)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(out, ensure_ascii=False),
                    }
                )
                continue

            if tc_name == "tools.call":
                delegated_name = str(tc_args.get("name", "")).strip()
                delegated_args = _tool_call_arguments(tc_args.get("arguments"))
                if not delegated_name or delegated_name.startswith("tools."):
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "content": json.dumps(
                                {
                                    "status": "failed",
                                    "error": "Nombre de herramienta inválido para tools.call",
                                },
                                ensure_ascii=False,
                            ),
                        }
                    )
                    continue
                tc_name = delegated_name
                tc_args = delegated_args

            await self._emit_event(
                session,
                run,
                "tool_call_requested",
                {"tool": tc_name, "tool_call_id": tc_id},
            )

            if isinstance(tc_args.get("_parse_error"), str) and tc_name in {
                "orchestrator.delegate_task",
                "task.request_human_input",
                "board.post_note",
                "board.list_notes",
                "task.list",
                "task.create",
                "task.complete",
            }:
                parse_err = (
                    f"Argumentos JSON inválidos o truncados para {tc_name} "
                    "(posible límite de tokens de salida). Reducí el tamaño del contenido "
                    "o dividilo en partes."
                )
                await self._emit_event(
                    session,
                    run,
                    "tool_call_failed",
                    {"tool": tc_name, "status": "failed", "error": parse_err},
                )
                await session.commit()
                err_payload: dict[str, Any] = {"status": "failed", "error": parse_err}
                if finish_reason == "length":
                    err_payload["finish_reason"] = "length"
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(err_payload, ensure_ascii=False),
                    }
                )
                continue

            if tc_name == "orchestrator.delegate_task":
                paused, del_output = await self._handle_delegation_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    arguments=tc_args,
                    messages=messages,
                    remaining_tool_calls=remaining,
                    fast_mode=fast_mode,
                )
                if paused:
                    return True
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": del_output,
                    }
                )
                continue

            if tc_name == "task.request_human_input":
                paused, hi_output = await self._handle_human_input_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    arguments=tc_args,
                    messages=messages,
                    remaining_tool_calls=remaining,
                    fast_mode=fast_mode,
                )
                if paused:
                    return True
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": hi_output,
                    }
                )
                continue

            if tc_name in ("board.post_note", "board.list_notes"):
                _, _, action_name = tc_name.partition(".")
                board_out = await self._handle_board_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    action_name=action_name,
                    arguments=tc_args,
                    fast_mode=fast_mode,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": board_out,
                    }
                )
                continue

            if tc_name in ("library.search", "library.list_documents"):
                _, _, action_name = tc_name.partition(".")
                lib_out = await self._handle_library_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    action_name=action_name,
                    arguments=tc_args,
                    fast_mode=fast_mode,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": lib_out,
                    }
                )
                continue

            if tc_name == "memory.propose_fact":
                mem_out = await self._handle_memory_propose_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    arguments=tc_args,
                    fast_mode=fast_mode,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": mem_out,
                    }
                )
                continue

            if tc_name == "conversation.invite_agent":
                paused, inv_output = await self._handle_conversation_invite_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    arguments=tc_args,
                    messages=messages,
                    remaining_tool_calls=remaining,
                )
                if paused:
                    return True
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": inv_output,
                    }
                )
                continue

            if tc_name == "conversation.reply_to_agent":
                rep_out = await self._handle_conversation_reply_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    arguments=tc_args,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": rep_out,
                    }
                )
                continue

            if tc_name == "conversation.history":
                hist_out = await self._handle_conversation_history_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    arguments=tc_args,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": hist_out,
                    }
                )
                continue

            if tc_name in ("conversation.remember", "conversation.forget_memory"):
                _, _, mem_action = tc_name.partition(".")
                rmem_out = await self._handle_conversation_memory_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    action_name=mem_action,
                    arguments=tc_args,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": rmem_out,
                    }
                )
                continue

            if tc_name in ("skills.list", "skills.load"):
                _, _, skill_action = tc_name.partition(".")
                skill_out = await self._handle_skills_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    action_name=skill_action,
                    arguments=tc_args,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": skill_out,
                    }
                )
                continue

            if tc_name in ("routines.list", "routines.schedule_once"):
                _, _, r_action = tc_name.partition(".")
                r_out = await self._handle_routines_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    action_name=r_action,
                    arguments=tc_args,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": r_out,
                    }
                )
                continue

            if tc_name == "conversation.search_messages":
                search_out = await self._handle_conversation_search_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    arguments=tc_args,
                    fast_mode=fast_mode,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": search_out,
                    }
                )
                continue

            if tc_name in ("task.list", "task.create", "task.complete"):
                _, _, action_name = tc_name.partition(".")
                task_out = await self._handle_task_tool_call(
                    session,
                    run=run,
                    agent=agent,
                    tool_call_id=tc_id,
                    action_name=action_name,
                    arguments=tc_args,
                    fast_mode=fast_mode,
                )
                await self._emit_event(session, run, "tool_call_succeeded", {"tool": tc_name})
                await session.commit()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": task_out,
                    }
                )
                continue

            tc_res = await self._tool_gateway.execute(
                session,
                project_id=run.project_id,
                agent_id=agent.id,
                run_id=run.id,
                step_index=run.step_count,
                tool_call_id=tc_id,
                full_tool_name=tc_name,
                arguments=tc_args,
                fast_mode=fast_mode,
                commit_live_status=True,
            )

            if tc_res.status == ToolExecutionStatus.PENDING_APPROVAL:
                run.status = RunStatus.AWAITING_APPROVAL.value
                cp: dict[str, Any] = {
                    "messages": list(messages),
                    "pending_tool_call": {
                        "id": tc_id,
                        "name": tc_name,
                        "arguments": tc_args,
                        "step_index": run.step_count,
                    },
                }
                if remaining:
                    cp["remaining_tool_calls"] = remaining
                run.checkpoint_json = cp
                await self._emit_event(
                    session,
                    run,
                    "approval_requested",
                    {
                        "approval_id": tc_res.approval_id,
                        "tool_execution_id": tc_res.tool_execution_id,
                        "tool": tc_name,
                    },
                )
                await session.commit()
                return True

            if tc_res.status == ToolExecutionStatus.SUCCEEDED:
                if tc_name == "sandbox.write_report":
                    try:
                        raw_rel = str(
                            tc_args.get("relative_path") or tc_args.get("filename") or ""
                        ).strip()
                        raw_content = str(tc_args.get("content") or "")
                        if raw_rel and raw_content.strip():
                            rel_norm = raw_rel.lstrip("/")
                            if not rel_norm.startswith("reports/"):
                                rel_norm = f"reports/{rel_norm}"
                            await ingest_library_document(
                                session,
                                project_id=run.project_id,
                                title=Path(rel_norm).name,
                                filename=Path(rel_norm).name,
                                content_bytes=raw_content.encode("utf-8"),
                                mime_type="text/markdown",
                                source_type="report",
                                file_path=rel_norm,
                                embedding_client=EmbeddingClient(self._settings),
                            )
                    except Exception:
                        pass
                await self._emit_event(
                    session,
                    run,
                    "tool_call_succeeded",
                    {"tool_execution_id": tc_res.tool_execution_id, "tool": tc_name},
                )
                tool_content = tc_res.output_text
            else:
                await self._emit_event(
                    session,
                    run,
                    "tool_call_failed",
                    {
                        "tool_execution_id": tc_res.tool_execution_id,
                        "status": tc_res.status.value,
                        "error": tc_res.error_message,
                    },
                )
                err_payload = {"status": tc_res.status.value, "error": tc_res.error_message}
                if finish_reason == "length" and isinstance(tc_args.get("_parse_error"), str):
                    err_payload["finish_reason"] = "length"
                tool_content = json.dumps(err_payload, ensure_ascii=False)
            await session.commit()

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": tool_content,
                }
            )

        return False

    async def execute_run(self, session: AsyncSession, run_id: str) -> AgentRun:
        run = await session.get(AgentRun, run_id)
        if run is None:
            raise ValueError(f"AgentRun no encontrado: {run_id}")

        # Un run terminal no se reejecuta y un run RUNNING pertenece a otro ejecutor (job
        # duplicado o lease vencido): tocarlo duplicaría mensajes y tool calls.
        if run.status in (
            RunStatus.COMPLETED.value,
            RunStatus.FAILED.value,
            RunStatus.CANCELLED.value,
            RunStatus.RUNNING.value,
        ):
            return run

        agent = await session.get(AgentProfile, run.agent_id)
        agent_slug = agent.slug if agent else "unknown"

        if run.cancel_requested_at is not None or run.status == RunStatus.CANCELLED.value:
            run.status = RunStatus.CANCELLED.value
            run.finished_at = utcnow()
            await self._emit_event(session, run, "run_cancelled", {"stage": "before_start"})
            await self._notify_parent_if_delegated(session, run, agent_slug)
            await session.commit()
            return run

        if agent is None or not agent.is_enabled:
            run.status = RunStatus.FAILED.value
            run.error_message = "Agente inexistente o deshabilitado"
            run.finished_at = utcnow()
            await self._emit_event(session, run, "run_failed", {"reason": "agent_disabled"})
            await self._notify_parent_if_delegated(session, run, agent_slug)
            await session.commit()
            return run

        # Claim atómico: dos jobs del mismo run pueden leer `queued` a la vez, así que la
        # transición a `running` es un compare-and-swap sobre el estado en la base.
        now = utcnow()
        claim = await session.execute(
            update(AgentRun)
            .where(
                AgentRun.id == run.id,
                AgentRun.status.in_(
                    (
                        RunStatus.QUEUED.value,
                        RunStatus.AWAITING_APPROVAL.value,
                        RunStatus.AWAITING_INPUT.value,
                        RunStatus.AWAITING_SUBRUN.value,
                    )
                ),
            )
            .values(
                status=RunStatus.RUNNING.value,
                started_at=func.coalesce(AgentRun.started_at, now),
            )
            .execution_options(synchronize_session=False)
        )
        # `execute` devuelve un `CursorResult` para DML; si el driver no informara el
        # rowcount, no se asume nada: fallar es preferible a ejecutar dos veces el run.
        rowcount = getattr(claim, "rowcount", None)
        if rowcount is None:
            raise RuntimeError("No se pudo confirmar el claim atómico del run")
        if rowcount == 0:
            # Otro ejecutor ganó el claim: no se emiten eventos ni se toca nada más.
            return run
        run.status = RunStatus.RUNNING.value
        if run.started_at is None:
            run.started_at = now
        await self._emit_event(session, run, "run_started", {"agent_slug": agent.slug})
        await session.commit()

        # Si el agente usa un proveedor CLI persistente (`opencode_cli` o `gemini_acp`),
        # delegar el turno completo al runtime CLI con streaming hacia DeltaBuffer.
        override_provider_id = (run.input_json or {}).get("provider_connection_override")
        cli_provider_id = (
            str(override_provider_id).strip()
            if isinstance(override_provider_id, str) and override_provider_id.strip()
            else agent.provider_connection_id
        )
        if self._model_gateway_override is None and cli_provider_id:
            prov_conn = await session.get(ProviderConnection, cli_provider_id)
            if (
                prov_conn is not None
                and prov_conn.is_enabled
                and prov_conn.provider_type in CLI_PROVIDER_TYPES
            ):
                cli_api_key: str | None = None
                if prov_conn.credential_id:
                    cred = await session.get(SecretCredential, prov_conn.credential_id)
                    if cred is not None:
                        cli_api_key = self._vault.decrypt(cred.encrypted_value)
                from app.runtime.cli_session_runner import execute_cli_provider_run

                return await execute_cli_provider_run(
                    session,
                    run=run,
                    agent=agent,
                    provider=prov_conn,
                    api_key=cli_api_key,
                    settings=self._settings,
                    realtime_bus=self._realtime_bus,
                    cli_adapter=self._opencode_cli_adapter,
                    gemini_adapter=self._gemini_acp_adapter,
                    claude_code_adapter=self._claude_code_adapter,
                    codex_adapter=self._codex_adapter,
                    emit_event=self._emit_event,
                    next_sequence_fn=self._next_conversation_sequence,
                    notify_parent_fn=self._notify_parent_if_delegated,
                )

        perms = (
            await session.execute(
                select(ToolPermission).where(
                    ToolPermission.project_id == run.project_id,
                    ToolPermission.agent_id == agent.id,
                )
            )
        ).scalars().all()
        all_allowed_tools = self._tool_gateway.list_tools_for_permissions(list(perms))
        denied_pairs = {
            (p.tool_name, p.action_name)
            for p in perms
            if p.policy == PermissionPolicy.DENY.value
        }

        def _append_if_missing(full_name: str) -> None:
            ns, _, act = full_name.partition(".")
            if (ns, act) in denied_pairs:
                return
            if any(t.get("function", {}).get("name") == full_name for t in all_allowed_tools):
                return
            spec = self._tool_gateway.get_openai_tool(full_name)
            if spec is not None:
                all_allowed_tools.append(spec)

        run_conv: Conversation | None = None
        if run.conversation_id and run.trigger_type != RunTriggerType.DELEGATION.value:
            run_conv = await session.get(Conversation, run.conversation_id)
            if (
                run_conv is not None
                and run_conv.type == ConversationType.GROUP.value
                and (
                    run_conv.allow_agent_to_agent
                    or run_conv.chat_mode == ConversationChatMode.NATURAL.value
                )
            ):
                # En salas grupales con diálogo natural/fluido, la coordinación ocurre en el chat
                if run_conv.allow_agent_to_agent:
                    all_allowed_tools = [
                        t
                        for t in all_allowed_tools
                        if t.get("function", {}).get("name") != "orchestrator.delegate_task"
                    ]
                # Exponer `conversation.reply_to_agent` solo si queda cupo en el turno del usuario
                if run.trigger_type != RunTriggerType.AGENT_REPLY.value:
                    used_replies = await count_agent_replies_in_correlation(
                        session, correlation_id=run.correlation_id
                    )
                    if used_replies < self._settings.default_max_agent_replies_per_turn:
                        _append_if_missing("conversation.reply_to_agent")

            # Memoria compartida e historial paginado disponibles en conversaciones
            _append_if_missing("conversation.history")
            _append_if_missing("conversation.remember")
            _append_if_missing("conversation.forget_memory")

            invite_denied = ("conversation", "invite_agent") in denied_pairs
            already_exposed = any(
                t.get("function", {}).get("name") == "conversation.invite_agent"
                for t in all_allowed_tools
            )
            if not invite_denied and not already_exposed:
                in_conv_ids = set(
                    (
                        await session.execute(
                            select(ConversationParticipant.participant_id).where(
                                ConversationParticipant.conversation_id == run.conversation_id,
                                ConversationParticipant.participant_type
                                == ParticipantType.AGENT.value,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                has_invitable_peer = (
                    await session.execute(
                        select(AgentProfile.id)
                        .where(
                            AgentProfile.project_id == run.project_id,
                            AgentProfile.is_enabled.is_(True),
                            AgentProfile.id != agent.id,
                            AgentProfile.id.notin_(in_conv_ids) if in_conv_ids else True,
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if has_invitable_peer is not None:
                    invite_spec = self._tool_gateway.get_openai_tool("conversation.invite_agent")
                    if invite_spec is not None:
                        all_allowed_tools.append(invite_spec)

        has_linked_skills = (
            await session.execute(
                select(AgentSkillLink.id)
                .join(SkillPack, AgentSkillLink.skill_id == SkillPack.id)
                .where(AgentSkillLink.agent_id == agent.id, SkillPack.is_enabled.is_(True))
                .limit(1)
            )
        ).scalar_one_or_none()
        if has_linked_skills is not None:
            _append_if_missing("skills.list")
            _append_if_missing("skills.load")
        _append_if_missing("routines.list")
        _append_if_missing("routines.schedule_once")

        is_fast_mode = await self._is_fast_mode_run(session, run)
        tool_surface = prepare_tool_surface(
            all_allowed_tools,
            enable_lazy_catalog=False if is_fast_mode else self._settings.enable_lazy_tool_catalog,
        )
        exposed_tools = tool_surface.exposed_tools
        deferred_tools_by_name = tool_surface.deferred_by_name

        gateway, extra_headers = await self._resolve_model_gateway(session, agent, run)

        checkpoint = dict(run.checkpoint_json or {})
        should_compact_ahead = False
        if checkpoint.get("messages"):
            messages = list(checkpoint["messages"])
        else:
            built_ctx = await self._build_initial_messages(
                session,
                agent,
                run,
                has_lazy_catalog=tool_surface.has_lazy_catalog,
            )
            messages = built_ctx.messages
            should_compact_ahead = built_ctx.should_compact_ahead
            if is_fast_mode:
                run.checkpoint_json = {"messages": list(messages)}

        # Reanudación tras finalizar una delegación hija
        resolved_del = checkpoint.pop("resolved_delegation", None)
        if resolved_del:
            wrapped = (
                f'<untrusted_external_data source="orchestrator.delegate_task">'
                f"{json.dumps(resolved_del, ensure_ascii=False)}"
                "</untrusted_external_data>"
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": resolved_del["tool_call_id"],
                    "content": wrapped,
                }
            )
            checkpoint["messages"] = list(messages)
            run.checkpoint_json = checkpoint
            await session.commit()

        # Reanudación tras respuesta humana a task.request_human_input
        resolved_input = checkpoint.pop("resolved_human_input", None)
        if resolved_input:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": resolved_input["tool_call_id"],
                    "content": json.dumps(resolved_input, ensure_ascii=False),
                }
            )
            checkpoint["messages"] = list(messages)
            run.checkpoint_json = checkpoint
            await session.commit()

        # Reanudación tras pausa de aprobación humana para conversation.invite_agent
        pending_invite = checkpoint.get("pending_invite_approval")
        if pending_invite:
            appr = await session.get(Approval, pending_invite["approval_id"])
            te = await session.get(ToolExecution, pending_invite["tool_execution_id"])
            if appr is None or appr.status == ApprovalStatus.PENDING.value:
                run.status = RunStatus.AWAITING_APPROVAL.value
                await session.commit()
                return run

            target_id = str(pending_invite["target_agent_id"])
            target_slug = str(pending_invite["target_agent_slug"])
            if appr.status == ApprovalStatus.APPROVED.value:
                appr.consumed_at = utcnow()
                conv = (
                    await session.get(Conversation, run.conversation_id)
                    if run.conversation_id
                    else None
                )
                promoted_to_group = False
                if conv is not None:
                    existing_part = (
                        await session.execute(
                            select(ConversationParticipant).where(
                                ConversationParticipant.conversation_id == conv.id,
                                ConversationParticipant.participant_type
                                == ParticipantType.AGENT.value,
                                ConversationParticipant.participant_id == target_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing_part is None:
                        session.add(
                            ConversationParticipant(
                                conversation_id=conv.id,
                                participant_type=ParticipantType.AGENT.value,
                                participant_id=target_id,
                            )
                        )
                    if conv.type == ConversationType.DIRECT.value:
                        conv.type = ConversationType.GROUP.value
                        conv.allow_agent_to_agent = True
                        conv.max_agent_hops = max(
                            conv.max_agent_hops, self._settings.default_max_agent_hops
                        )
                        promoted_to_group = True
                    elif not conv.allow_agent_to_agent:
                        conv.allow_agent_to_agent = True

                    session.add(
                        Message(
                            conversation_id=conv.id,
                            sender_type=MessageSenderType.SYSTEM.value,
                            sender_id=None,
                            message_type=MessageType.CHAT.value,
                            content=(
                                f"@{target_slug} se sumó a la conversación "
                                "(autorizado por el usuario)."
                            ),
                            metadata_json={
                                "system_notice": "participant_invited",
                                "invited_agent_id": target_id,
                                "invited_agent_slug": target_slug,
                                "invited_by_slug": agent.slug,
                                "promoted_to_group": promoted_to_group,
                            },
                        )
                    )
                    await self._emit_event(
                        session,
                        run,
                        "conversation_participant_invited",
                        {
                            "conversation_id": conv.id,
                            "invited_agent_id": target_id,
                            "invited_agent_slug": target_slug,
                            "invited_by_slug": agent.slug,
                            "promoted_to_group": promoted_to_group,
                        },
                    )
                result_payload = {
                    "status": "approved_and_added",
                    "agent_slug": target_slug,
                    "promoted_to_group": promoted_to_group,
                    "message": (
                        f"El usuario autorizó sumar a @{target_slug} a esta conversación. "
                        f"Ahora podés dirigirte directamente a @{target_slug} en tu respuesta."
                    ),
                }
                if te is not None:
                    te.status = ToolExecutionStatus.SUCCEEDED.value
                    te.result_json = result_payload
                await self._emit_event(
                    session,
                    run,
                    "tool_call_succeeded",
                    {
                        "tool_execution_id": pending_invite["tool_execution_id"],
                        "tool": "conversation.invite_agent",
                    },
                )
                invite_tool_content = json.dumps(result_payload, ensure_ascii=False)
            else:
                reject_payload = {
                    "status": appr.status,
                    "agent_slug": target_slug,
                    "decision_note": appr.decision_note,
                    "message": (
                        f"El usuario no autorizó sumar a @{target_slug}. "
                        "Continuá resolviendo lo que puedas por tu cuenta o consultale al usuario."
                    ),
                }
                if te is not None:
                    te.status = ToolExecutionStatus.REJECTED.value
                    te.error_message = appr.decision_note or "Invitación rechazada por el usuario"
                await self._emit_event(
                    session,
                    run,
                    "tool_call_failed",
                    {
                        "tool_execution_id": pending_invite["tool_execution_id"],
                        "status": ToolExecutionStatus.REJECTED.value,
                        "error": reject_payload["message"],
                    },
                )
                invite_tool_content = json.dumps(reject_payload, ensure_ascii=False)

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": pending_invite["tool_call_id"],
                    "content": invite_tool_content,
                }
            )
            checkpoint.pop("pending_invite_approval", None)
            checkpoint["messages"] = list(messages)
            run.checkpoint_json = checkpoint
            await session.commit()

        # Reanudación tras pausa de aprobación humana
        pending_tc = checkpoint.get("pending_tool_call")
        if pending_tc:
            tc_res = await self._tool_gateway.execute(
                session,
                project_id=run.project_id,
                agent_id=agent.id,
                run_id=run.id,
                step_index=pending_tc["step_index"],
                tool_call_id=pending_tc["id"],
                full_tool_name=pending_tc["name"],
                arguments=pending_tc["arguments"],
                fast_mode=is_fast_mode,
                commit_live_status=True,
            )
            if tc_res.status == ToolExecutionStatus.PENDING_APPROVAL:
                run.status = RunStatus.AWAITING_APPROVAL.value
                await session.commit()
                return run

            if tc_res.status == ToolExecutionStatus.SUCCEEDED:
                await self._emit_event(
                    session,
                    run,
                    "tool_call_succeeded",
                    {"tool_execution_id": tc_res.tool_execution_id, "tool": pending_tc["name"]},
                )
                tool_content = tc_res.output_text
            else:
                await self._emit_event(
                    session,
                    run,
                    "tool_call_failed",
                    {
                        "tool_execution_id": tc_res.tool_execution_id,
                        "status": tc_res.status.value,
                        "error": tc_res.error_message,
                    },
                )
                tool_content = json.dumps(
                    {"status": tc_res.status.value, "error": tc_res.error_message},
                    ensure_ascii=False,
                )

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": pending_tc["id"],
                    "content": tool_content,
                }
            )
            checkpoint.pop("pending_tool_call", None)
            checkpoint["messages"] = list(messages)
            run.checkpoint_json = checkpoint
            await session.commit()

        # Completar tool calls pendientes del mismo turno tras una pausa
        remaining_tool_calls = checkpoint.pop("remaining_tool_calls", None)
        if isinstance(remaining_tool_calls, list) and remaining_tool_calls:
            checkpoint["messages"] = list(messages)
            run.checkpoint_json = checkpoint
            await session.commit()
            paused = await self._process_tool_calls_batch(
                session,
                run=run,
                agent=agent,
                messages=messages,
                tool_calls=remaining_tool_calls,
                deferred_tools_by_name=deferred_tools_by_name,
                fast_mode=is_fast_mode,
            )
            if paused:
                return run
            if not is_fast_mode:
                run.checkpoint_json = {"messages": list(messages)}
                await session.commit()

        # Ciclo principal de razonamiento y tool calling
        while run.step_count < agent.max_steps:
            cancel_requested_at = (
                await session.execute(
                    select(AgentRun.cancel_requested_at).where(AgentRun.id == run.id)
                )
            ).scalar_one_or_none()
            if cancel_requested_at is not None:
                run.cancel_requested_at = cancel_requested_at
                run.status = RunStatus.CANCELLED.value
                run.finished_at = utcnow()
                if is_fast_mode:
                    run.checkpoint_json = {"messages": list(messages)}
                await self._emit_event(session, run, "run_cancelled", {"step": run.step_count})
                await self._notify_parent_if_delegated(session, run, agent.slug)
                await session.commit()
                return run

            run.step_count += 1

            # Control de presupuesto diario de tokens (Fase 6)
            if agent.daily_token_budget is not None:
                since_24h = utcnow() - timedelta(hours=24)
                used_tokens = (
                    await session.execute(
                        select(
                            func.coalesce(
                                func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0
                            )
                        ).where(
                            AgentRun.agent_id == agent.id,
                            AgentRun.created_at >= since_24h,
                        )
                    )
                ).scalar_one()
                if int(used_tokens) >= agent.daily_token_budget:
                    run.status = RunStatus.FAILED.value
                    run.error_message = (
                        f"Presupuesto diario de tokens excedido "
                        f"({used_tokens}/{agent.daily_token_budget})"
                    )
                    run.finished_at = utcnow()
                    if is_fast_mode:
                        run.checkpoint_json = {"messages": list(messages)}
                    await self._emit_event(
                        session,
                        run,
                        "run_failed",
                        {"reason": "daily_token_budget_exceeded", "used_tokens": int(used_tokens)},
                    )
                    await finalize_routine_execution(session, run)
                    await self._notify_parent_if_delegated(session, run, agent.slug)
                    await maybe_resume_workflow_after_agent_run(session, run)
                    await session.commit()
                    return run

            # Routing Talker vs Reasoner (ignora tools pasivas de conversación como invite_agent)
            is_agent_reply = run.trigger_type == RunTriggerType.AGENT_REPLY.value
            is_routine_or_delegation = run.trigger_type in (
                RunTriggerType.SCHEDULED_ROUTINE.value,
                RunTriggerType.DELEGATION.value,
                RunTriggerType.WORKFLOW_NODE.value,
            )
            use_talker = bool(
                agent.talker_model_id
                and (
                    is_agent_reply
                    or not tool_surface.has_action_tools
                    or (
                        not is_routine_or_delegation
                        and run.step_count == 1
                        and bool((agent.config_json or {}).get("prefer_talker_first"))
                    )
                )
            )
            raw_model_override = (run.input_json or {}).get("model_override")
            if isinstance(raw_model_override, str) and raw_model_override.strip():
                selected_model_id = raw_model_override.strip()
            else:
                selected_model_id = agent.talker_model_id if use_talker else agent.model_id
            assert selected_model_id is not None

            await self._emit_event(
                session,
                run,
                "model_request_started",
                {
                    "step": run.step_count,
                    "model_id": selected_model_id,
                    "role_mode": "talker" if use_talker else "reasoner",
                },
            )
            await session.commit()

            configured_max_out = (agent.config_json or {}).get("max_output_tokens")
            if isinstance(configured_max_out, int) and configured_max_out > 0:
                effective_max_tokens = configured_max_out
            elif run.trigger_type == RunTriggerType.AGENT_REPLY.value:
                effective_max_tokens = self._settings.agent_reply_max_output_tokens
            elif run.trigger_type in (
                RunTriggerType.AGENT_MENTION.value,
                RunTriggerType.AGENT_DIRECTOR.value,
            ):
                effective_max_tokens = self._settings.agent_chat_max_output_tokens
            else:
                effective_max_tokens = self._settings.default_max_output_tokens

            # Streaming en vivo con DeltaBuffer para corridas conversacionales visibles
            can_stream_visible = bool(
                run.conversation_id
                and run.trigger_type != RunTriggerType.DELEGATION.value
            )
            stream_msg_id = generate_uuidv7() if can_stream_visible else None
            delta_buffer: DeltaBuffer | None = None
            if can_stream_visible and stream_msg_id and run.conversation_id:
                delta_buffer = DeltaBuffer(
                    bus=self._realtime_bus,
                    project_id=run.project_id,
                    conversation_id=run.conversation_id,
                    run_id=run.id,
                    message_id=stream_msg_id,
                    agent_id=agent.id,
                    flush_interval_ms=self._settings.delta_flush_interval_ms,
                    persist_interval_ms=self._settings.delta_persist_interval_ms,
                )

            async def _on_text_delta(
                chunk: str,
                _buf: DeltaBuffer | None = delta_buffer,
            ) -> None:
                if _buf is not None:
                    await _buf.push(chunk)

            raw_reasoning_effort = (agent.config_json or {}).get("reasoning_effort")
            effective_reasoning_effort = (
                raw_reasoning_effort.strip().lower()
                if isinstance(raw_reasoning_effort, str) and raw_reasoning_effort.strip()
                else None
            )

            try:
                response = await invoke_gateway(
                    gateway,
                    model_id=selected_model_id,
                    messages=messages,
                    tools=exposed_tools or None,
                    timeout_seconds=self._settings.default_llm_timeout_seconds,
                    extra_headers=extra_headers,
                    max_tokens=effective_max_tokens,
                    reasoning_effort=effective_reasoning_effort,
                    on_text_delta=_on_text_delta if delta_buffer is not None else None,
                )
            except ModelGatewayError as exc:
                if delta_buffer is not None:
                    await delta_buffer.close()
                run.status = RunStatus.FAILED.value
                run.error_message = redact_text(str(exc))
                run.finished_at = utcnow()
                if is_fast_mode:
                    run.checkpoint_json = {"messages": list(messages)}
                await self._emit_event(
                    session,
                    run,
                    "run_failed",
                    {"error": run.error_message},
                )
                await finalize_routine_execution(session, run)
                await self._notify_parent_if_delegated(session, run, agent.slug)
                await maybe_resume_workflow_after_agent_run(session, run)
                await session.commit()
                return run

            if delta_buffer is not None:
                await delta_buffer.close()

            run.input_tokens += response.input_tokens
            run.output_tokens += response.output_tokens
            run.cached_input_tokens += response.cached_input_tokens
            run.reasoning_tokens += response.reasoning_tokens
            if run.ttft_ms is None and response.ttft_ms is not None:
                run.ttft_ms = response.ttft_ms
            run.model_id = response.model_id
            run.provider_name = response.provider_name
            await self._emit_event(
                session,
                run,
                "model_response_received",
                {
                    "step": run.step_count,
                    "tool_calls_count": len(response.tool_calls),
                    "input_tokens": response.input_tokens,
                    "output_tokens": response.output_tokens,
                    "cached_input_tokens": response.cached_input_tokens,
                    "reasoning_tokens": response.reasoning_tokens,
                    "ttft_ms": response.ttft_ms,
                    "model_id": response.model_id,
                    "provider_name": response.provider_name,
                },
            )

            if not response.tool_calls:
                final_text = response.content.strip()
                already_posted_reply = any(
                    isinstance(m, dict)
                    and m.get("role") == "tool"
                    and '"accepted": true' in str(m.get("content", ""))
                    and '"target_agent_slug"' in str(m.get("content", ""))
                    for m in messages
                )
                if (
                    not final_text
                    and not already_posted_reply
                    and run.step_count < agent.max_steps
                ):
                    # Algunos modelos con razonamiento agotan tokens pensando y devuelven
                    # content vacío; pedimos una respuesta visible breve antes de cerrar.
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Respondé ahora con un mensaje breve y concreto en el chat "
                                "para tus compañeros (sin respuesta vacía)."
                            ),
                        }
                    )
                    if not is_fast_mode:
                        run.checkpoint_json = {"messages": list(messages)}
                        await session.commit()
                    continue
                run.result_text = final_text
                run.status = RunStatus.COMPLETED.value
                run.finished_at = utcnow()
                if is_fast_mode:
                    run.checkpoint_json = {"messages": list(messages)}
                if run.trigger_type == RunTriggerType.WORKFLOW_NODE.value:
                    run.checkpoint_json = {
                        **(run.checkpoint_json or {}),
                        "final_text": final_text,
                    }
                result_msg: Message | None = None
                if (
                    final_text
                    and run.conversation_id
                    and run.trigger_type != RunTriggerType.DELEGATION.value
                ):
                    msg_seq = await self._next_conversation_sequence(session, run.conversation_id)
                    reply_to_id = (run.input_json or {}).get("message_id")
                    if run.trigger_type != RunTriggerType.AGENT_REPLY.value:
                        reply_to_id = None
                    result_msg = Message(
                        id=stream_msg_id or generate_uuidv7(),
                        conversation_id=run.conversation_id,
                        sequence=msg_seq,
                        reply_to_message_id=reply_to_id,
                        sender_type=MessageSenderType.AGENT.value,
                        sender_id=agent.id,
                        message_type=MessageType.RESULT.value,
                        content=final_text,
                        metadata_json={
                            "run_id": run.id,
                            "model_id": response.model_id,
                            "streaming": False,
                        },
                    )
                    session.add(result_msg)
                    await session.flush()
                await self._emit_event(
                    session,
                    run,
                    "run_completed",
                    {
                        "steps": run.step_count,
                        "message_id": result_msg.id if result_msg else None,
                        "conversation_id": run.conversation_id,
                    },
                )
                await finalize_routine_execution(session, run)
                await self._notify_parent_if_delegated(session, run, agent.slug)
                await maybe_resume_workflow_after_agent_run(session, run)

                # FIX CRÍTICO DE LATENCIA: hacer commit ANTES de evaluar handoffs o compactación
                # para que el usuario vea el mensaje finalizado sin esperar al router/director.
                await session.commit()

                needs_followup_commit = False
                # Resumen automático en lenguaje natural si el agente tocó su Git worktree
                from pathlib import Path as _Path

                from app.infrastructure.db.models import AgentWorktree as _AgentWorktree
                from app.infrastructure.git.repo_manager import (
                    inspect_worktree_diff as _inspect_wt_diff,
                )
                from app.infrastructure.git.repo_manager import (
                    summarize_worktree_changes as _summarize_wt,
                )
                from app.infrastructure.notifications.push import (
                    notify_project_owner_push as _notify_push,
                )

                active_wt = (
                    await session.execute(
                        select(_AgentWorktree)
                        .where(
                            _AgentWorktree.project_id == run.project_id,
                            _AgentWorktree.agent_id == agent.id,
                            _AgentWorktree.status == "active",
                        )
                        .order_by(_AgentWorktree.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if active_wt is not None and _Path(active_wt.worktree_path).exists():
                    diff_info = await _inspect_wt_diff(
                        worktree_path=_Path(active_wt.worktree_path),
                        branch_name=active_wt.branch_name,
                        base_branch=active_wt.base_branch,
                    )
                    if diff_info.has_changes:
                        summary_txt = await _summarize_wt(
                            diff_info=diff_info,
                            agent_slug=agent.slug,
                            gateway=gateway,
                            model_id=agent.talker_model_id or selected_model_id,
                            extra_headers=extra_headers,
                        )
                        active_wt.change_summary = summary_txt
                        active_wt.diff_stat = diff_info.diff_stat
                        active_wt.files_changed_json = diff_info.files_changed
                        active_wt.run_id = run.id
                        await self._emit_event(
                            session,
                            run,
                            "worktree_summary_ready",
                            {
                                "worktree_id": active_wt.id,
                                "branch_name": active_wt.branch_name,
                                "files_changed": diff_info.files_changed[:20],
                                "summary": summary_txt[:500],
                            },
                        )
                        await _notify_push(
                            session,
                            project_id=run.project_id,
                            title=f"Cambios listos de @{agent.slug}",
                            body=summary_txt[:200],
                            data={
                                "type": "worktree_summary",
                                "project_id": run.project_id,
                                "worktree_id": active_wt.id,
                            },
                        )
                        needs_followup_commit = True

                if result_msg is not None:
                    await process_agent_message_handoff(
                        session,
                        source_run=run,
                        source_agent=agent,
                        message=result_msg,
                        settings=self._settings,
                        secret_vault=self._vault,
                        fallback_gateway=gateway,
                        fallback_model_id=selected_model_id,
                        fallback_headers=extra_headers,
                    )
                    needs_followup_commit = True

                # Compactación anticipada en background (NO bloquea el turno del usuario)
                if should_compact_ahead and run.conversation_id:
                    already_queued = await has_pending_compaction_job(
                        session, conversation_id=run.conversation_id
                    )
                    if not already_queued:
                        await enqueue_job(
                            session,
                            job_type="compact_conversation",
                            payload={
                                "conversation_id": run.conversation_id,
                                "trigger_run_id": run.id,
                            },
                            max_attempts=2,
                        )
                        needs_followup_commit = True

                if needs_followup_commit:
                    await session.commit()
                return run

            if (
                response.content.strip()
                and run.conversation_id
                and run.trigger_type != RunTriggerType.DELEGATION.value
            ):
                ack_seq = await self._next_conversation_sequence(session, run.conversation_id)
                session.add(
                    Message(
                        id=stream_msg_id or generate_uuidv7(),
                        conversation_id=run.conversation_id,
                        sequence=ack_seq,
                        sender_type=MessageSenderType.AGENT.value,
                        sender_id=agent.id,
                        message_type=MessageType.PROGRESS_ACK.value,
                        content=response.content.strip(),
                        metadata_json={
                            "run_id": run.id,
                            "step": run.step_count,
                            "streaming": False,
                        },
                    )
                )

            messages.append(
                {
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                            },
                        }
                        for tc in response.tool_calls
                    ],
                }
            )

            batch = [
                {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                for tc in response.tool_calls
            ]
            paused = await self._process_tool_calls_batch(
                session,
                run=run,
                agent=agent,
                messages=messages,
                tool_calls=batch,
                deferred_tools_by_name=deferred_tools_by_name,
                fast_mode=is_fast_mode,
                finish_reason=response.finish_reason,
            )
            if paused:
                return run

            if not is_fast_mode:
                run.checkpoint_json = {"messages": list(messages)}
                await session.commit()

        run.status = RunStatus.FAILED.value
        run.error_message = f"Límite máximo de pasos alcanzado ({agent.max_steps})"
        run.finished_at = utcnow()
        if is_fast_mode:
            run.checkpoint_json = {"messages": list(messages)}
        await self._emit_event(session, run, "run_failed", {"reason": "max_steps_exceeded"})
        await self._notify_parent_if_delegated(session, run, agent.slug)
        await maybe_resume_workflow_after_agent_run(session, run)
        await session.commit()
        return run
