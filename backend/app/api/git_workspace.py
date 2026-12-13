from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session, get_secret_vault
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.core.security import SecretVault, generate_uuidv7
from app.domain.enums import CLI_PROVIDER_TYPES, WorktreeStatus
from app.infrastructure.db.models import (
    AgentProfile,
    AgentWorktree,
    ProviderConnection,
    SecretCredential,
    User,
)
from app.infrastructure.git.repo_manager import (
    GitWorkspaceError,
    attach_or_clone_repo,
    create_agent_worktree,
    discard_agent_worktree,
    get_repo_status,
    inspect_worktree_diff,
    merge_agent_worktree,
    summarize_worktree_changes,
    sync_repo,
)
from app.infrastructure.git.worktree_service import ensure_active_agent_worktree
from app.runtime.agent_chat_service import resolve_director_gateway

router = APIRouter(prefix="/api/v1/projects/{project_id}/git", tags=["git-workspace"])


class GitAttachRequest(BaseModel):
    repo_url: str | None = Field(default=None, max_length=512)
    local_relative_path: str | None = Field(default=None, max_length=512)
    default_branch: str = Field(default="main", min_length=1, max_length=120)
    credential_id: str | None = None


class WorktreeCreateRequest(BaseModel):
    agent_id: str
    conversation_id: str | None = None


class WorktreeMergeRequest(BaseModel):
    commit_message: str | None = Field(default=None, max_length=240)


class WorktreeOut(BaseModel):
    id: str
    project_id: str
    agent_id: str
    agent_slug: str | None = None
    conversation_id: str | None = None
    run_id: str | None = None
    branch_name: str
    worktree_path: str
    base_branch: str
    status: str
    change_summary: str | None = None
    diff_stat: str | None = None
    files_changed: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


async def _serialize_worktree(session: AsyncSession, wt: AgentWorktree) -> WorktreeOut:
    agent = await session.get(AgentProfile, wt.agent_id)
    return WorktreeOut(
        id=wt.id,
        project_id=wt.project_id,
        agent_id=wt.agent_id,
        agent_slug=agent.slug if agent else None,
        conversation_id=wt.conversation_id,
        run_id=wt.run_id,
        branch_name=wt.branch_name,
        worktree_path=wt.worktree_path,
        base_branch=wt.base_branch,
        status=wt.status,
        change_summary=wt.change_summary,
        diff_stat=wt.diff_stat,
        files_changed=list(wt.files_changed_json or []),
        created_at=wt.created_at,
        updated_at=wt.updated_at,
    )


async def _resolve_token(
    session: AsyncSession, project_id: str, cred_id: str | None, vault: SecretVault
) -> str | None:
    if not cred_id:
        return None
    cred = await session.get(SecretCredential, cred_id)
    if cred is None:
        return None
    return vault.decrypt(cred.encrypted_value)


@router.post("/attach")
async def attach_git_repo(
    project_id: str,
    payload: GitAttachRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    vault: SecretVault = Depends(get_secret_vault),
) -> dict[str, Any]:
    """Ancla un repo local del sandbox o clona un repositorio remoto para el proyecto."""
    project = await get_owned_project(project_id, current_user, session)
    token = await _resolve_token(session, project_id, payload.credential_id, vault)
    try:
        repo_path, detected_branch = await attach_or_clone_repo(
            sandbox_root=settings.sandbox_root,
            project_id=project.id,
            repo_url=payload.repo_url,
            local_relative_path=payload.local_relative_path,
            default_branch=payload.default_branch,
            token=token,
        )
        repo_status = await get_repo_status(repo_path)
    except GitWorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    project.git_repo_url = (payload.repo_url or "").strip() or None
    project.git_local_path = str(repo_path)
    project.git_default_branch = detected_branch or payload.default_branch
    project.git_credential_id = payload.credential_id
    await session.flush()

    # Asegurar worktrees activos para agentes de código (coder/frontend/backend) con CLI persistente
    cli_coding_agents = (
        (
            await session.execute(
                select(AgentProfile)
                .join(
                    ProviderConnection, AgentProfile.provider_connection_id == ProviderConnection.id
                )
                .where(
                    AgentProfile.project_id == project.id,
                    ProviderConnection.provider_type.in_(CLI_PROVIDER_TYPES),
                )
            )
        )
        .scalars()
        .all()
    )
    for ag in cli_coding_agents:
        await ensure_active_agent_worktree(
            session,
            project=project,
            agent=ag,
            sandbox_root=settings.sandbox_root,
            only_for_coding_roles=True,
        )

    await session.commit()
    return {
        "attached": True,
        "git_repo_url": project.git_repo_url,
        "git_local_path": project.git_local_path,
        "git_default_branch": project.git_default_branch,
        "status": repo_status,
    }


