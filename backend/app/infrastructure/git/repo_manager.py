from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

from app.infrastructure.llm.gateway import (
    DeterministicMockAdapter,
    ModelGateway,
    ModelGatewayError,
    OpenAICompatibleAdapter,
)

logger = logging.getLogger(__name__)

_SAFE_BRANCH_RE = re.compile(r"[^a-zA-Z0-9._/-]+")


class GitWorkspaceError(RuntimeError):
    """Error controlado en operaciones Git / worktrees del proyecto."""


@dataclass(slots=True)
class GitCommandResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass(slots=True)
class WorktreeDiffInfo:
    branch_name: str
    base_branch: str
    status_short: str
    diff_stat: str
    files_changed: list[str]
    diff_text: str
    has_changes: bool


def _inject_token_in_https_url(repo_url: str, token: str | None) -> str:
    if not token or not repo_url.lower().startswith(("http://", "https://")):
        return repo_url
    parsed = urlparse(repo_url)
    if parsed.username:
        return repo_url
    netloc = f"x-access-token:{token}@{parsed.netloc}"
    return urlunparse(parsed._replace(netloc=netloc))


def _build_git_basic_auth_header(token: str) -> str:
    encoded = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    return f"AUTHORIZATION: basic {encoded}"


def _sanitize_git_output(text: str, token: str | None = None) -> str:
    out = text or ""
    if token:
        out = out.replace(token, "***")
        encoded = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
        out = out.replace(encoded, "***")
    return out


