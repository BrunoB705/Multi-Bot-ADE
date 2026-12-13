from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import stat
import subprocess
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from app.infrastructure.git.repo_manager import (
    GitWorkspaceError,
    WorktreeDiffInfo,
    detect_current_branch,
    inspect_worktree_diff,
    run_git,
)

_SKIP_DISCOVERY_DIRS: frozenset[str] = frozenset(
    {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache"}
)
_PROTECTED_BASE_BRANCHES: frozenset[str] = frozenset({"main", "master"})
_BRANCH_VERSION_SUFFIX_RE = re.compile(r"^(?P<base>.+)-v(?P<num>\d+)$")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_MAX_SETUP_OUTPUT_CHARS = 24_000


class CoderGitError(GitWorkspaceError):
    """Error controlado en operaciones Git y bootstrap del sandbox de Modo Coder."""


@dataclass(slots=True)
class LocalRepoInfo:
    name: str
    rel_path: str
    abs_path: str
    current_branch: str
    is_clean: bool


@dataclass(slots=True)
class SandboxBootstrapResult:
    sandbox_path: Path
    branch_name: str
    base_commit_sha: str
    copied_files: list[str]
    setup_command: str | None
    setup_output: str


@dataclass(slots=True)
class PublishBranchResult:
    status: Literal["published", "collision"]
    branch_name: str
    suggested_branch_name: str | None
    commit_sha: str | None
    reason: str | None


def _is_unsafe_relative_input(raw_path: str) -> bool:
    if not raw_path or "\x00" in raw_path:
        return True
    if raw_path.startswith(("/", "\\")):
        return True
    if Path(raw_path).is_absolute():
        return True
    if PurePosixPath(raw_path).is_absolute() or PureWindowsPath(raw_path).is_absolute():
        return True
    if PureWindowsPath(raw_path).drive:
        return True
    parts = PurePosixPath(raw_path.replace("\\", "/")).parts
    return any(part == ".." for part in parts)


def resolve_safe_local_repo(host_projects_dir: Path, repo_rel_path: str) -> Path:
    """Resuelve un repositorio local dentro de `host_projects_dir` bloqueando traversal."""
    raw = (repo_rel_path or "").strip()
    if _is_unsafe_relative_input(raw):
        raise CoderGitError(
            f"Ruta de repositorio inválida o fuera de la raíz permitida: '{repo_rel_path}'"
        )

    root = host_projects_dir.resolve()
    candidate = (root / raw).resolve()
    if root not in candidate.parents:
        raise CoderGitError(
            f"La ruta '{repo_rel_path}' escapa del directorio raíz de proyectos locales"
        )
    if not candidate.exists() or not candidate.is_dir() or not (candidate / ".git").exists():
        raise CoderGitError(f"No se encontró un repositorio Git válido en '{repo_rel_path}'")
    return candidate


async def discover_local_repos(
    host_projects_dir: Path, *, max_depth: int = 2
) -> list[LocalRepoInfo]:
    """Descubre repositorios Git locales bajo `host_projects_dir` hasta `max_depth` niveles."""
    if max_depth < 1 or not host_projects_dir.exists() or not host_projects_dir.is_dir():
        return []

    root = host_projects_dir.resolve()
    discovered_paths: list[Path] = []

    def _walk(current_dir: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(current_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return

        for entry in entries:
            if entry.name.startswith(".") or entry.name in _SKIP_DISCOVERY_DIRS:
                continue
            if not entry.is_dir():
                continue
            resolved = entry.resolve()
            if root not in resolved.parents:
                continue
            if (resolved / ".git").exists():
                discovered_paths.append(resolved)
                continue
            if depth < max_depth:
                _walk(resolved, depth + 1)

    _walk(root, 1)

    repos: list[LocalRepoInfo] = []
    for repo_path in discovered_paths:
        rel_path = repo_path.relative_to(root).as_posix()
        current_branch = await detect_current_branch(repo_path)
        status_res = await run_git(["status", "--porcelain"], cwd=repo_path)
        is_clean = status_res.returncode == 0 and not status_res.stdout.strip()
        repos.append(
            LocalRepoInfo(
                name=repo_path.name,
                rel_path=rel_path,
                abs_path=str(repo_path),
                current_branch=current_branch,
                is_clean=is_clean,
            )
        )

    repos.sort(key=lambda item: item.rel_path)
    return repos


def detect_repo_commands(repo_path: Path) -> tuple[str | None, str | None]:
    """Detecta `(setup_command, test_command)` según los archivos de manifiesto del repo."""
    if not repo_path.exists() or not repo_path.is_dir():
        return None, None

    if (repo_path / "package.json").is_file():
        setup_cmd, test_cmd = _detect_node_commands(repo_path)
        if setup_cmd is not None or test_cmd is not None:
            return setup_cmd, test_cmd

    if (repo_path / "pyproject.toml").is_file() or (repo_path / "requirements.txt").is_file():
        return _detect_python_commands(repo_path)

    if (repo_path / "Cargo.toml").is_file():
        return "cargo fetch", "cargo test"

    if (repo_path / "go.mod").is_file():
        return "go mod download", "go test ./..."

    return None, None


def _detect_node_commands(repo_path: Path) -> tuple[str | None, str | None]:
    if (repo_path / "pnpm-lock.yaml").is_file():
        pm = "pnpm"
    elif (repo_path / "yarn.lock").is_file():
        pm = "yarn"
    elif (repo_path / "bun.lockb").is_file() or (repo_path / "bun.lock").is_file():
        pm = "bun"
    elif (repo_path / "package-lock.json").is_file():
        pm = "npm"
    else:
        pm = "npm"

    has_lock = (repo_path / "package-lock.json").is_file()
    setup_cmd = "npm ci" if pm == "npm" and has_lock else f"{pm} install"

    test_cmd: str | None = None
    try:
        pkg = json.loads((repo_path / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        pkg = {}

    scripts = pkg.get("scripts") if isinstance(pkg, dict) else None
    if isinstance(scripts, dict):
        raw_test = scripts.get("test")
        if isinstance(raw_test, str) and raw_test.strip() and "no test specified" not in raw_test:
            test_cmd = f"{pm} test"
    return setup_cmd, test_cmd


def _detect_python_commands(repo_path: Path) -> tuple[str | None, str | None]:
    has_tests_dir = (repo_path / "tests").is_dir() or (repo_path / "test").is_dir()
    if (repo_path / "uv.lock").is_file():
        return "uv sync", "uv run pytest"
    if (repo_path / "poetry.lock").is_file():
        return "poetry install", "poetry run pytest"
    if (repo_path / "pyproject.toml").is_file():
        try:
            content = (repo_path / "pyproject.toml").read_text(encoding="utf-8")
        except OSError:
            content = ""
        has_pytest = has_tests_dir or "pytest" in content
        return "pip install -e .", ("pytest" if has_pytest else None)
    return "pip install -r requirements.txt", ("pytest" if has_tests_dir else None)


def slugify_branch_name(title: str) -> str:
    """Genera un nombre de rama seguro con prefijo `ade/` a partir del título de la tarea."""
    normalized = unicodedata.normalize("NFKD", title or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = _SLUG_NON_ALNUM_RE.sub("-", ascii_text).strip("-")
    if len(slug) > 48:
        slug = slug[:48].rstrip("-")
    if not slug:
        slug = "task"
    return f"ade/{slug}"


async def _validate_branch_name(branch_name: str, *, cwd: Path) -> str:
    clean = (branch_name or "").strip()
    if not clean or any(ch.isspace() for ch in clean) or clean.startswith("-"):
        raise CoderGitError(f"Nombre de rama inválido: '{branch_name}'")
    res = await run_git(["check-ref-format", "--branch", clean], cwd=cwd)
    if res.returncode != 0:
        raise CoderGitError(f"Nombre de rama Git inválido: '{branch_name}'")
    return clean


async def _ensure_sandbox_git_identity(sandbox_path: Path) -> None:
    """Garantiza identidad local en el clon del sandbox para commits en CI/Docker."""
    name_res = await run_git(["config", "--get", "user.name"], cwd=sandbox_path)
    if name_res.returncode != 0 or not name_res.stdout.strip():
        await run_git(["config", "user.name", "Multi-Bot ADE"], cwd=sandbox_path)
    email_res = await run_git(["config", "--get", "user.email"], cwd=sandbox_path)
    if email_res.returncode != 0 or not email_res.stdout.strip():
        await run_git(["config", "user.email", "ade@local.dev"], cwd=sandbox_path)


async def _get_protected_branch_names(local_repo_path: Path) -> set[str]:
    protected = set(_PROTECTED_BASE_BRANCHES)
    if not local_repo_path.exists():
        return protected
    sym_res = await run_git(
        ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        cwd=local_repo_path,
    )
    if sym_res.returncode == 0:
        ref = sym_res.stdout.strip()
        if ref.startswith("origin/"):
            protected.add(ref.removeprefix("origin/").lower())
        elif ref:
            protected.add(ref.lower())
    init_res = await run_git(
        ["config", "--local", "--get", "init.defaultBranch"],
        cwd=local_repo_path,
    )
    if init_res.returncode == 0 and init_res.stdout.strip():
        protected.add(init_res.stdout.strip().lower())
    return protected


def _copy_allowlisted_files(
    local_repo_path: Path, sandbox_path: Path, copy_globs: list[str]
) -> list[str]:
    """Copia solo archivos regulares dentro de `local_repo_path`, bloqueando escapes/symlinks."""
    local_root = local_repo_path.resolve()
    sandbox_root = sandbox_path.resolve()
    copied: list[str] = []
    seen: set[str] = set()

    for raw_pattern in copy_globs:
        pattern = (raw_pattern or "").strip()
        if not pattern:
            continue
        if _is_unsafe_relative_input(pattern):
            raise CoderGitError(
                f"Patrón copy_globs inválido o fuera del repositorio: '{raw_pattern}'"
            )

        for match in sorted(local_root.glob(pattern)):
            if match.is_symlink() or not match.is_file():
                continue
            resolved_src = match.resolve()
            if local_root not in resolved_src.parents:
                continue
            try:
                rel = match.relative_to(local_root)
            except ValueError:
                continue
            if ".git" in rel.parts:
                continue

            rel_posix = rel.as_posix()
            if rel_posix in seen:
                continue
            dst = (sandbox_root / rel).resolve()
            if sandbox_root not in dst.parents:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(resolved_src, dst)
            seen.add(rel_posix)
            copied.append(rel_posix)

    return copied


def _append_sandbox_git_excludes(sandbox_path: Path, rel_posix_paths: list[str]) -> None:
    """Agrega archivos copiados a `.git/info/exclude` del sandbox para evitar commitear secretos."""
    if not rel_posix_paths:
        return
    exclude_file = sandbox_path / ".git" / "info" / "exclude"
    exclude_file.parent.mkdir(parents=True, exist_ok=True)
    existing_lines: list[str] = []
    if exclude_file.exists():
        existing_lines = exclude_file.read_text(encoding="utf-8", errors="replace").splitlines()
    existing_set = {line.strip() for line in existing_lines}
    to_add: list[str] = []
    for rel in rel_posix_paths:
        entry = f"/{rel.lstrip('/')}"
        if entry not in existing_set and rel not in existing_set:
            existing_set.add(entry)
            to_add.append(entry)
    if not to_add:
        return
    content = "\n".join(existing_lines)
    if content and not content.endswith("\n"):
        content += "\n"
    content += "\n".join(to_add) + "\n"
    exclude_file.write_text(content, encoding="utf-8")


async def _run_setup_command(
    *, command: str, cwd: Path, timeout_seconds: float
) -> tuple[int, str]:
    def _exec() -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            command,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )

    try:
        completed = await asyncio.to_thread(_exec)
    except subprocess.TimeoutExpired as exc:
        raise CoderGitError(
            f"El comando de bootstrap '{command}' superó el timeout ({timeout_seconds}s)"
        ) from exc

    stdout = completed.stdout.decode("utf-8", errors="replace")
    stderr = completed.stderr.decode("utf-8", errors="replace")
    combined = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part).strip()
    return completed.returncode, combined[:_MAX_SETUP_OUTPUT_CHARS]


async def clone_and_bootstrap_sandbox(
    *,
    local_repo_path: Path,
    sandbox_path: Path,
    base_branch: str,
    branch_name: str,
    copy_globs: list[str],
    setup_command: str | None,
    auto_bootstrap: bool,
    timeout_seconds: float,
    on_step: Callable[[str], Awaitable[None]] | None = None,
) -> SandboxBootstrapResult:
    """Clona el repo local sin hardlinks, crea la rama dedicada, copia globs y corre bootstrap."""
    local_root = local_repo_path.resolve()
    if not local_root.exists() or not (local_root / ".git").exists():
        raise CoderGitError(f"Repositorio local inválido: '{local_repo_path}'")

    raw_base = (base_branch or "").strip() or "main"
    clean_base = await _validate_branch_name(raw_base, cwd=local_root)
    clean_branch = await _validate_branch_name(branch_name, cwd=local_root)
    protected = await _get_protected_branch_names(local_root)
    if clean_branch.lower() in protected:
        raise CoderGitError(
            f"No se puede crear un sandbox directamente sobre la rama protegida '{clean_branch}'"
        )

    async def _emit(message: str) -> None:
        if on_step is not None:
            await on_step(message)

    target_sandbox = sandbox_path.resolve()
    if target_sandbox.exists():
        await discard_task_sandbox(target_sandbox)
    target_sandbox.parent.mkdir(parents=True, exist_ok=True)

    await _emit(f"Clonando repositorio local desde '{clean_base}'...")
    clone_res = await run_git(
        [
            "clone",
            "--local",
            "--no-hardlinks",
            "--branch",
            clean_base,
            str(local_root),
            str(target_sandbox),
        ],
        cwd=target_sandbox.parent,
        timeout_seconds=timeout_seconds,
    )
    if clone_res.returncode != 0:
        err = clone_res.stderr.strip() or clone_res.stdout.strip()
        raise CoderGitError(f"No se pudo clonar el repositorio local: {err}")

    await _ensure_sandbox_git_identity(target_sandbox)

    await _emit(f"Creando rama aislada '{clean_branch}'...")
    co_res = await run_git(
        ["checkout", "-b", clean_branch],
        cwd=target_sandbox,
        timeout_seconds=timeout_seconds,
    )
    if co_res.returncode != 0:
        err = co_res.stderr.strip() or co_res.stdout.strip()
        raise CoderGitError(f"No se pudo crear la rama '{clean_branch}' en el sandbox: {err}")

    sha_res = await run_git(["rev-parse", "HEAD"], cwd=target_sandbox)
    if sha_res.returncode != 0 or not sha_res.stdout.strip():
        raise CoderGitError("No se pudo obtener el commit base del sandbox")
    base_commit_sha = sha_res.stdout.strip()

    copied_files = _copy_allowlisted_files(local_root, target_sandbox, copy_globs)
    if copied_files:
        _append_sandbox_git_excludes(target_sandbox, copied_files)
        await _emit(f"Copiados {len(copied_files)} archivo(s) de entorno/configuración...")

    effective_setup: str | None = (
        setup_command.strip() if setup_command and setup_command.strip() else None
    )
    ran_setup: str | None = None
    setup_output = ""
    if auto_bootstrap:
        if effective_setup is None:
            detected_setup, _ = detect_repo_commands(target_sandbox)
            effective_setup = detected_setup
        if effective_setup:
            ran_setup = effective_setup
            await _emit(f"Ejecutando bootstrap: {effective_setup}")
            code, setup_output = await _run_setup_command(
                command=effective_setup,
                cwd=target_sandbox,
                timeout_seconds=timeout_seconds,
            )
            if code != 0:
                detail = setup_output.strip()[:2000] or f"código de salida {code}"
                raise CoderGitError(f"Error en bootstrap del sandbox ({code}): {detail}")

    return SandboxBootstrapResult(
        sandbox_path=target_sandbox,
        branch_name=clean_branch,
        base_commit_sha=base_commit_sha,
        copied_files=copied_files,
        setup_command=ran_setup,
        setup_output=setup_output,
    )


async def inspect_sandbox_diff(sandbox_path: Path, base_commit_sha: str) -> WorktreeDiffInfo:
    """Inspecciona cambios pendientes y commits del sandbox respecto a `base_commit_sha`."""
    resolved = sandbox_path.resolve()
    branch_name = await detect_current_branch(resolved) if resolved.exists() else ""
    base_ref = (base_commit_sha or "").strip() or "HEAD"
    return await inspect_worktree_diff(
        worktree_path=resolved,
        branch_name=branch_name,
        base_branch=base_ref,
    )


async def _branch_exists_in_repo(repo_path: Path, branch_name: str) -> bool:
    res = await run_git(
        ["show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}"],
        cwd=repo_path,
    )
    return res.returncode == 0


async def _next_available_branch_name(
    local_repo_path: Path, branch_name: str, local_head: str | None
) -> str:
    match = _BRANCH_VERSION_SUFFIX_RE.match(branch_name)
    if match:
        base = match.group("base")
        version = int(match.group("num")) + 1
    else:
        base = branch_name
        version = 2

    while True:
        candidate = f"{base}-v{version}"
        if candidate != local_head and not await _branch_exists_in_repo(local_repo_path, candidate):
            return candidate
        version += 1


async def publish_sandbox_branch(
    *,
    sandbox_path: Path,
    local_repo_path: Path,
    branch_name: str,
    commit_message: str,
) -> PublishBranchResult:
    """Commitea cambios del sandbox y publica hacia `refs/heads/<branch_name>` sin tocar `main`."""
    sandbox_root = sandbox_path.resolve()
    local_root = local_repo_path.resolve()

    if not sandbox_root.exists() or not (sandbox_root / ".git").exists():
        raise CoderGitError(f"El sandbox no existe o no es un repo Git válido: '{sandbox_path}'")
    if not local_root.exists() or not (local_root / ".git").exists():
        raise CoderGitError(f"El repositorio local no es válido: '{local_repo_path}'")

    clean_branch = await _validate_branch_name(branch_name, cwd=local_root)
    protected = await _get_protected_branch_names(local_root)
    if clean_branch.lower() in protected:
        raise CoderGitError(
            f"Publicación bloqueada: '{clean_branch}' es una rama protegida/por defecto"
        )

    await _ensure_sandbox_git_identity(sandbox_root)

    status_res = await run_git(["status", "--short"], cwd=sandbox_root)
    if status_res.stdout.strip():
        add_res = await run_git(["add", "-A"], cwd=sandbox_root)
        if add_res.returncode != 0:
            raise CoderGitError(
                f"No se pudieron preparar cambios en el sandbox: {add_res.stderr.strip()}"
            )
        msg = (commit_message or f"Cambios de tarea ({clean_branch})").strip()
        commit_res = await run_git(["commit", "-m", msg], cwd=sandbox_root)
        combined = f"{commit_res.stdout}\n{commit_res.stderr}".lower()
        if commit_res.returncode != 0 and "nothing to commit" not in combined:
            detail = commit_res.stderr.strip() or commit_res.stdout.strip()
            raise CoderGitError(f"Error al commitear cambios en el sandbox: {detail}")

    sha_res = await run_git(["rev-parse", "HEAD"], cwd=sandbox_root)
    if sha_res.returncode != 0 or not sha_res.stdout.strip():
        raise CoderGitError("No se pudo obtener el SHA del commit del sandbox")
    commit_sha = sha_res.stdout.strip()

    head_res = await run_git(["symbolic-ref", "--short", "HEAD"], cwd=local_root)
    local_head = head_res.stdout.strip() if head_res.returncode == 0 else None

    if local_head == clean_branch:
        suggested = await _next_available_branch_name(local_root, clean_branch, local_head)
        return PublishBranchResult(
            status="collision",
            branch_name=clean_branch,
            suggested_branch_name=suggested,
            commit_sha=commit_sha,
            reason=(
                f"La rama '{clean_branch}' está actualmente en checkout en el repositorio local."
            ),
        )

    if await _branch_exists_in_repo(local_root, clean_branch):
        ref_sha_res = await run_git(["rev-parse", f"refs/heads/{clean_branch}"], cwd=local_root)
        existing_sha = ref_sha_res.stdout.strip() if ref_sha_res.returncode == 0 else ""
        is_ff = False
        if existing_sha:
            anc_res = await run_git(
                ["merge-base", "--is-ancestor", existing_sha, "HEAD"],
                cwd=sandbox_root,
            )
            is_ff = anc_res.returncode == 0
        if not is_ff:
            suggested = await _next_available_branch_name(local_root, clean_branch, local_head)
            return PublishBranchResult(
                status="collision",
                branch_name=clean_branch,
                suggested_branch_name=suggested,
                commit_sha=commit_sha,
                reason=(
                    f"La rama '{clean_branch}' ya existe en el repositorio local "
                    "con commits divergentes."
                ),
            )

    push_res = await run_git(
        ["push", str(local_root), f"HEAD:refs/heads/{clean_branch}"],
        cwd=sandbox_root,
    )
    if push_res.returncode != 0:
        err = push_res.stderr.strip() or push_res.stdout.strip()
        raise CoderGitError(f"No se pudo publicar la rama '{clean_branch}': {err}")

    return PublishBranchResult(
        status="published",
        branch_name=clean_branch,
        suggested_branch_name=None,
        commit_sha=commit_sha,
        reason=None,
    )


def _handle_remove_readonly(func: Callable[..., Any], path: str, exc: BaseException) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


async def discard_task_sandbox(sandbox_path: Path) -> None:
    """Elimina del disco el directorio del sandbox de una tarea descartada."""
    resolved = sandbox_path.resolve()
    if not resolved.exists():
        return

    def _remove() -> None:
        shutil.rmtree(resolved, onexc=_handle_remove_readonly)

    await asyncio.to_thread(_remove)


@dataclass(slots=True)
class LocalBranchInfo:
    name: str
    is_current: bool
    is_ade_branch: bool
    last_commit_sha: str
    last_commit_subject: str


@dataclass(slots=True)
class LocalCommitInfo:
    sha: str
    subject: str
    author: str
    relative_date: str


@dataclass(slots=True)
class LocalRepoGitOverview:
    current_branch: str
    is_clean: bool
    status_entries: list[str]
    branches: list[LocalBranchInfo]
    recent_commits: list[LocalCommitInfo]


async def _ensure_repo_clean(local_root: Path, action_label: str) -> None:
    st_res = await run_git(["status", "--porcelain"], cwd=local_root)
    if st_res.returncode != 0:
        raise CoderGitError(f"No se pudo verificar el estado de Git: {st_res.stderr.strip()}")
    dirty = [ln for ln in st_res.stdout.splitlines() if ln.strip()]
    if dirty:
        raise CoderGitError(
            f"Hay {len(dirty)} archivo(s) con cambios sin guardar en tu repo local. "
            f"Guardalos o descartalos antes de {action_label}."
        )


async def get_local_repo_git_overview(
    local_repo_path: Path, *, max_commits: int = 8
) -> LocalRepoGitOverview:
    """Devuelve estado actual, ramas locales y últimos commits de un repositorio local."""
    local_root = local_repo_path.resolve()
    if not local_root.exists() or not (local_root / ".git").exists():
        raise CoderGitError("El repositorio Git local no existe en disco.")

    current_branch = await detect_current_branch(local_root)

    status_res = await run_git(["status", "--short"], cwd=local_root)
    status_entries = [
        ln.rstrip() for ln in status_res.stdout.splitlines() if ln.strip()
    ][:100]
    is_clean = len(status_entries) == 0

    branch_res = await run_git(
        [
            "for-each-ref",
            "--sort=-committerdate",
            "--format=%(refname:short)%09%(objectname:short)%09%(subject)",
            "refs/heads",
        ],
        cwd=local_root,
    )
    branches: list[LocalBranchInfo] = []
    if branch_res.returncode == 0:
        for line in branch_res.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t", 2)
            name = parts[0].strip()
            sha = parts[1].strip() if len(parts) > 1 else ""
            subj = parts[2].strip() if len(parts) > 2 else ""
            branches.append(
                LocalBranchInfo(
                    name=name,
                    is_current=(name == current_branch),
                    is_ade_branch=name.startswith("ade/"),
                    last_commit_sha=sha,
                    last_commit_subject=subj[:140],
                )
            )
    # Orden: rama actual primero, luego ramas ade/*, luego el resto (ya ordenadas por fecha)
    branches.sort(key=lambda b: (not b.is_current, not b.is_ade_branch))

    log_res = await run_git(
        [
            "log",
            f"-n{max(1, min(max_commits, 20))}",
            "--pretty=format:%h%x09%s%x09%an%x09%cr",
        ],
        cwd=local_root,
    )
    recent_commits: list[LocalCommitInfo] = []
    if log_res.returncode == 0:
        for line in log_res.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t", 3)
            recent_commits.append(
                LocalCommitInfo(
                    sha=parts[0].strip(),
                    subject=(parts[1].strip() if len(parts) > 1 else "")[:140],
                    author=(parts[2].strip() if len(parts) > 2 else "")[:80],
                    relative_date=(parts[3].strip() if len(parts) > 3 else "")[:60],
                )
            )

    return LocalRepoGitOverview(
        current_branch=current_branch,
        is_clean=is_clean,
        status_entries=status_entries,
        branches=branches,
        recent_commits=recent_commits,
    )


async def checkout_local_branch(local_repo_path: Path, branch_name: str) -> str:
    """Cambia la rama activa del repo local si el árbol de trabajo está limpio."""
    local_root = local_repo_path.resolve()
    clean_branch = await _validate_branch_name(branch_name, cwd=local_root)
    if not await _branch_exists_in_repo(local_root, clean_branch):
        raise CoderGitError(f"La rama '{clean_branch}' no existe en el repositorio local.")
    current = await detect_current_branch(local_root)
    if current == clean_branch:
        return clean_branch
    await _ensure_repo_clean(local_root, "cambiar de rama")
    res = await run_git(["checkout", clean_branch], cwd=local_root)
    if res.returncode != 0:
        err = res.stderr.strip() or res.stdout.strip()
        raise CoderGitError(f"No se pudo cambiar a la rama '{clean_branch}': {err}")
    return clean_branch


async def _git_identity_prefix(local_root: Path) -> list[str]:
    """Devuelve `-c user.name/email` solo si falta identidad configurada en el repo/entorno."""
    prefix: list[str] = []
    name_res = await run_git(["config", "user.name"], cwd=local_root)
    email_res = await run_git(["config", "user.email"], cwd=local_root)
    if name_res.returncode != 0 or not name_res.stdout.strip():
        prefix.extend(["-c", "user.name=Multi-Bot ADE"])
    if email_res.returncode != 0 or not email_res.stdout.strip():
        prefix.extend(["-c", "user.email=ade@local.dev"])
    return prefix


async def merge_local_branch(
    local_repo_path: Path,
    *,
    source_branch: str,
    target_branch: str | None = None,
) -> str:
    """Mergea `source_branch` en `target_branch` (o actual), abortando si hay conflictos."""
    local_root = local_repo_path.resolve()
    clean_source = await _validate_branch_name(source_branch, cwd=local_root)
    if not await _branch_exists_in_repo(local_root, clean_source):
        raise CoderGitError(f"La rama origen '{clean_source}' no existe en el repositorio local.")

    current = await detect_current_branch(local_root)
    clean_target = (
        await _validate_branch_name(target_branch, cwd=local_root)
        if target_branch and target_branch.strip()
        else current
    )
    if clean_source == clean_target:
        raise CoderGitError("La rama origen y la rama destino no pueden ser la misma.")
    if not await _branch_exists_in_repo(local_root, clean_target):
        raise CoderGitError(f"La rama destino '{clean_target}' no existe en el repositorio local.")

    await _ensure_repo_clean(local_root, f"mergear '{clean_source}' en '{clean_target}'")

    if current != clean_target:
        co = await run_git(["checkout", clean_target], cwd=local_root)
        if co.returncode != 0:
            err = co.stderr.strip() or co.stdout.strip()
            raise CoderGitError(f"No se pudo cambiar a '{clean_target}': {err}")

    git_prefix = await _git_identity_prefix(local_root)
    merge_res = await run_git(
        [
            *git_prefix,
            "merge",
            "--no-ff",
            "-m",
            f"Merge branch '{clean_source}' into {clean_target}",
            clean_source,
        ],
        cwd=local_root,
    )
    if merge_res.returncode != 0:
        await run_git(["merge", "--abort"], cwd=local_root)
        detail = (merge_res.stderr.strip() or merge_res.stdout.strip())[:400]
        raise CoderGitError(
            f"El merge de '{clean_source}' en '{clean_target}' tuvo conflictos y fue abortado "
            f"para proteger tu repositorio local: {detail}"
        )
    summary = merge_res.stdout.strip() or f"Merge completado: '{clean_source}' -> '{clean_target}'"
    return summary[:500]


async def pull_local_repo(local_repo_path: Path) -> str:
    """Ejecuta un `git pull --ff-only` seguro sobre el repo local si está limpio."""
    local_root = local_repo_path.resolve()
    await _ensure_repo_clean(local_root, "hacer pull")
    res = await run_git(["pull", "--ff-only"], cwd=local_root, timeout_seconds=60.0)
    if res.returncode != 0:
        err = res.stderr.strip() or res.stdout.strip()
        raise CoderGitError(f"No se pudo hacer pull (--ff-only): {err}")
    return (res.stdout.strip() or "Repositorio actualizado.")[:500]


async def delete_local_ade_branch(
    local_repo_path: Path, branch_name: str, *, force: bool = False
) -> str:
    """Elimina una rama `ade/*` del repo local (nunca la rama activa ni ramas fuera de `ade/`)."""
    local_root = local_repo_path.resolve()
    clean_branch = await _validate_branch_name(branch_name, cwd=local_root)
    if not clean_branch.startswith("ade/"):
        raise CoderGitError(
            "Por seguridad, desde aquí solo se pueden borrar ramas creadas por el ADE (`ade/*`)."
        )
    current = await detect_current_branch(local_root)
    if current == clean_branch:
        raise CoderGitError(
            f"No podés borrar la rama '{clean_branch}' porque estás parado en ella."
        )
    if not await _branch_exists_in_repo(local_root, clean_branch):
        raise CoderGitError(f"La rama '{clean_branch}' no existe en el repositorio local.")

    flag = "-D" if force else "-d"
    res = await run_git(["branch", flag, clean_branch], cwd=local_root)
    if res.returncode != 0:
        err = res.stderr.strip() or res.stdout.strip()
        raise CoderGitError(f"No se pudo borrar la rama '{clean_branch}': {err}")
    return clean_branch


async def commit_local_changes(
    local_repo_path: Path,
    *,
    message: str,
    stage_all: bool = True,
) -> str:
    """Hace `git add -A` (opcional) y `git commit -m <message>` sobre el repositorio local."""
    local_root = local_repo_path.resolve()
    if not local_root.exists() or not (local_root / ".git").exists():
        raise CoderGitError("El repositorio Git local no existe en disco.")

    clean_msg = (message or "").strip()
    if not clean_msg:
        raise CoderGitError("Indicá un mensaje para el commit.")

    st_res = await run_git(["status", "--porcelain"], cwd=local_root)
    if st_res.returncode != 0:
        raise CoderGitError(f"No se pudo verificar el estado de Git: {st_res.stderr.strip()}")
    if not any(ln.strip() for ln in st_res.stdout.splitlines()):
        raise CoderGitError("No hay cambios locales para commitear.")

    if stage_all:
        add_res = await run_git(["add", "-A"], cwd=local_root)
        if add_res.returncode != 0:
            err = add_res.stderr.strip() or add_res.stdout.strip()
            raise CoderGitError(f"No se pudieron preparar los archivos (`git add -A`): {err}")

    git_prefix = await _git_identity_prefix(local_root)
    commit_res = await run_git([*git_prefix, "commit", "-m", clean_msg], cwd=local_root)
    if commit_res.returncode != 0:
        err = commit_res.stderr.strip() or commit_res.stdout.strip()
        raise CoderGitError(f"No se pudo crear el commit: {err}")

    sha_res = await run_git(["rev-parse", "--short", "HEAD"], cwd=local_root)
    short_sha = sha_res.stdout.strip() if sha_res.returncode == 0 else ""
    return f"Commit {short_sha} creado: {clean_msg}".strip()


_TEST_SCAN_SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    ".next",
    ".turbo",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "target",
}


def _detect_package_scripts(pkg_dir: Path, prefix_cd: str) -> list[dict[str, str]]:
    pkg_json = pkg_dir / "package.json"
    if not pkg_json.is_file():
        return []
    try:
        pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    scripts = pkg.get("scripts") if isinstance(pkg, dict) else None
    if not isinstance(scripts, dict):
        return []
    pm = "pnpm" if (pkg_dir / "pnpm-lock.yaml").is_file() else (
        "yarn" if (pkg_dir / "yarn.lock").is_file() else "npm"
    )
    presets: list[dict[str, str]] = []
    scope = f"{pkg_dir.name}: " if prefix_cd else ""
    for script_name, label_base in (
        ("test", "Tests"),
        ("test:e2e", "Tests E2E"),
        ("typecheck", "Typecheck"),
        ("lint", "Lint"),
    ):
        raw = scripts.get(script_name)
        if not isinstance(raw, str) or not raw.strip() or "no test specified" in raw:
            continue
        run_verb = f"{pm} test" if (script_name == "test" and pm in ("npm", "pnpm", "yarn")) else (
            f"{pm} run {script_name}" if pm == "npm" else f"{pm} {script_name}"
        )
        cmd = f"{prefix_cd}{run_verb}"
        presets.append(
            {
                "id": f"suite:{cmd}",
                "label": f"{scope}{label_base} ({run_verb})",
                "command": cmd,
                "kind": "suite",
            }
        )
    return presets


def _detect_python_runner(py_dir: Path) -> str | None:
    if (py_dir / "uv.lock").is_file():
        return "uv run pytest"
    if (py_dir / "poetry.lock").is_file():
        return "poetry run pytest"
    if (py_dir / "pyproject.toml").is_file() or (py_dir / "requirements.txt").is_file():
        return "pytest"
    return None


def discover_repo_test_presets(repo_path: Path, *, max_files: int = 80) -> list[dict[str, str]]:
    """Detecta comandos de tests y archivos de test individuales dentro del repo/sandbox."""
    root = repo_path.resolve()
    if not root.exists():
        return []

    presets: list[dict[str, str]] = []
    seen_cmds: set[str] = set()

    def _add(item: dict[str, str]) -> None:
        if item["command"] not in seen_cmds:
            seen_cmds.add(item["command"])
            presets.append(item)

    # 1. Suites en raíz y subcarpetas típicas de monorepo (1 nivel)
    candidate_dirs = [root]
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if (
            child.is_dir()
            and not child.name.startswith(".")
            and child.name not in _TEST_SCAN_SKIP_DIRS
        ):
            candidate_dirs.append(child)

    py_roots: list[tuple[Path, str, str]] = []  # (dir, prefix_cd, runner)
    for cdir in candidate_dirs:
        rel_dir = "" if cdir == root else cdir.relative_to(root).as_posix()
        prefix_cd = f"cd {rel_dir} && " if rel_dir else ""
        scope = f"{rel_dir}: " if rel_dir else ""

        py_runner = _detect_python_runner(cdir)
        has_py_tests = (cdir / "tests").is_dir() or (cdir / "test").is_dir()
        if py_runner and (cdir == root or has_py_tests):
            py_roots.append((cdir, prefix_cd, py_runner))
            if has_py_tests:
                _add(
                    {
                        "id": f"suite:{prefix_cd}{py_runner}",
                        "label": f"{scope}Todos los tests ({py_runner})",
                        "command": f"{prefix_cd}{py_runner}",
                        "kind": "suite",
                    }
                )

        for js_item in _detect_package_scripts(cdir, prefix_cd):
            _add(js_item)

        if (cdir / "Cargo.toml").is_file():
            _add(
                {
                    "id": f"suite:{prefix_cd}cargo test",
                    "label": f"{scope}Cargo test",
                    "command": f"{prefix_cd}cargo test",
                    "kind": "suite",
                }
            )
        if (cdir / "go.mod").is_file():
            _add(
                {
                    "id": f"suite:{prefix_cd}go test ./...",
                    "label": f"{scope}Go test",
                    "command": f"{prefix_cd}go test ./...",
                    "kind": "suite",
                }
            )

    # 2. Archivos individuales de test
    file_count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _TEST_SCAN_SKIP_DIRS and not d.startswith(".")
        )
        cur = Path(dirpath)
        for fname in sorted(filenames):
            if file_count >= max_files:
                return presets
            is_py_test = (
                fname.endswith(".py")
                and (fname.startswith("test_") or fname.endswith("_test.py"))
            )
            is_js_test = fname.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx"))
            if not is_py_test and not is_js_test:
                continue

            fpath = cur / fname
            rel_from_root = fpath.relative_to(root).as_posix()

            if is_py_test:
                matched = next(
                    ((d, pcd, run) for (d, pcd, run) in reversed(py_roots) if d in fpath.parents),
                    None,
                )
                if matched:
                    pdir, prefix_cd, runner = matched
                    rel_arg = fpath.relative_to(pdir).as_posix()
                    cmd = f"{prefix_cd}{runner} {rel_arg}"
                else:
                    cmd = f"pytest {rel_from_root}"
                _add(
                    {
                        "id": f"file:{rel_from_root}",
                        "label": rel_from_root,
                        "command": cmd,
                        "kind": "file",
                    }
                )
                file_count += 1
            elif is_js_test:
                # Buscar package.json más cercano
                pkg_dir = next(
                    (
                        p
                        for p in [cur, *cur.parents]
                        if (p == root or root in p.parents) and (p / "package.json").is_file()
                    ),
                    root,
                )
                rel_pkg = "" if pkg_dir == root else pkg_dir.relative_to(root).as_posix()
                prefix_cd = f"cd {rel_pkg} && " if rel_pkg else ""
                rel_arg = fpath.relative_to(pkg_dir).as_posix()
                pm = "pnpm" if (pkg_dir / "pnpm-lock.yaml").is_file() else "npm"
                cmd = (
                    f"{prefix_cd}{pm} test {rel_arg}"
                    if pm == "pnpm"
                    else f"{prefix_cd}{pm} test -- {rel_arg}"
                )
                _add(
                    {
                        "id": f"file:{rel_from_root}",
                        "label": rel_from_root,
                        "command": cmd,
                        "kind": "file",
                    }
                )
                file_count += 1

    return presets


async def push_local_repo(local_repo_path: Path) -> str:
    """Hace `git push -u origin <rama_actual>` sin force-push sobre el repositorio local."""
    local_root = local_repo_path.resolve()
    if not local_root.exists() or not (local_root / ".git").exists():
        raise CoderGitError("El repositorio Git local no existe en disco.")

    remote_res = await run_git(["remote", "get-url", "origin"], cwd=local_root)
    if remote_res.returncode != 0 or not remote_res.stdout.strip():
        raise CoderGitError("Este repositorio local no tiene configurado un remoto `origin`.")

    current = await detect_current_branch(local_root)
    push_res = await run_git(
        ["push", "-u", "origin", current],
        cwd=local_root,
        timeout_seconds=60.0,
    )
    if push_res.returncode != 0:
        err = push_res.stderr.strip() or push_res.stdout.strip()
        raise CoderGitError(f"No se pudo hacer push de '{current}' a origin: {err}")

    out = push_res.stdout.strip() or push_res.stderr.strip()
    return (out or f"Push de '{current}' a origin completado.")[:500]