@router.get("/status")
async def get_git_workspace_status(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    project = await get_owned_project(project_id, current_user, session)
    if not project.git_local_path:
        return {"attached": False, "worktrees_count": 0}
    wt_rows = (
        (
            await session.execute(
                select(AgentWorktree).where(
                    AgentWorktree.project_id == project.id,
                    AgentWorktree.status == WorktreeStatus.ACTIVE.value,
                )
            )
        )
        .scalars()
        .all()
    )
    try:
        repo_status = await get_repo_status(Path(project.git_local_path))
    except GitWorkspaceError as exc:
        return {
            "attached": True,
            "git_repo_url": project.git_repo_url,
            "git_local_path": project.git_local_path,
            "git_default_branch": project.git_default_branch,
            "error": str(exc),
            "worktrees_count": len(wt_rows),
        }
    return {
        "attached": True,
        "git_repo_url": project.git_repo_url,
        "git_local_path": project.git_local_path,
        "git_default_branch": project.git_default_branch,
        "status": repo_status,
        "worktrees_count": len(wt_rows),
    }


@router.post("/sync")
async def sync_git_repo(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    vault: SecretVault = Depends(get_secret_vault),
) -> dict[str, Any]:
    project = await get_owned_project(project_id, current_user, session)
    if not project.git_local_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El proyecto no tiene un repositorio Git anclado",
        )
    token = await _resolve_token(session, project_id, project.git_credential_id, vault)
    try:
        return await sync_repo(Path(project.git_local_path), token=token)
    except GitWorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.delete("/detach", status_code=status.HTTP_204_NO_CONTENT)
