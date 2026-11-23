from __future__ import annotations

from app.core.security import (
    SecretVault,
    canonical_args_sha256,
    generate_uuidv7,
    hash_password,
    redact_structure,
    verify_password,
)
from app.domain.enums import (
    AgentObservableStatus,
    RunStatus,
    can_transition_run,
    derive_agent_status,
)


def test_secret_vault_roundtrip_and_redaction() -> None:
    vault = SecretVault("clave-maestra-de-prueba")
    ciphertext = vault.encrypt("sk-1234567890abcdef")
    assert "sk-1234567890abcdef" not in ciphertext
    assert vault.decrypt(ciphertext) == "sk-1234567890abcdef"

    redacted = redact_structure(
        {
            "authorization": "Bearer supersecrettoken1234",
            "note": "usando clave sk-9999999999abcdef en prueba",
            "safe": "valor_normal",
        }
    )
    assert redacted["authorization"] == "[REDACTED]"
    assert "[REDACTED]" in redacted["note"]
    assert "sk-9999999999abcdef" not in redacted["note"]
    assert redacted["safe"] == "valor_normal"


def test_password_hashing_and_canonical_args_hash() -> None:
    hashed = hash_password("mi_clave_segura")
    assert verify_password("mi_clave_segura", hashed) is True
    assert verify_password("incorrecta", hashed) is False

    h1 = canonical_args_sha256("sandbox", "write", {"b": 2, "a": 1})
    h2 = canonical_args_sha256("sandbox", "write", {"a": 1, "b": 2})
    h3 = canonical_args_sha256("sandbox", "write", {"a": 1, "b": 3})
    assert h1 == h2
    assert h1 != h3


def test_uuidv7_is_lexicographically_ordered() -> None:
    ids = [generate_uuidv7() for _ in range(5)]
    assert len(set(ids)) == 5


def test_run_transitions_and_agent_status_derivation() -> None:
    assert can_transition_run(RunStatus.QUEUED, RunStatus.RUNNING)
    assert can_transition_run(RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL)
    assert not can_transition_run(RunStatus.COMPLETED, RunStatus.RUNNING)

    assert (
        derive_agent_status(is_enabled=False, active_run_statuses=[RunStatus.RUNNING])
        == AgentObservableStatus.DISABLED
    )
    assert (
        derive_agent_status(
            is_enabled=True,
            active_run_statuses=[RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL],
        )
        == AgentObservableStatus.AWAITING_APPROVAL
    )
    assert (
        derive_agent_status(is_enabled=True, active_run_statuses=[], last_run_failed=True)
        == AgentObservableStatus.FAILED
    )
    assert (
        derive_agent_status(is_enabled=True, active_run_statuses=[])
        == AgentObservableStatus.IDLE
    )
