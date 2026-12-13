from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from pydantic import BaseModel, Field


class ContextPacket(BaseModel):
    """Paquete explícito y acotado que un agente delega a otro sin filtrar contexto privado."""

    target_agent_slug: str = Field(min_length=2, max_length=64)
    objective: str = Field(min_length=3, max_length=2000)
    relevant_facts: list[str] = Field(default_factory=list, max_length=10)
    expected_output: str = Field(default="Resumen estructurado y evidencia.", max_length=1000)


@dataclass(slots=True)
class DelegationTarget:
    """Vista mínima del agente destino: lo único que las reglas necesitan para decidir."""

    id: str
    slug: str
    is_enabled: bool


@dataclass(slots=True)
class DelegationValidationResult:
    """Decisión de delegación, con el destino solo cuando la delegación se permite."""

    allowed: bool
    target_agent: DelegationTarget | None = None
    reason: str = "ok"
    objective_hash: str = ""


def compute_delegation_hash(target_agent_id: str, objective: str) -> str:
    """Hash canónico de (destino, objetivo) para detectar delegaciones duplicadas."""
    canonical = json.dumps(
        {"target": target_agent_id, "objective": objective.strip().lower()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def evaluate_delegation(
    *,
    packet: ContextPacket,
    target: DelegationTarget | None,
    parent_agent_id: str,
    parent_depth: int,
    ancestor_agent_ids: set[str],
    runs_in_turn: int,
    sibling_objective_hashes: list[str],
    max_delegation_depth: int,
    max_runs_per_turn: int,
) -> DelegationValidationResult:
    """Aplica las reglas deterministas de delegación sobre datos ya cargados.

    El orden fija qué mensaje gana cuando más de una regla se incumple:
    1. El destino debe existir.
    2. El destino debe estar habilitado.
    3. Un agente no puede delegarse una tarea a sí mismo.
    4. La profundidad del hijo no puede superar `max_delegation_depth`.
    5. El destino no puede estar en la cadena ancestral (A -> B -> A).
    6. El turno no puede superar `max_runs_per_turn` corridas.
    7. No puede repetirse el mismo objetivo bajo el mismo padre.

    `ancestor_agent_ids` incluye al agente padre y a la cadena ancestral ya cargada; el
    presupuesto y los hashes de hermanos también llegan resueltos desde el llamador.
    """
    target_slug = packet.target_agent_slug.strip().lstrip("@").lower()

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
    if target.id == parent_agent_id:
        return DelegationValidationResult(
            allowed=False,
            reason="cycle_detected: un agente no puede delegarse una tarea a sí mismo",
        )
    if parent_depth + 1 > max_delegation_depth:
        return DelegationValidationResult(
            allowed=False,
            reason=(
                f"max_depth_exceeded: profundidad {parent_depth + 1} "
                f"supera el límite ({max_delegation_depth})"
            ),
        )
    if target.id in ancestor_agent_ids:
        return DelegationValidationResult(
            allowed=False,
            reason=f"cycle_detected: '@{target_slug}' ya participa en la cadena de delegación",
        )
    if runs_in_turn >= max_runs_per_turn:
        return DelegationValidationResult(
            allowed=False,
            reason=f"max_runs_per_turn_exceeded: límite de {max_runs_per_turn} corridas alcanzado",
        )

    objective_hash = compute_delegation_hash(target.id, packet.objective)
    for sibling_hash in sibling_objective_hashes:
        if sibling_hash == objective_hash:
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
        objective_hash=objective_hash,
    )