async def detach_git_repo(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    project = await get_owned_project(project_id, current_user, session)
    project.git_repo_url = None
    project.git_local_path = None
    project.git_credential_id = None
    await session.commit()


@router.get("/worktrees", response_model=list[WorktreeOut])
async def list_worktrees(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[WorktreeOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        (
            await session.execute(
                select(AgentWorktree)
                .where(AgentWorktree.project_id == project_id)
                .order_by(AgentWorktree.created_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    return [await _serialize_worktree(session, w) for w in rows]


@router.post("/worktrees", response_model=WorktreeOut, status_code=status.HTTP_201_CREATED)
async def create_worktree(
    project_id: str,
    payload: WorktreeCreateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> WorktreeOut:
    """Crea un Git worktree aislado para un agente sobre el repo anclado del proyecto."""
    project = await get_owned_project(project_id, current_user, session)
    if not project.git_local_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Primero anclá un repositorio Git al proyecto",
        )
    agent = await session.get(AgentProfile, payload.agent_id)
    if agent is None or agent.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agente no encontrado")

    wt_id = generate_uuidv7()
    short_id = wt_id[-6:]
    try:
        branch_name, wt_path = await create_agent_worktree(
            repo_path=Path(project.git_local_path),
            sandbox_root=settings.sandbox_root,
            project_id=project.id,
            agent_slug=agent.slug,
            short_id=short_id,
            base_branch=project.git_default_branch or "main",
        )
    except GitWorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    wt = AgentWorktree(
        id=wt_id,
        project_id=project.id,
        agent_id=agent.id,
        conversation_id=payload.conversation_id,
        branch_name=branch_name,
        worktree_path=str(wt_path),
        base_branch=project.git_default_branch or "main",
        status=WorktreeStatus.ACTIVE.value,
        files_changed_json=[],
    )
    session.add(wt)
    await session.commit()
    await session.refresh(wt)
    return await _serialize_worktree(session, wt)


@router.get("/worktrees/{worktree_id}/diff")
async def get_worktree_diff_endpoint(
    project_id: str,
    worktree_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await get_owned_project(project_id, current_user, session)
    wt = await session.get(AgentWorktree, worktree_id)
    if wt is None or wt.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worktree no encontrado")
    info = await inspect_worktree_diff(
        worktree_path=Path(wt.worktree_path),
        branch_name=wt.branch_name,
        base_branch=wt.base_branch,
    )
    wt.diff_stat = info.diff_stat
    wt.files_changed_json = info.files_changed
    await session.commit()
    return {
        "worktree_id": wt.id,
        "branch_name": info.branch_name,
        "base_branch": info.base_branch,
        "status_short": info.status_short,
        "diff_stat": info.diff_stat,
        "files_changed": info.files_changed,
        "diff_text": info.diff_text,
        "has_changes": info.has_changes,
        "change_summary": wt.change_summary,
    }


@router.post("/worktrees/{worktree_id}/summarize", response_model=WorktreeOut)
async def summarize_worktree_endpoint(
    project_id: str,
    worktree_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    vault: SecretVault = Depends(get_secret_vault),
) -> WorktreeOut:
    """Genera o actualiza el resumen en lenguaje natural de los cambios del worktree."""
    project = await get_owned_project(project_id, current_user, session)
    wt = await session.get(AgentWorktree, worktree_id)
    if wt is None or wt.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worktree no encontrado")
    agent = await session.get(AgentProfile, wt.agent_id)
    info = await inspect_worktree_diff(
        worktree_path=Path(wt.worktree_path),
        branch_name=wt.branch_name,
        base_branch=wt.base_branch,
    )
    gw, model_id, headers = await resolve_director_gateway(
        session,
        project=project,
        secret_vault=vault,
        fallback_gateway=None,
        fallback_model_id=agent.talker_model_id if agent else None,
        fallback_headers=None,
        preferred_agent=agent,
    )
    summary = await summarize_worktree_changes(
        diff_info=info,
        agent_slug=agent.slug if agent else "agente",
        gateway=gw,
        model_id=model_id,
        extra_headers=headers,
    )
    wt.change_summary = summary
    wt.diff_stat = info.diff_stat
    wt.files_changed_json = info.files_changed
    await session.commit()
    await session.refresh(wt)
    return await _serialize_worktree(session, wt)


@router.post("/worktrees/{worktree_id}/merge")
async def merge_worktree_endpoint(
    project_id: str,
    worktree_id: str,
    payload: WorktreeMergeRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    project = await get_owned_project(project_id, current_user, session)
    wt = await session.get(AgentWorktree, worktree_id)
    if wt is None or wt.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worktree no encontrado")
    if wt.status != WorktreeStatus.ACTIVE.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"El worktree no está activo ({wt.status})",
        )
    if not project.git_local_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El proyecto ya no tiene un repositorio Git anclado",
        )
    agent = await session.get(AgentProfile, wt.agent_id)
    try:
        res = await merge_agent_worktree(
            repo_path=Path(project.git_local_path),
            worktree_path=Path(wt.worktree_path),
            branch_name=wt.branch_name,
            base_branch=wt.base_branch,
            agent_slug=agent.slug if agent else "agente",
            commit_message=payload.commit_message if payload else None,
        )
    except GitWorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    wt.status = WorktreeStatus.MERGED.value
    await session.commit()
    return res


@router.delete("/worktrees/{worktree_id}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_worktree_endpoint(
    project_id: str,
    worktree_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    project = await get_owned_project(project_id, current_user, session)
    wt = await session.get(AgentWorktree, worktree_id)
    if wt is None or wt.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worktree no encontrado")
    if project.git_local_path:
        await discard_agent_worktree(
            repo_path=Path(project.git_local_path),
            worktree_path=Path(wt.worktree_path),
            branch_name=wt.branch_name,
        )
    wt.status = WorktreeStatus.DISCARDED.value
    await session.commit()
