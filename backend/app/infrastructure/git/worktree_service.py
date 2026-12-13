from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import generate_uuidv7
from app.domain.enums import WorktreeStatus
from app.infrastructure.db.models import AgentProfile, AgentWorktree, Project
from app.infrastructure.git.repo_manager import GitWorkspaceError, create_agent_worktree

logger = logging.getLogger(__name__)

AUTO_WORKTREE_AGENT_SLUGS: frozenset[str] = frozenset({"coder", "frontend", "backend"})


async def get_active_agent_worktree(
    session: AsyncSession,
    *,
    project_id: str,
    agent_id: str,
) -> AgentWorktree | None:
    """Devuelve el worktree activo más reciente del agente si existe en disco."""
    rows = (
        await session.execute(
            select(AgentWorktree)
            .where(
                AgentWorktree.project_id == project_id,
                AgentWorktree.agent_id == agent_id,
                AgentWorktree.status == WorktreeStatus.ACTIVE.value,
            )
            .order_by(AgentWorktree.created_at.desc())
            .limit(5)
        )
    ).scalars().all()
    for wt in rows:
        if wt.worktree_path and Path(wt.worktree_path).exists():
            return wt
    return None


async def ensure_active_agent_worktree(
    session: AsyncSession,
    *,
    project: Project | None,
    agent: AgentProfile,
    sandbox_root: Path,
    conversation_id: str | None = None,
    only_for_coding_roles: bool = True,
) -> AgentWorktree | None:
    """Retorna el `AgentWorktree` activo del agente o crea uno nuevo automáticamente si corresponde.

    Cuando `only_for_coding_roles=True`, solo crea worktrees automáticamente para roles de código
    (`coder`, `frontend`, `backend`), siempre que el proyecto tenga un repositorio Git anclado.
    """
    existing = await get_active_agent_worktree(
        session, project_id=agent.project_id, agent_id=agent.id
    )
    if existing is not None:
        return existing

    if only_for_coding_roles and agent.slug.strip().lower() not in AUTO_WORKTREE_AGENT_SLUGS:
        return None

    if project is None or not project.git_local_path:
        return None

    repo_path = Path(project.git_local_path)
    if not repo_path.exists() or not (repo_path / ".git").exists():
        return None

    wt_id = generate_uuidv7()
    short_id = wt_id[-6:]
    base_branch = project.git_default_branch or "main"
    try:
        branch_name, wt_path = await create_agent_worktree(
            repo_path=repo_path,
            sandbox_root=sandbox_root,
            project_id=project.id,
            agent_slug=agent.slug,
            short_id=short_id,
            base_branch=base_branch,
        )
    except GitWorkspaceError as exc:
        logger.warning(
            "No se pudo crear worktree automático para @%s en proyecto %s: %s",
            agent.slug,
            project.id,
            exc,
        )
        return None

    wt = AgentWorktree(
        id=wt_id,
        project_id=project.id,
        agent_id=agent.id,
        conversation_id=conversation_id,
        branch_name=branch_name,
        worktree_path=str(wt_path),
        base_branch=base_branch,
        status=WorktreeStatus.ACTIVE.value,
        files_changed_json=[],
    )
    session.add(wt)
    await session.flush()
    return wt
