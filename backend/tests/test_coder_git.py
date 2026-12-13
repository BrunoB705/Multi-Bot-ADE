from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from app.infrastructure.git.coder_git import (
    CoderGitError,
    clone_and_bootstrap_sandbox,
    detect_repo_commands,
    discard_task_sandbox,
    discover_local_repos,
    inspect_sandbox_diff,
    publish_sandbox_branch,
    resolve_safe_local_repo,
    slugify_branch_name,
)


def _run_git_sync(args: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture
def run_git_sync() -> Callable[..., subprocess.CompletedProcess[str]]:
    return _run_git_sync


@pytest.fixture
def init_git_repo() -> Callable[[Path, str], Path]:
    def _init(repo_dir: Path, default_branch: str = "main") -> Path:
        repo_dir.mkdir(parents=True, exist_ok=True)
        _run_git_sync(["init", "-b", default_branch], cwd=repo_dir)
        _run_git_sync(["config", "user.name", "Tester"], cwd=repo_dir)
        _run_git_sync(["config", "user.email", "tester@local.dev"], cwd=repo_dir)
        (repo_dir / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
        _run_git_sync(["add", "README.md"], cwd=repo_dir)
        _run_git_sync(["commit", "-m", "Commit inicial"], cwd=repo_dir)
        return repo_dir

    return _init


def test_resolve_safe_local_repo_blocks_traversal(
    tmp_path: Path, init_git_repo: Callable[[Path, str], Path]
) -> None:
    host_dir = tmp_path / "host_projects"
    repo = init_git_repo(host_dir / "org" / "mi-app", "main")

    assert resolve_safe_local_repo(host_dir, "org/mi-app") == repo.resolve()

    for bad in ("../../etc", "../outside", "/etc/passwd", r"C:\Windows", "", "   ", ".", "no-git"):
        with pytest.raises(CoderGitError):
            resolve_safe_local_repo(host_dir, bad)


def test_resolve_safe_local_repo_blocks_symlink_escape(
    tmp_path: Path, init_git_repo: Callable[[Path, str], Path]
) -> None:
    host_dir = tmp_path / "host_projects"
    host_dir.mkdir(parents=True, exist_ok=True)
    outside_repo = init_git_repo(tmp_path / "outside_repo", "main")
    link_path = host_dir / "escape-link"
    try:
        os.symlink(outside_repo, link_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name == "nt":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(outside_repo)],
                check=True,
                capture_output=True,
            )
        else:
            raise

    with pytest.raises(CoderGitError):
        resolve_safe_local_repo(host_dir, "escape-link")


def test_slugify_and_detect_repo_commands(tmp_path: Path) -> None:
    assert (
        slugify_branch_name("Corregir Login OAuth2 & Sesión!")
        == "ade/corregir-login-oauth2-sesion"
    )
    assert slugify_branch_name("   ---   ") == "ade/task"

    py_repo = tmp_path / "py-repo"
    py_repo.mkdir()
    (py_repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (py_repo / "uv.lock").write_text("", encoding="utf-8")
    assert detect_repo_commands(py_repo) == ("uv sync", "uv run pytest")

    node_repo = tmp_path / "node-repo"
    node_repo.mkdir()
    (node_repo / "package.json").write_text(
        '{"name": "app", "scripts": {"test": "vitest run"}}',
        encoding="utf-8",
    )
    (node_repo / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    assert detect_repo_commands(node_repo) == ("pnpm install", "pnpm test")


@pytest.mark.asyncio
async def test_clone_bootstrap_and_publish_never_touches_main(
    tmp_path: Path, init_git_repo: Callable[[Path, str], Path]
) -> None:
    host_dir = tmp_path / "host_projects"
    repo = init_git_repo(host_dir / "mi-app", "main")
    (repo / ".env.local").write_text("FOO=bar\n", encoding="utf-8")
    (repo / "dirty.txt").write_text("trabajo local sin commitear\n", encoding="utf-8")

    repos = await discover_local_repos(host_dir)
    assert [r.rel_path for r in repos] == ["mi-app"]
    assert repos[0].current_branch == "main"
    assert repos[0].is_clean is False

    sandbox = tmp_path / "sandbox" / "t1"
    steps: list[str] = []

    async def _on_step(msg: str) -> None:
        steps.append(msg)

    boot = await clone_and_bootstrap_sandbox(
        local_repo_path=repo,
        sandbox_path=sandbox,
        base_branch="main",
        branch_name="ade/fix-login",
        copy_globs=[".env", ".env.local"],
        setup_command=None,
        auto_bootstrap=False,
        timeout_seconds=30.0,
        on_step=_on_step,
    )
    assert (sandbox / ".env.local").exists()
    assert not (sandbox / "dirty.txt").exists()
    assert boot.copied_files == [".env.local"]
    assert len(steps) >= 1

    (sandbox / "app.py").write_text("print('fixed')\n", encoding="utf-8")
    diff = await inspect_sandbox_diff(sandbox, boot.base_commit_sha)
    assert "app.py" in diff.files_changed
    assert diff.has_changes is True

    pub = await publish_sandbox_branch(
        sandbox_path=sandbox,
        local_repo_path=repo,
        branch_name="ade/fix-login",
        commit_message="fix: corregir login",
    )
    assert pub.status == "published"
    assert pub.branch_name == "ade/fix-login"
    assert pub.commit_sha is not None
    # El repo local sigue en main con dirty.txt intacto
    assert (repo / "dirty.txt").read_text(encoding="utf-8") == "trabajo local sin commitear\n"
    head_branch = _run_git_sync(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo).stdout.strip()
    assert head_branch == "main"

    await discard_task_sandbox(sandbox)
    assert not sandbox.exists()


@pytest.mark.asyncio
async def test_bootstrap_copy_globs_safety_and_setup_command_execution(
    tmp_path: Path,
    init_git_repo: Callable[[Path, str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = init_git_repo(tmp_path / "host" / "mi-app", "main")
    secret_outside = tmp_path / "secret.txt"
    secret_outside.write_text("TOP_SECRET\n", encoding="utf-8")

    with pytest.raises(CoderGitError):
        await clone_and_bootstrap_sandbox(
            local_repo_path=repo,
            sandbox_path=tmp_path / "sandbox" / "bad-glob",
            base_branch="main",
            branch_name="ade/bad-glob",
            copy_globs=["../secret.txt"],
            setup_command=None,
            auto_bootstrap=False,
            timeout_seconds=30.0,
        )

    # Symlinks inside repo must never be copied into sandbox
    env_file = repo / ".env"
    env_file.write_text("SECRET=1\n", encoding="utf-8")
    orig_is_symlink = Path.is_symlink
    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda self: True if self.name == ".env" else orig_is_symlink(self),
    )
    sandbox_sym = tmp_path / "sandbox" / "sym-check"
    boot_sym = await clone_and_bootstrap_sandbox(
        local_repo_path=repo,
        sandbox_path=sandbox_sym,
        base_branch="main",
        branch_name="ade/sym-check",
        copy_globs=[".env"],
        setup_command=None,
        auto_bootstrap=False,
        timeout_seconds=30.0,
    )
    monkeypatch.undo()
    assert boot_sym.copied_files == []
    assert not (sandbox_sym / ".env").exists()

    # Test auto_bootstrap success
    sandbox_ok = tmp_path / "sandbox" / "ok-boot"
    boot_ok = await clone_and_bootstrap_sandbox(
        local_repo_path=repo,
        sandbox_path=sandbox_ok,
        base_branch="main",
        branch_name="ade/ok-boot",
        copy_globs=[],
        setup_command='python -c "print(\'setup ok\')"',
        auto_bootstrap=True,
        timeout_seconds=30.0,
    )
    assert boot_ok.setup_command == 'python -c "print(\'setup ok\')"'
    assert "setup ok" in boot_ok.setup_output

    # Test auto_bootstrap failure raises CoderGitError with output
    sandbox_fail = tmp_path / "sandbox" / "fail-boot"
    with pytest.raises(CoderGitError, match="boom-setup"):
        await clone_and_bootstrap_sandbox(
            local_repo_path=repo,
            sandbox_path=sandbox_fail,
            base_branch="main",
            branch_name="ade/fail-boot",
            copy_globs=[],
            setup_command=(
                "python -c \"import sys; print('boom-setup', file=sys.stderr); sys.exit(2)\""
            ),
            auto_bootstrap=True,
            timeout_seconds=30.0,
        )


@pytest.mark.asyncio
async def test_publish_branch_collision_when_checked_out_locally(
    tmp_path: Path,
    init_git_repo: Callable[[Path, str], Path],
    run_git_sync: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    repo = init_git_repo(tmp_path / "host" / "mi-app", "main")
    sandbox = tmp_path / "sandbox" / "t2"
    await clone_and_bootstrap_sandbox(
        local_repo_path=repo,
        sandbox_path=sandbox,
        base_branch="main",
        branch_name="ade/feature-x",
        copy_globs=[],
        setup_command=None,
        auto_bootstrap=False,
        timeout_seconds=30.0,
    )
    (sandbox / "a.py").write_text("v1\n", encoding="utf-8")
    first = await publish_sandbox_branch(
        sandbox_path=sandbox,
        local_repo_path=repo,
        branch_name="ade/feature-x",
        commit_message="v1",
    )
    assert first.status == "published"

    # El usuario hace checkout de esa rama en su repo local
    run_git_sync(["checkout", "ade/feature-x"], cwd=repo)
    (sandbox / "a.py").write_text("v2\n", encoding="utf-8")
    second = await publish_sandbox_branch(
        sandbox_path=sandbox,
        local_repo_path=repo,
        branch_name="ade/feature-x",
        commit_message="v2",
    )
    assert second.status == "collision"
    assert second.suggested_branch_name == "ade/feature-x-v2"


@pytest.mark.asyncio
async def test_publish_blocks_protected_branches_and_diverged_branch(
    tmp_path: Path,
    init_git_repo: Callable[[Path, str], Path],
    run_git_sync: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    repo = init_git_repo(tmp_path / "host" / "mi-app", "main")
    sandbox = tmp_path / "sandbox" / "t3"
    await clone_and_bootstrap_sandbox(
        local_repo_path=repo,
        sandbox_path=sandbox,
        base_branch="main",
        branch_name="ade/feature-div",
        copy_globs=[],
        setup_command=None,
        auto_bootstrap=False,
        timeout_seconds=30.0,
    )
    (sandbox / "s.py").write_text("sandbox\n", encoding="utf-8")

    for protected in ("main", "master"):
        with pytest.raises(CoderGitError):
            await publish_sandbox_branch(
                sandbox_path=sandbox,
                local_repo_path=repo,
                branch_name=protected,
                commit_message="nope",
            )

    # Crear rama divergente con el mismo nombre en el repo local sin dejarla en checkout
    run_git_sync(["checkout", "-b", "ade/feature-div"], cwd=repo)
    (repo / "local_only.txt").write_text("local commit\n", encoding="utf-8")
    run_git_sync(["add", "local_only.txt"], cwd=repo)
    run_git_sync(["commit", "-m", "commit local divergente"], cwd=repo)
    run_git_sync(["checkout", "main"], cwd=repo)

    res = await publish_sandbox_branch(
        sandbox_path=sandbox,
        local_repo_path=repo,
        branch_name="ade/feature-div",
        commit_message="sandbox commit",
    )
    assert res.status == "collision"
    assert res.suggested_branch_name == "ade/feature-div-v2"


@pytest.mark.asyncio
async def test_publish_does_not_treat_clone_time_local_feature_branch_as_protected(
    tmp_path: Path,
    init_git_repo: Callable[[Path, str], Path],
    run_git_sync: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    repo = init_git_repo(tmp_path / "host" / "mi-app", "main")
    # El usuario tiene una rama de feature en checkout al momento de clonar el sandbox
    run_git_sync(["checkout", "-b", "ade/feature-x"], cwd=repo)

    sandbox = tmp_path / "sandbox" / "t4"
    await clone_and_bootstrap_sandbox(
        local_repo_path=repo,
        sandbox_path=sandbox,
        base_branch="main",
        branch_name="ade/feature-x",
        copy_globs=[],
        setup_command=None,
        auto_bootstrap=False,
        timeout_seconds=30.0,
    )
    (sandbox / "fix.py").write_text("print('ok')\n", encoding="utf-8")

    # Como ade/feature-x sigue en checkout local, debe devolver collision (no CoderGitError)
    coll = await publish_sandbox_branch(
        sandbox_path=sandbox,
        local_repo_path=repo,
        branch_name="ade/feature-x",
        commit_message="fix",
    )
    assert coll.status == "collision"
    assert coll.suggested_branch_name == "ade/feature-x-v2"

    # Si el usuario vuelve a main en local, publicar ade/feature-x debe funcionar
    run_git_sync(["checkout", "main"], cwd=repo)
    pub = await publish_sandbox_branch(
        sandbox_path=sandbox,
        local_repo_path=repo,
        branch_name="ade/feature-x",
        commit_message="fix",
    )
    assert pub.status == "published"
    assert pub.branch_name == "ade/feature-x"


@pytest.mark.asyncio
async def test_clone_rejects_invalid_base_branch_and_excludes_copied_env_on_publish(
    tmp_path: Path,
    init_git_repo: Callable[[Path, str], Path],
    run_git_sync: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    repo = init_git_repo(tmp_path / "host" / "mi-app", "main")
    # Sin .gitignore en el repo: .env.local sería untracked normal si no se excluye
    assert not (repo / ".gitignore").exists()
    (repo / ".env.local").write_text("API_SECRET=super-secret-value\n", encoding="utf-8")

    with pytest.raises(CoderGitError):
        await clone_and_bootstrap_sandbox(
            local_repo_path=repo,
            sandbox_path=tmp_path / "sandbox" / "bad-base",
            base_branch="-bad-ref",
            branch_name="ade/bad-base",
            copy_globs=[],
            setup_command=None,
            auto_bootstrap=False,
            timeout_seconds=30.0,
        )

    sandbox = tmp_path / "sandbox" / "env-safe"
    boot = await clone_and_bootstrap_sandbox(
        local_repo_path=repo,
        sandbox_path=sandbox,
        base_branch="main",
        branch_name="ade/env-safe",
        copy_globs=[".env.local"],
        setup_command=None,
        auto_bootstrap=False,
        timeout_seconds=30.0,
    )
    assert boot.copied_files == [".env.local"]
    assert (sandbox / ".env.local").exists()
    exclude_text = (sandbox / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert "/.env.local" in exclude_text.splitlines()

    (sandbox / "safe_change.py").write_text("VALUE = 42\n", encoding="utf-8")
    diff = await inspect_sandbox_diff(sandbox, boot.base_commit_sha)
    assert "safe_change.py" in diff.files_changed
    assert ".env.local" not in diff.files_changed

    pub = await publish_sandbox_branch(
        sandbox_path=sandbox,
        local_repo_path=repo,
        branch_name="ade/env-safe",
        commit_message="feat: cambio seguro sin secretos",
    )
    assert pub.status == "published"

    tree_files = (
        run_git_sync(["ls-tree", "-r", "--name-only", "ade/env-safe"], cwd=repo)
        .stdout.strip()
        .splitlines()
    )
    assert "safe_change.py" in tree_files
    assert ".env.local" not in tree_files

