from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.core.security import generate_uuidv7
from app.domain.enums import CLI_PROVIDER_TYPES, CodingTaskStatus, RunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    CoderRepoConfig,
    CodingTask,
    CodingTaskTurn,
    Project,
    ProviderConnection,
    User,
)
from app.infrastructure.git.coder_git import (
    CoderGitError,
    _get_protected_branch_names,
    _is_unsafe_relative_input,
    _validate_branch_name,
    checkout_local_branch,
    commit_local_changes,
    delete_local_ade_branch,
    detect_repo_commands,
    discard_task_sandbox,
    discover_local_repos,
    get_local_repo_git_overview,
    inspect_sandbox_diff,
    merge_local_branch,
    publish_sandbox_branch,
    pull_local_repo,
    push_local_repo,
    resolve_safe_local_repo,
    slugify_branch_name,
)
from app.infrastructure.git.repo_manager import GitWorkspaceError, detect_current_branch
from app.infrastructure.queue.postgres_queue import enqueue_job
from app.infrastructure.realtime.bus import RealtimeBus, get_realtime_bus
from app.runtime.coder_runtime import (
    emit_coding_task_updated,
    handoff_coding_task,
    redirect_coding_task,
    run_coding_task_tests,
    stop_coding_task,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/coder", tags=["coder"])
logger = logging.getLogger(__name__)

_ACTIVE_RUN_STATUSES = (
    RunStatus.QUEUED.value,
    RunStatus.RUNNING.value,
    RunStatus.AWAITING_APPROVAL.value,
    RunStatus.AWAITING_INPUT.value,
    RunStatus.AWAITING_SUBRUN.value,
)


class LocalRepoOut(BaseModel):
    name: str
    rel_path: str
    abs_path: str
    current_branch: str
    is_clean: bool
    default_base_branch: str
    test_command: str | None = None
    setup_command: str | None = None
    copy_untracked_globs: list[str] = Field(default_factory=lambda: [".env", ".env.local"])
    auto_bootstrap: bool = True
    detected_setup_command: str | None = None
    detected_test_command: str | None = None


class LocalReposResponse(BaseModel):
    host_projects_configured: bool
    repos: list[LocalRepoOut] = Field(default_factory=list)


class CoderRepoConfigUpsert(BaseModel):
    repo_rel_path: str = Field(min_length=1, max_length=512)
    default_base_branch: str = Field(default="main", min_length=1, max_length=120)
    test_command: str | None = Field(default=None, max_length=512)
    setup_command: str | None = Field(default=None, max_length=512)
    copy_untracked_globs: list[str] = Field(default_factory=lambda: [".env", ".env.local"])
    auto_bootstrap: bool = True


class CoderRepoConfigOut(BaseModel):
    id: str
    project_id: str
    repo_rel_path: str
    default_base_branch: str
    test_command: str | None = None
    setup_command: str | None = None
    copy_untracked_globs: list[str] = Field(default_factory=list)
    auto_bootstrap: bool
    created_at: datetime
    updated_at: datetime


class CodingTaskStepOut(BaseModel):
    kind: str
    tool_name: str
    label: str
    status: str
    duration_ms: int | None = None
    target: str = ""


class CodingTaskTurnOut(BaseModel):
    id: str
    task_id: str
    turn_index: int
    agent_id: str | None = None
    agent_slug: str | None = None
    agent_name: str | None = None
    agent_avatar_color: str | None = None
    run_id: str | None = None
    kind: str
    prompt: str
    model_id: str | None = None
    reasoning_effort: str | None = None
    status: str
    summary_text: str | None = None
    steps: list[CodingTaskStepOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class CodingTaskOut(BaseModel):
    id: str
    project_id: str
    title: str
    initial_prompt: str
    repo_name: str
    repo_rel_path: str
    base_branch: str
    base_commit_sha: str | None = None
    branch_name: str
    sandbox_path: str
    status: str
    current_agent_id: str | None = None
    current_agent_slug: str | None = None
    current_agent_name: str | None = None
    current_agent_avatar_color: str | None = None
    active_run_id: str | None = None
    provider_connection_id: str | None = None
    model_id: str | None = None
    reasoning_effort: str | None = None
    test_command: str | None = None
    last_test_status: str
    last_test_output: str | None = None
    last_test_duration_ms: int | None = None
    diff_stat: str | None = None
    files_changed: list[str] = Field(default_factory=list)
    change_summary: str | None = None
    published_branch_name: str | None = None
    published_at: datetime | None = None
    bootstrap_log: str | None = None
    error_message: str | None = None
    last_step_label: str | None = None
    created_at: datetime
    updated_at: datetime


class CodingTaskDetailOut(CodingTaskOut):
    turns: list[CodingTaskTurnOut] = Field(default_factory=list)


class CodingTaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1)
    repo_rel_path: str = Field(min_length=1, max_length=512)
    agent_id: str = Field(min_length=1)
    provider_connection_id: str | None = None
    model_id: str | None = Field(default=None, max_length=160)
    reasoning_effort: str | None = Field(default=None, max_length=32)
    base_branch: str | None = Field(default=None, max_length=120)
    branch_name: str | None = Field(default=None, max_length=160)
    test_command: str | None = Field(default=None, max_length=512)


class CodingTaskDiffOut(BaseModel):
    branch_name: str
    base_branch: str
    diff_stat: str
    files_changed: list[str] = Field(default_factory=list)
    diff_text: str
    has_changes: bool


class CodingTaskRedirectRequest(BaseModel):
    instruction: str = Field(min_length=1)
    model_id: str | None = Field(default=None, max_length=160)
    reasoning_effort: str | None = Field(default=None, max_length=32)
    provider_connection_id: str | None = None


class CodingTaskHandoffRequest(BaseModel):
    target_agent_id: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    model_id: str | None = Field(default=None, max_length=160)
    reasoning_effort: str | None = Field(default=None, max_length=32)
    provider_connection_id: str | None = None


class CodingTaskRunTestsRequest(BaseModel):
    command: str | None = Field(default=None, max_length=512)
    save_as_repo_default: bool = False


class PublishBranchRequest(BaseModel):
    branch_name: str | None = Field(default=None, max_length=160)
    commit_message: str | None = Field(default=None, max_length=240)


class PublishBranchOut(BaseModel):
    status: Literal["published", "collision"]
    branch_name: str
    suggested_branch_name: str | None = None
    commit_sha: str | None = None
    reason: str | None = None


class DiscardTaskOut(BaseModel):
    discarded: bool


def _is_host_projects_configured(settings: Settings) -> bool:
    raw = settings.host_projects_dir
    if raw is None:
        return False
    return str(raw).strip() not in ("", ".")


def _require_host_projects_dir(settings: Settings) -> Path:
    if not _is_host_projects_configured(settings) or settings.host_projects_dir is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ADE_HOST_PROJECTS_DIR no está configurado en el servidor.",
        )
    return settings.host_projects_dir


