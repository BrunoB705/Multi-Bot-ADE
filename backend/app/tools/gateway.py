from __future__ import annotations

import asyncio
import json
import os
import subprocess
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
    AgentWorktree,
    Approval,
    McpServerConfig,
    Project,
    SecretCredential,
    ToolExecution,
    ToolPermission,
)
from app.infrastructure.git.repo_manager import run_git
from app.infrastructure.notifications.push import notify_project_owner_push
from app.tools.github_adapter import (
    ToolExecutionContext,
    github_add_issue_comment,
    github_create_issue,
    github_delete_repo,
    github_get_issue,
    github_get_pr,
    github_list_issues,
    github_list_prs,
    github_read_file,
)
from app.tools.mcp_bridge import McpBridge, build_mcp_bridge
from app.tools.ops_adapters import (
    cloudflare_purge_cache,
    http_probe,
    http_request,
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


_SANDBOX_SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".turbo",
    ".cache",
    "coverage",
    ".pnpm-store",
    "target",
}

_SANDBOX_SKIP_BINARY_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".mp3",
    ".wav",
    ".sqlite",
    ".db",
    ".pyc",
    ".map",
}

_SANDBOX_SEARCH_MAX_FILE_BYTES = 512 * 1024
_SANDBOX_SEARCH_MAX_FILES = 2000
_SANDBOX_SEARCH_MAX_TOTAL_BYTES = 25 * 1024 * 1024
_SANDBOX_SEARCH_MAX_SECONDS = 10.0
_SANDBOX_LIST_MAX_DIRS = 5000

_CRITICAL_SHELL_PATTERNS: tuple[str, ...] = (
    "rm -rf /",
    "rm -rf ~",
    "rm -rf /*",
    "sudo ",
    "shutdown",
    "reboot",
    "mkfs",
    "dd if=",
    ":(){",
    "git push --force",
    "git push -f",
    "git reset --hard",
    "format ",
    "del /s",
    "rd /s",
)

_SAFE_SHELL_PREFIXES: tuple[str, ...] = (
    "git status",
    "git diff",
    "git log",
    "git branch",
    "git show",
    "pytest",
    "uv run pytest",
    "uv run ruff",
    "uv run mypy",
    "python -m pytest",
    "ruff ",
    "mypy ",
    "pnpm typecheck",
    "pnpm lint",
    "pnpm test",
    "npm test",
    "ls",
    "dir",
    "pwd",
    "echo ",
    "rg ",
    "cat ",
    "head ",
    "tail ",
)


def classify_shell_command_risk(command: str) -> RiskLevel:
    """Clasifica el riesgo de un comando shell: bloquea destructivos, auto-permite safe checks."""
    cmd = (command or "").strip().lower()
    if not cmd:
        return RiskLevel.CRITICAL
    for bad in _CRITICAL_SHELL_PATTERNS:
        if bad in cmd:
            return RiskLevel.CRITICAL
    # Pipes, redirecciones destructivas o encadenamiento con && / ; fuera de lectura segura -> HIGH
    if any(ch in cmd for ch in ("|", ">", "`", "$(", ";")):
        return RiskLevel.HIGH
    for safe in _SAFE_SHELL_PREFIXES:
        if cmd == safe.strip() or cmd.startswith(safe):
            return RiskLevel.MEDIUM
    return RiskLevel.HIGH


def _effective_workspace_root(ctx: ToolExecutionContext) -> Path:
    return (ctx.workspace_root or ctx.settings.sandbox_root).resolve()


async def _sandbox_read_file(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    rel = str(args.get("relative_path", "")).strip()
    if not rel:
        raise ValueError("relative_path es obligatorio")
    target = _resolve_safe_sandbox_path(_effective_workspace_root(ctx), rel)
    raw_start = args.get("start_line")
    raw_end = args.get("end_line")

    def _sync_read() -> dict[str, Any]:
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"Archivo no encontrado en sandbox: {rel}")

        full_text = target.read_text(encoding="utf-8")
        all_lines = full_text.splitlines()
        total_lines = len(all_lines)

        if raw_start is not None or raw_end is not None:
            start_line = max(1, int(raw_start or 1))
            end_line = min(total_lines, int(raw_end or total_lines)) if total_lines > 0 else 0
            selected_lines = all_lines[start_line - 1 : end_line] if end_line >= start_line else []
            slice_text = "\n".join(selected_lines)
        else:
            start_line = 1 if total_lines > 0 else 0
            end_line = total_lines
            slice_text = full_text

        max_chars = 24_000
        truncated = len(slice_text) > max_chars
        content = slice_text[:max_chars]
        return {
            "path": rel,
            "content": content,
            "total_lines": total_lines,
            "start_line": start_line,
            "end_line": end_line,
            "truncated": truncated,
        }

    return await asyncio.to_thread(_sync_read)


