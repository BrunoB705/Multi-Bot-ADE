from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import SecretVault, canonical_args_sha256, redact_structure, redact_text
from app.domain.enums import (
    ApprovalStatus,
    PermissionPolicy,
    RiskLevel,
    ToolExecutionStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    Approval,
    McpServerConfig,
    SecretCredential,
    ToolExecution,
    ToolPermission,
)
from app.tools.github_adapter import (
    ToolExecutionContext,
    github_add_issue_comment,
    github_create_issue,
    github_delete_repo,
    github_get_issue,
    github_list_issues,
    github_read_file,
)
from app.tools.mcp_bridge import McpHttpBridge
from app.tools.ops_adapters import (
    cloudflare_purge_cache,
    http_probe,
    posthog_query_events,
)


@dataclass(slots=True)
class ToolSpec:
    tool_name: str
    action_name: str
    description: str
    risk_level: RiskLevel
    parameters_schema: dict[str, Any]
    handler: Callable[[dict[str, Any], ToolExecutionContext], Awaitable[dict[str, Any]]]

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


async def _sandbox_read_file(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    rel = str(args.get("relative_path", "")).strip()
    if not rel:
        raise ValueError("relative_path es obligatorio")
    target = _resolve_safe_sandbox_path(ctx.settings.sandbox_root, rel)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"Archivo no encontrado en sandbox: {rel}")
    content = target.read_text(encoding="utf-8")[:8000]
    return {"path": rel, "content": content}


async def _sandbox_write_draft_report(
    args: dict[str, Any], ctx: ToolExecutionContext
) -> dict[str, Any]:
    filename = Path(str(args.get("filename", "")).strip()).name
    content = str(args.get("content", ""))
    if not filename or not filename.endswith(".md"):
        raise ValueError("filename debe ser un archivo .md válido")
    drafts_dir = ctx.settings.sandbox_root.resolve() / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    target = _resolve_safe_sandbox_path(drafts_dir, filename)
    target.write_text(content, encoding="utf-8")
    return {"written_path": f"drafts/{filename}", "bytes": len(content.encode("utf-8"))}


async def _sandbox_delete_all(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    raise PermissionError("Operación crítica bloqueada por política")


async def _runtime_internal_placeholder(
    args: dict[str, Any], ctx: ToolExecutionContext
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
                    "relevant_facts": {"type": "array", "items": {"type": "string"}},
                    "expected_output": {"type": "string"},
                },
                "required": ["target_agent_slug", "objective"],
            },
            handler=_runtime_internal_placeholder,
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
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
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
            parameters_schema={"type": "object", "properties": {"limit": {"type": "integer"}}},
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
                "properties": {"filename": {"type": "string"}, "content": {"type": "string"}},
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
        # --- GitHub Adapter (Fase 4) ---
        ToolSpec(
            tool_name="github",
            action_name="list_issues",
            description="Lista issues de un repositorio GitHub permitido en allowed_repos.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "state": {"type": "string", "enum": ["open", "closed", "all"]},
                    "limit": {"type": "integer"},
                },
                "required": ["repo"],
            },
            handler=github_list_issues,
        ),
        ToolSpec(
            tool_name="github",
            action_name="get_issue",
            description="Obtiene el detalle de un issue en un repositorio GitHub permitido.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "issue_number": {"type": "integer"},
                },
                "required": ["repo", "issue_number"],
            },
            handler=github_get_issue,
        ),
        ToolSpec(
            tool_name="github",
            action_name="read_file",
            description="Lee un archivo de un repositorio GitHub permitido.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "path": {"type": "string"},
                    "ref": {"type": "string"},
                },
                "required": ["repo", "path"],
            },
            handler=github_read_file,
        ),
        ToolSpec(
            tool_name="github",
            action_name="create_issue",
            description="Crea un issue en un repositorio GitHub (requiere aprobación humana).",
            risk_level=RiskLevel.HIGH,
            parameters_schema={
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "labels": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["repo", "title"],
            },
            handler=github_create_issue,
        ),
        ToolSpec(
            tool_name="github",
            action_name="add_issue_comment",
            description="Agrega un comentario a un issue de GitHub (requiere aprobación humana).",
            risk_level=RiskLevel.HIGH,
            parameters_schema={
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "issue_number": {"type": "integer"},
                    "body": {"type": "string"},
                },
                "required": ["repo", "issue_number", "body"],
            },
            handler=github_add_issue_comment,
        ),
        ToolSpec(
            tool_name="github",
            action_name="delete_repo",
            description="Operación destructiva crítica bloqueada por defecto.",
            risk_level=RiskLevel.CRITICAL,
            parameters_schema={"type": "object", "properties": {"repo": {"type": "string"}}},
            handler=github_delete_repo,
        ),
        # --- Ops Adapters (Fase 6) ---
        ToolSpec(
            tool_name="http",
            action_name="probe",
            description="Consulta HTTP GET acotada a constraints_json.allowed_domains.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
            handler=http_probe,
        ),
        ToolSpec(
            tool_name="posthog",
            action_name="query_events",
            description="Consulta de solo lectura de eventos recientes en PostHog.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "posthog_project_id": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["posthog_project_id"],
            },
            handler=posthog_query_events,
        ),
        ToolSpec(
            tool_name="cloudflare",
            action_name="purge_cache",
            description="Purga de caché de zona Cloudflare (requiere aprobación humana).",
            risk_level=RiskLevel.HIGH,
            parameters_schema={
                "type": "object",
                "properties": {
                    "zone_id": {"type": "string"},
                    "files": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["zone_id"],
            },
            handler=cloudflare_purge_cache,
        ),
    ]
    return {s.full_name: s for s in specs}