def _get_realtime_bus_from_request(request: Request, settings: Settings) -> RealtimeBus:
    bus = getattr(request.app.state, "realtime_bus", None)
    if isinstance(bus, RealtimeBus):
        return bus
    return get_realtime_bus(settings.database_url)


def _normalize_effort(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned or cleaned == "default":
        return None
    return cleaned


def _normalize_optional_command(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _serialize_repo_config(cfg: CoderRepoConfig) -> CoderRepoConfigOut:
    return CoderRepoConfigOut(
        id=cfg.id,
        project_id=cfg.project_id,
        repo_rel_path=cfg.repo_rel_path,
        default_base_branch=cfg.default_base_branch,
        test_command=cfg.test_command,
        setup_command=cfg.setup_command,
        copy_untracked_globs=list(cfg.copy_untracked_globs_json or []),
        auto_bootstrap=cfg.auto_bootstrap,
        created_at=cfg.created_at,
        updated_at=cfg.updated_at,
    )


def _serialize_step(raw: dict[str, Any]) -> CodingTaskStepOut:
    return CodingTaskStepOut(
        kind=str(raw.get("kind") or "tool"),
        tool_name=str(raw.get("tool_name") or "tool"),
        label=str(raw.get("label") or ""),
        status=str(raw.get("status") or "completed"),
        duration_ms=raw.get("duration_ms") if isinstance(raw.get("duration_ms"), int) else None,
        target=str(raw.get("target") or ""),
    )


def _serialize_task_out(
    task: CodingTask,
    *,
    agents_by_id: dict[str, AgentProfile],
    last_step_by_task: dict[str, str | None],
) -> CodingTaskOut:
    agent = agents_by_id.get(task.current_agent_id) if task.current_agent_id else None
    return CodingTaskOut(
        id=task.id,
        project_id=task.project_id,
        title=task.title,
        initial_prompt=task.initial_prompt,
        repo_name=task.repo_name,
        repo_rel_path=task.repo_rel_path,
        base_branch=task.base_branch,
        base_commit_sha=task.base_commit_sha,
        branch_name=task.branch_name,
        sandbox_path=task.sandbox_path,
        status=task.status,
        current_agent_id=task.current_agent_id,
        current_agent_slug=agent.slug if agent else None,
        current_agent_name=agent.name if agent else None,
        current_agent_avatar_color=agent.avatar_color if agent else None,
        active_run_id=task.active_run_id,
        provider_connection_id=task.provider_connection_id,
        model_id=task.model_id,
        reasoning_effort=task.reasoning_effort,
        test_command=task.test_command,
        last_test_status=task.last_test_status,
        last_test_output=task.last_test_output,
        last_test_duration_ms=task.last_test_duration_ms,
        diff_stat=task.diff_stat,
        files_changed=list(task.files_changed_json or []),
        change_summary=task.change_summary,
        published_branch_name=task.published_branch_name,
        published_at=task.published_at,
        bootstrap_log=task.bootstrap_log,
        error_message=task.error_message,
        last_step_label=last_step_by_task.get(task.id),
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


async def _load_agents_map(
    session: AsyncSession, agent_ids: set[str]
) -> dict[str, AgentProfile]:
    if not agent_ids:
        return {}
    rows = (
        (await session.execute(select(AgentProfile).where(AgentProfile.id.in_(agent_ids))))
        .scalars()
        .all()
    )
    return {a.id: a for a in rows}


async def _build_task_detail(session: AsyncSession, task: CodingTask) -> CodingTaskDetailOut:
    turns = (
        (
            await session.execute(
                select(CodingTaskTurn)
                .where(CodingTaskTurn.task_id == task.id)
                .order_by(CodingTaskTurn.turn_index.asc())
            )
        )
        .scalars()
        .all()
    )
    agent_ids: set[str] = set()
    if task.current_agent_id:
        agent_ids.add(task.current_agent_id)
    for t in turns:
        if t.agent_id:
            agent_ids.add(t.agent_id)
    agents_by_id = await _load_agents_map(session, agent_ids)

    last_step_label: str | None = None
    for t in reversed(turns):
        steps = t.steps_json or []
        if steps:
            last_raw = steps[-1]
            if isinstance(last_raw, dict):
                label = str(last_raw.get("label") or "").strip()
                if label:
                    last_step_label = label
                    break

    base = _serialize_task_out(
        task,
        agents_by_id=agents_by_id,
        last_step_by_task={task.id: last_step_label},
    )
    turn_items: list[CodingTaskTurnOut] = []
    for t in turns:
        t_agent = agents_by_id.get(t.agent_id) if t.agent_id else None
        raw_steps = [s for s in (t.steps_json or []) if isinstance(s, dict)]
        turn_items.append(
            CodingTaskTurnOut(
                id=t.id,
                task_id=t.task_id,
                turn_index=t.turn_index,
                agent_id=t.agent_id,
                agent_slug=t_agent.slug if t_agent else None,
                agent_name=t_agent.name if t_agent else None,
                agent_avatar_color=t_agent.avatar_color if t_agent else None,
                run_id=t.run_id,
                kind=t.kind,
                prompt=t.prompt,
                model_id=t.model_id,
                reasoning_effort=t.reasoning_effort,
                status=t.status,
                summary_text=t.summary_text,
                steps=[_serialize_step(s) for s in raw_steps],
                created_at=t.created_at,
                updated_at=t.updated_at,
            )
        )
    return CodingTaskDetailOut(**base.model_dump(), turns=turn_items)


async def _get_project_coding_task(
    session: AsyncSession, *, project_id: str, task_id: str
) -> CodingTask:
    task = await session.get(CodingTask, task_id)
    if task is None or task.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tarea de código no encontrada"
        )
    return task


async def _validate_cli_provider(
    session: AsyncSession,
    *,
    project_id: str,
    owner_user_id: str,
    provider_connection_id: str | None,
) -> ProviderConnection:
    clean_id = (provider_connection_id or "").strip()
    provider = await session.get(ProviderConnection, clean_id) if clean_id else None
    cross_project_allowed = True
    if (
        provider is not None
        and provider.project_id is not None
        and provider.project_id != project_id
    ):
        prov_project = await session.get(Project, provider.project_id)
        cross_project_allowed = (
            prov_project is not None and prov_project.owner_user_id == owner_user_id
        )
    if (
        provider is None
        or not cross_project_allowed
        or not provider.is_enabled
        or provider.provider_type not in CLI_PROVIDER_TYPES
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Modo Coder solo admite proveedores CLI/ACP habilitados "
                "(opencode_cli, claude_code_cli, codex_cli, gemini_acp o antigravity_acp)."
            ),
        )
    return provider


async def _resolve_task_branch_name(
    session: AsyncSession,
    *,
    project_id: str,
    repo_rel_path: str,
    local_repo_path: Path,
    title: str,
    requested_branch: str | None,
) -> str:
    clean_req = (requested_branch or "").strip()
    if clean_req:
        try:
            validated = await _validate_branch_name(clean_req, cwd=local_repo_path)
            protected = await _get_protected_branch_names(local_repo_path)
        except CoderGitError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if validated.lower() in protected:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No se puede crear una tarea sobre la rama protegida '{validated}'.",
            )
        return validated

    base_slug = slugify_branch_name(title)
    active_branches = set(
        (
            await session.execute(
                select(CodingTask.branch_name).where(
                    CodingTask.project_id == project_id,
                    CodingTask.repo_rel_path == repo_rel_path,
                    CodingTask.status != CodingTaskStatus.DISCARDED.value,
                )
            )
        )
        .scalars()
        .all()
    )
    if base_slug not in active_branches:
        return base_slug
    version = 2
    while f"{base_slug}-v{version}" in active_branches:
        version += 1
    return f"{base_slug}-v{version}"