async def _sandbox_list_files(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    rel_dir = str(args.get("relative_dir", "") or "").strip()
    max_results = min(max(int(args.get("max_results", 100) or 100), 1), 200)
    root = _effective_workspace_root(ctx)
    target_dir = _resolve_safe_sandbox_path(root, rel_dir)

    def _sync_list() -> dict[str, Any]:
        if not target_dir.exists() or not target_dir.is_dir():
            raise FileNotFoundError(f"Directorio no encontrado en sandbox: {rel_dir or '.'}")

        files: list[str] = []
        visited_dirs = 0
        for dirpath, dirnames, filenames in os.walk(target_dir):
            visited_dirs += 1
            if visited_dirs > _SANDBOX_LIST_MAX_DIRS:
                return {"dir": rel_dir or ".", "files": files[:max_results], "truncated": True}
            dirnames[:] = sorted(d for d in dirnames if d not in _SANDBOX_SKIP_DIRS)
            for fname in sorted(filenames):
                rel_posix = (Path(dirpath) / fname).relative_to(root).as_posix()
                files.append(rel_posix)
                if len(files) > max_results:
                    return {
                        "dir": rel_dir or ".",
                        "files": files[:max_results],
                        "truncated": True,
                    }
        return {"dir": rel_dir or ".", "files": files, "truncated": False}

    return await asyncio.to_thread(_sync_list)


async def _sandbox_search_text(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ValueError("query es obligatorio")
    rel_dir = str(args.get("relative_dir", "") or "").strip()
    max_matches = min(max(int(args.get("max_matches", 30) or 30), 1), 50)
    root = _effective_workspace_root(ctx)
    target_dir = _resolve_safe_sandbox_path(root, rel_dir)

    def _sync_search() -> dict[str, Any]:
        if not target_dir.exists() or not target_dir.is_dir():
            raise FileNotFoundError(f"Directorio no encontrado en sandbox: {rel_dir or '.'}")

        needle = query.lower()
        matches: list[dict[str, Any]] = []
        scanned_files = 0
        scanned_bytes = 0
        started = time.monotonic()

        for dirpath, dirnames, filenames in os.walk(target_dir):
            dirnames[:] = sorted(d for d in dirnames if d not in _SANDBOX_SKIP_DIRS)
            for fname in sorted(filenames):
                if (
                    scanned_files >= _SANDBOX_SEARCH_MAX_FILES
                    or scanned_bytes >= _SANDBOX_SEARCH_MAX_TOTAL_BYTES
                    or (time.monotonic() - started) >= _SANDBOX_SEARCH_MAX_SECONDS
                ):
                    return {
                        "query": query,
                        "matches": matches[:max_matches],
                        "truncated": True,
                    }

                fpath = Path(dirpath) / fname
                if fpath.suffix.lower() in _SANDBOX_SKIP_BINARY_EXTS:
                    continue
                try:
                    size = fpath.stat().st_size
                    if size > _SANDBOX_SEARCH_MAX_FILE_BYTES:
                        continue
                    scanned_files += 1
                    scanned_bytes += size
                    raw = fpath.read_bytes()
                    if b"\x00" in raw:
                        continue
                    text = raw.decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    continue

                rel_posix = fpath.relative_to(root).as_posix()
                for line_no, line in enumerate(text.splitlines(), start=1):
                    if needle in line.lower():
                        matches.append(
                            {"path": rel_posix, "line": line_no, "snippet": line.strip()[:200]}
                        )
                        if len(matches) > max_matches:
                            return {
                                "query": query,
                                "matches": matches[:max_matches],
                                "truncated": True,
                            }
        return {"query": query, "matches": matches, "truncated": False}

    return await asyncio.to_thread(_sync_search)


async def _sandbox_write_file(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    rel = str(args.get("relative_path", "")).strip()
    if not rel:
        raise ValueError("relative_path es obligatorio")
    content = str(args.get("content", ""))
    if len(content) > 200_000:
        raise ValueError("content supera el máximo de 200000 caracteres")
    root = _effective_workspace_root(ctx)
    target = _resolve_safe_sandbox_path(root, rel)

    def _sync_write() -> dict[str, Any]:
        if target == root or target.is_dir():
            raise ValueError("relative_path debe apuntar a un archivo")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"path": rel, "bytes": len(content.encode("utf-8"))}

    return await asyncio.to_thread(_sync_write)


async def _sandbox_edit_file(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    rel = str(args.get("relative_path", "")).strip()
    old_text = str(args.get("old_text", ""))
    new_text = str(args.get("new_text", ""))
    if not rel or not old_text:
        raise ValueError("relative_path y old_text son obligatorios")
    target = _resolve_safe_sandbox_path(_effective_workspace_root(ctx), rel)

    def _sync_edit() -> dict[str, Any]:
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"Archivo no encontrado en sandbox: {rel}")

        raw_bytes = target.read_bytes()
        has_crlf = b"\r\n" in raw_bytes
        current_norm = raw_bytes.decode("utf-8").replace("\r\n", "\n")
        old_norm = old_text.replace("\r\n", "\n")
        new_norm = new_text.replace("\r\n", "\n")

        if old_norm in current_norm:
            updated_norm = current_norm.replace(old_norm, new_norm, 1)
        else:
            # Fallback tolerante: ignora solo espacios al final de línea si coincide bloque exacto
            cur_lines = current_norm.split("\n")
            old_lines = old_norm.split("\n")
            match_idx: int | None = None
            if old_lines and len(old_lines) <= len(cur_lines):
                stripped_old = [ln.rstrip() for ln in old_lines]
                for i in range(len(cur_lines) - len(old_lines) + 1):
                    if [cur_lines[i + j].rstrip() for j in range(len(old_lines))] == stripped_old:
                        match_idx = i
                        break
            if match_idx is None:
                raise ValueError(
                    "old_text no encontrado en el archivo. Leé el rango exacto con "
                    "`sandbox.read_file` (usando start_line/end_line si el archivo es largo) "
                    "o usá `sandbox.write_file` para reescribirlo completo."
                )
            replaced_lines = (
                cur_lines[:match_idx]
                + new_norm.split("\n")
                + cur_lines[match_idx + len(old_lines) :]
            )
            updated_norm = "\n".join(replaced_lines)

        final_text = updated_norm.replace("\n", "\r\n") if has_crlf else updated_norm
        encoded = final_text.encode("utf-8")
        target.write_bytes(encoded)
        return {"path": rel, "replaced": True, "bytes": len(encoded)}

    return await asyncio.to_thread(_sync_edit)


async def _sandbox_write_draft_report(
    args: dict[str, Any], ctx: ToolExecutionContext
) -> dict[str, Any]:
    filename = Path(str(args.get("filename", "")).strip()).name
    content = str(args.get("content", ""))
    if not filename or not filename.endswith(".md"):
        raise ValueError("filename debe ser un archivo .md válido")
    drafts_dir = ctx.settings.sandbox_root.resolve() / "drafts"
    target = _resolve_safe_sandbox_path(drafts_dir, filename)

    def _sync_write_draft() -> dict[str, Any]:
        drafts_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"written_path": f"drafts/{filename}", "bytes": len(content.encode("utf-8"))}

    return await asyncio.to_thread(_sync_write_draft)


def _normalize_report_relative_path(raw: str) -> str:
    clean = raw.strip().replace("\\", "/").lstrip("/")
    while clean.startswith("./"):
        clean = clean[2:]
    lower = clean.lower()
    for prefix in ("archivos/reportes/", "archivos/", "reportes/", "reports/"):
        if lower.startswith(prefix):
            clean = clean[len(prefix) :]
            break
    return clean.lstrip("/")


async def _sandbox_write_report(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    raw_rel = str(args.get("relative_path") or args.get("filename") or "").strip()
    rel = _normalize_report_relative_path(raw_rel)
    if not rel:
        raise ValueError("relative_path es obligatorio")
    content = str(args.get("content", ""))
    if len(content) > 200_000:
        raise ValueError("content supera el máximo de 200000 caracteres")
    reports_dir = ctx.settings.sandbox_root.resolve() / "reports"
    target = _resolve_safe_sandbox_path(reports_dir, rel)

    def _sync_write_report() -> dict[str, Any]:
        reports_dir.mkdir(parents=True, exist_ok=True)
        if target == reports_dir or target.is_dir():
            raise ValueError("relative_path debe apuntar a un archivo")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        rel_posix = target.relative_to(reports_dir).as_posix()
        return {"written_path": f"reports/{rel_posix}", "bytes": len(content.encode("utf-8"))}

    return await asyncio.to_thread(_sync_write_report)


def _normalize_instruction_relative_path(raw: str) -> str:
    clean = raw.strip().replace("\\", "/").lstrip("/")
    while clean.startswith("./"):
        clean = clean[2:]
    lower = clean.lower()
    for prefix in ("archivos/instrucciones/", "archivos/", "instrucciones/", "instructions/"):
        if lower.startswith(prefix):
            clean = clean[len(prefix) :]
            break
    clean = clean.lstrip("/")
    if not clean:
        return ""
    suffix = Path(clean).suffix.lower()
    if not suffix:
        clean = f"{clean}.md"
    elif suffix not in (".md", ".markdown"):
        raise ValueError(
            "Las instrucciones deben guardarse en formato Markdown (.md o .markdown)."
        )
    return clean


async def _sandbox_write_instruction(
    args: dict[str, Any], ctx: ToolExecutionContext
) -> dict[str, Any]:
    raw_rel = str(args.get("relative_path") or args.get("filename") or "").strip()
    rel = _normalize_instruction_relative_path(raw_rel)
    if not rel:
        raise ValueError("relative_path es obligatorio")
    content = str(args.get("content", ""))
    if len(content) > 200_000:
        raise ValueError("content supera el máximo de 200000 caracteres")
    instructions_dir = ctx.settings.sandbox_root.resolve() / "instrucciones"
    target = _resolve_safe_sandbox_path(instructions_dir, rel)

    def _sync_write_instruction() -> dict[str, Any]:
        instructions_dir.mkdir(parents=True, exist_ok=True)
        if target == instructions_dir or target.is_dir():
            raise ValueError("relative_path debe apuntar a un archivo .md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        rel_posix = target.relative_to(instructions_dir).as_posix()
        return {
            "written_path": f"instrucciones/{rel_posix}",
            "bytes": len(content.encode("utf-8")),
        }

    return await asyncio.to_thread(_sync_write_instruction)


async def _sandbox_delete_all(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    raise PermissionError("Operación crítica bloqueada por política")


async def _sandbox_run_command(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    command = str(args.get("command", "")).strip()
    if not command:
        raise ValueError("command es obligatorio")
    if classify_shell_command_risk(command) == RiskLevel.CRITICAL:
        raise PermissionError("Comando destructivo bloqueado por política de seguridad")
    timeout_s = min(max(float(args.get("timeout_seconds", 30) or 30), 1.0), 90.0)
    cwd = _effective_workspace_root(ctx)
    cwd.mkdir(parents=True, exist_ok=True)

    def _exec_shell() -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            command,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )

    try:
        completed = await asyncio.to_thread(_exec_shell)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"El comando superó el timeout de {timeout_s}s") from exc

    return {
        "command": command,
        "cwd": str(cwd),
        "returncode": completed.returncode,
        "stdout": completed.stdout.decode("utf-8", errors="replace")[:12_000],
        "stderr": completed.stderr.decode("utf-8", errors="replace")[:4_000],
    }


async def _git_status(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    cwd = _effective_workspace_root(ctx)
    res = await run_git(["status", "--short", "--branch"], cwd=cwd)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "No es un repositorio Git válido")
    return {"cwd": str(cwd), "status": res.stdout.strip()}


async def _git_diff(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    cwd = _effective_workspace_root(ctx)
    cmd = ["diff"]
    if args.get("stat_only"):
        cmd.append("--stat")
    rel_path = str(args.get("relative_path", "") or "").strip()
    if rel_path:
        _resolve_safe_sandbox_path(cwd, rel_path)
        cmd.extend(["--", rel_path])
    res = await run_git(cmd, cwd=cwd)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "Error al ejecutar git diff")
    return {"cwd": str(cwd), "diff": res.stdout[:16_000]}


async def _git_log(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    cwd = _effective_workspace_root(ctx)
    limit = min(max(int(args.get("limit", 10) or 10), 1), 30)
    res = await run_git(["log", f"-n{limit}", "--oneline"], cwd=cwd)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "Error al ejecutar git log")
    return {"cwd": str(cwd), "commits": [ln for ln in res.stdout.splitlines() if ln.strip()]}


async def _git_commit(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    cwd = _effective_workspace_root(ctx)
    message = str(args.get("message", "")).strip()
    if not message:
        raise ValueError("message es obligatorio para git.commit")
    add_res = await run_git(["add", "-A"], cwd=cwd)
    if add_res.returncode != 0:
        raise RuntimeError(add_res.stderr.strip() or "Error en git add")
    commit_res = await run_git(
        [
            "-c",
            "user.name=Multi-Bot ADE",
            "-c",
            "user.email=ade@local.dev",
            "commit",
            "-m",
            message[:240],
        ],
        cwd=cwd,
    )
    if commit_res.returncode != 0:
        raise RuntimeError(
            commit_res.stderr.strip() or commit_res.stdout.strip() or "No se pudo crear el commit"
        )
    return {"cwd": str(cwd), "committed": True, "output": commit_res.stdout.strip()[:1000]}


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
            tool_name="conversation",
            action_name="invite_agent",
            description=(
                "Solicita autorización al usuario para sumar a otro agente del proyecto "
                "a la conversación actual (1:1 o grupal) y conversar directamente con él."
            ),
            risk_level=RiskLevel.HIGH,
            parameters_schema={
                "type": "object",
                "properties": {
                    "agent_slug": {
                        "type": "string",
                        "description": "Slug del agente del proyecto que querés sumar.",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Motivo breve para el usuario de por qué conviene sumarlo.",
                    },
                    "handoff_message": {
                        "type": "string",
                        "description": "Consulta o contexto inicial opcional para ese compañero.",
                    },
                },
                "required": ["agent_slug", "reason"],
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
            tool_name="task",
            action_name="list",
            description="Lista las tareas recientes del proyecto (solo lectura).",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "status": {"type": "string"},
                    "assigned_to_me": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="task",
            action_name="create",
            description="Crea una nueva tarea en el proyecto (opcionalmente asignada por slug).",
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                    "assigned_agent_slug": {"type": "string"},
                },
                "required": ["title"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="task",
            action_name="complete",
            description=(
                "Marca como completada una tarea asignada o creada por el agente "
                "y deja constancia de la resolución en el tablero."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "resolution": {"type": "string"},
                },
                "required": ["task_id", "resolution"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="conversation",
            action_name="reply_to_agent",
            description=(
                "Responde en el chat grupal a un mensaje de otro compañero cuando necesitás "
                "hacerle una pregunta puntual, corregir un dato o acordar algo antes de cerrar. "
                "Ese compañero recibe 1 turno breve para contestarte "
                "(máximo 2 intercambios por pedido). "
                "Nunca la uses solo para agradecer o coincidir."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "string",
                        "description": "ID del mensaje del compañero al que respondés.",
                    },
                    "text": {
                        "type": "string",
                        "description": "Pregunta o respuesta breve (máx. 1200 caracteres).",
                    },
                },
                "required": ["message_id", "text"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="conversation",
            action_name="history",
            description=(
                "Lee historial anterior de la conversación actual (paginado por `before_sequence`, "
                "lectura de un mensaje largo por `message_id` + `offset`, o búsqueda por `query`). "
                "Solo lectura; nunca activa a otros agentes."
            ),
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "before_sequence": {"type": "integer"},
                    "message_id": {"type": "string"},
                    "offset": {"type": "integer"},
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="conversation",
            action_name="remember",
            description=(
                "Guarda un hecho o decisión durable compartida para todos los miembros de la sala "
                "(máximo 500 caracteres). Se guarda de inmediato."
            ),
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "Hecho o decisión breve a recordar en esta sala.",
                    }
                },
                "required": ["content"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="conversation",
            action_name="forget_memory",
            description="Elimina una memoria compartida de esta sala usando su `memory_id`.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "memory_id": {"type": "string", "description": "ID de la memoria de sala."}
                },
                "required": ["memory_id"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="conversation",
            action_name="search_messages",
            description=(
                "Busca por texto en mensajes anteriores de la conversación actual (solo lectura)."
            ),
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["query"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="memory",
            action_name="propose_fact",
            description=(
                "Propone un hecho o preferencia durable para la memoria privada del agente. "
                "Queda pendiente de aprobación humana antes de activarse."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["key", "content"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="skills",
            action_name="list",
            description="Lista las skills dinámicas asignadas al agente y su modo de carga.",
            risk_level=RiskLevel.LOW,
            parameters_schema={"type": "object", "properties": {}},
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="library",
            action_name="search",
            description=(
                "Busca fragmentos relevantes en la Biblioteca de documentos del proyecto "
                "(PDFs, Markdown, notas y reportes indexados)."
            ),
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Consulta semántica o palabras clave.",
                    },
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "required": ["query"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="library",
            action_name="list_documents",
            description="Lista los documentos y reportes indexados en la Biblioteca del proyecto.",
            risk_level=RiskLevel.LOW,
            parameters_schema={"type": "object", "properties": {}},
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="skills",
            action_name="load",
            description=(
                "Carga el contenido Markdown completo de una skill bajo demanda por su `slug`."
            ),
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "slug": {
                        "type": "string",
                        "description": "Slug de la skill a cargar (ej. 'code-review').",
                    }
                },
                "required": ["slug"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="routines",
            action_name="list",
            description="Lista las rutinas programadas del agente en el proyecto.",
            risk_level=RiskLevel.LOW,
            parameters_schema={"type": "object", "properties": {}},
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="routines",
            action_name="schedule_once",
            description=(
                "Agenda una tarea o recordatorio único (one-shot) para este agente "
                "indicando `in_minutes` o `run_at_iso`."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Nombre breve de la tarea."},
                    "instruction": {"type": "string", "description": "Instrucción a ejecutar."},
                    "in_minutes": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 43200,
                        "description": (
                            "Minutos desde ahora para ejecutar (alternativa a run_at_iso)."
                        ),
                    },
                    "run_at_iso": {
                        "type": "string",
                        "description": (
                            "Fecha/hora ISO-8601 con zona o UTC (ej. 2026-12-02T12:00:00Z)."
                        ),
                    },
                },
                "required": ["name", "instruction"],
            },
            handler=_runtime_internal_placeholder,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="read_file",
            description=(
                "Lee un archivo dentro del sandbox (hasta 24k chars; acepta start_line y end_line)."
            ),
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "relative_path": {"type": "string"},
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": ["relative_path"],
            },
            handler=_sandbox_read_file,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="list_files",
            description="Lista archivos dentro del directorio sandbox autorizado.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "relative_dir": {"type": "string"},
                    "max_results": {"type": "integer"},
                },
            },
            handler=_sandbox_list_files,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="search_text",
            description="Busca texto (case-insensitive) en archivos del sandbox autorizado.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "relative_dir": {"type": "string"},
                    "max_matches": {"type": "integer"},
                },
                "required": ["query"],
            },
            handler=_sandbox_search_text,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="write_file",
            description="Crea o sobrescribe un archivo dentro del sandbox aislado.",
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "relative_path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["relative_path", "content"],
            },
            handler=_sandbox_write_file,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="edit_file",
            description="Reemplaza un bloque exacto de texto en un archivo del sandbox aislado.",
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "relative_path": {"type": "string"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                },
                "required": ["relative_path", "old_text", "new_text"],
            },
            handler=_sandbox_edit_file,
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
            action_name="write_report",
            description=(
                "Guarda un archivo o reporte (.md, .html, .json, .txt, etc.) en el directorio "
                "sandbox/reports para que quede visible en la pestaña Archivos."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "relative_path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["relative_path", "content"],
            },
            handler=_sandbox_write_report,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="write_instruction",
            description=(
                "Guarda un archivo de instrucciones Markdown (.md) en sandbox/instrucciones "
                "para verlo en la pestaña Archivos y vincularlo en tarjetas de Agente de Flujos."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "relative_path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["relative_path", "content"],
            },
            handler=_sandbox_write_instruction,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="delete_all",
            description="Operación destructiva crítica bloqueada por defecto.",
            risk_level=RiskLevel.CRITICAL,
            parameters_schema={"type": "object", "properties": {}},
            handler=_sandbox_delete_all,
        ),
        ToolSpec(
            tool_name="sandbox",
            action_name="run_command",
            description=(
                "Ejecuta un comando de terminal/shell dentro del workspace o worktree del agente. "
                "Comandos de verificación (pytest, ruff, git status/diff, pnpm typecheck) corren "
                "directo; comandos arbitrarios requieren aprobación humana y los destructivos "
                "están bloqueados."
            ),
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout_seconds": {"type": "number", "minimum": 1, "maximum": 90},
                },
                "required": ["command"],
            },
            handler=_sandbox_run_command,
        ),
        ToolSpec(
            tool_name="git",
            action_name="status",
            description="Muestra la rama y archivos modificados en el repo o worktree del agente.",
            risk_level=RiskLevel.LOW,
            parameters_schema={"type": "object", "properties": {}},
            handler=_git_status,
        ),
        ToolSpec(
            tool_name="git",
            action_name="diff",
            description="Muestra el diff de cambios en el repo o worktree del agente.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "stat_only": {"type": "boolean"},
                    "relative_path": {"type": "string"},
                },
            },
            handler=_git_diff,
        ),
        ToolSpec(
            tool_name="git",
            action_name="log",
            description="Lista los últimos commits del repo o worktree actual.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 30}},
            },
            handler=_git_log,
        ),
        ToolSpec(
            tool_name="git",
            action_name="commit",
            description="Guarda un commit en la rama/worktree actual del agente (sin push).",
            risk_level=RiskLevel.MEDIUM,
            parameters_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
            },
            handler=_git_commit,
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
        ToolSpec(
            tool_name="github",
            action_name="list_prs",
            description="Lista Pull Requests de un repositorio GitHub permitido en allowed_repos.",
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
            handler=github_list_prs,
        ),
        ToolSpec(
            tool_name="github",
            action_name="get_pr",
            description="Lee el detalle de un Pull Request de un repositorio GitHub permitido.",
            risk_level=RiskLevel.LOW,
            parameters_schema={
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "pr_number": {"type": "integer"},
                },
                "required": ["repo", "pr_number"],
            },
            handler=github_get_pr,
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
            tool_name="http",
            action_name="request",
            description=(
                "Ejecuta una petición HTTP (GET/POST/PUT/PATCH) sobre HTTPS acotada a "
                "constraints_json.allowed_domains (requiere aprobación humana)."
            ),
            risk_level=RiskLevel.HIGH,
            parameters_schema={
                "type": "object",
                "properties": {
                    "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH"]},
                    "url": {"type": "string"},
                    "headers": {"type": "object"},
                    "body": {"type": "string"},
                    "timeout_seconds": {"type": "number"},
                },
                "required": ["method", "url"],
            },
            handler=http_request,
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


