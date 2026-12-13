from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import redact_text
from app.domain.enums import (
    CLI_PROVIDER_TYPES,
    CodingTaskStatus,
    CodingTestStatus,
    RunStatus,
    RunTriggerType,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    CoderRepoConfig,
    CodingTask,
    CodingTaskTurn,
    ProviderConnection,
    SecretCredential,
)
from app.infrastructure.git.coder_git import (
    CoderGitError,
    clone_and_bootstrap_sandbox,
    detect_repo_commands,
    discard_task_sandbox,
    inspect_sandbox_diff,
    resolve_safe_local_repo,
)
from app.infrastructure.llm.opencode_cli import OpenCodeToolEvent, compact_cli_output
from app.infrastructure.queue.postgres_queue import enqueue_job
from app.infrastructure.realtime.bus import MAX_DELTA_CHUNK_BYTES, RealtimeBus, chunk_utf8_text
from app.runtime.cli_session_runner import execute_cli_provider_run

if TYPE_CHECKING:
    from app.runtime.runner import AgentRuntime

_READ_TOOLS = frozenset({"read", "read_file", "view_file", "open", "cat"})
_EDIT_TOOLS = frozenset(
    {"edit", "multiedit", "write", "write_file", "replace", "patch", "file_change", "create"}
)
_DELETE_TOOLS = frozenset({"delete", "remove", "rm", "delete_file"})
_COMMAND_TOOLS = frozenset(
    {
        "bash",
        "execute",
        "run_shell_command",
        "command_execution",
        "shell",
        "terminal",
        "run_command",
    }
)
_SEARCH_TOOLS = frozenset(
    {"grep", "glob", "search", "grep_search", "find_by_name", "list", "ls", "find", "list_dir"}
)
_FETCH_TOOLS = frozenset({"webfetch", "websearch", "fetch", "web_search"})
_THINK_TOOLS = frozenset({"think", "todowrite"})

_ACTIVE_RUN_STATUSES = (
    RunStatus.QUEUED.value,
    RunStatus.RUNNING.value,
    RunStatus.AWAITING_APPROVAL.value,
    RunStatus.AWAITING_INPUT.value,
    RunStatus.AWAITING_SUBRUN.value,
)


