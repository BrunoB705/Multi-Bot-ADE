from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.models import AgentProfile, AgentRun
from app.orchestration.delegation import (
    ContextPacket,
    DelegationTarget,
    DelegationValidationResult,
    evaluate_delegation,
)


async def validate_delegation(
    session: AsyncSession,
    *,
    parent_run: AgentRun,
    packet: ContextPacket,
    max_delegation_depth: int,
    max_runs_per_turn: int,
) -> DelegationValidationResult:
    """Carga desde la base el estado de la delegación y deja la decisión a las reglas puras."""
    target_slug = packet.target_agent_slug.strip().lstrip("@").lower()
    profile_result = await session.execute(
        select(AgentProfile).where(
            AgentProfile.project_id == parent_run.project_id,
            AgentProfile.slug == target_slug,
        )
    )
    profile = profile_result.scalar_one_or_none()
    target = (
        None
        if profile is None
        else DelegationTarget(id=profile.id, slug=profile.slug, is_enabled=profile.is_enabled)
    )

    ancestor_agent_ids: set[str] = {parent_run.agent_id}
    runs_in_turn = 0
    sibling_objective_hashes: list[str] = []

    # Un destino ausente o deshabilitado se rechaza sin cargar cadena, presupuesto ni duplicados.
    if target is not None and target.is_enabled:
        cursor_parent_id = parent_run.parent_run_id
        hops = 0
        while cursor_parent_id and hops <= max_delegation_depth + 2:
            ancestor = await session.get(AgentRun, cursor_parent_id)
            if ancestor is None:
                break
            ancestor_agent_ids.add(ancestor.agent_id)
            cursor_parent_id = ancestor.parent_run_id
            hops += 1

        runs_result = await session.execute(
            select(func.count(AgentRun.id)).where(
                AgentRun.correlation_id == parent_run.correlation_id
            )
        )
        runs_in_turn = int(runs_result.scalar_one())

        siblings_result = await session.execute(
            select(AgentRun).where(
                AgentRun.parent_run_id == parent_run.id,
                AgentRun.agent_id == target.id,
            )
        )
        for sibling in siblings_result.scalars().all():
            sibling_hash = (sibling.input_json or {}).get("objective_hash")
            if isinstance(sibling_hash, str):
                sibling_objective_hashes.append(sibling_hash)

    return evaluate_delegation(
        packet=packet,
        target=target,
        parent_agent_id=parent_run.agent_id,
        parent_depth=parent_run.depth,
        ancestor_agent_ids=ancestor_agent_ids,
        runs_in_turn=runs_in_turn,
        sibling_objective_hashes=sibling_objective_hashes,
        max_delegation_depth=max_delegation_depth,
        max_runs_per_turn=max_runs_per_turn,
    )