async def run_git(
    args: list[str],
    *,
    cwd: Path,
    timeout_seconds: float = 45.0,
    redact_token: str | None = None,
) -> GitCommandResult:
    """Ejecuta un subcomando git sin bloquear el event loop (compatible Linux/Windows)."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"

    def _exec() -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )

    try:
        completed = await asyncio.to_thread(_exec)
    except subprocess.TimeoutExpired as exc:
        raise GitWorkspaceError(f"git {' '.join(args[:2])} superó el timeout") from exc

    stdout = _sanitize_git_output(
        completed.stdout.decode("utf-8", errors="replace"), redact_token
    )
    stderr = _sanitize_git_output(
        completed.stderr.decode("utf-8", errors="replace"), redact_token
    )
    return GitCommandResult(returncode=completed.returncode, stdout=stdout, stderr=stderr)


async def attach_or_clone_repo(
    *,
    sandbox_root: Path,
    project_id: str,
    repo_url: str | None,
    local_relative_path: str | None,
    default_branch: str = "main",
    token: str | None = None,
) -> tuple[Path, str]:
    """Ancla un repo local dentro del sandbox o clona un repositorio remoto."""
    root = sandbox_root.resolve()
    root.mkdir(parents=True, exist_ok=True)

    if local_relative_path and local_relative_path.strip():
        candidate = (root / local_relative_path.strip()).resolve()
        if root not in candidate.parents and candidate != root:
            raise GitWorkspaceError("La ruta local debe estar dentro de sandbox_workspace")
        if not candidate.exists() or not (candidate / ".git").exists():
            raise GitWorkspaceError(
                f"No se encontró un repositorio Git válido en {local_relative_path}"
            )
        branch = await detect_current_branch(candidate) or default_branch
        return candidate, branch

    if not repo_url or not repo_url.strip():
        raise GitWorkspaceError("Indicá una URL de repositorio Git o una ruta local en el sandbox")

    clean_url = repo_url.strip()
    dest = (root / "repos" / project_id).resolve()
    if dest.exists():
        if (dest / ".git").exists():
            branch = await detect_current_branch(dest) or default_branch
            return dest, branch
        shutil.rmtree(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    auth_url = _inject_token_in_https_url(clean_url, token)
    res = await run_git(
        ["clone", "--depth", "50", auth_url, str(dest)],
        cwd=dest.parent,
        timeout_seconds=90.0,
        redact_token=token,
    )
    if res.returncode != 0:
        raise GitWorkspaceError(f"No se pudo clonar el repositorio: {res.stderr.strip()}")

    # Limpiar token de .git/config si fue inyectado en la URL
    if token and clean_url != auth_url:
        await run_git(["remote", "set-url", "origin", clean_url], cwd=dest)

    branch = await detect_current_branch(dest) or default_branch
    return dest, branch


async def detect_current_branch(repo_path: Path) -> str:
    res = await run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_path)
    if res.returncode == 0:
        name = res.stdout.strip()
        if name and name != "HEAD":
            return name
    return "main"


async def get_repo_status(repo_path: Path) -> dict[str, Any]:
    if not repo_path.exists() or not (repo_path / ".git").exists():
        raise GitWorkspaceError("El repositorio anclado no existe en disco")
    branch = await detect_current_branch(repo_path)
    head_res = await run_git(["rev-parse", "--short", "HEAD"], cwd=repo_path)
    status_res = await run_git(["status", "--short"], cwd=repo_path)
    dirty_lines = [ln for ln in status_res.stdout.splitlines() if ln.strip()]
    return {
        "repo_path": str(repo_path),
        "branch": branch,
        "head_commit": head_res.stdout.strip() if head_res.returncode == 0 else None,
        "dirty_files": dirty_lines[:100],
        "is_clean": len(dirty_lines) == 0,
    }


async def sync_repo(repo_path: Path, *, token: str | None = None) -> dict[str, Any]:
    if not repo_path.exists() or not (repo_path / ".git").exists():
        raise GitWorkspaceError("El repositorio anclado no existe en disco")
    pull_args: list[str] = []
    if token:
        pull_args.extend(["-c", f"http.extraHeader={_build_git_basic_auth_header(token)}"])
    pull_args.extend(["pull", "--ff-only"])
    res = await run_git(
        pull_args,
        cwd=repo_path,
        timeout_seconds=60.0,
        redact_token=token,
    )
    if res.returncode != 0:
        err = res.stderr.strip() or res.stdout.strip()
        if not token and ("could not read Username" in err or "Authentication failed" in err):
            raise GitWorkspaceError(
                "Error al sincronizar repo: el repositorio remoto requiere autenticación. "
                "Desvinculá y volvé a anclarlo seleccionando una credencial Git (PAT)."
            )
        raise GitWorkspaceError(f"Error al sincronizar repo: {err}")
    status = await get_repo_status(repo_path)
    status["sync_output"] = res.stdout.strip()[:1000]
    return status


async def create_agent_worktree(
    *,
    repo_path: Path,
    sandbox_root: Path,
    project_id: str,
    agent_slug: str,
    short_id: str,
    base_branch: str,
) -> tuple[str, Path]:
    """Crea un git worktree aislado y una rama dedicada para un agente."""
    if not repo_path.exists() or not (repo_path / ".git").exists():
        raise GitWorkspaceError("El proyecto no tiene un repositorio Git válido en disco")

    safe_slug = _SAFE_BRANCH_RE.sub("-", agent_slug.lower()).strip("-") or "agent"
    branch_name = f"ade/{safe_slug}/{short_id}"
    wt_root = (sandbox_root.resolve() / "worktrees" / project_id).resolve()
    wt_root.mkdir(parents=True, exist_ok=True)
    wt_path = (wt_root / f"{safe_slug}-{short_id}").resolve()

    res = await run_git(
        ["worktree", "add", "-b", branch_name, str(wt_path), base_branch],
        cwd=repo_path,
        timeout_seconds=45.0,
    )
    if res.returncode != 0:
        # Fallback: usar HEAD si base_branch no existe localmente
        res_head = await run_git(
            ["worktree", "add", "-b", branch_name, str(wt_path), "HEAD"],
            cwd=repo_path,
            timeout_seconds=45.0,
        )
        if res_head.returncode != 0:
            raise GitWorkspaceError(
                f"No se pudo crear worktree para @{agent_slug}: {res_head.stderr.strip()}"
            )
    return branch_name, wt_path


async def inspect_worktree_diff(
    *,
    worktree_path: Path,
    branch_name: str,
    base_branch: str,
) -> WorktreeDiffInfo:
    if not worktree_path.exists():
        return WorktreeDiffInfo(
            branch_name=branch_name,
            base_branch=base_branch,
            status_short="",
            diff_stat="",
            files_changed=[],
            diff_text="",
            has_changes=False,
        )

    status_res = await run_git(
        ["-c", "core.quotepath=false", "status", "--short"], cwd=worktree_path
    )
    status_short = status_res.stdout.strip("\r\n")

    # Cambios sin commitear + commits en la rama respecto a base_branch
    stat_wt = await run_git(["diff", "--stat", base_branch], cwd=worktree_path)
    diff_wt = await run_git(["diff", base_branch], cwd=worktree_path)
    if stat_wt.returncode != 0:
        stat_wt = await run_git(["diff", "--stat"], cwd=worktree_path)
        diff_wt = await run_git(["diff"], cwd=worktree_path)

    files_set: list[str] = []
    seen: set[str] = set()
    untracked_files: list[str] = []
    for ln in status_short.splitlines():
        raw_line = ln.rstrip()
        if not raw_line.strip():
            continue
        code = raw_line[:2]
        rel_name = raw_line[3:].strip() if len(raw_line) > 3 else raw_line.strip()
        if " -> " in rel_name:
            rel_name = rel_name.split(" -> ", 1)[1].strip()
        rel_name = rel_name.strip('"')
        if rel_name and rel_name not in seen:
            seen.add(rel_name)
            files_set.append(rel_name)
        if code == "??" and rel_name:
            untracked_files.append(rel_name)

    names_res = await run_git(["diff", "--name-only", base_branch], cwd=worktree_path)
    if names_res.returncode == 0:
        for fn in names_res.stdout.splitlines():
            clean = fn.strip()
            if clean and clean not in seen:
                seen.add(clean)
                files_set.append(clean)

    diff_chunks: list[str] = []
    if diff_wt.stdout.strip():
        diff_chunks.append(diff_wt.stdout.rstrip())

    # Incluir archivos nuevos sin trackear (`??`) en el diff textual para revisarlos en UI
    remaining_budget = 20_000 - sum(len(c) for c in diff_chunks)
    for rel_path in untracked_files[:20]:
        if remaining_budget <= 200:
            break
        candidate = (worktree_path / rel_path).resolve()
        if not candidate.exists() or not candidate.is_file():
            continue
        try:
            raw_bytes = candidate.read_bytes()[:4096]
        except OSError:
            continue
        if b"\x00" in raw_bytes:
            snippet = (
                f"diff --git a/{rel_path} b/{rel_path}\n"
                "new file mode 100644\n"
                f"Binary file {rel_path} added"
            )
        else:
            text_lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
            added_body = "\n".join(f"+{line}" for line in text_lines[:120])
            snippet = (
                f"diff --git a/{rel_path} b/{rel_path}\n"
                "new file mode 100644\n"
                "--- /dev/null\n"
                f"+++ b/{rel_path}\n"
                f"@@ -0,0 +1,{max(1, len(text_lines))} @@\n"
                f"{added_body}"
            )
        diff_chunks.append(snippet[:remaining_budget])
        remaining_budget -= len(snippet) + 2

    diff_text = "\n\n".join(diff_chunks)[:20_000]
    diff_stat = stat_wt.stdout.strip()
    if not diff_stat and untracked_files:
        diff_stat = "\n".join(f" {fn} (nuevo archivo)" for fn in untracked_files[:20])
    has_changes = bool(files_set or status_short or diff_text.strip())
    return WorktreeDiffInfo(
        branch_name=branch_name,
        base_branch=base_branch,
        status_short=status_short,
        diff_stat=diff_stat,
        files_changed=files_set,
        diff_text=diff_text,
        has_changes=has_changes,
    )


async def summarize_worktree_changes(
    *,
    diff_info: WorktreeDiffInfo,
    agent_slug: str,
    gateway: ModelGateway | None = None,
    model_id: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> str:
    """Genera un resumen conciso en lenguaje natural de los cambios del worktree."""
    if not diff_info.has_changes:
        return f"@{agent_slug} no dejó cambios pendientes en la rama `{diff_info.branch_name}`."

    fallback = (
        f"@{agent_slug} modificó {len(diff_info.files_changed)} archivo(s) en "
        f"`{diff_info.branch_name}`: {', '.join(diff_info.files_changed[:8])}."
    )
    if diff_info.diff_stat:
        fallback += f"\n\n{diff_info.diff_stat[:600]}"

    if gateway is None or not model_id or isinstance(gateway, DeterministicMockAdapter):
        return fallback

    prompt = (
        "Resumí en español, de forma breve y clara (3 a 5 líneas máximo), los cambios hechos "
        f"por @{agent_slug} en la rama `{diff_info.branch_name}`.\n"
        "Explicá: 1) qué archivos tocó, 2) qué modificó en concreto y 3) el propósito probable.\n\n"
        f"Archivos:\n{', '.join(diff_info.files_changed[:30])}\n\n"
        f"Diff stat:\n{diff_info.diff_stat[:1500]}\n\n"
        f"Diff (recortado):\n{diff_info.diff_text[:6000]}"
    )
    messages = [
        {
            "role": "system",
            "content": (
                "Sos un revisor técnico que resume diffs de Git en español claro y conciso."
            ),
        },
        {"role": "user", "content": prompt},
    ]
    try:
        if isinstance(gateway, OpenAICompatibleAdapter):
            resp = await gateway.complete(
                model_id=model_id,
                messages=messages,
                tools=None,
                timeout_seconds=30.0,
                extra_headers=extra_headers,
                max_tokens=1400,
                reasoning_effort="low",
            )
        else:
            resp = await gateway.complete(
                model_id=model_id,
                messages=messages,
                tools=None,
                timeout_seconds=30.0,
                extra_headers=extra_headers,
            )
        cleaned = (resp.content or "").strip()
        if cleaned:
            return cleaned[:2000]
        logger.warning(
            "Resumen LLM del worktree devolvió contenido vacío (model=%s, out=%s, reasoning=%s)",
            model_id,
            resp.output_tokens,
            resp.reasoning_tokens,
        )
    except (ModelGatewayError, TimeoutError, Exception) as exc:
        logger.warning("No se pudo generar resumen LLM del worktree: %s", exc)
    return fallback


async def merge_agent_worktree(
    *,
    repo_path: Path,
    worktree_path: Path,
    branch_name: str,
    base_branch: str,
    agent_slug: str,
    commit_message: str | None = None,
) -> dict[str, Any]:
    """Commitea cambios pendientes en el worktree, mergea en base_branch y limpia el worktree."""
    if not worktree_path.exists():
        raise GitWorkspaceError("El directorio del worktree ya no existe")

    # 1. Stage + commit si hay cambios sin commitear en el worktree
    status_res = await run_git(["status", "--short"], cwd=worktree_path)
    if status_res.stdout.strip():
        await run_git(["add", "-A"], cwd=worktree_path)
        msg = (commit_message or f"Cambios de @{agent_slug} ({branch_name})").strip()
        commit_res = await run_git(
            [
                "-c",
                "user.name=Multi-Bot ADE",
                "-c",
                "user.email=ade@local.dev",
                "commit",
                "-m",
                msg,
            ],
            cwd=worktree_path,
        )
        if commit_res.returncode != 0 and "nothing to commit" not in commit_res.stdout.lower():
            raise GitWorkspaceError(
                f"Error al commitear cambios en worktree: {commit_res.stderr.strip()}"
            )

    # 2. Checkout base_branch en el repo principal y merge --no-ff
    co_res = await run_git(["checkout", base_branch], cwd=repo_path)
    if co_res.returncode != 0:
        raise GitWorkspaceError(
            f"No se pudo cambiar a la rama base '{base_branch}': {co_res.stderr.strip()}"
        )

    merge_res = await run_git(
        [
            "-c",
            "user.name=Multi-Bot ADE",
            "-c",
            "user.email=ade@local.dev",
            "merge",
            "--no-ff",
            branch_name,
            "-m",
            commit_message or f"Merge {branch_name} de @{agent_slug}",
        ],
        cwd=repo_path,
    )
    if merge_res.returncode != 0:
        await run_git(["merge", "--abort"], cwd=repo_path)
        raise GitWorkspaceError(
            f"Conflicto al mergear '{branch_name}' en '{base_branch}': "
            f"{merge_res.stderr.strip() or merge_res.stdout.strip()}"
        )

    # 3. Limpiar worktree y rama temporal
    await run_git(["worktree", "remove", "--force", str(worktree_path)], cwd=repo_path)
    await run_git(["branch", "-d", branch_name], cwd=repo_path)
    head_res = await run_git(["rev-parse", "--short", "HEAD"], cwd=repo_path)
    return {
        "merged": True,
        "base_branch": base_branch,
        "merged_branch": branch_name,
        "head_commit": head_res.stdout.strip() if head_res.returncode == 0 else None,
    }


async def discard_agent_worktree(
    *,
    repo_path: Path,
    worktree_path: Path,
    branch_name: str,
) -> None:
    """Descarta un worktree aislado y borra su rama temporal."""
    if repo_path.exists() and (repo_path / ".git").exists():
        if worktree_path.exists():
            await run_git(["worktree", "remove", "--force", str(worktree_path)], cwd=repo_path)
        await run_git(["worktree", "prune"], cwd=repo_path)
        await run_git(["branch", "-D", branch_name], cwd=repo_path)
    elif worktree_path.exists():
        shutil.rmtree(worktree_path, ignore_errors=True)
