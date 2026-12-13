from __future__ import annotations

from app.orchestration.delegation import (
    ContextPacket,
    DelegationTarget,
    compute_delegation_hash,
    evaluate_delegation,
)

TARGET = DelegationTarget(id="agent-b", slug="operador", is_enabled=True)
OBJECTIVE = "Revisá los logs del último deploy"


def test_target_ausente_rechaza_por_target_not_found() -> None:
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="  @Fantasma ", objective=OBJECTIVE),
        target=None,
        parent_agent_id="agent-a",
        parent_depth=0,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=1,
        sibling_objective_hashes=[],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )

    assert result.allowed is False
    assert result.target_agent is None
    assert result.reason == "target_not_found: no existe '@fantasma' en el proyecto"


def test_target_deshabilitado_rechaza_por_target_disabled() -> None:
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="operador", objective=OBJECTIVE),
        target=DelegationTarget(id="agent-b", slug="operador", is_enabled=False),
        parent_agent_id="agent-a",
        parent_depth=0,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=1,
        sibling_objective_hashes=[],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )

    assert result.allowed is False
    assert result.target_agent is None
    assert result.reason == "target_disabled: '@operador' está deshabilitado"


def test_autodelegacion_gana_sobre_profundidad_y_cadena() -> None:
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="coordinador", objective=OBJECTIVE),
        target=DelegationTarget(id="agent-a", slug="coordinador", is_enabled=True),
        parent_agent_id="agent-a",
        parent_depth=2,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=5,
        sibling_objective_hashes=[],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )

    assert result.allowed is False
    assert result.reason == "cycle_detected: un agente no puede delegarse una tarea a sí mismo"


def test_profundidad_excedida_en_el_hijo() -> None:
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="operador", objective=OBJECTIVE),
        target=TARGET,
        parent_agent_id="agent-a",
        parent_depth=2,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=1,
        sibling_objective_hashes=[],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )

    assert result.allowed is False
    assert result.reason == "max_depth_exceeded: profundidad 3 supera el límite (2)"


def test_ciclo_por_cadena_ancestral() -> None:
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="operador", objective=OBJECTIVE),
        target=TARGET,
        parent_agent_id="agent-c",
        parent_depth=1,
        ancestor_agent_ids={"agent-a", "agent-b"},
        runs_in_turn=1,
        sibling_objective_hashes=[],
        max_delegation_depth=3,
        max_runs_per_turn=5,
    )

    assert result.allowed is False
    assert result.reason == ("cycle_detected: '@operador' ya participa en la cadena de delegación")


def test_presupuesto_de_corridas_por_turno_agotado() -> None:
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="operador", objective=OBJECTIVE),
        target=TARGET,
        parent_agent_id="agent-a",
        parent_depth=0,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=5,
        sibling_objective_hashes=[],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )

    assert result.allowed is False
    assert result.reason == "max_runs_per_turn_exceeded: límite de 5 corridas alcanzado"


def test_delegacion_duplicada_por_hash_de_objetivo() -> None:
    obj_hash = compute_delegation_hash(TARGET.id, OBJECTIVE)
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="operador", objective=OBJECTIVE),
        target=TARGET,
        parent_agent_id="agent-a",
        parent_depth=0,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=1,
        sibling_objective_hashes=["hash-de-otra-tarea", obj_hash],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )

    assert result.allowed is False
    assert result.reason == (
        "duplicate_delegation: ya existe una subtarea idéntica delegada a ese agente"
    )


def test_delegacion_permitida_con_hash_de_objetivo_estable() -> None:
    result = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="operador", objective=OBJECTIVE),
        target=TARGET,
        parent_agent_id="agent-a",
        parent_depth=0,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=1,
        sibling_objective_hashes=[],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )
    same_objective = evaluate_delegation(
        packet=ContextPacket(target_agent_slug="operador", objective=f"  {OBJECTIVE.upper()}  "),
        target=TARGET,
        parent_agent_id="agent-a",
        parent_depth=0,
        ancestor_agent_ids={"agent-a"},
        runs_in_turn=1,
        sibling_objective_hashes=["hash-de-otra-tarea"],
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )

    assert result.allowed is True
    assert result.reason == "ok"
    assert result.target_agent == TARGET
    assert result.objective_hash == compute_delegation_hash(TARGET.id, OBJECTIVE)
    assert same_objective.allowed is True
    assert same_objective.objective_hash == result.objective_hash
