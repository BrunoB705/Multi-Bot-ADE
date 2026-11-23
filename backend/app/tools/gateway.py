from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import canonical_args_sha256, redact_structure, redact_text
from app.domain.enums import (
    ApprovalStatus,
    PermissionPolicy,
    RiskLevel,
    ToolExecutionStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import Approval, ToolExecution, ToolPermission


@dataclass(slots=True)
class ToolSpec:
    tool_name: str
    action_name: str
    description: str
    risk_level: RiskLevel
    parameters_schema: dict[str, Any]
    handler: Callable[[dict[str, Any], Settings], Awaitable[dict[str, Any]]]

    @property
    def full_name(self) -> str:
        return f"{self.tool_name}.{self.action_name}"

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.full_name,
                "description": self.description,
                "parameters": self.parameters_schema,
            },
        }


@dataclass(slots=True)
class ToolGatewayResult:
    status: ToolExecutionStatus
    tool_execution_id: str
    output_text: str = ""
    approval_id: str | None = None
    error_message: str | None = None


def _resolve_safe_sandbox_path(root: Path, relative_path: str) -> Path:
    resolved_root = root.resolve()
    candidate = (resolved_root / relative_path).resolve()
    if resolved_root not in candidate.parents and candidate != resolved_root:
        raise ValueError("Ruta fuera del sandbox permitido")
    return candidate


async def _sandbox_read_file(args: dict[str, Any], settings: Settings) -> dict[str, Any]:
    rel = str(args.get("relative_path", "")).strip()
    if not rel:
        raise ValueError("relative_path es obligatorio")
    target = _resolve_safe_sandbox_path(settings.sandbox_root, rel)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"Archivo no encontrado en sandbox: {rel}")
    content = target.read_text(encoding="utf-8")[:8000]
    return {"path": rel, "content": content}


async def _sandbox_write_draft_report(args: dict[str, Any], settings: Settings) -> dict[str, Any]:
    filename = Path(str(args.get("filename", "")).strip()).name
    content = str(args.get("content", ""))
    if not filename or not filename.endswith(".md"):
        raise ValueError("filename debe ser un archivo .md válido")
    drafts_dir = settings.sandbox_root.resolve() / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    target = _resolve_safe_sandbox_path(drafts_dir, filename)
    target.write_text(content, encoding="utf-8")
    return {"written_path": f"drafts/{filename}", "bytes": len(content.encode("utf-8"))}


async def _sandbox_delete_all(args: dict[str, Any], settings: Settings) -> dict[str, Any]:
    raise PermissionError("Operación crítica bloqueada por política")


async def _orchestrator_delegate_placeholder(
    args: dict[str, Any], settings: Settings
) -> dict[str, Any]:
    raise RuntimeError("orchestrator.delegate_task debe ejecutarse a través de AgentRuntime")


async def _runtime_internal_placeholder(
    args: dict[str, Any], settings: Settings
) -> dict[str, Any]:
    raise RuntimeError("Esta herramienta interna debe ejecutarse a través de AgentRuntime")


def build_default_tool_registry() -> dict[str, ToolSpec]:
    specs = [
        ToolSpec(
            tool_name="orchestrator",
            action_name="delegate_task",
            description=(
                "Delega una subtarea acotada a otro agente del mismo proyecto "
                "enviando únicamente un ContextPacket explícito."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "target_agent_slug": {"type": "string"},
                    "objective": {"type": "string"},
                    "relevant_facts": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "expected_output": {"type": "string"},
                },
                "required": ["target_agent_slug", "objective"],
            },
            handler=_orchestrator_delegate_placeholder,
        ),
        ToolSpec(
            tool_name="task",
            action_name="request_human_input",
            description=(
                "Pausa la corrida y solicita información o decisión al usuario "
                "en la bandeja de tareas pendientes."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "question": {"type": "string"},
                    "priority": {
                        "type": "string",
                        "enum": ["low", "medium", "high", "urgent"],
                    },
                },
                "required": ["title", "question"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="board",
            action_name="post_note",
            description=(
                "Publica una nota informativa (finding, decision, blocker, progress) "
                "en el tablero compartido del proyecto."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["finding", "decision", "blocker", "progress"],
                    },
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["kind", "title", "content"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="board",
            action_name="list_notes",
            description="Consulta las notas recientes del tablero del proyecto (solo lectura).",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {"limit": {"type": "integer"}},
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="read_file",
            description="Lee un archivo de texto dentro del directorio sandbox autorizado.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {"relative_path": {"type": "string"}},
                "required": ["relative_path"],
            },
            handler=_sandbox_read_file,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="write_draft_report",
            description="Escribe un borrador .md en sandbox/drafts (requiere aprobación humana).",
            risk_level=RiskLevel.HIGH,
            parameters_schema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["filename", "content"],
            },
            handler=_sandbox_write_draft_report,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="delete_all",
            description="Operación destructiva crítica bloqueada por defecto.",
            risk_level=RiskLevel.CRITICAL,
            parameters_schema={"type": "object", "properties": {}},
            handler=_sandbox_delete_all,
        ),
    ]
    return {s.full_name: s for s in specs}