class ToolGateway:
    """Punto único de control, permisos, aprobaciones de uso único, secretos y MCP."""

    def __init__(
        self,
        settings: Settings,
        registry: dict[str, ToolSpec] | None = None,
        secret_vault: SecretVault | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._registry = registry or build_default_tool_registry()
        self._vault = secret_vault or SecretVault(settings.master_key)
        self._http_transport = http_transport

    def catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "tool_name": spec.tool_name,
                "action_name": spec.action_name,
                "full_name": spec.full_name,
                "description": spec.description,
                "risk_level": spec.risk_level.value,
            }
            for spec in self._registry.values()
        ]

    def list_tools_for_permissions(self, permissions: list[ToolPermission]) -> list[dict[str, Any]]:
        allowed_keys = {
            f"{p.tool_name}.{p.action_name}"
            for p in permissions
            if p.policy != PermissionPolicy.DENY.value
        }
        result = [
            spec.to_openai_tool()
            for key, spec in self._registry.items()
            if key in allowed_keys and spec.risk_level != RiskLevel.CRITICAL
        ]
        # Exponer también permisos dinámicos de servidores MCP (`mcp:<server>.<action>`)
        for p in permissions:
            if p.policy == PermissionPolicy.DENY.value:
                continue
            if p.tool_name.startswith("mcp:"):
                constraints = p.constraints_json or {}
                raw_schema = constraints.get("input_schema")
                params_schema = (
                    raw_schema
                    if isinstance(raw_schema, dict)
                    else {"type": "object", "properties": {}}
                )
                desc = constraints.get("description")
                description = (
                    str(desc)
                    if isinstance(desc, str) and desc.strip()
                    else f"Herramienta MCP remota {p.tool_name}.{p.action_name}"
                )
                result.append(
                    {
                        "type": "function",
                        "function": {
                            "name": f"{p.tool_name}.{p.action_name}",
                            "description": description,
                            "parameters": params_schema,
                        },
                    }
                )
        return result

    async def _resolve_secret(
        self,
        session: AsyncSession,
        project_id: str,
        credential_id: str | None,
    ) -> str | None:
        if not credential_id:
            return None
        cred = await session.get(SecretCredential, credential_id)
        if not cred or cred.project_id != project_id:
            return None
        return self._vault.decrypt(cred.encrypted_value)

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
        is_mcp = spec is None and full_tool_name.startswith("mcp:") and "." in full_tool_name

        if spec is None and not is_mcp:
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

        if is_mcp:
            tool_name, _, action_name = full_tool_name.partition(".")
            risk_level = RiskLevel.MEDIUM
        else:
            assert spec is not None
            tool_name = spec.tool_name
            action_name = spec.action_name
            risk_level = spec.risk_level

        idempotency_key = f"{run_id}:{step_index}:{tool_call_id}"
        redacted_args = redact_structure(arguments)
        args_hash = canonical_args_sha256(tool_name, action_name, arguments)

        # 1. Bloqueo incondicional de riesgo crítico
        if risk_level == RiskLevel.CRITICAL:
            exec_row = ToolExecution(
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
                tool_name=tool_name,
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=risk_level.value,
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
            ToolPermission.tool_name == tool_name,
            ToolPermission.action_name == action_name,
        )
        perm = (await session.execute(perm_stmt)).scalar_one_or_none()
        if perm is None or perm.policy == PermissionPolicy.DENY.value:
            exec_row = ToolExecution(
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
                tool_name=tool_name,
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=risk_level.value,
                status=ToolExecutionStatus.PERMISSION_DENIED.value,
                redacted_args_json=redacted_args,
                error_message=f"Permiso denegado para {full_tool_name}",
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
            risk_level == RiskLevel.HIGH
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

            if existing_appr and existing_appr.status == ApprovalStatus.REJECTED.value:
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

            if existing_appr is not None:
                expires_at = existing_appr.expires_at
                # SQLite devuelve datetimes naive; Postgres los devuelve con zona.
                if expires_at is not None and expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=UTC)
                is_expired = expires_at is not None and utcnow() >= expires_at
                if is_expired or existing_appr.status == ApprovalStatus.EXPIRED.value:
                    # La expiración gana sobre APPROVED: nunca se ejecuta una aprobación vencida.
                    existing_appr.status = ApprovalStatus.EXPIRED.value
                    if existing_exec:
                        existing_exec.status = ToolExecutionStatus.FAILED.value
                        existing_exec.error_message = "La aprobación expiró"
                    await session.flush()
                    return ToolGatewayResult(
                        status=ToolExecutionStatus.PERMISSION_DENIED,
                        tool_execution_id=existing_exec.id if existing_exec else "",
                        error_message="La aprobación expiró",
                    )

            if existing_appr and existing_appr.status == ApprovalStatus.APPROVED.value:
                if existing_appr.consumed_at is not None:
                    return ToolGatewayResult(
                        status=ToolExecutionStatus.PERMISSION_DENIED,
                        tool_execution_id=existing_exec.id if existing_exec else "",
                        error_message="La aprobación ya fue consumida previamente",
                    )
                approval_to_consume = existing_appr
            else:
                exec_row = existing_exec or ToolExecution(
                    project_id=project_id,
                    run_id=run_id,
                    agent_id=agent_id,
                    tool_name=tool_name,
                    action_name=action_name,
                    idempotency_key=idempotency_key,
                    risk_level=risk_level.value,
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
                    tool_name=tool_name,
                    action_name=action_name,
                    risk_level=risk_level.value,
                    args_sha256=args_hash,
                    redacted_args_json=redacted_args,
                    status=ApprovalStatus.PENDING.value,
                    expires_at=utcnow()
                    + timedelta(seconds=self._settings.approval_ttl_seconds),
                )
                if existing_appr is None:
                    session.add(appr)
                    await session.flush()

                return ToolGatewayResult(
                    status=ToolExecutionStatus.PENDING_APPROVAL,
                    tool_execution_id=exec_row.id,
                    approval_id=appr.id,
                )

        # 4. Ejecución controlada con secretos inyectados, timeout y auditoría
        exec_row = existing_exec or ToolExecution(
            project_id=project_id,
            run_id=run_id,
            agent_id=agent_id,
            tool_name=tool_name,
            action_name=action_name,
            idempotency_key=idempotency_key,
            risk_level=risk_level.value,
            status=ToolExecutionStatus.RUNNING.value,
            redacted_args_json=redacted_args,
        )
        if existing_exec is None:
            session.add(exec_row)
        else:
            exec_row.status = ToolExecutionStatus.RUNNING.value
        await session.flush()

        constraints = dict(perm.constraints_json or {})
        secret_value = await self._resolve_secret(
            session, project_id, constraints.get("credential_id")
        )
        extra_secrets = [secret_value] if secret_value else []

        started = time.perf_counter()
        try:
            if is_mcp:
                server_name = tool_name.removeprefix("mcp:")
                mcp_cfg = (
                    await session.execute(
                        select(McpServerConfig).where(
                            McpServerConfig.project_id == project_id,
                            McpServerConfig.name == server_name,
                            McpServerConfig.is_enabled.is_(True),
                        )
                    )
                ).scalar_one_or_none()
                if mcp_cfg is None:
                    raise PermissionError(f"Servidor MCP '{server_name}' no habilitado")
                mcp_token = await self._resolve_secret(session, project_id, mcp_cfg.credential_id)
                if mcp_token:
                    extra_secrets.append(mcp_token)
                bridge = McpHttpBridge(
                    url=mcp_cfg.url,
                    bearer_token=mcp_token,
                    timeout_seconds=self._settings.default_tool_timeout_seconds,
                    http_transport=self._http_transport,
                )
                raw_result = await asyncio.wait_for(
                    bridge.call_tool(action_name, arguments),
                    timeout=self._settings.default_tool_timeout_seconds,
                )
            else:
                assert spec is not None
                ctx = ToolExecutionContext(
                    settings=self._settings,
                    secret_value=secret_value,
                    constraints=constraints,
                    http_transport=self._http_transport,
                )
                raw_result = await asyncio.wait_for(
                    spec.handler(arguments, ctx),
                    timeout=self._settings.default_tool_timeout_seconds,
                )

            elapsed_ms = int((time.perf_counter() - started) * 1000)
            safe_result = redact_structure(raw_result, extra_secrets=extra_secrets)
            exec_row.status = ToolExecutionStatus.SUCCEEDED.value
            exec_row.result_json = safe_result
            exec_row.duration_ms = elapsed_ms
            if approval_to_consume is not None:
                approval_to_consume.consumed_at = utcnow()
            await session.flush()

            wrapped = (
                f'<untrusted_external_data source="{full_tool_name}">'
                f"{json.dumps(safe_result, ensure_ascii=False)}"
                "</untrusted_external_data>"
            )
            return ToolGatewayResult(
                status=ToolExecutionStatus.SUCCEEDED,
                tool_execution_id=exec_row.id,
                output_text=wrapped,
            )
        except PermissionError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            err_msg = redact_text(str(exc), extra_secrets=extra_secrets)
            exec_row.status = ToolExecutionStatus.PERMISSION_DENIED.value
            exec_row.error_message = err_msg
            exec_row.duration_ms = elapsed_ms
            await session.flush()
            return ToolGatewayResult(
                status=ToolExecutionStatus.PERMISSION_DENIED,
                tool_execution_id=exec_row.id,
                error_message=err_msg,
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            err_msg = redact_text(str(exc), extra_secrets=extra_secrets)
            exec_row.status = ToolExecutionStatus.FAILED.value
            exec_row.error_message = err_msg
            exec_row.duration_ms = elapsed_ms
            await session.flush()
            return ToolGatewayResult(
                status=ToolExecutionStatus.FAILED,
                tool_execution_id=exec_row.id,
                error_message=err_msg,
            )