MAX_MCP_SNAPSHOT_CHARS = 80_000


def _truncate_head_tail(text: str, max_chars: int = MAX_MCP_SNAPSHOT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    head_len = int(max_chars * 0.32)
    tail_len = max_chars - head_len
    marker = (
        f"\n\n... [snapshot truncado por tamaño ({len(text)} chars); "
        "si necesitás un dato puntual del medio usá browser_evaluate] ...\n\n"
    )
    return text[:head_len] + marker + text[-tail_len:]


def _compact_mcp_tool_result(action_name: str, raw_result: Any) -> Any:
    if action_name != "browser_snapshot":
        return raw_result
    if isinstance(raw_result, str):
        return _truncate_head_tail(raw_result)
    if isinstance(raw_result, dict):
        result = dict(raw_result)
        if isinstance(result.get("text"), str):
            result["text"] = _truncate_head_tail(result["text"])
        content = result.get("content")
        if isinstance(content, list):
            new_content: list[Any] = []
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    new_content.append({**item, "text": _truncate_head_tail(item["text"])})
                else:
                    new_content.append(item)
            result["content"] = new_content
        return result
    return raw_result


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
        self._mcp_bridges: dict[tuple[str, str], tuple[tuple[Any, ...], McpBridge]] = {}
        self._mcp_bridges_lock = asyncio.Lock()

    async def _get_or_create_mcp_bridge(
        self,
        *,
        project_id: str,
        server_id: str,
        transport: str,
        url: str | None,
        command: str | None,
        args: list[str] | None,
        env: dict[str, str] | None,
        bearer_token: str | None,
    ) -> McpBridge:
        """Devuelve un puente MCP persistente cacheado por `(project_id, server_id)`."""
        key = (project_id, server_id)
        norm_args = tuple(str(a) for a in (args or []))
        norm_env = tuple(sorted((str(k), str(v)) for k, v in (env or {}).items()))
        fingerprint: tuple[Any, ...] = (
            transport,
            url,
            command,
            norm_args,
            norm_env,
            bearer_token,
            self._settings.default_tool_timeout_seconds,
        )
        stale_bridge: McpBridge | None = None
        async with self._mcp_bridges_lock:
            cached = self._mcp_bridges.get(key)
            if cached is not None:
                cached_fp, cached_bridge = cached
                if cached_fp == fingerprint:
                    return cached_bridge
                stale_bridge = cached_bridge
            bridge = build_mcp_bridge(
                transport=transport,
                url=url,
                command=command,
                args=list(norm_args),
                env=dict(norm_env),
                bearer_token=bearer_token,
                allowed_stdio_binaries=self._settings.mcp_stdio_allowed_binary_set,
                timeout_seconds=self._settings.default_tool_timeout_seconds,
                http_transport=self._http_transport,
            )
            self._mcp_bridges[key] = (fingerprint, bridge)
        if stale_bridge is not None:
            await stale_bridge.aclose()
        return bridge

    async def aclose(self) -> None:
        """Cierra todas las sesiones HTTP/MCP cacheadas en este gateway."""
        async with self._mcp_bridges_lock:
            bridges = [bridge for _, bridge in self._mcp_bridges.values()]
            self._mcp_bridges.clear()
        for bridge in bridges:
            await bridge.aclose()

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

    def get_openai_tool(self, full_name: str) -> dict[str, Any] | None:
        spec = self._registry.get(full_name)
        if spec is None or spec.risk_level == RiskLevel.CRITICAL:
            return None
        return spec.to_openai_tool()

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
        if not cred:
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
        fast_mode: bool = False,
        commit_live_status: bool = False,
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
            if full_tool_name == "sandbox.run_command":
                risk_level = classify_shell_command_risk(str(arguments.get("command", "")))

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

        # 2. Verificación de permiso explícito (Deny by default; en fast_mode se auto-permite
        #    riesgo bajo y medio salvo DENY explícito)
        perm_stmt = select(ToolPermission).where(
            ToolPermission.project_id == project_id,
            ToolPermission.agent_id == agent_id,
            ToolPermission.tool_name == tool_name,
            ToolPermission.action_name == action_name,
        )
        perm = (await session.execute(perm_stmt)).scalar_one_or_none()
        fast_auto_allow = fast_mode and risk_level in (RiskLevel.LOW, RiskLevel.MEDIUM)
        if perm is not None and perm.policy == PermissionPolicy.DENY.value:
            perm_denied = True
        elif perm is None:
            perm_denied = not fast_auto_allow
        else:
            perm_denied = False

        if perm_denied:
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
        if fast_auto_allow:
            needs_approval = False
        else:
            needs_approval = risk_level == RiskLevel.HIGH or (
                perm is not None and perm.policy == PermissionPolicy.REQUIRE_APPROVAL.value
            )

        existing_exec = (
            await session.execute(
                select(ToolExecution).where(ToolExecution.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()

        if isinstance(arguments.get("_parse_error"), str):
            err_msg = (
                f"Argumentos JSON inválidos o truncados para {full_tool_name} "
                "(posible límite de tokens de salida). Reducí el tamaño del contenido, "
                "usá un formato más compacto o dividilo en partes."
            )
            exec_row = existing_exec or ToolExecution(
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
                tool_name=tool_name,
                action_name=action_name,
                idempotency_key=idempotency_key,
                risk_level=risk_level.value,
                status=ToolExecutionStatus.FAILED.value,
                redacted_args_json=redacted_args,
                error_message=err_msg,
            )
            if existing_exec is None:
                session.add(exec_row)
            else:
                existing_exec.status = ToolExecutionStatus.FAILED.value
                existing_exec.error_message = err_msg
            await session.flush()
            return ToolGatewayResult(
                status=ToolExecutionStatus.FAILED,
                tool_execution_id=exec_row.id,
                error_message=err_msg,
            )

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
                    expires_at=utcnow() + timedelta(seconds=self._settings.approval_ttl_seconds),
                )
                if existing_appr is None:
                    session.add(appr)
                    await session.flush()
                    await notify_project_owner_push(
                        session,
                        project_id=project_id,
                        title="Aprobación pendiente en Multi-Bot ADE",
                        body=f"Un agente solicitó aprobar `{tool_name}.{action_name}`.",
                        data={"type": "approval", "project_id": project_id, "approval_id": appr.id},
                    )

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
        if commit_live_status:
            await session.commit()

        constraints = dict(perm.constraints_json or {}) if perm is not None else {}
        secret_value = await self._resolve_secret(
            session, project_id, constraints.get("credential_id")
        )
        extra_secrets = [secret_value] if secret_value else []

        started = time.perf_counter()
        try:
            if is_mcp:
                server_name = tool_name.removeprefix("mcp:")
                mcp_candidates = (
                    (
                        await session.execute(
                            select(McpServerConfig)
                            .where(
                                McpServerConfig.name == server_name,
                                McpServerConfig.is_enabled.is_(True),
                            )
                            .order_by(McpServerConfig.created_at.desc())
                        )
                    )
                    .scalars()
                    .all()
                )
                mcp_cfg = next(
                    (c for c in mcp_candidates if c.project_id == project_id),
                    mcp_candidates[0] if mcp_candidates else None,
                )
                if mcp_cfg is None:
                    raise PermissionError(f"Servidor MCP '{server_name}' no habilitado")
                mcp_token = await self._resolve_secret(session, project_id, mcp_cfg.credential_id)
                if mcp_token:
                    extra_secrets.append(mcp_token)
                merged_env: dict[str, str] = {
                    str(k): str(v) for k, v in (mcp_cfg.env_json or {}).items()
                }
                for env_var, cred_id in (mcp_cfg.env_secret_refs_json or {}).items():
                    resolved_val = await self._resolve_secret(session, project_id, cred_id)
                    if resolved_val:
                        merged_env[str(env_var)] = resolved_val
                        extra_secrets.append(resolved_val)
                bridge = await self._get_or_create_mcp_bridge(
                    project_id=project_id,
                    server_id=mcp_cfg.id,
                    transport=mcp_cfg.transport,
                    url=mcp_cfg.url,
                    command=mcp_cfg.command,
                    args=list(mcp_cfg.args_json or []),
                    env=merged_env,
                    bearer_token=mcp_token,
                )
                raw_result = await asyncio.wait_for(
                    bridge.call_tool(action_name, arguments),
                    timeout=self._settings.default_tool_timeout_seconds,
                )
                raw_result = _compact_mcp_tool_result(action_name, raw_result)
            else:
                assert spec is not None
                workspace_root: Path | None = None
                if tool_name in ("sandbox", "git"):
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
                    if active_wt and Path(active_wt.worktree_path).exists():
                        workspace_root = Path(active_wt.worktree_path)
                    else:
                        proj_row = await session.get(Project, project_id)
                        if (
                            proj_row is not None
                            and proj_row.git_local_path
                            and Path(proj_row.git_local_path).exists()
                        ):
                            workspace_root = Path(proj_row.git_local_path)
                ctx = ToolExecutionContext(
                    settings=self._settings,
                    secret_value=secret_value,
                    constraints=constraints,
                    http_transport=self._http_transport,
                    workspace_root=workspace_root,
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