class ToolGateway:
    """Punto único de control, permisos, aprobaciones de uso único y auditoría."""

    def __init__(
        self,
        settings: Settings,
        registry: dict[str, ToolSpec] | None = None,
    ) -> None:
        self._settings = settings
        self._registry = registry or build_default_tool_registry()

    def list_tools_for_permissions(self, permissions: list[ToolPermission]) -> list[dict[str, Any]]:
        allowed_keys = {
            f"{p.tool_name}.{p.action_name}"
            for p in permissions
            if p.policy != PermissionPolicy.DENY.value
        }
        return [
            spec.to_openai_tool()
            for key, spec in self._registry.items()
            if key in allowed_keys and spec.risk_level != RiskLevel.CRITICAL
        ]

    async def execute(
        self,
        session: AsyncSession,
        *,
        project_id: str,
        agent_id: str,
        run_id: str,
        step_index: int,
        tool_call_id: str,
        full_tool_name: str,
        arguments: dict[str, Any],
    ) -> ToolGatewayResult:
        spec = self._registry.get(full_tool_name)
        if spec is None:
            tool_name, _, action_name = full_tool_name.partition(".")
            redacted = redact_structure(arguments)
            exec_row = ToolExecution(
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
                tool_name=tool_name or full_tool_name,
                action_name=action_name or "unknown",
                idempotency_key=f"{run_id}:{step_index}:{tool_call_id}",
                risk_level=RiskLevel.CRITICAL.value,
                status=ToolExecutionStatus.PERMISSION_DENIED.value,
                redacted_args_json=redacted,
                error_message=f"Herramienta desconocida: {full_tool_name}",
            )
            session.add(exec_row)
            await session.flush()
            return ToolGatewayResult(
                status=ToolExecutionStatus.PERMISSION_DENIED,
                tool_execution_id=exec_row.id,
                error_message=exec_row.error_message,
            )

        idempotency_key = f"{run_id}:{step_index}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        args_hash = canonical_args_sha256(spec.tool_name, spec.action_name, arguments)

        # 1. Bloqueo incondicional de riesgo crítico
        if spec.risk_level == RiskLevel.CRITICAL:
            exec_row = ToolExecution(
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
                tool_name=spec.tool_name,
                action_name=spec.action_name,
                idempotency_key=idempotency_key,
                risk_level=spec.risk_level.value,
                status=ToolExecutionStatus.PERMISSION_DENIED.value,
                redacted_args_json=redacted_args,
                error_message="Operación crítica bloqueada por política de seguridad",
            )
            session.add(exec_row)
            await session.flush()
            return ToolGatewayResult(
                status=ToolExecutionStatus.PERMISSION_DENIED,
                tool_execution_id=exec_row.id,
                error_message=exec_row.error_message,
            )

        # 2. Verificación de permiso explícito (Deny by default)
        perm_stmt = select(ToolPermission).where(
            ToolPermission.project_id == project_id,
            ToolPermission.agent_id == agent_id,
            ToolPermission.tool_name == spec.tool_name,
            ToolPermission.action_name == spec.action_name,
        )
        perm = (await session.execute(perm_stmt)).scalar_one_or_none()
        if perm is None or perm.policy == PermissionPolicy.DENY.value:
            exec_row = ToolExecution(
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
                tool_name=spec.tool_name,
                action_name=spec.action_name,
                idempotency_key=idempotency_key,
                risk_level=spec.risk_level.value,
                status=ToolExecutionStatus.PERMISSION_DENIED.value,
                redacted_args_json=redacted_args,
                error_message=f"Permiso denegado para {spec.full_name}",
            )
            session.add(exec_row)
            await session.flush()
            return ToolGatewayResult(
                status=ToolExecutionStatus.PERMISSION_DENIED,
                tool_execution_id=exec_row.id,
                error_message=exec_row.error_message,
            )

        # 3. Verificación de aprobación humana para riesgo alto o política require_approval
        needs_approval = (
            spec.risk_level == RiskLevel.HIGH
            or perm.policy == PermissionPolicy.REQUIRE_APPROVAL.value
        )

        existing_exec = (
            await session.execute(
                select(ToolExecution).where(ToolExecution.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()

        approval_to_consume: Approval | None = None
        if needs_approval:
            appr_stmt = (
                select(Approval)
                .where(
                    Approval.run_id == run_id,
                    Approval.args_sha256 == args_hash,
                )
                .order_by(Approval.created_at.desc())
                .limit(1)
            )
            existing_appr = (await session.execute(appr_stmt)).scalar_one_or_none()

            if existing_appr and existing_appr.status == ApprovalStatus.APPROVED.value:
                if existing_appr.consumed_at is not None:
                    return ToolGatewayResult(
                        status=ToolExecutionStatus.PERMISSION_DENIED,
                        tool_execution_id=existing_exec.id if existing_exec else "",
                        error_message="La aprobación ya fue consumida previamente",
                    )
                approval_to_consume = existing_appr
            elif existing_appr and existing_appr.status == ApprovalStatus.REJECTED.value:
                if existing_exec:
                    existing_exec.status = ToolExecutionStatus.REJECTED.value
                    existing_exec.error_message = (
                        existing_appr.decision_note or "Aprobación rechazada por el usuario"
                    )
                    await session.flush()
                return ToolGatewayResult(
                    status=ToolExecutionStatus.REJECTED,
                    tool_execution_id=existing_exec.id if existing_exec else "",
                    error_message="Operación rechazada por el usuario",
                )
            else:
                exec_row = existing_exec or ToolExecution(
                    project_id=project_id,
                    run_id=run_id,
                    agent_id=agent_id,
                    tool_name=spec.tool_name,
                    action_name=spec.action_name,
                    idempotency_key=idempotency_key,
                    risk_level=spec.risk_level.value,
                    status=ToolExecutionStatus.PENDING_APPROVAL.value,
                    redacted_args_json=redacted_args,
                )
                if existing_exec is None:
                    session.add(exec_row)
                    await session.flush()

                appr = existing_appr or Approval(
                    project_id=project_id,
                    run_id=run_id,
                    tool_execution_id=exec_row.id,
                    agent_id=agent_id,
                    tool_name=spec.tool_name,
                    action_name=spec.action_name,
                    risk_level=spec.risk_level.value,
                    args_sha256=args_hash,
                    redacted_args_json=redacted_args,
                    status=ApprovalStatus.PENDING.value,
                )
                if existing_appr is None:
                    session.add(appr)
                    await session.flush()

                return ToolGatewayResult(
                    status=ToolExecutionStatus.PENDING_APPROVAL,
                    tool_execution_id=exec_row.id,
                    approval_id=appr.id,
                )

        # 4. Ejecución controlada con timeout y auditoría
        exec_row = existing_exec or ToolExecution(
            project_id=project_id,
            run_id=run_id,
            agent_id=agent_id,
            tool_name=spec.tool_name,
            action_name=spec.action_name,
            idempotency_key=idempotency_key,
            risk_level=spec.risk_level.value,
            status=ToolExecutionStatus.RUNNING.value,
            redacted_args_json=redacted_args,
        )
        if existing_exec is None:
            session.add(exec_row)
        else:
            exec_row.status = ToolExecutionStatus.RUNNING.value
        await session.flush()

        started = time.perf_counter()
        try:
            raw_result = await asyncio.wait_for(
                spec.handler(arguments, self._settings),
                timeout=self._settings.default_tool_timeout_seconds,
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            safe_result = redact_structure(raw_result)
            exec_row.status = ToolExecutionStatus.SUCCEEDED.value
            exec_row.result_json = safe_result
            exec_row.duration_ms = elapsed_ms
            if approval_to_consume is not None:
                approval_to_consume.consumed_at = utcnow()
            await session.flush()

            wrapped = (
                f'<untrusted_external_data source="{spec.full_name}">'
                f"{json.dumps(safe_result, ensure_ascii=False)}"
                "</untrusted_external_data>"
            )
            return ToolGatewayResult(
                status=ToolExecutionStatus.SUCCEEDED,
                tool_execution_id=exec_row.id,
                output_text=wrapped,
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            err_msg = redact_text(str(exc))
            exec_row.status = ToolExecutionStatus.FAILED.value
            exec_row.error_message = err_msg
            exec_row.duration_ms = elapsed_ms
            await session.flush()
            return ToolGatewayResult(
                status=ToolExecutionStatus.FAILED,
                tool_execution_id=exec_row.id,
                error_message=err_msg,
            )
