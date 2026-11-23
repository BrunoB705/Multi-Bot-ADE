from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.models import AgentProfile, AgentRun


class ContextPacket(BaseModel):
    """Paquete explícito y acotado que un agente delega a otro sin filtrar contexto privado."""

    target_agent_slug: str = Field(min_length=2, max_length=64)
    objective: str = Field(min_length=3, max_length=2000)
    relevant_facts: list[str] = Field(default_factory=list, max_length=10)
    expected_output: str = Field(default="Resumen estructurado y evidencia.", max_length=1000)


@dataclass(slots=True)
class DelegationValidationResult:
    allowed: bool
    target_agent: AgentProfile | None = None
    reason: str = "ok"
    objective_hash: str = ""


def compute_delegation_hash(target_agent_id: str, objective: str) -> str:
    canonical = json.dumps(
        {"target": target_agent_id, "objective": objective.strip().lower()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def validate_delegation(
    session: AsyncSession,
    *,
    parent_run: AgentRun,
    packet: ContextPacket,
    max_delegation_depth: int,
    max_runs_per_turn: int,
) -> DelegationValidationResult:
    """Valida determinísticamente reglas de delegación, profundidad, ciclos y duplicados."""
    target_slug = packet.target_agent_slug.strip().lstrip("@").lower()

    target = (
        await session.execute(
            select(AgentProfile).where(
                AgentProfile.project_id == parent_run.project_id,
                AgentProfile.slug == target_slug,
            )
        )
    ).scalar_one_or_none()

    if target is None:
        return DelegationValidationResult(
            allowed=False,
            reason=f"target_not_found: no existe '@{target_slug}' en el proyecto",
        )
    if not target.is_enabled:
        return DelegationValidationResult(
            allowed=False,
            reason=f"target_disabled: '@{target_slug}' está deshabilitado",
        )
    if target.id == parent_run.agent_id:
        return DelegationValidationResult(
            allowed=False,
            reason="cycle_detected: un agente no puede delegarse una tarea a sí mismo",
        )

    # 1. Profundidad máxima
    if parent_run.depth + 1 > max_delegation_depth:
        return DelegationValidationResult(
            allowed=False,
            reason=(
                f"max_depth_exceeded: profundidad {parent_run.depth + 1} "
                f"supera el límite ({max_delegation_depth})"
            ),
        )

    # 2. Recorrido de cadena ancestral para prevención de ciclos (A -> B -> A)
    ancestor_agent_ids: set[str] = {parent_run.agent_id}
    cursor_parent_id = parent_run.parent_run_id
    hops = 0
    while cursor_parent_id and hops <= max_delegation_depth + 2:
        anc = await session.get(AgentRun, cursor_parent_id)
        if anc is None:
            break
        ancestor_agent_ids.add(anc.agent_id)
        cursor_parent_id = anc.parent_run_id
        hops += 1

    if target.id in ancestor_agent_ids:
        return DelegationValidationResult(
            allowed=False,
            reason=f"cycle_detected: '@{target_slug}' ya participa en la cadena de delegación",
        )

    # 3. Presupuesto total de corridas por turno (correlation_id)
    total_runs = (
        await session.execute(
            select(func.count(AgentRun.id)).where(
                AgentRun.correlation_id == parent_run.correlation_id
            )
        )
    ).scalar_one()
    if total_runs >= max_runs_per_turn:
        return DelegationValidationResult(
            allowed=False,
            reason=f"max_runs_per_turn_exceeded: límite de {max_runs_per_turn} corridas alcanzado",
        )

    # 4. Prevención de delegaciones duplicadas bajo el mismo padre
    obj_hash = compute_delegation_hash(target.id, packet.objective)
    siblings = (
        await session.execute(
            select(AgentRun).where(
                AgentRun.parent_run_id == parent_run.id,
                AgentRun.agent_id == target.id,
            )
        )
    ).scalars().all()
    for sib in siblings:
        if (sib.input_json or {}).get("objective_hash") == obj_hash:
            return DelegationValidationResult(
                allowed=False,
                reason=(
                    "duplicate_delegation: ya existe una subtarea idéntica "
                    "delegada a ese agente"
                ),
            )

    return DelegationValidationResult(
        allowed=True,
        target_agent=target,
        reason="ok",
        objective_hash=obj_hash,
    )