@router.get("/local-repos", response_model=LocalReposResponse)
async def list_local_repos(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> LocalReposResponse:
    await get_owned_project(project_id, current_user, session)
    if not _is_host_projects_configured(settings) or settings.host_projects_dir is None:
        return LocalReposResponse(host_projects_configured=False, repos=[])

    discovered = await discover_local_repos(settings.host_projects_dir)
    configs = (
        (
            await session.execute(
                select(CoderRepoConfig).where(CoderRepoConfig.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    configs_by_path = {cfg.repo_rel_path: cfg for cfg in configs}

    repos: list[LocalRepoOut] = []
    for repo in discovered:
        detected_setup, detected_test = detect_repo_commands(Path(repo.abs_path))
        cfg = configs_by_path.get(repo.rel_path)
        fallback_branch = (
            repo.current_branch
            if repo.current_branch and repo.current_branch != "HEAD"
            else "main"
        )
        repos.append(
            LocalRepoOut(
                name=repo.name,
                rel_path=repo.rel_path,
                abs_path=repo.abs_path,
                current_branch=repo.current_branch,
                is_clean=repo.is_clean,
                default_base_branch=cfg.default_base_branch if cfg else fallback_branch,
                test_command=(
                    cfg.test_command
                    if cfg is not None and cfg.test_command is not None
                    else detected_test
                ),
                setup_command=(
                    cfg.setup_command
                    if cfg is not None and cfg.setup_command is not None
                    else detected_setup
                ),
                copy_untracked_globs=(
                    list(cfg.copy_untracked_globs_json or [])
                    if cfg is not None
                    else [".env", ".env.local"]
                ),
                auto_bootstrap=cfg.auto_bootstrap if cfg is not None else True,
                detected_setup_command=detected_setup,
                detected_test_command=detected_test,
            )
        )
    return LocalReposResponse(host_projects_configured=True, repos=repos)


@router.put("/repos/config", response_model=CoderRepoConfigOut)
async def upsert_repo_config(
    project_id: str,
    payload: CoderRepoConfigUpsert,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> CoderRepoConfigOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    normalized_rel_path = local_repo_path.relative_to(host_dir.resolve()).as_posix()
    clean_globs: list[str] = []
    for raw_glob in payload.copy_untracked_globs:
        pattern = raw_glob.strip()
        if not pattern:
            continue
        if _is_unsafe_relative_input(pattern):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Patrón copy_untracked_globs inválido: '{raw_glob}'",
            )
        clean_globs.append(pattern)

    existing = (
        await session.execute(
            select(CoderRepoConfig).where(
                CoderRepoConfig.project_id == project_id,
                CoderRepoConfig.repo_rel_path == normalized_rel_path,
            )
        )
    ).scalar_one_or_none()

    raw_branch = payload.default_base_branch.strip() or "main"
    try:
        clean_branch = await _validate_branch_name(raw_branch, cwd=local_repo_path)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    clean_test = _normalize_optional_command(payload.test_command)
    clean_setup = _normalize_optional_command(payload.setup_command)

    if existing is None:
        cfg = CoderRepoConfig(
            project_id=project_id,
            repo_rel_path=normalized_rel_path,
            default_base_branch=clean_branch,
            test_command=clean_test,
            setup_command=clean_setup,
            copy_untracked_globs_json=clean_globs,
            auto_bootstrap=payload.auto_bootstrap,
        )
        session.add(cfg)
    else:
        cfg = existing
        cfg.default_base_branch = clean_branch
        cfg.test_command = clean_test
        cfg.setup_command = clean_setup
        cfg.copy_untracked_globs_json = clean_globs
        cfg.auto_bootstrap = payload.auto_bootstrap

    await session.commit()
    await session.refresh(cfg)
    return _serialize_repo_config(cfg)


class LocalBranchOut(BaseModel):
    name: str
    is_current: bool
    is_ade_branch: bool
    last_commit_sha: str
    last_commit_subject: str


class LocalCommitOut(BaseModel):
    sha: str
    subject: str
    author: str
    relative_date: str


class LocalRepoGitOverviewOut(BaseModel):
    repo_rel_path: str
    current_branch: str
    is_clean: bool
    status_entries: list[str] = Field(default_factory=list)
    branches: list[LocalBranchOut] = Field(default_factory=list)
    recent_commits: list[LocalCommitOut] = Field(default_factory=list)


class GitCheckoutRequest(BaseModel):
    repo_rel_path: str = Field(min_length=1, max_length=512)
    branch_name: str = Field(min_length=1, max_length=160)


class GitMergeRequest(BaseModel):
    repo_rel_path: str = Field(min_length=1, max_length=512)
    source_branch: str = Field(min_length=1, max_length=160)
    target_branch: str | None = Field(default=None, max_length=160)


class GitPullRequest(BaseModel):
    repo_rel_path: str = Field(min_length=1, max_length=512)


class GitDeleteBranchRequest(BaseModel):
    repo_rel_path: str = Field(min_length=1, max_length=512)
    branch_name: str = Field(min_length=1, max_length=160)
    force: bool = False


class GitCommitRequest(BaseModel):
    repo_rel_path: str = Field(min_length=1, max_length=512)
    message: str = Field(min_length=1, max_length=240)
    stage_all: bool = True


class GitActionResultOut(BaseModel):
    ok: bool = True
    message: str
    overview: LocalRepoGitOverviewOut


async def _build_git_overview_out(
    local_repo_path: Path, normalized_rel_path: str
) -> LocalRepoGitOverviewOut:
    ov = await get_local_repo_git_overview(local_repo_path)
    return LocalRepoGitOverviewOut(
        repo_rel_path=normalized_rel_path,
        current_branch=ov.current_branch,
        is_clean=ov.is_clean,
        status_entries=ov.status_entries,
        branches=[
            LocalBranchOut(
                name=b.name,
                is_current=b.is_current,
                is_ade_branch=b.is_ade_branch,
                last_commit_sha=b.last_commit_sha,
                last_commit_subject=b.last_commit_subject,
            )
            for b in ov.branches
        ],
        recent_commits=[
            LocalCommitOut(
                sha=c.sha,
                subject=c.subject,
                author=c.author,
                relative_date=c.relative_date,
            )
            for c in ov.recent_commits
        ],
    )


@router.get("/repos/git-overview", response_model=LocalRepoGitOverviewOut)
async def get_local_repo_git_overview_endpoint(
    project_id: str,
    repo_rel_path: str = Query(min_length=1, max_length=512),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> LocalRepoGitOverviewOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        return await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/repos/git/checkout", response_model=GitActionResultOut)
async def checkout_local_branch_endpoint(
    project_id: str,
    payload: GitCheckoutRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        branch = await checkout_local_branch(local_repo_path, payload.branch_name)
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=f"Ahora estás en la rama '{branch}'.", overview=overview)


@router.post("/repos/git/merge", response_model=GitActionResultOut)
async def merge_local_branch_endpoint(
    project_id: str,
    payload: GitMergeRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        msg = await merge_local_branch(
            local_repo_path,
            source_branch=payload.source_branch,
            target_branch=payload.target_branch,
        )
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=msg, overview=overview)


@router.post("/repos/git/push", response_model=GitActionResultOut)
async def push_local_repo_endpoint(
    project_id: str,
    payload: GitPullRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        msg = await push_local_repo(local_repo_path)
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=msg, overview=overview)


@router.post("/repos/git/pull", response_model=GitActionResultOut)
async def pull_local_repo_endpoint(
    project_id: str,
    payload: GitPullRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        msg = await pull_local_repo(local_repo_path)
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=msg, overview=overview)


@router.post("/repos/git/push", response_model=GitActionResultOut)
async def push_local_repo_endpoint(
    project_id: str,
    payload: GitPullRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        msg = await push_local_repo(local_repo_path)
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=msg, overview=overview)


@router.post("/repos/git/delete-branch", response_model=GitActionResultOut)
async def delete_local_ade_branch_endpoint(
    project_id: str,
    payload: GitDeleteBranchRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        deleted = await delete_local_ade_branch(
            local_repo_path, payload.branch_name, force=payload.force
        )
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=f"Rama '{deleted}' eliminada.", overview=overview)


@router.post("/repos/git/commit", response_model=GitActionResultOut)
async def commit_local_changes_endpoint(
    project_id: str,
    payload: GitCommitRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        msg = await commit_local_changes(
            local_repo_path,
            message=payload.message,
            stage_all=payload.stage_all,
        )
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=msg, overview=overview)


@router.post("/repos/git/push", response_model=GitActionResultOut)
async def push_local_repo_endpoint(
    project_id: str,
    payload: GitPullRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> GitActionResultOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
        normalized = local_repo_path.relative_to(host_dir.resolve()).as_posix()
        msg = await push_local_repo(local_repo_path)
        overview = await _build_git_overview_out(local_repo_path, normalized)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return GitActionResultOut(message=msg, overview=overview)


@router.get("/tasks", response_model=list[CodingTaskOut])
async def list_coding_tasks(
    project_id: str,
    repo_rel_path: str | None = Query(default=None),
    include_discarded: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[CodingTaskOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(CodingTask).where(CodingTask.project_id == project_id)
    if repo_rel_path is not None and repo_rel_path.strip():
        normalized = repo_rel_path.strip().replace("\\", "/")
        stmt = stmt.where(CodingTask.repo_rel_path == normalized)
    if not include_discarded:
        stmt = stmt.where(CodingTask.status != CodingTaskStatus.DISCARDED.value)
    stmt = stmt.order_by(CodingTask.created_at.desc())

    tasks = (await session.execute(stmt)).scalars().all()
    if not tasks:
        return []

    agent_ids = {t.current_agent_id for t in tasks if t.current_agent_id}
    agents_by_id = await _load_agents_map(session, agent_ids)

    task_ids = [t.id for t in tasks]
    turns = (
        (
            await session.execute(
                select(CodingTaskTurn)
                .where(CodingTaskTurn.task_id.in_(task_ids))
                .order_by(CodingTaskTurn.turn_index.desc())
            )
        )
        .scalars()
        .all()
    )
    last_step_by_task: dict[str, str | None] = {}
    for t in turns:
        if t.task_id in last_step_by_task:
            continue
        steps = t.steps_json or []
        if steps and isinstance(steps[-1], dict):
            label = str(steps[-1].get("label") or "").strip()
            if label:
                last_step_by_task[t.task_id] = label

    return [
        _serialize_task_out(t, agents_by_id=agents_by_id, last_step_by_task=last_step_by_task)
        for t in tasks
    ]


@router.post("/tasks", response_model=CodingTaskDetailOut, status_code=status.HTTP_201_CREATED)
async def create_coding_task(
    project_id: str,
    payload: CodingTaskCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> CodingTaskDetailOut:
    await get_owned_project(project_id, current_user, session)
    host_dir = _require_host_projects_dir(settings)

    agent = await session.get(AgentProfile, payload.agent_id)
    if agent is None or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")

    effective_provider_id = (
        payload.provider_connection_id.strip()
        if payload.provider_connection_id and payload.provider_connection_id.strip()
        else agent.provider_connection_id
    )
    provider = await _validate_cli_provider(
        session,
        project_id=project_id,
        owner_user_id=current_user.id,
        provider_connection_id=effective_provider_id,
    )

    try:
        local_repo_path = resolve_safe_local_repo(host_dir, payload.repo_rel_path)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    normalized_rel_path = local_repo_path.relative_to(host_dir.resolve()).as_posix()
    repo_cfg = (
        await session.execute(
            select(CoderRepoConfig).where(
                CoderRepoConfig.project_id == project_id,
                CoderRepoConfig.repo_rel_path == normalized_rel_path,
            )
        )
    ).scalar_one_or_none()

    if payload.base_branch and payload.base_branch.strip():
        raw_base_branch = payload.base_branch.strip()
    elif repo_cfg is not None and repo_cfg.default_base_branch.strip():
        raw_base_branch = repo_cfg.default_base_branch.strip()
    else:
        detected_branch = await detect_current_branch(local_repo_path)
        raw_base_branch = (
            detected_branch if detected_branch and detected_branch != "HEAD" else "main"
        )
    try:
        effective_base_branch = await _validate_branch_name(raw_base_branch, cwd=local_repo_path)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    effective_branch = await _resolve_task_branch_name(
        session,
        project_id=project_id,
        repo_rel_path=normalized_rel_path,
        local_repo_path=local_repo_path,
        title=payload.title,
        requested_branch=payload.branch_name,
    )

    _, detected_test = detect_repo_commands(local_repo_path)
    effective_test_cmd = _normalize_optional_command(payload.test_command)
    if effective_test_cmd is None and repo_cfg is not None:
        effective_test_cmd = _normalize_optional_command(repo_cfg.test_command)
    if effective_test_cmd is None:
        effective_test_cmd = detected_test

    effective_model = (
        payload.model_id.strip()
        if payload.model_id and payload.model_id.strip()
        else agent.model_id
    )
    effective_effort = (
        _normalize_effort(payload.reasoning_effort)
        if payload.reasoning_effort is not None
        else _normalize_effort((agent.config_json or {}).get("reasoning_effort"))
    )

    task_id = generate_uuidv7()
    sandbox_path = str((settings.sandbox_root / "coder_tasks" / task_id).resolve())

    task = CodingTask(
        id=task_id,
        project_id=project_id,
        title=payload.title.strip(),
        initial_prompt=payload.prompt.strip(),
        repo_name=local_repo_path.name,
        repo_rel_path=normalized_rel_path,
        base_branch=effective_base_branch,
        branch_name=effective_branch,
        sandbox_path=sandbox_path,
        status=CodingTaskStatus.PREPARING.value,
        current_agent_id=agent.id,
        provider_connection_id=provider.id,
        model_id=effective_model,
        reasoning_effort=effective_effort,
        test_command=effective_test_cmd,
        files_changed_json=[],
    )
    session.add(task)
    await session.flush()

    initial_turn = CodingTaskTurn(
        task_id=task.id,
        turn_index=1,
        agent_id=agent.id,
        kind="initial",
        prompt=payload.prompt.strip(),
        model_id=effective_model,
        reasoning_effort=effective_effort,
        status="queued",
    )
    session.add(initial_turn)
    await session.flush()

    await enqueue_job(
        session,
        job_type="prepare_coding_task",
        payload={"task_id": task.id},
        agent_id=agent.id,
    )
    bus = _get_realtime_bus_from_request(request, settings)
    await emit_coding_task_updated(session, bus, task, turn_id=initial_turn.id)
    await session.commit()
    await session.refresh(task)
    return await _build_task_detail(session, task)


@router.get("/tasks/{task_id}", response_model=CodingTaskDetailOut)
async def get_coding_task(
    project_id: str,
    task_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> CodingTaskDetailOut:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)
    return await _build_task_detail(session, task)


@router.get("/tasks/{task_id}/diff", response_model=CodingTaskDiffOut)
async def get_coding_task_diff(
    project_id: str,
    task_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> CodingTaskDiffOut:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)
    sandbox_path = Path(task.sandbox_path)
    if not task.sandbox_path or not sandbox_path.exists() or not (sandbox_path / ".git").exists():
        return CodingTaskDiffOut(
            branch_name=task.branch_name,
            base_branch=task.base_branch,
            diff_stat=task.diff_stat or "",
            files_changed=list(task.files_changed_json or []),
            diff_text="",
            has_changes=False,
        )

    try:
        info = await inspect_sandbox_diff(
            sandbox_path=sandbox_path,
            base_commit_sha=task.base_commit_sha or "HEAD",
        )
    except GitWorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    task.diff_stat = info.diff_stat or None
    task.files_changed_json = list(info.files_changed)
    await session.commit()

    return CodingTaskDiffOut(
        branch_name=info.branch_name or task.branch_name,
        base_branch=task.base_branch,
        diff_stat=info.diff_stat,
        files_changed=list(info.files_changed),
        diff_text=info.diff_text,
        has_changes=info.has_changes,
    )


@router.post("/tasks/{task_id}/stop", response_model=CodingTaskOut)
async def stop_coding_task_endpoint(
    project_id: str,
    task_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> CodingTaskOut:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)
    bus = _get_realtime_bus_from_request(request, settings)
    try:
        updated = await stop_coding_task(session, task_id=task.id, realtime_bus=bus)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    agents_by_id = await _load_agents_map(
        session, {updated.current_agent_id} if updated.current_agent_id else set()
    )
    return _serialize_task_out(updated, agents_by_id=agents_by_id, last_step_by_task={})


@router.post("/tasks/{task_id}/redirect", response_model=CodingTaskDetailOut)
async def redirect_coding_task_endpoint(
    project_id: str,
    task_id: str,
    payload: CodingTaskRedirectRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> CodingTaskDetailOut:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)

    if payload.provider_connection_id and payload.provider_connection_id.strip():
        await _validate_cli_provider(
            session,
            project_id=project_id,
            owner_user_id=current_user.id,
            provider_connection_id=payload.provider_connection_id,
        )

    bus = _get_realtime_bus_from_request(request, settings)
    try:
        await redirect_coding_task(
            session,
            task_id=task.id,
            instruction=payload.instruction,
            model_id=payload.model_id,
            reasoning_effort=payload.reasoning_effort,
            provider_connection_id=payload.provider_connection_id,
            realtime_bus=bus,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    refreshed = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)
    return await _build_task_detail(session, refreshed)


@router.post("/tasks/{task_id}/handoff", response_model=CodingTaskDetailOut)
async def handoff_coding_task_endpoint(
    project_id: str,
    task_id: str,
    payload: CodingTaskHandoffRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> CodingTaskDetailOut:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)

    target_agent = await session.get(AgentProfile, payload.target_agent_id)
    if target_agent is None or target_agent.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Agente destino no encontrado"
        )

    effective_provider_id = (
        payload.provider_connection_id.strip()
        if payload.provider_connection_id and payload.provider_connection_id.strip()
        else target_agent.provider_connection_id
    )
    provider = await _validate_cli_provider(
        session,
        project_id=project_id,
        owner_user_id=current_user.id,
        provider_connection_id=effective_provider_id,
    )

    bus = _get_realtime_bus_from_request(request, settings)
    try:
        await handoff_coding_task(
            session,
            task_id=task.id,
            target_agent_id=target_agent.id,
            instruction=payload.instruction,
            model_id=payload.model_id,
            reasoning_effort=payload.reasoning_effort,
            provider_connection_id=provider.id,
            realtime_bus=bus,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    refreshed = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)
    return await _build_task_detail(session, refreshed)


@router.post("/tasks/{task_id}/run-tests", response_model=CodingTaskOut)
async def run_coding_task_tests_endpoint(
    project_id: str,
    task_id: str,
    request: Request,
    payload: CodingTaskRunTestsRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> CodingTaskOut:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)
    bus = _get_realtime_bus_from_request(request, settings)
    try:
        updated = await run_coding_task_tests(
            session,
            task_id=task.id,
            command=payload.command if payload else None,
            save_as_repo_default=payload.save_as_repo_default if payload else False,
            settings=settings,
            realtime_bus=bus,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    agents_by_id = await _load_agents_map(
        session, {updated.current_agent_id} if updated.current_agent_id else set()
    )
    return _serialize_task_out(updated, agents_by_id=agents_by_id, last_step_by_task={})


@router.post("/tasks/{task_id}/publish-branch", response_model=PublishBranchOut)
async def publish_coding_task_branch_endpoint(
    project_id: str,
    task_id: str,
    request: Request,
    payload: PublishBranchRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> PublishBranchOut | Response:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)
    if task.status == CodingTaskStatus.DISCARDED.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se puede publicar la rama de una tarea descartada.",
        )
    if task.status in (
        CodingTaskStatus.PREPARING.value,
        CodingTaskStatus.QUEUED.value,
        CodingTaskStatus.RUNNING.value,
        CodingTaskStatus.IN_QA.value,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Detené la tarea antes de publicar la rama para evitar commits parciales.",
        )

    host_dir = _require_host_projects_dir(settings)
    try:
        local_repo_path = resolve_safe_local_repo(host_dir, task.repo_rel_path)
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    target_branch = (
        payload.branch_name.strip()
        if payload and payload.branch_name and payload.branch_name.strip()
        else task.branch_name
    )
    commit_msg = (
        payload.commit_message.strip()
        if payload and payload.commit_message and payload.commit_message.strip()
        else f"Cambios de Modo Coder: {task.title}"
    )

    try:
        result = await publish_sandbox_branch(
            sandbox_path=Path(task.sandbox_path),
            local_repo_path=local_repo_path,
            branch_name=target_branch,
            commit_message=commit_msg,
        )
    except CoderGitError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if result.status == "collision":
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": result.reason
                or f"La rama '{result.branch_name}' ya existe o está en uso en el repo local.",
                "status": "collision",
                "branch_name": result.branch_name,
                "suggested_branch_name": result.suggested_branch_name,
                "commit_sha": result.commit_sha,
            },
        )

    task.status = CodingTaskStatus.BRANCH_PUBLISHED.value
    task.branch_name = result.branch_name
    task.published_branch_name = result.branch_name
    task.published_at = utcnow()
    task.error_message = None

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

    bus = _get_realtime_bus_from_request(request, settings)
    await emit_coding_task_updated(session, bus, task)
    await session.commit()

    return PublishBranchOut(
        status="published",
        branch_name=result.branch_name,
        suggested_branch_name=result.suggested_branch_name,
        commit_sha=result.commit_sha,
        reason=result.reason,
    )


@router.delete("/tasks/{task_id}", response_model=DiscardTaskOut)
async def discard_coding_task_endpoint(
    project_id: str,
    task_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> DiscardTaskOut:
    await get_owned_project(project_id, current_user, session)
    task = await _get_project_coding_task(session, project_id=project_id, task_id=task_id)

    if task.status != CodingTaskStatus.DISCARDED.value:
        if task.active_run_id:
            active_run = await session.get(AgentRun, task.active_run_id)
            if active_run is not None and active_run.status in _ACTIVE_RUN_STATUSES:
                now = utcnow()
                active_run.cancel_requested_at = now
                if active_run.status == RunStatus.QUEUED.value:
                    active_run.status = RunStatus.CANCELLED.value
                    active_run.finished_at = now
            task.active_run_id = None

        queued_turns = (
            (
                await session.execute(
                    select(CodingTaskTurn).where(
                        CodingTaskTurn.task_id == task.id,
                        CodingTaskTurn.status == "queued",
                    )
                )
            )
            .scalars()
            .all()
        )
        for qturn in queued_turns:
            qturn.status = "cancelled"

        task.status = CodingTaskStatus.DISCARDED.value
        bus = _get_realtime_bus_from_request(request, settings)
        await emit_coding_task_updated(session, bus, task)
        await session.commit()

        if task.sandbox_path:
            try:
                await discard_task_sandbox(Path(task.sandbox_path))
            except OSError as exc:
                logger.warning(
                    "No se pudo eliminar el sandbox de la tarea descartada %s (%s): %s",
                    task.id,
                    task.sandbox_path,
                    exc,
                )

    return DiscardTaskOut(discarded=True)