def _normalize_effort(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned or cleaned == "default":
        return None
    return cleaned


def _is_qa_or_reviewer_agent(agent: AgentProfile) -> bool:
    cfg = agent.config_json if isinstance(agent.config_json, dict) else {}
    role = str(cfg.get("role") or "").strip().lower()
    if role in ("qa", "reviewer"):
        return True
    slug = (agent.slug or "").strip().lower()
    if slug in ("qa", "reviewer"):
        return True
    return slug.startswith(("qa-", "qa_", "reviewer-", "reviewer_"))


def _extract_first_str(args: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list) and val:
            first = val[0]
            if isinstance(first, str) and first.strip():
                return first.strip()
    return ""


def _short_path(raw_path: str) -> str:
    cleaned = raw_path.replace("\\", "/").strip()
    if not cleaned:
        return ""
    parts = [p for p in cleaned.split("/") if p]
    if len(parts) <= 2:
        return "/".join(parts)
    return "/".join(parts[-2:])


def format_human_tool_step(
    tool_name: str,
    arguments: dict[str, Any],
    status: str,
    duration_ms: int | None,
) -> dict[str, Any]:
    """Traduce un evento técnico de tool CLI/ACP a un paso legible en español para la UI."""
    raw_name = (tool_name or "tool").strip()
    lowered = raw_name.lower()
    args = arguments if isinstance(arguments, dict) else {}

    norm_status = (status or "completed").strip().lower()
    if norm_status in ("completed", "succeeded", "ok"):
        norm_status = "completed"
    elif norm_status in ("failed", "error", "rejected"):
        norm_status = "failed"

    path_val = _extract_first_str(
        args,
        (
            "filePath",
            "file_path",
            "path",
            "relative_path",
            "target_file",
            "TargetFile",
            "filename",
            "file",
            "absolute_path",
            "locations",
        ),
    )
    short_target = _short_path(path_val)
    cmd_val = _extract_first_str(args, ("command", "cmd", "CommandLine", "script"))
    search_val = _extract_first_str(
        args, ("pattern", "query", "Query", "Pattern", "SearchPath", "path")
    )
    url_val = _extract_first_str(args, ("url", "query", "Query"))

    if lowered in _READ_TOOLS:
        kind = "read"
        target = short_target or path_val
        label = f"Leyendo {target}" if target else "Leyendo archivo"
    elif lowered in _EDIT_TOOLS:
        kind = "edit"
        target = short_target or path_val
        label = f"Editando {target}" if target else "Editando archivo"
    elif lowered in _DELETE_TOOLS:
        kind = "delete"
        target = short_target or path_val
        label = f"Eliminando {target}" if target else "Eliminando archivo"
    elif lowered in _COMMAND_TOOLS:
        kind = "command"
        safe_cmd = redact_text(cmd_val).strip()[:80]
        target = safe_cmd
        label = f"Ejecutando `{safe_cmd}`" if safe_cmd else "Ejecutando comando"
    elif lowered in _SEARCH_TOOLS:
        kind = "search"
        target = redact_text(search_val).strip()[:60]
        label = f"Buscando {target}" if target else "Buscando en el código"
    elif lowered in _FETCH_TOOLS:
        kind = "fetch"
        target = redact_text(url_val).strip()[:80]
        label = f"Consultando {target}" if target else "Consultando recurso externo"
    elif lowered in _THINK_TOOLS:
        kind = "think"
        target = ""
        label = "Planificando pasos"
    else:
        kind = "tool"
        target = short_target or redact_text(cmd_val or search_val).strip()[:60]
        label = f"Ejecutando {raw_name}" if not target else f"{raw_name}: {target}"

    return {
        "kind": kind,
        "tool_name": raw_name,
        "label": label,
        "status": norm_status,
        "duration_ms": duration_ms,
        "target": target,
    }


def _tail_utf8_bytes(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[-max_bytes:].decode("utf-8", errors="ignore")


class _CoderDeltaBuffer:
    """Agrupa chunks de streaming de un turno Coder antes de emitir `coder_task_delta`."""

    def __init__(
        self,
        *,
        bus: RealtimeBus,
        project_id: str,
        task_id: str,
        turn_id: str,
        run_id: str,
        flush_interval_ms: int = 120,
        immediate_flush_bytes: int = MAX_DELTA_CHUNK_BYTES,
    ) -> None:
        self._bus = bus
        self._project_id = project_id
        self._task_id = task_id
        self._turn_id = turn_id
        self._run_id = run_id
        self._flush_interval_s = max(20, flush_interval_ms) / 1000.0
        self._immediate_flush_bytes = max(256, min(immediate_flush_bytes, MAX_DELTA_CHUNK_BYTES))

        self._pending_parts: list[str] = []
        self._pending_bytes = 0
        self._timer_task: asyncio.Task[None] | None = None
        self._buf_lock = asyncio.Lock()
        self._emit_lock = asyncio.Lock()
        self._closed = False

    async def push(self, chunk: str) -> None:
        if not chunk or self._closed:
            return
        should_flush_now = False
        async with self._buf_lock:
            if self._closed:
                return
            self._pending_parts.append(chunk)
            self._pending_bytes += len(chunk.encode("utf-8"))
            if self._pending_bytes >= self._immediate_flush_bytes:
                should_flush_now = True
            elif self._timer_task is None or self._timer_task.done():
                self._timer_task = asyncio.create_task(self._delayed_flush())

        if should_flush_now:
            await self.flush()

    async def _delayed_flush(self) -> None:
        try:
            await asyncio.sleep(self._flush_interval_s)
            await self.flush()
        except asyncio.CancelledError:
            return

    async def flush(self, *, close: bool = False) -> None:
        async with self._emit_lock:
            async with self._buf_lock:
                if self._timer_task is not None and not self._timer_task.done():
                    current = asyncio.current_task()
                    if self._timer_task is not current:
                        self._timer_task.cancel()
                    self._timer_task = None
                delta_text = "".join(self._pending_parts)
                self._pending_parts.clear()
                self._pending_bytes = 0
                if close:
                    self._closed = True

            if not delta_text:
                return

            for piece in chunk_utf8_text(delta_text, MAX_DELTA_CHUNK_BYTES):
                await self._bus.notify(
                    "ade_events",
                    {
                        "event_type": "coder_task_delta",
                        "project_id": self._project_id,
                        "task_id": self._task_id,
                        "turn_id": self._turn_id,
                        "run_id": self._run_id,
                        "delta": piece,
                    },
                )

    async def close(self) -> None:
        await self.flush(close=True)


async def emit_coding_task_updated(
    session: AsyncSession,
    realtime_bus: RealtimeBus,
    task: CodingTask,
    *,
    turn_id: str | None = None,
) -> None:
    files_changed = list(task.files_changed_json or [])
    payload: dict[str, Any] = {
        "event_type": "coder_task_updated",
        "project_id": task.project_id,
        "task_id": task.id,
        "status": task.status,
        "current_agent_id": task.current_agent_id,
        "active_run_id": task.active_run_id,
        "diff_stat": task.diff_stat[:1000] if task.diff_stat else None,
        "files_changed": files_changed[:25],
        "files_changed_count": len(files_changed),
        "error_message": task.error_message[:500] if task.error_message else None,
    }
    if turn_id is not None:
        payload["turn_id"] = turn_id
    await realtime_bus.notify_in_session(session, "ade_events", payload)


_emit_task_updated = emit_coding_task_updated


async def _request_active_run_cancel(session: AsyncSession, task: CodingTask) -> None:
    if not task.active_run_id:
        return
    active_run = await session.get(AgentRun, task.active_run_id)
    if active_run is None or active_run.status not in _ACTIVE_RUN_STATUSES:
        return
    now = utcnow()
    active_run.cancel_requested_at = now
    if active_run.status == RunStatus.QUEUED.value:
        active_run.status = RunStatus.CANCELLED.value
        active_run.finished_at = now


async def _cancel_queued_turns(session: AsyncSession, task_id: str) -> None:
    queued_turns = (
        await session.execute(
            select(CodingTaskTurn).where(
                CodingTaskTurn.task_id == task_id,
                CodingTaskTurn.status == "queued",
            )
        )
    ).scalars().all()
    for qturn in queued_turns:
        qturn.status = "cancelled"


async def _has_newer_pending_turn(
    session: AsyncSession, *, task_id: str, turn_index: int
) -> bool:
    row = (
        await session.execute(
            select(CodingTaskTurn.id)
            .where(
                CodingTaskTurn.task_id == task_id,
                CodingTaskTurn.turn_index > turn_index,
                CodingTaskTurn.status.in_(("queued", "running")),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return row is not None


async def _next_turn_index(session: AsyncSession, task_id: str) -> int:
    current_max = (
        await session.execute(
            select(func.coalesce(func.max(CodingTaskTurn.turn_index), 0)).where(
                CodingTaskTurn.task_id == task_id
            )
        )
    ).scalar_one()
    return int(current_max) + 1


async def execute_prepare_coding_task(
    session: AsyncSession,
    *,
    task_id: str,
    settings: Settings,
    realtime_bus: RealtimeBus,
) -> CodingTask:
    """Clona el repo local al sandbox aislado, ejecuta bootstrap y encola el Turno 1."""
    task = await session.get(CodingTask, task_id)
    if task is None:
        raise ValueError(f"CodingTask no encontrada: {task_id}")
    if task.status == CodingTaskStatus.DISCARDED.value:
        return task

    task.status = CodingTaskStatus.PREPARING.value
    await _emit_task_updated(session, realtime_bus, task)
    await session.commit()

    if settings.host_projects_dir is None:
        task.status = CodingTaskStatus.FAILED.value
        task.error_message = "ADE_HOST_PROJECTS_DIR no está configurado en el servidor."
        task.bootstrap_log = task.error_message
        await _emit_task_updated(session, realtime_bus, task)
        await session.commit()
        return task

    repo_cfg = (
        await session.execute(
            select(CoderRepoConfig).where(
                CoderRepoConfig.project_id == task.project_id,
                CoderRepoConfig.repo_rel_path == task.repo_rel_path,
            )
        )
    ).scalar_one_or_none()

    copy_globs = (
        list(repo_cfg.copy_untracked_globs_json or [])
        if repo_cfg is not None
        else [".env", ".env.local"]
    )
    setup_command = repo_cfg.setup_command if repo_cfg is not None else None
    auto_bootstrap = repo_cfg.auto_bootstrap if repo_cfg is not None else True
    repo_test_command = repo_cfg.test_command if repo_cfg is not None else None

    async def _on_bootstrap_step(message: str) -> None:
        await realtime_bus.notify(
            "ade_events",
            {
                "event_type": "coder_task_step",
                "project_id": task.project_id,
                "task_id": task.id,
                "phase": "bootstrap",
                "step": {
                    "kind": "bootstrap",
                    "tool_name": "bootstrap",
                    "label": message,
                    "status": "running",
                    "duration_ms": None,
                    "target": task.repo_rel_path,
                },
            },
        )

    try:
        local_repo_path = resolve_safe_local_repo(
            settings.host_projects_dir, task.repo_rel_path
        )
        bootstrap_res = await clone_and_bootstrap_sandbox(
            local_repo_path=local_repo_path,
            sandbox_path=Path(task.sandbox_path),
            base_branch=task.base_branch,
            branch_name=task.branch_name,
            copy_globs=copy_globs,
            setup_command=setup_command,
            auto_bootstrap=auto_bootstrap,
            timeout_seconds=settings.coder_bootstrap_timeout_seconds,
            on_step=_on_bootstrap_step,
        )
    except CoderGitError as exc:
        await session.refresh(task)
        if task.status == CodingTaskStatus.DISCARDED.value:
            if task.sandbox_path:
                try:
                    await discard_task_sandbox(Path(task.sandbox_path))
                except OSError:
                    pass
            return task
        if task.status == CodingTaskStatus.READY_FOR_REVIEW.value:
            task.bootstrap_log = str(exc)[:24_000]
            await session.commit()
            return task
        task.status = CodingTaskStatus.FAILED.value
        task.error_message = str(exc)[:2000]
        task.bootstrap_log = str(exc)[:24_000]
        await _emit_task_updated(session, realtime_bus, task)
        await session.commit()
        return task
    except Exception as exc:
        await session.refresh(task)
        if task.status == CodingTaskStatus.DISCARDED.value:
            if task.sandbox_path:
                try:
                    await discard_task_sandbox(Path(task.sandbox_path))
                except OSError:
                    pass
            return task
        err_msg = redact_text(str(exc))[:2000] or "Error preparando sandbox"
        if task.status == CodingTaskStatus.READY_FOR_REVIEW.value:
            task.bootstrap_log = err_msg
            await session.commit()
            return task
        task.status = CodingTaskStatus.FAILED.value
        task.error_message = err_msg
        task.bootstrap_log = err_msg
        await _emit_task_updated(session, realtime_bus, task)
        await session.commit()
        return task

    await session.refresh(task)
    if task.status == CodingTaskStatus.DISCARDED.value:
        try:
            await discard_task_sandbox(Path(bootstrap_res.sandbox_path))
        except OSError:
            pass
        return task

    task.sandbox_path = str(bootstrap_res.sandbox_path)
    task.branch_name = bootstrap_res.branch_name
    task.base_commit_sha = bootstrap_res.base_commit_sha
    if not task.test_command and repo_test_command:
        task.test_command = repo_test_command
    if not task.test_command:
        _, detected_test = detect_repo_commands(bootstrap_res.sandbox_path)
        if detected_test:
            task.test_command = detected_test

    log_parts: list[str] = []
    if bootstrap_res.copied_files:
        log_parts.append(f"Archivos copiados: {', '.join(bootstrap_res.copied_files)}")
    if bootstrap_res.setup_command:
        setup_entry = f"$ {bootstrap_res.setup_command}"
        if bootstrap_res.setup_output:
            setup_entry = f"{setup_entry}\n{bootstrap_res.setup_output}"
        log_parts.append(setup_entry)
    task.bootstrap_log = "\n\n".join(log_parts)[:24_000] if log_parts else None
    task.error_message = None

    if task.status == CodingTaskStatus.READY_FOR_REVIEW.value:
        await _emit_task_updated(session, realtime_bus, task)
        await session.commit()
        return task

    turn = (
        await session.execute(
            select(CodingTaskTurn)
            .where(CodingTaskTurn.task_id == task.id)
            .order_by(CodingTaskTurn.turn_index.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if turn is None:
        turn = CodingTaskTurn(
            task_id=task.id,
            turn_index=1,
            agent_id=task.current_agent_id,
            kind="initial",
            prompt=task.initial_prompt,
            model_id=task.model_id,
            reasoning_effort=_normalize_effort(task.reasoning_effort),
            status="queued",
        )
        session.add(turn)
        await session.flush()
    else:
        turn.status = "queued"

    task.status = CodingTaskStatus.QUEUED.value
    await enqueue_job(
        session,
        job_type="run_coding_task_turn",
        payload={"task_id": task.id, "turn_id": turn.id},
        agent_id=turn.agent_id or task.current_agent_id,
    )
    await _emit_task_updated(session, realtime_bus, task, turn_id=turn.id)
    await session.commit()
    return task


async def _build_turn_prompt(
    *,
    task: CodingTask,
    turn: CodingTaskTurn,
    agent: AgentProfile,
    sandbox_path: Path,
    reusing_session: bool,
    prev_summary: str | None,
) -> str:
    if reusing_session:
        return (
            f"[Tarea: {task.title} | Rama: {task.branch_name}]\n"
            f"Nueva instrucción del usuario:\n{turn.prompt}"
        )

    sections: list[str] = []
    if agent.system_instructions and agent.system_instructions.strip():
        sys_inst = agent.system_instructions.strip()
        sections.append(f"[INSTRUCCIONES DE IDENTIDAD Y ESTILO]\n{sys_inst}")

    sections.append(
        "[TAREA DE CÓDIGO AISLADA]\n"
        f"Título: {task.title}\n"
        f"Repositorio: {task.repo_name} ({task.repo_rel_path})\n"
        f"Rama dedicada: {task.branch_name}\n"
        f"Pedido inicial:\n{task.initial_prompt}"
    )

    if turn.turn_index > 1:
        diff_lines: list[str] = []
        try:
            diff_info = await inspect_sandbox_diff(
                sandbox_path=sandbox_path,
                base_commit_sha=task.base_commit_sha or "HEAD",
            )
            if diff_info.files_changed:
                diff_lines.append(
                    f"Archivos modificados ({len(diff_info.files_changed)}): "
                    + ", ".join(diff_info.files_changed[:25])
                )
            if diff_info.diff_stat:
                diff_lines.append(
                    compact_cli_output(diff_info.diff_stat, max_chars=2500, max_block_chars=2000)
                )
        except Exception:
            if task.files_changed_json:
                diff_lines.append(
                    "Archivos modificados: " + ", ".join(task.files_changed_json[:25])
                )
        if prev_summary and prev_summary.strip():
            diff_lines.append(
                f"Resumen del turno anterior:\n{compact_cli_output(prev_summary, max_chars=1500)}"
            )
        if diff_lines:
            sections.append("[CONTEXTO ACTUAL DEL SANDBOX]\n" + "\n".join(diff_lines))

    prompt_clean = turn.prompt.strip()
    if prompt_clean and (
        turn.turn_index > 1 or prompt_clean != task.initial_prompt.strip()
    ):
        sections.append(f"[INSTRUCCIÓN DEL TURNO ({turn.kind})]\n{prompt_clean}")

    sections.append(
        "[REGLA DE EJECUCIÓN]\n"
        "Trabajá únicamente dentro del directorio actual del sandbox. Al finalizar, respondé con "
        "un resumen breve y concreto de los cambios realizados o validaciones ejecutadas."
    )
    return "\n\n".join(sections)


async def execute_coding_task_turn(
    session: AsyncSession,
    *,
    task_id: str,
    turn_id: str,
    runtime: AgentRuntime,
) -> CodingTask:
    """Ejecuta un turno CLI/ACP dentro del sandbox de una `CodingTask` con streaming en vivo."""
    task = await session.get(CodingTask, task_id)
    if task is None:
        raise ValueError(f"CodingTask no encontrada: {task_id}")
    turn = await session.get(CodingTaskTurn, turn_id)
    if turn is None or turn.task_id != task.id:
        raise ValueError(f"CodingTaskTurn no encontrado: {turn_id}")

    bus = runtime._realtime_bus

    if task.status == CodingTaskStatus.DISCARDED.value:
        turn.status = "cancelled"
        await session.commit()
        return task
    if turn.status in ("completed", "cancelled", "failed"):
        return task
    if await _has_newer_pending_turn(session, task_id=task.id, turn_index=turn.turn_index):
        turn.status = "cancelled"
        await session.commit()
        return task

    agent_id = turn.agent_id or task.current_agent_id
    agent = await session.get(AgentProfile, agent_id) if agent_id else None
    if agent is None:
        turn.status = "failed"
        task.status = CodingTaskStatus.FAILED.value
        task.error_message = "No hay agente asignado para ejecutar este turno."
        await _emit_task_updated(session, bus, task, turn_id=turn.id)
        await session.commit()
        return task

    effective_provider_id = task.provider_connection_id or agent.provider_connection_id
    provider = (
        await session.get(ProviderConnection, effective_provider_id)
        if effective_provider_id
        else None
    )
    if (
        provider is None
        or not provider.is_enabled
        or provider.provider_type not in CLI_PROVIDER_TYPES
    ):
        turn.status = "failed"
        task.status = CodingTaskStatus.FAILED.value
        task.error_message = (
            "Modo Coder solo admite proveedores CLI/ACP habilitados "
            "(opencode_cli, claude_code_cli, codex_cli, gemini_acp o antigravity_acp)."
        )
        await _emit_task_updated(session, bus, task, turn_id=turn.id)
        await session.commit()
        return task

    sandbox_path = Path(task.sandbox_path)
    if not sandbox_path.exists():
        turn.status = "failed"
        task.status = CodingTaskStatus.FAILED.value
        task.error_message = "El directorio sandbox de la tarea no existe en disco."
        await _emit_task_updated(session, bus, task, turn_id=turn.id)
        await session.commit()
        return task

    api_key: str | None = None
    if provider.credential_id:
        cred = await session.get(SecretCredential, provider.credential_id)
        if cred is not None:
            api_key = runtime._vault.decrypt(cred.encrypted_value)

    selected_model = (turn.model_id or task.model_id or agent.model_id or "default").strip()
    selected_effort = _normalize_effort(
        turn.reasoning_effort
        if turn.reasoning_effort is not None
        else (task.reasoning_effort or (agent.config_json or {}).get("reasoning_effort"))
    )

    prev_turn = (
        await session.execute(
            select(CodingTaskTurn)
            .where(
                CodingTaskTurn.task_id == task.id,
                CodingTaskTurn.turn_index < turn.turn_index,
            )
            .order_by(CodingTaskTurn.turn_index.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    reuse_external_session_id: str | None = None
    if (
        prev_turn is not None
        and prev_turn.agent_id == agent.id
        and turn.kind != "handoff"
        and prev_turn.run_id
    ):
        prev_run = await session.get(AgentRun, prev_turn.run_id)
        if (
            prev_run is not None
            and (prev_turn.model_id or "") == selected_model
            and (prev_run.provider_name or "") == provider.provider_type
        ):
            ext_id = (prev_run.checkpoint_json or {}).get("external_session_id")
            if isinstance(ext_id, str) and ext_id.strip():
                reuse_external_session_id = ext_id.strip()

    turn_prompt = await _build_turn_prompt(
        task=task,
        turn=turn,
        agent=agent,
        sandbox_path=sandbox_path,
        reusing_session=reuse_external_session_id is not None,
        prev_summary=prev_turn.summary_text if prev_turn is not None else None,
    )
    fallback_prompt: str | None = None
    if reuse_external_session_id is not None:
        fallback_prompt = await _build_turn_prompt(
            task=task,
            turn=turn,
            agent=agent,
            sandbox_path=sandbox_path,
            reusing_session=False,
            prev_summary=prev_turn.summary_text if prev_turn is not None else None,
        )

    run = AgentRun(
        project_id=task.project_id,
        agent_id=agent.id,
        conversation_id=None,
        status=RunStatus.RUNNING.value,
        trigger_type=RunTriggerType.MANUAL_TASK.value,
        input_json={
            "coding_task_id": task.id,
            "coding_turn_id": turn.id,
            "turn_index": turn.turn_index,
            "turn_kind": turn.kind,
            "instruction": turn.prompt,
            "model_override": selected_model,
            "reasoning_effort": selected_effort,
        },
        model_id=selected_model,
        provider_name=provider.provider_type,
        started_at=utcnow(),
    )
    session.add(run)
    await session.flush()

    turn.run_id = run.id
    turn.agent_id = agent.id
    turn.model_id = selected_model
    turn.reasoning_effort = selected_effort
    turn.status = "running"

    in_qa = task.status == CodingTaskStatus.IN_QA.value or _is_qa_or_reviewer_agent(agent)
    task.status = CodingTaskStatus.IN_QA.value if in_qa else CodingTaskStatus.RUNNING.value
    task.current_agent_id = agent.id
    task.active_run_id = run.id
    task.error_message = None

    await _emit_task_updated(session, bus, task, turn_id=turn.id)
    await session.commit()

    async def _on_live_step(tev: OpenCodeToolEvent) -> None:
        step_dict = format_human_tool_step(
            tev.tool_name, tev.arguments, tev.status, tev.duration_ms
        )
        turn.steps_json = [*(turn.steps_json or []), step_dict]
        await session.flush()
        await bus.notify(
            "ade_events",
            {
                "event_type": "coder_task_step",
                "project_id": task.project_id,
                "task_id": task.id,
                "turn_id": turn.id,
                "run_id": run.id,
                "step": step_dict,
            },
        )

    coder_delta_buffer = _CoderDeltaBuffer(
        bus=bus,
        project_id=task.project_id,
        task_id=task.id,
        turn_id=turn.id,
        run_id=run.id,
        flush_interval_ms=runtime._settings.delta_flush_interval_ms,
    )

    async def _on_live_delta(chunk: str) -> None:
        await coder_delta_buffer.push(chunk)

    try:
        completed_run = await execute_cli_provider_run(
            session,
            run=run,
            agent=agent,
            provider=provider,
            api_key=api_key,
            settings=runtime._settings,
            realtime_bus=bus,
            cli_adapter=runtime._opencode_cli_adapter,
            gemini_adapter=runtime._gemini_acp_adapter,
            claude_code_adapter=runtime._claude_code_adapter,
            codex_adapter=runtime._codex_adapter,
            emit_event=runtime._emit_event,
            next_sequence_fn=runtime._next_conversation_sequence,
            notify_parent_fn=None,
            workspace_override=sandbox_path,
            model_override=selected_model,
            reasoning_effort_override=selected_effort,
            prompt_override=turn_prompt,
            fallback_prompt_override=fallback_prompt,
            external_session_id_override=reuse_external_session_id,
            auto_approve_in_workspace=True,
            on_live_tool_step=_on_live_step,
            on_live_text_delta=_on_live_delta,
        )
    finally:
        await coder_delta_buffer.close()

    await session.refresh(task)
    has_newer_pending = await _has_newer_pending_turn(
        session, task_id=task.id, turn_index=turn.turn_index
    )
    if sandbox_path.exists():
        try:
            diff_info = await inspect_sandbox_diff(
                sandbox_path=sandbox_path,
                base_commit_sha=task.base_commit_sha or "HEAD",
            )
            task.diff_stat = diff_info.diff_stat or None
            task.files_changed_json = list(diff_info.files_changed)
        except Exception:
            pass

    if completed_run.status == RunStatus.COMPLETED.value:
        turn.status = "completed"
        turn.summary_text = completed_run.result_text or ""
        if task.active_run_id == run.id:
            task.active_run_id = None
        if completed_run.result_text and completed_run.result_text.strip():
            task.change_summary = completed_run.result_text.strip()[:4000]
        if not has_newer_pending and task.status not in (
            CodingTaskStatus.DISCARDED.value,
            CodingTaskStatus.BRANCH_PUBLISHED.value,
        ):
            task.error_message = None
            task.status = CodingTaskStatus.READY_FOR_REVIEW.value
    elif completed_run.status == RunStatus.CANCELLED.value:
        turn.status = "cancelled"
        if task.active_run_id == run.id:
            task.active_run_id = None
            if not has_newer_pending and task.status in (
                CodingTaskStatus.RUNNING.value,
                CodingTaskStatus.IN_QA.value,
            ):
                task.status = CodingTaskStatus.READY_FOR_REVIEW.value
    else:
        turn.status = "failed"
        turn.summary_text = completed_run.error_message
        if task.active_run_id == run.id:
            task.active_run_id = None
        if not has_newer_pending and task.status not in (
            CodingTaskStatus.DISCARDED.value,
            CodingTaskStatus.BRANCH_PUBLISHED.value,
        ):
            task.status = CodingTaskStatus.FAILED.value
            task.error_message = completed_run.error_message or "Falló la ejecución del turno."

    await _emit_task_updated(session, bus, task, turn_id=turn.id)
    await session.commit()
    return task


async def stop_coding_task(
    session: AsyncSession,
    *,
    task_id: str,
    realtime_bus: RealtimeBus,
) -> CodingTask:
    """Solicita detener el turno activo preservando intactos el sandbox y sus cambios."""
    task = await session.get(CodingTask, task_id)
    if task is None:
        raise ValueError(f"CodingTask no encontrada: {task_id}")
    if task.status in (
        CodingTaskStatus.DISCARDED.value,
        CodingTaskStatus.BRANCH_PUBLISHED.value,
    ):
        return task

    await _request_active_run_cancel(session, task)
    await _cancel_queued_turns(session, task.id)

    if task.active_run_id:
        active_run = await session.get(AgentRun, task.active_run_id)
        if active_run is None or active_run.status == RunStatus.CANCELLED.value:
            task.active_run_id = None
    if task.status in (
        CodingTaskStatus.PREPARING.value,
        CodingTaskStatus.QUEUED.value,
        CodingTaskStatus.RUNNING.value,
        CodingTaskStatus.IN_QA.value,
    ):
        task.status = CodingTaskStatus.READY_FOR_REVIEW.value

    sandbox_path = Path(task.sandbox_path)
    if sandbox_path.exists() and task.base_commit_sha:
        try:
            diff_info = await inspect_sandbox_diff(
                sandbox_path=sandbox_path,
                base_commit_sha=task.base_commit_sha,
            )
            task.diff_stat = diff_info.diff_stat or None
            task.files_changed_json = list(diff_info.files_changed)
        except Exception:
            pass

    await _emit_task_updated(session, realtime_bus, task)
    await session.commit()
    return task


async def redirect_coding_task(
    session: AsyncSession,
    *,
    task_id: str,
    instruction: str,
    model_id: str | None,
    reasoning_effort: str | None,
    provider_connection_id: str | None,
    realtime_bus: RealtimeBus,
) -> CodingTaskTurn:
    """Cancela la corrida activa si existe, conserva el sandbox y encola un turno `redirect`."""
    task = await session.get(CodingTask, task_id)
    if task is None:
        raise ValueError(f"CodingTask no encontrada: {task_id}")
    if task.status in (CodingTaskStatus.DISCARDED.value, CodingTaskStatus.PREPARING.value):
        raise ValueError(f"No se puede redirigir una tarea en estado '{task.status}'")

    clean_instruction = (instruction or "").strip()
    if not clean_instruction:
        raise ValueError("La instrucción de redirección no puede estar vacía")

    await _request_active_run_cancel(session, task)
    await _cancel_queued_turns(session, task.id)

    if isinstance(model_id, str) and model_id.strip():
        task.model_id = model_id.strip()
    if reasoning_effort is not None:
        task.reasoning_effort = _normalize_effort(reasoning_effort)
    if isinstance(provider_connection_id, str) and provider_connection_id.strip():
        task.provider_connection_id = provider_connection_id.strip()

    next_idx = await _next_turn_index(session, task.id)
    turn = CodingTaskTurn(
        task_id=task.id,
        turn_index=next_idx,
        agent_id=task.current_agent_id,
        kind="redirect",
        prompt=clean_instruction,
        model_id=task.model_id,
        reasoning_effort=task.reasoning_effort,
        status="queued",
    )
    session.add(turn)
    await session.flush()

    task.status = CodingTaskStatus.QUEUED.value
    task.error_message = None

    await enqueue_job(
        session,
        job_type="run_coding_task_turn",
        payload={"task_id": task.id, "turn_id": turn.id},
        agent_id=task.current_agent_id,
    )
    await _emit_task_updated(session, realtime_bus, task, turn_id=turn.id)
    await session.commit()
    return turn


async def handoff_coding_task(
    session: AsyncSession,
    *,
    task_id: str,
    target_agent_id: str,
    instruction: str,
    model_id: str | None,
    reasoning_effort: str | None,
    provider_connection_id: str | None,
    realtime_bus: RealtimeBus,
) -> CodingTaskTurn:
    """Pasa la posta a otro agente en el mismo sandbox sin heredar sesión CLI del anterior."""
    task = await session.get(CodingTask, task_id)
    if task is None:
        raise ValueError(f"CodingTask no encontrada: {task_id}")
    if task.status in (CodingTaskStatus.DISCARDED.value, CodingTaskStatus.PREPARING.value):
        raise ValueError(f"No se puede pasar la posta de una tarea en estado '{task.status}'")

    target_agent = await session.get(AgentProfile, target_agent_id)
    if target_agent is None or target_agent.project_id != task.project_id:
        raise ValueError(f"Agente destino inválido para la posta: {target_agent_id}")

    clean_instruction = (instruction or "").strip()
    if not clean_instruction:
        raise ValueError("La instrucción de posta no puede estar vacía")

    await _request_active_run_cancel(session, task)
    await _cancel_queued_turns(session, task.id)

    effective_model = (
        model_id.strip()
        if isinstance(model_id, str) and model_id.strip()
        else target_agent.model_id
    )
    effective_effort = (
        _normalize_effort(reasoning_effort)
        if reasoning_effort is not None
        else _normalize_effort((target_agent.config_json or {}).get("reasoning_effort"))
    )
    if isinstance(provider_connection_id, str) and provider_connection_id.strip():
        task.provider_connection_id = provider_connection_id.strip()
    elif target_agent.provider_connection_id:
        task.provider_connection_id = target_agent.provider_connection_id

    task.current_agent_id = target_agent.id
    task.model_id = effective_model
    task.reasoning_effort = effective_effort
    task.error_message = None
    task.status = (
        CodingTaskStatus.IN_QA.value
        if _is_qa_or_reviewer_agent(target_agent)
        else CodingTaskStatus.RUNNING.value
    )

    next_idx = await _next_turn_index(session, task.id)
    turn = CodingTaskTurn(
        task_id=task.id,
        turn_index=next_idx,
        agent_id=target_agent.id,
        kind="handoff",
        prompt=clean_instruction,
        model_id=effective_model,
        reasoning_effort=effective_effort,
        status="queued",
    )
    session.add(turn)
    await session.flush()

    await enqueue_job(
        session,
        job_type="run_coding_task_turn",
        payload={"task_id": task.id, "turn_id": turn.id},
        agent_id=target_agent.id,
    )
    await _emit_task_updated(session, realtime_bus, task, turn_id=turn.id)
    await session.commit()
    return turn


_MAX_TEST_OUTPUT_CHARS = 24_000
_MAX_TEST_OUTPUT_BYTES = 24 * 1024


def _decode_process_stream(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _combine_process_output(
    stdout_raw: bytes | str | None,
    stderr_raw: bytes | str | None,
) -> str:
    stdout = _decode_process_stream(stdout_raw).strip()
    stderr = _decode_process_stream(stderr_raw).strip()
    return "\n".join(part for part in (stdout, stderr) if part).strip()


def _truncate_test_output(text: str) -> str:
    if not text:
        return ""
    if len(text) > _MAX_TEST_OUTPUT_CHARS:
        head_len = 6_000
        tail_len = 17_800
        omitted = len(text) - head_len - tail_len
        marker = f"\n\n... [{omitted} caracteres omitidos] ...\n\n"
        text = f"{text[:head_len].rstrip()}{marker}{text[-tail_len:].lstrip()}"
    encoded = text.encode("utf-8")
    if len(encoded) > _MAX_TEST_OUTPUT_BYTES:
        text = encoded[-_MAX_TEST_OUTPUT_BYTES:].decode("utf-8", errors="ignore")
    return text[:_MAX_TEST_OUTPUT_CHARS]


async def _emit_task_test_completed(
    session: AsyncSession,
    realtime_bus: RealtimeBus,
    task: CodingTask,
    *,
    command: str,
) -> None:
    preview = _tail_utf8_bytes(task.last_test_output, 1500) if task.last_test_output else None
    payload: dict[str, Any] = {
        "event_type": "coder_task_test_completed",
        "project_id": task.project_id,
        "task_id": task.id,
        "test_command": command[:512],
        "last_test_status": task.last_test_status,
        "last_test_duration_ms": task.last_test_duration_ms,
        "output_preview": preview,
    }
    await realtime_bus.notify_in_session(session, "ade_events", payload)


async def run_coding_task_tests(
    session: AsyncSession,
    *,
    task_id: str,
    command: str | None,
    save_as_repo_default: bool,
    settings: Settings,
    realtime_bus: RealtimeBus,
) -> CodingTask:
    """Ejecuta la suite de tests bajo demanda estrictamente dentro del sandbox de la tarea."""
    task = await session.get(CodingTask, task_id)
    if task is None:
        raise ValueError(f"CodingTask no encontrada: {task_id}")
    if task.status == CodingTaskStatus.DISCARDED.value:
        raise ValueError("No se pueden ejecutar tests en una tarea descartada.")
    if task.status == CodingTaskStatus.PREPARING.value:
        raise ValueError("No se pueden ejecutar tests mientras el sandbox se está preparando.")

    raw_sandbox = (task.sandbox_path or "").strip()
    if not raw_sandbox:
        raise ValueError("La tarea no tiene un directorio sandbox configurado.")
    sandbox_path = Path(raw_sandbox)
    if not sandbox_path.exists() or not sandbox_path.is_dir():
        raise ValueError("El directorio sandbox de la tarea no existe en disco.")

    repo_cfg = (
        await session.execute(
            select(CoderRepoConfig).where(
                CoderRepoConfig.project_id == task.project_id,
                CoderRepoConfig.repo_rel_path == task.repo_rel_path,
            )
        )
    ).scalar_one_or_none()

    clean_arg = command.strip() if isinstance(command, str) and command.strip() else None
    clean_task_cmd = (
        task.test_command.strip()
        if isinstance(task.test_command, str) and task.test_command.strip()
        else None
    )
    clean_repo_cmd = (
        repo_cfg.test_command.strip()
        if repo_cfg is not None
        and isinstance(repo_cfg.test_command, str)
        and repo_cfg.test_command.strip()
        else None
    )

    effective_command = clean_arg or clean_task_cmd or clean_repo_cmd
    if effective_command is None:
        _, detected_test = detect_repo_commands(sandbox_path)
        if isinstance(detected_test, str) and detected_test.strip():
            effective_command = detected_test.strip()

    if not effective_command:
        raise ValueError(
            "No hay un comando de tests configurado ni detectado para esta tarea."
        )

    if clean_arg is not None or not clean_task_cmd:
        task.test_command = effective_command

    if save_as_repo_default:
        if repo_cfg is None:
            repo_cfg = CoderRepoConfig(
                project_id=task.project_id,
                repo_rel_path=task.repo_rel_path,
                default_base_branch=task.base_branch or "main",
                test_command=effective_command,
            )
            session.add(repo_cfg)
        else:
            repo_cfg.test_command = effective_command

    task.last_test_status = CodingTestStatus.RUNNING.value
    await session.commit()

    timeout_seconds = settings.coder_test_timeout_seconds

    def _exec() -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            effective_command,
            shell=True,
            cwd=str(sandbox_path),
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )

    started_at = time.monotonic()
    passed = False
    try:
        completed = await asyncio.to_thread(_exec)
        combined = _combine_process_output(completed.stdout, completed.stderr)
        passed = completed.returncode == 0
    except subprocess.TimeoutExpired as exc:
        partial = _combine_process_output(exc.stdout, exc.stderr)
        timeout_msg = f"Timeout: el comando superó el límite de {timeout_seconds:g}s."
        combined = f"{partial}\n\n{timeout_msg}" if partial else timeout_msg
    except OSError as exc:
        combined = f"Error ejecutando comando de tests: {exc}"
        passed = False
    except asyncio.CancelledError:
        task.last_test_status = CodingTestStatus.FAILED.value
        task.last_test_output = _truncate_test_output("Ejecución de tests cancelada.")
        task.last_test_duration_ms = max(0, int((time.monotonic() - started_at) * 1000))
        await session.commit()
        raise

    task.last_test_status = (
        CodingTestStatus.PASSED.value if passed else CodingTestStatus.FAILED.value
    )
    task.last_test_output = _truncate_test_output(redact_text(combined))
    task.last_test_duration_ms = max(0, int((time.monotonic() - started_at) * 1000))

    await _emit_task_test_completed(
        session, realtime_bus, task, command=effective_command
    )
    await session.commit()
    return task
