"""Política de permisos para solicitudes `session/request_permission` de Gemini CLI (ACP).

Modos configurables por agente (`agent.config_json["acp_permission_mode"]`):

- `balanced` (default): auto-aprueba lecturas/búsquedas/razonamiento, ediciones dentro del
  workspace (Git worktree aislado) y comandos seguros (`git status`, `pytest`, ...).
  Pide aprobación humana para comandos de riesgo, rutas fuera del workspace o acciones
  desconocidas. Rechaza comandos críticos (`rm -rf /`, `git push --force`, ...).
- `strict`: todo lo que no sea lectura/búsqueda/razonamiento pide aprobación humana.
- `auto`: aprueba todo salvo comandos críticos.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

from app.domain.enums import RiskLevel
from app.infrastructure.llm.gemini_acp import AcpPermissionRequest
from app.tools.gateway import classify_shell_command_risk

ACP_PERMISSION_MODES = ("balanced", "strict", "auto")
DEFAULT_ACP_PERMISSION_MODE = "balanced"

_READ_ONLY_KINDS = frozenset({"read", "search", "think", "fetch"})
_FILE_MUTATION_KINDS = frozenset({"edit", "delete", "move"})


class AcpPermissionDecision(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    REJECT = "reject"


def resolve_acp_permission_mode(config_json: dict[str, Any] | None) -> str:
    raw = (config_json or {}).get("acp_permission_mode")
    if isinstance(raw, str) and raw.strip().lower() in ACP_PERMISSION_MODES:
        return raw.strip().lower()
    return DEFAULT_ACP_PERMISSION_MODE


def extract_shell_command(req: AcpPermissionRequest) -> str:
    raw = req.raw_input or {}
    for key in ("command", "cmd", "script"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list) and val:
            return " ".join(str(v) for v in val)
    return req.title.strip().strip("`")


def _paths_inside(paths: list[str], root: Path) -> bool:
    resolved_root = root.resolve()
    for raw in paths:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = resolved_root / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            return False
        if resolved != resolved_root and resolved_root not in resolved.parents:
            return False
    return True


def _mutation_paths(req: AcpPermissionRequest) -> list[str]:
    paths = list(req.locations)
    raw = req.raw_input or {}
    for key in ("file_path", "path", "absolute_path", "new_path", "destination"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            paths.append(val.strip())
    return paths


def decide_acp_permission(
    req: AcpPermissionRequest,
    *,
    workspace_root: Path,
    mode: str = DEFAULT_ACP_PERMISSION_MODE,
) -> tuple[AcpPermissionDecision, RiskLevel, str]:
    """Devuelve `(decisión, riesgo, motivo)` para una solicitud de permiso ACP."""
    kind = (req.kind or "other").lower()

    if kind == "execute":
        command = extract_shell_command(req)
        risk = classify_shell_command_risk(command)
        if risk == RiskLevel.CRITICAL:
            return AcpPermissionDecision.REJECT, risk, f"Comando crítico bloqueado: {command[:120]}"
        if mode == "auto":
            return AcpPermissionDecision.ALLOW, risk, "Modo auto"
        if mode == "balanced" and risk in (RiskLevel.LOW, RiskLevel.MEDIUM):
            return AcpPermissionDecision.ALLOW, risk, "Comando seguro"
        return (
            AcpPermissionDecision.ASK,
            RiskLevel.HIGH,
            f"Comando requiere aprobación: {command[:120]}",
        )

    if kind in _READ_ONLY_KINDS:
        return AcpPermissionDecision.ALLOW, RiskLevel.LOW, "Operación de solo lectura"

    if mode == "auto":
        return AcpPermissionDecision.ALLOW, RiskLevel.MEDIUM, "Modo auto"

    if kind in _FILE_MUTATION_KINDS and mode == "balanced":
        paths = _mutation_paths(req)
        if paths and _paths_inside(paths, workspace_root):
            return AcpPermissionDecision.ALLOW, RiskLevel.MEDIUM, "Edición dentro del workspace"
        return AcpPermissionDecision.ASK, RiskLevel.HIGH, "Edición fuera del workspace o sin ruta"

    return AcpPermissionDecision.ASK, RiskLevel.HIGH, f"Acción '{kind}' requiere aprobación"


def decide_sandbox_acp_permission(
    req: AcpPermissionRequest,
    *,
    workspace_root: Path,
) -> tuple[AcpPermissionDecision, RiskLevel, str]:
    """Política estricta de sandbox para Modo Coder: auto-aprueba dentro y rechaza fuera."""
    kind = (req.kind or "other").lower()
    paths = _mutation_paths(req)
    if paths and not _paths_inside(paths, workspace_root):
        return (
            AcpPermissionDecision.REJECT,
            RiskLevel.HIGH,
            "Ruta rechazada: apunta fuera del sandbox de la tarea",
        )

    if kind == "execute":
        command = extract_shell_command(req)
        risk = classify_shell_command_risk(command)
        if risk == RiskLevel.CRITICAL:
            return (
                AcpPermissionDecision.REJECT,
                risk,
                f"Comando crítico bloqueado: {command[:120]}",
            )
        return AcpPermissionDecision.ALLOW, risk, "Comando auto-aprobado dentro del sandbox"

    if kind in _READ_ONLY_KINDS:
        return AcpPermissionDecision.ALLOW, RiskLevel.LOW, "Lectura dentro del sandbox"

    if kind in _FILE_MUTATION_KINDS:
        if paths:
            return AcpPermissionDecision.ALLOW, RiskLevel.MEDIUM, "Edición dentro del sandbox"
        return (
            AcpPermissionDecision.REJECT,
            RiskLevel.HIGH,
            "Mutación rechazada: no especifica una ruta verificable dentro del sandbox",
        )

    if paths:
        return (
            AcpPermissionDecision.ALLOW,
            RiskLevel.MEDIUM,
            "Acción auto-aprobada dentro del sandbox",
        )
    return (
        AcpPermissionDecision.REJECT,
        RiskLevel.HIGH,
        f"Acción '{kind}' rechazada fuera del alcance verificable del sandbox",
    )
