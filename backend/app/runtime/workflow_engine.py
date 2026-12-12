from __future__ import annotations

import asyncio
import copy
import ipaddress
import re
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.files import (
    INSTRUCTION_EXTENSIONS,
    INSTRUCTIONS_DIR_NAME,
    MAX_PREVIEW_BYTES,
    _resolve_safe_file_path,
)
from app.core.security import canonical_args_sha256, generate_uuidv7
from app.domain.enums import (
    ApprovalStatus,
    BoardNoteKind,
    MessageSenderType,
    MessageType,
    RiskLevel,
    RunStatus,
    RunTriggerType,
    ToolExecutionStatus,
    WorkflowNodeRunStatus,
    WorkflowRunStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Approval,
    BoardNote,
    Conversation,
    Message,
    SecretCredential,
    ToolExecution,
    Workflow,
    WorkflowNodeRun,
    WorkflowRun,
)
from app.infrastructure.notifications.push import notify_project_owner_push
from app.infrastructure.queue.postgres_queue import enqueue_job
from app.runtime.scheduler import compute_next_run_at

_TEMPLATE_NODE_REF_RE = re.compile(r"\{\{\s*node\.([a-zA-Z0-9_-]+)\s*\}\}")
_NUMBER_TOKEN_RE = re.compile(r"-?\d+(?:[.,]\d+)?")

WORKFLOW_TEMPLATES: list[dict[str, Any]] = [
    {
        "key": "morning_brief",
        "name": "Resumen matinal",
        "description": (
            "Ideal para recibir un digest periódico (noticias, métricas o estado del repo) "
            "directo como notificación."
        ),
        "preview": {
            "nodes": [
                {"x": 16, "y": 42, "w": 52, "h": 34, "tone": "amber"},
                {"x": 92, "y": 36, "w": 68, "h": 46, "tone": "emerald"},
                {"x": 184, "y": 42, "w": 54, "h": 34, "tone": "blue"},
            ],
            "edges": [[68, 59, 92, 59], [160, 59, 184, 59]],
        },
        "graph": {
            "nodes": [
                {
                    "id": "trigger-1",
                    "type": "trigger",
                    "position": {"x": 80, "y": 170},
                    "data": {
                        "label": "Activador",
                        "triggerKind": "schedule",
                        "scheduleMode": "daily",
                        "intervalDays": 1,
                        "intervalMinutes": 1440,
                        "timeOfDay": "08:00",
                        "daysOfWeek": [1, 2, 3, 4, 5, 6, 0],
                        "cronExpression": "0 8 * * *",
                        "timezone": "UTC",
                        "inputText": "",
                        "payloadText": "Generar resumen matinal de noticias",
                    },
                },
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 450, "y": 135},
                    "data": {
                        "label": "Agente",
                        "agentId": "",
                        "modelOverride": "",
                        "providerConnectionId": "",
                        "fastMode": True,
                        "prompt": (
                            "Busca noticias del último día sobre estos temas: IA, startups. "
                            "Escribe las 5 más importantes, una línea cada una, con un enlace."
                        ),
                    },
                },
                {
                    "id": "output-1",
                    "type": "output",
                    "position": {"x": 860, "y": 165},
                    "data": {
                        "label": "Salida",
                        "outputKind": "notification",
                        "title": "Resumen matinal",
                        "template": "",
                        "conversationId": "",
                        "filePath": "reports/resumen-matinal-{{date}}.md",
                        "boardKind": "progress",
                    },
                },
            ],
            "edges": [
                {"id": "e-trigger-agent", "source": "trigger-1", "target": "agent-1"},
                {"id": "e-agent-output", "source": "agent-1", "target": "output-1"},
            ],
        },
    },
    {
        "key": "github_issues",
        "name": "Responder issues nuevos",
        "description": (
            "Útil para monitorear issues o tickets, redactar una respuesta sugerida y avisar "
            "en sala de chat y notificación en paralelo."
        ),
        "preview": {
            "nodes": [
                {"x": 16, "y": 42, "w": 48, "h": 32, "tone": "amber"},
                {"x": 84, "y": 40, "w": 62, "h": 36, "tone": "emerald"},
                {"x": 174, "y": 18, "w": 52, "h": 28, "tone": "blue"},
                {"x": 174, "y": 66, "w": 52, "h": 28, "tone": "blue"},
            ],
            "edges": [
                [64, 58, 84, 58],
                [146, 54, 174, 32],
                [146, 62, 174, 80],
            ],
        },
        "graph": {
            "nodes": [
                {
                    "id": "trigger-1",
                    "type": "trigger",
                    "position": {"x": 70, "y": 180},
                    "data": {
                        "label": "Activador",
                        "triggerKind": "schedule",
                        "scheduleMode": "interval",
                        "intervalDays": 1,
                        "intervalMinutes": 30,
                        "timeOfDay": "09:00",
                        "daysOfWeek": [1, 2, 3, 4, 5],
                        "cronExpression": "*/30 * * * *",
                        "timezone": "UTC",
                        "inputText": "",
                        "payloadText": "Revisar issues nuevos abiertos en el repositorio.",
                    },
                },
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 430, "y": 150},
                    "data": {
                        "label": "Agente",
                        "agentId": "",
                        "modelOverride": "",
                        "providerConnectionId": "",
                        "fastMode": False,
                        "prompt": (
                            "Revisa los issues nuevos pendientes del repositorio, redacta una "
                            "respuesta amable y útil para el usuario, y sugiere la etiqueta "
                            "adecuada."
                        ),
                    },
                },
                {
                    "id": "output-1",
                    "type": "output",
                    "position": {"x": 840, "y": 75},
                    "data": {
                        "label": "Salida",
                        "outputKind": "chat",
                        "title": "Issues revisados",
                        "template": "**Resumen de issues nuevos**\n\n{{input}}",
                        "conversationId": "",
                        "filePath": "reports/issues-{{date}}.md",
                        "boardKind": "progress",
                    },
                },
                {
                    "id": "output-2",
                    "type": "output",
                    "position": {"x": 840, "y": 295},
                    "data": {
                        "label": "Salida",
                        "outputKind": "notification",
                        "title": "Nuevos issues procesados",
                        "template": "",
                        "conversationId": "",
                        "filePath": "reports/issues-{{date}}.md",
                        "boardKind": "progress",
                    },
                },
            ],
            "edges": [
                {"id": "e-1", "source": "trigger-1", "target": "agent-1"},
                {"id": "e-2", "source": "agent-1", "target": "output-1"},
                {"id": "e-3", "source": "agent-1", "target": "output-2"},
            ],
        },
    },
    {
        "key": "weekly_report",
        "name": "Informe semanal",
        "description": (
            "Pensado para generar reportes periódicos que se pausan en tu Bandeja Activa "
            "hasta que apruebes guardarlos en Archivos."
        ),
        "preview": {
            "nodes": [
                {"x": 14, "y": 42, "w": 44, "h": 30, "tone": "amber"},
                {"x": 72, "y": 38, "w": 52, "h": 38, "tone": "emerald"},
                {"x": 138, "y": 42, "w": 44, "h": 30, "tone": "terracotta"},
                {"x": 196, "y": 42, "w": 46, "h": 30, "tone": "blue"},
            ],
            "edges": [
                [58, 57, 72, 57],
                [124, 57, 138, 57],
                [182, 57, 196, 57],
            ],
        },
        "graph": {
            "nodes": [
                {
                    "id": "trigger-1",
                    "type": "trigger",
                    "position": {"x": 40, "y": 175},
                    "data": {
                        "label": "Activador",
                        "triggerKind": "schedule",
                        "scheduleMode": "weekly",
                        "intervalDays": 7,
                        "intervalMinutes": 10080,
                        "timeOfDay": "16:00",
                        "daysOfWeek": [5],
                        "cronExpression": "0 16 * * 5",
                        "timezone": "UTC",
                        "inputText": "",
                        "payloadText": "Consolidar avances y métricas de la semana.",
                    },
                },
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 380, "y": 145},
                    "data": {
                        "label": "Agente",
                        "agentId": "",
                        "modelOverride": "",
                        "providerConnectionId": "",
                        "fastMode": True,
                        "prompt": (
                            "Redacta un informe semanal claro en Markdown con los logros clave, "
                            "bloqueos resueltos y próximos pasos para la semana siguiente."
                        ),
                    },
                },
                {
                    "id": "approval-1",
                    "type": "approval",
                    "position": {"x": 760, "y": 165},
                    "data": {
                        "label": "Aprobación",
                        "title": "Aprobar informe semanal",
                        "instructions": (
                            "Revisá el borrador generado antes de guardarlo y publicarlo."
                        ),
                    },
                },
                {
                    "id": "output-1",
                    "type": "output",
                    "position": {"x": 1110, "y": 165},
                    "data": {
                        "label": "Salida",
                        "outputKind": "file",
                        "title": "Informe semanal",
                        "template": "# Informe semanal ({{date}})\n\n{{input}}",
                        "conversationId": "",
                        "filePath": "reports/informe-semanal-{{date}}.md",
                        "boardKind": "progress",
                    },
                },
            ],
            "edges": [
                {"id": "e-1", "source": "trigger-1", "target": "agent-1"},
                {"id": "e-2", "source": "agent-1", "target": "approval-1"},
                {
                    "id": "e-3",
                    "source": "approval-1",
                    "sourceHandle": "approved",
                    "target": "output-1",
                },
            ],
        },
    },
    {
        "key": "price_watch",
        "name": "Vigilar un precio",
        "description": (
            "Sirve para controlar precios, cuotas o métricas y disparar una alerta solo "
            "cuando se cumple una condición."
        ),
        "preview": {
            "nodes": [
                {"x": 14, "y": 42, "w": 44, "h": 30, "tone": "amber"},
                {"x": 72, "y": 38, "w": 52, "h": 38, "tone": "emerald"},
                {"x": 138, "y": 42, "w": 44, "h": 30, "tone": "purple"},
                {"x": 196, "y": 42, "w": 46, "h": 30, "tone": "blue"},
            ],
            "edges": [
                [58, 57, 72, 57],
                [124, 57, 138, 57],
                [182, 57, 196, 57],
            ],
        },
        "graph": {
            "nodes": [
                {
                    "id": "trigger-1",
                    "type": "trigger",
                    "position": {"x": 40, "y": 175},
                    "data": {
                        "label": "Activador",
                        "triggerKind": "schedule",
                        "scheduleMode": "daily",
                        "intervalDays": 1,
                        "intervalMinutes": 1440,
                        "timeOfDay": "09:00",
                        "daysOfWeek": [1, 2, 3, 4, 5, 6, 0],
                        "cronExpression": "0 9 * * *",
                        "timezone": "UTC",
                        "inputText": "",
                        "payloadText": "Verificar precio actual del producto monitoreado.",
                    },
                },
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 380, "y": 145},
                    "data": {
                        "label": "Agente",
                        "agentId": "",
                        "modelOverride": "",
                        "providerConnectionId": "",
                        "fastMode": True,
                        "prompt": (
                            "Consulta el precio actual del producto objetivo y responde indicando "
                            "el valor numérico en la primera línea (ej. 450 USD) y el enlace."
                        ),
                    },
                },
                {
                    "id": "condition-1",
                    "type": "condition",
                    "position": {"x": 760, "y": 160},
                    "data": {
                        "label": "Condición",
                        "operator": "number_lt",
                        "value": "500",
                        "caseSensitive": False,
                    },
                },
                {
                    "id": "output-1",
                    "type": "output",
                    "position": {"x": 1110, "y": 160},
                    "data": {
                        "label": "Salida",
                        "outputKind": "notification",
                        "title": "Alerta de precio bajo",
                        "template": "",
                        "conversationId": "",
                        "filePath": "reports/precio-{{date}}.md",
                        "boardKind": "finding",
                    },
                },
            ],
            "edges": [
                {"id": "e-1", "source": "trigger-1", "target": "agent-1"},
                {"id": "e-2", "source": "agent-1", "target": "condition-1"},
                {
                    "id": "e-3",
                    "source": "condition-1",
                    "sourceHandle": "true",
                    "target": "output-1",
                },
            ],
        },
    },
    {
        "key": "social_post",
        "name": "Publicación con imagen",
        "description": (
            "A partir de una idea, dos agentes trabajan en paralelo (copy y concepto visual) "
            "y guardan el resultado en el Board."
        ),
        "preview": {
            "nodes": [
                {"x": 42, "y": 42, "w": 50, "h": 34, "tone": "blue"},
                {"x": 134, "y": 20, "w": 56, "h": 30, "tone": "purple"},
                {"x": 134, "y": 66, "w": 56, "h": 30, "tone": "magenta"},
            ],
            "edges": [
                [92, 54, 134, 35],
                [92, 64, 134, 81],
            ],
        },
        "graph": {
            "nodes": [
                {
                    "id": "trigger-1",
                    "type": "trigger",
                    "position": {"x": 70, "y": 175},
                    "data": {
                        "label": "Activador",
                        "triggerKind": "input",
                        "scheduleMode": "daily",
                        "intervalDays": 1,
                        "intervalMinutes": 1440,
                        "timeOfDay": "09:00",
                        "daysOfWeek": [1, 2, 3, 4, 5],
                        "cronExpression": "0 9 * * *",
                        "timezone": "UTC",
                        "inputText": "Lanzamos flujos visuales multi-agente en tiempo real.",
                        "payloadText": "",
                    },
                },
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 440, "y": 55},
                    "data": {
                        "label": "Agente Copy",
                        "agentId": "",
                        "modelOverride": "",
                        "providerConnectionId": "",
                        "fastMode": True,
                        "prompt": (
                            "A partir de esta idea, escribe una publicación corta y atractiva "
                            "para redes sociales (máximo 280 caracteres, con 2 hashtags):\n\n"
                            "{{input}}"
                        ),
                    },
                },
                {
                    "id": "agent-2",
                    "type": "agent",
                    "position": {"x": 440, "y": 295},
                    "data": {
                        "label": "Agente Visual",
                        "agentId": "",
                        "modelOverride": "",
                        "providerConnectionId": "",
                        "fastMode": True,
                        "prompt": (
                            "Describe un concepto visual cuadrado 1:1 y su prompt detallado de "
                            "generación de imagen para acompañar esta idea:\n\n{{input}}"
                        ),
                    },
                },
                {
                    "id": "output-1",
                    "type": "output",
                    "position": {"x": 850, "y": 175},
                    "data": {
                        "label": "Salida",
                        "outputKind": "board_note",
                        "title": "Publicación con imagen",
                        "template": (
                            "## Copy\n{{node.agent-1}}\n\n"
                            "## Concepto visual\n{{node.agent-2}}"
                        ),
                        "conversationId": "",
                        "filePath": "reports/publicacion-{{date}}.md",
                        "boardKind": "decision",
                    },
                },
            ],
            "edges": [
                {"id": "e-1", "source": "trigger-1", "target": "agent-1"},
                {"id": "e-2", "source": "trigger-1", "target": "agent-2"},
                {"id": "e-3", "source": "agent-1", "target": "output-1"},
                {"id": "e-4", "source": "agent-2", "target": "output-1"},
            ],
        },
    },
    {
        "key": "blank",
        "name": "Lienzo en blanco",
        "description": (
            "Empezá desde cero conectando activadores, agentes, condiciones, "
            "aprobaciones y notas adhesivas."
        ),
        "preview": {"nodes": [], "edges": []},
        "graph": {"nodes": [], "edges": []},
    },
]

_TEMPLATES_BY_KEY = {t["key"]: t for t in WORKFLOW_TEMPLATES}


def list_workflow_templates() -> list[dict[str, Any]]:
    """Devuelve el catálogo de plantillas iniciales para la pantalla de creación."""
    return copy.deepcopy(WORKFLOW_TEMPLATES)


def get_workflow_template(template_key: str) -> dict[str, Any] | None:
    tpl = _TEMPLATES_BY_KEY.get(template_key)
    return copy.deepcopy(tpl) if tpl else None


def build_template_graph(
    template_key: str,
    *,
    default_agent_id: str | None = None,
    default_conversation_id: str | None = None,
) -> dict[str, Any]:
    """Construye una copia del grafo de plantilla hidratando agente/sala por defecto."""
    tpl = _TEMPLATES_BY_KEY.get(template_key) or _TEMPLATES_BY_KEY["blank"]
    graph = copy.deepcopy(tpl["graph"])
    for node in graph.get("nodes", []):
        data = node.get("data")
        if not isinstance(data, dict):
            continue
        if node.get("type") == "agent" and not data.get("agentId") and default_agent_id:
            data["agentId"] = default_agent_id
        if (
            node.get("type") == "output"
            and data.get("outputKind") == "chat"
            and not data.get("conversationId")
            and default_conversation_id
        ):
            data["conversationId"] = default_conversation_id
    return graph


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _cron_from_trigger_data(data: dict[str, Any]) -> tuple[str, int, str | None, str]:
    """Traduce el nodo Activador a `(schedule_type, interval, cron, tz)`."""
    schedule_mode = str(data.get("scheduleMode") or "daily").strip().lower()
    tz_name = str(data.get("timezone") or "UTC").strip() or "UTC"
    time_of_day = str(data.get("timeOfDay") or "08:00").strip()
    hour, minute = 8, 0
    if ":" in time_of_day:
        h_part, _, m_part = time_of_day.partition(":")
        try:
            hour = max(0, min(23, int(h_part)))
            minute = max(0, min(59, int(m_part)))
        except ValueError:
            hour, minute = 8, 0

    if schedule_mode == "cron":
        raw_cron = str(data.get("cronExpression") or "0 9 * * *").strip()
        return "cron", 60, raw_cron, tz_name

    if schedule_mode == "interval":
        mins = data.get("intervalMinutes")
        try:
            interval_minutes = max(1, min(10080, int(mins if mins is not None else 60)))
        except (TypeError, ValueError):
            interval_minutes = 60
        return "interval", interval_minutes, None, tz_name

    if schedule_mode == "weekly":
        days = data.get("daysOfWeek")
        if isinstance(days, list) and days:
            clean_days = sorted({str(int(d) % 7) for d in days if isinstance(d, (int, float))})
            dow_expr = ",".join(clean_days) if clean_days else "1"
        else:
            dow_expr = "1"
        return "cron", 10080, f"{minute} {hour} * * {dow_expr}", tz_name

    # `daily` (con soporte de `intervalDays` cada N días si > 1)
    try:
        interval_days = max(1, int(data.get("intervalDays") or 1))
    except (TypeError, ValueError):
        interval_days = 1
    if interval_days == 1:
        return "cron", 1440, f"{minute} {hour} * * *", tz_name
    return "cron", interval_days * 1440, f"{minute} {hour} */{interval_days} * *", tz_name


def compute_workflow_next_run_at(
    graph_json: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> datetime | None:
    """Calcula el próximo disparo UTC si el grafo tiene un activador de programación."""
    nodes = (graph_json or {}).get("nodes") or []
    for node in nodes:
        if not isinstance(node, dict) or node.get("type") != "trigger":
            continue
        data = node.get("data") or {}
        if str(data.get("triggerKind") or "manual") != "schedule":
            continue
        sched_type, interval_mins, cron_expr, tz_name = _cron_from_trigger_data(data)
        try:
            return compute_next_run_at(
                schedule_type=sched_type,
                interval_minutes=interval_mins,
                cron_expression=cron_expr,
                timezone_name=tz_name,
                run_at=None,
                now=now,
            )
        except ValueError:
            base = _ensure_utc(now or utcnow()) or utcnow()
            return base + timedelta(minutes=max(1, interval_mins))
    return None


def render_template(
    template: str,
    *,
    input_text: str,
    node_outputs: dict[str, str],
) -> str:
    """Interpola `{{input}}`, `{{date}}`, `{{time}}` y `{{node.<id>}}` en prompts o salidas."""
    if not template:
        return ""
    now = utcnow()
    rendered = (
        template.replace("{{input}}", input_text)
        .replace("{{date}}", now.strftime("%Y-%m-%d"))
        .replace("{{time}}", now.strftime("%H:%M"))
    )

    def _replace_node_ref(match: re.Match[str]) -> str:
        ref_id = match.group(1)
        return node_outputs.get(ref_id, "")

    return _TEMPLATE_NODE_REF_RE.sub(_replace_node_ref, rendered)


def _load_linked_instruction_file(sandbox_root: Path, raw_path: str) -> tuple[str, str]:
    """Lee un archivo `.md` vinculado dentro de `sandbox_root/instrucciones/`."""
    try:
        target_path, rel_posix = _resolve_safe_file_path(sandbox_root, raw_path)
    except HTTPException as exc:
        raise ValueError(
            f"Ruta de archivo de instrucciones inválida ('{raw_path}'): {exc.detail}"
        ) from exc

    if not rel_posix.startswith(f"{INSTRUCTIONS_DIR_NAME}/"):
        raise ValueError(
            f"El archivo de instrucciones debe estar dentro de '{INSTRUCTIONS_DIR_NAME}/': "
            f"'{rel_posix}'."
        )
    if target_path.suffix.lower() not in INSTRUCTION_EXTENSIONS:
        raise ValueError(
            f"El archivo de instrucciones debe ser Markdown (.md o .markdown): '{rel_posix}'."
        )
    if not target_path.exists() or not target_path.is_file():
        raise FileNotFoundError(
            f"No se encontró el archivo de instrucciones vinculado: '{rel_posix}'."
        )

    raw_bytes = target_path.read_bytes()
    if len(raw_bytes) > MAX_PREVIEW_BYTES:
        raise ValueError(
            f"El archivo de instrucciones '{rel_posix}' supera el límite de "
            f"{MAX_PREVIEW_BYTES // 1024} KB."
        )
    if b"\x00" in raw_bytes:
        raise ValueError(
            f"El archivo de instrucciones '{rel_posix}' es binario y no se puede leer."
        )
    return rel_posix, raw_bytes.decode("utf-8")


def _extract_first_number(text: str) -> float | None:
    match = _NUMBER_TOKEN_RE.search(text or "")
    if not match:
        return None
    raw = match.group(0)
    # Normalizar coma decimal si no hay punto (ej. "420,50" -> "420.50")
    if "," in raw and "." not in raw:
        raw = raw.replace(",", ".")
    else:
        raw = raw.replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return None


def evaluate_condition(
    input_text: str,
    *,
    operator: str,
    value: str,
    case_sensitive: bool = False,
) -> bool:
    """Evalúa la regla booleana del nodo Condición sobre el texto de entrada."""
    op = (operator or "contains").strip().lower()
    src = input_text or ""
    target = value or ""

    if op == "not_empty":
        return bool(src.strip())
    if op == "number_lt":
        num_in = _extract_first_number(src)
        num_tgt = _extract_first_number(target)
        return num_in is not None and num_tgt is not None and num_in < num_tgt
    if op == "number_gt":
        num_in = _extract_first_number(src)
        num_tgt = _extract_first_number(target)
        return num_in is not None and num_tgt is not None and num_in > num_tgt
    if op == "regex":
        if not target or len(target) > 200:
            return False
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            return bool(re.search(target, src[:10000], flags=flags))
        except re.error:
            return False

    cmp_src = src if case_sensitive else src.lower()
    cmp_tgt = target if case_sensitive else target.lower()
    if op == "equals":
        return cmp_src.strip() == cmp_tgt.strip()
    if op == "not_contains":
        return cmp_tgt not in cmp_src
    # Default: `contains`
    return cmp_tgt in cmp_src


def _functional_nodes_and_edges(
    graph_json: dict[str, Any] | None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    raw_nodes = (graph_json or {}).get("nodes") or []
    raw_edges = (graph_json or {}).get("edges") or []
    nodes_by_id: dict[str, dict[str, Any]] = {}
    for n in raw_nodes:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or "").strip()
        ntype = str(n.get("type") or "").strip()
        if not nid or ntype == "note":
            continue
        nodes_by_id[nid] = n

    edges: list[dict[str, Any]] = []
    for e in raw_edges:
        if not isinstance(e, dict):
            continue
        src = str(e.get("source") or "").strip()
        tgt = str(e.get("target") or "").strip()
        if src in nodes_by_id and tgt in nodes_by_id:
            edges.append(e)
    return nodes_by_id, edges


def _topological_order(
    nodes_by_id: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
) -> list[str]:
    indegree: dict[str, int] = {nid: 0 for nid in nodes_by_id}
    adj: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        src = str(e["source"])
        tgt = str(e["target"])
        adj[src].append(tgt)
        indegree[tgt] += 1

    queue: deque[str] = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
    order: list[str] = []
    while queue:
        curr = queue.popleft()
        order.append(curr)
        for nxt in sorted(adj.get(curr, [])):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(nodes_by_id):
        raise ValueError("El flujo contiene un ciclo entre nodos")
    return order


def validate_workflow_graph(graph_json: dict[str, Any] | None) -> None:
    """Valida que el grafo tenga estructura válida (`nodes`/`edges`) y no contenga ciclos."""
    if not isinstance(graph_json, dict):
        raise ValueError("`graph_json` debe ser un objeto JSON válido.")
    raw_nodes = graph_json.get("nodes", [])
    raw_edges = graph_json.get("edges", [])
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        raise ValueError("`graph_json.nodes` y `graph_json.edges` deben ser listas.")
    nodes_by_id, edges = _functional_nodes_and_edges(graph_json)
    _topological_order(nodes_by_id, edges)


def _parse_node_resilience(data: dict[str, Any]) -> tuple[int, float, float, bool]:
    """Extrae `(max_retries, retry_delay_s, timeout_s, continue_on_error)` acotados."""
    raw_retries = data.get("maxRetries")
    try:
        max_retries = int(raw_retries) if raw_retries not in (None, "") else 0
    except (TypeError, ValueError):
        max_retries = 0
    max_retries = max(0, min(max_retries, 3))

    raw_delay = data.get("retryDelaySeconds")
    try:
        retry_delay = float(raw_delay) if raw_delay not in (None, "") else 5.0
    except (TypeError, ValueError):
        retry_delay = 5.0
    retry_delay = max(0.0, min(retry_delay, 60.0))

    raw_timeout = data.get("timeoutSeconds")
    try:
        timeout_s = float(raw_timeout) if raw_timeout not in (None, "") else 300.0
    except (TypeError, ValueError):
        timeout_s = 300.0
    timeout_s = max(0.05, min(timeout_s, 900.0))

    continue_on_error = bool(data.get("continueOnError", False))
    return max_retries, retry_delay, timeout_s, continue_on_error


def _reachable_subgraph(
    start_node_id: str,
    edges: list[dict[str, Any]],
) -> set[str]:
    adj: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        adj[str(e["source"])].append(str(e["target"]))
    visited: set[str] = {start_node_id}
    q: deque[str] = deque([start_node_id])
    while q:
        curr = q.popleft()
        for nxt in adj.get(curr, []):
            if nxt not in visited:
                visited.add(nxt)
                q.append(nxt)
    return visited


async def enqueue_workflow_run(
    session: AsyncSession,
    workflow: Workflow,
    *,
    trigger_mode: str = "manual",
    target_node_id: str | None = None,
    initial_input: str | None = None,
) -> WorkflowRun:
    """Crea un `WorkflowRun` y encola el job para ejecución asíncrona."""
    ctx: dict[str, Any] = {
        "node_outputs": {},
        "node_branches": {},
        "approval_decisions": {},
    }
    if initial_input is not None:
        ctx["initial_input"] = initial_input

    wf_run = WorkflowRun(
        id=generate_uuidv7(),
        workflow_id=workflow.id,
        project_id=workflow.project_id,
        status=WorkflowRunStatus.QUEUED.value,
        trigger_mode=trigger_mode,
        target_node_id=target_node_id,
        graph_snapshot_json=copy.deepcopy(workflow.graph_json or {}),
        context_json=ctx,
        started_at=utcnow(),
    )
    session.add(wf_run)
    await session.flush()
    await enqueue_job(
        session,
        job_type="execute_workflow_run",
        payload={"workflow_run_id": wf_run.id},
    )
    await session.flush()
    return wf_run


async def tick_due_workflows(session: AsyncSession) -> int:
    """Dispara los flujos activos cuya programación `next_run_at` haya vencido."""
    now = utcnow()
    stmt = (
        select(Workflow)
        .where(
            Workflow.is_enabled.is_(True),
            Workflow.next_run_at.is_not(None),
        )
        .order_by(Workflow.next_run_at.asc())
        .limit(50)
    )
    candidates = list((await session.execute(stmt)).scalars().all())
    triggered = 0
    for wf in candidates:
        next_at = _ensure_utc(wf.next_run_at)
        if next_at is None or next_at > now:
            continue
        await enqueue_workflow_run(session, wf, trigger_mode="schedule")
        wf.last_run_at = now
        wf.last_status = WorkflowRunStatus.QUEUED.value
        wf.next_run_at = compute_workflow_next_run_at(wf.graph_json, now=now)
        triggered += 1
    if triggered:
        await session.commit()
    return triggered


async def _emit_workflow_event(
    session: AsyncSession,
    runtime: Any,
    *,
    event_type: str,
    wf_run: WorkflowRun,
    extra: dict[str, Any] | None = None,
) -> None:
    bus = getattr(runtime, "_realtime_bus", None)
    if bus is None:
        return
    payload = {
        "event_type": event_type,
        "project_id": wf_run.project_id,
        "workflow_id": wf_run.workflow_id,
        "workflow_run_id": wf_run.id,
        "status": wf_run.status,
        **(extra or {}),
    }
    await bus.notify_in_session(session, "ade_events", payload)


async def _resolve_previous_node_outputs(
    session: AsyncSession,
    workflow_id: str,
    node_ids: list[str],
) -> dict[str, str]:
    if not node_ids:
        return {}
    stmt = (
        select(WorkflowNodeRun)
        .join(WorkflowRun, WorkflowRun.id == WorkflowNodeRun.workflow_run_id)
        .where(
            WorkflowRun.workflow_id == workflow_id,
            WorkflowNodeRun.node_id.in_(node_ids),
            WorkflowNodeRun.status == WorkflowNodeRunStatus.COMPLETED.value,
            WorkflowNodeRun.output_text.is_not(None),
        )
        .order_by(WorkflowNodeRun.finished_at.desc(), WorkflowNodeRun.created_at.desc())
        .limit(50)
    )
    rows = (await session.execute(stmt)).scalars().all()
    outputs: dict[str, str] = {}
    for row in rows:
        if row.node_id not in outputs and row.output_text is not None:
            outputs[row.node_id] = row.output_text
    return outputs


async def _get_or_create_node_run(
    session: AsyncSession,
    *,
    wf_run: WorkflowRun,
    node_id: str,
    node_type: str,
) -> WorkflowNodeRun:
    existing = (
        await session.execute(
            select(WorkflowNodeRun).where(
                WorkflowNodeRun.workflow_run_id == wf_run.id,
                WorkflowNodeRun.node_id == node_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    nr = WorkflowNodeRun(
        id=generate_uuidv7(),
        workflow_run_id=wf_run.id,
        node_id=node_id,
        node_type=node_type,
        status=WorkflowNodeRunStatus.PENDING.value,
    )
    session.add(nr)
    await session.flush()
    return nr


def _edge_matches_branch(
    edge: dict[str, Any], source_node: dict[str, Any], branch: str | None
) -> bool:
    src_type = str(source_node.get("type") or "")
    handle = str(edge.get("sourceHandle") or "").strip().lower()
    if src_type == "condition":
        expected = handle if handle in ("true", "false") else "true"
        return (branch or "true") == expected
    if src_type == "approval":
        expected = handle if handle in ("approved", "rejected") else "approved"
        return (branch or "approved") == expected
    if src_type in ("agent", "output"):
        if branch == "error":
            return handle == "error"
        return handle != "error"
    return True


async def _validate_public_webhook_url(
    url: str,
    *,
    allow_mock_http: bool = False,
) -> str:
    """Valida URL de webhook saliente contra SSRF (rechaza localhost e IPs no públicas)."""
    parsed = urlparse(url)
    allowed_schemes = ("https", "http") if allow_mock_http else ("https",)
    if parsed.scheme not in allowed_schemes or not parsed.hostname:
        expected = "https válido" if not allow_mock_http else "http/https válido"
        raise ValueError(f"La URL del webhook debe usar {expected}.")

    host = parsed.hostname.lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
        raise PermissionError("Destino 'localhost' bloqueado por seguridad SSRF.")

    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address]
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if allow_mock_http:
            addresses = []
        else:
            try:
                resolved = await asyncio.get_running_loop().getaddrinfo(host, None)
            except OSError:
                resolved = []
            addresses = [ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in resolved]

    for addr in addresses:
        if not addr.is_global:
            raise PermissionError(f"Destino '{host}' resuelve a una IP no pública (bloqueado).")
    return url


async def _execute_output_node_action(
    session: AsyncSession,
    *,
    runtime: Any,
    wf_run: WorkflowRun,
    workflow_name: str,
    nid: str,
    out_kind: str,
    title: str,
    body: str,
    data: dict[str, Any],
    input_text: str,
    node_outputs: dict[str, str],
) -> dict[str, Any]:
    """Ejecuta la acción concreta de un nodo Salida y devuelve su metadata."""
    meta: dict[str, Any] = {"output_kind": out_kind, "title": title}

    if out_kind == "notification":
        sent_count = await notify_project_owner_push(
            session,
            project_id=wf_run.project_id,
            title=title[:120],
            body=(body or title)[:240],
            data={
                "type": "workflow_notification",
                "project_id": wf_run.project_id,
                "workflow_id": wf_run.workflow_id,
                "workflow_run_id": wf_run.id,
            },
        )
        meta["push_sent"] = sent_count
        await _emit_workflow_event(
            session,
            runtime,
            event_type="workflow_notification",
            wf_run=wf_run,
            extra={"title": title, "body": (body or title)[:500]},
        )

    elif out_kind == "chat":
        conv_id = str(data.get("conversationId") or "").strip()
        conv = await session.get(Conversation, conv_id) if conv_id else None
        if conv is None or conv.project_id != wf_run.project_id:
            conv = (
                await session.execute(
                    select(Conversation)
                    .where(Conversation.project_id == wf_run.project_id)
                    .order_by(Conversation.updated_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if conv is None:
            raise ValueError(
                "No hay una sala de conversación disponible para la salida de Chat."
            )
        next_seq = (
            int(
                (
                    await session.execute(
                        select(func.coalesce(func.max(Message.sequence), 0)).where(
                            Message.conversation_id == conv.id
                        )
                    )
                ).scalar_one()
            )
            + 1
        )
        msg_content = (
            f"**{title}**\n\n{body}".strip() if title and body else (body or title)
        )
        msg = Message(
            id=generate_uuidv7(),
            conversation_id=conv.id,
            sequence=next_seq,
            sender_type=MessageSenderType.SYSTEM.value,
            sender_id=None,
            message_type=MessageType.RESULT.value,
            content=msg_content or "(sin contenido)",
            metadata_json={
                "workflow_id": wf_run.workflow_id,
                "workflow_run_id": wf_run.id,
                "workflow_node_id": nid,
            },
        )
        session.add(msg)
        conv.updated_at = utcnow()
        await session.flush()
        meta["conversation_id"] = conv.id
        meta["message_id"] = msg.id
        await _emit_workflow_event(
            session,
            runtime,
            event_type="message_created",
            wf_run=wf_run,
            extra={"conversation_id": conv.id, "message_id": msg.id},
        )

    elif out_kind == "file":
        raw_path = render_template(
            str(data.get("filePath") or "reports/flujo-{{date}}.md").strip()
            or "reports/flujo-{{date}}.md",
            input_text=input_text,
            node_outputs=node_outputs,
        )
        settings = getattr(runtime, "_settings", None)
        sandbox_root = Path(settings.sandbox_root) if settings else Path("sandbox_workspace")
        sandbox_root.mkdir(parents=True, exist_ok=True)
        target_path, rel_posix = _resolve_safe_file_path(sandbox_root, raw_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(body or title or "", encoding="utf-8")
        meta["file_path"] = rel_posix

    elif out_kind == "board_note":
        raw_kind = str(data.get("boardKind") or BoardNoteKind.PROGRESS.value).strip()
        valid_kinds = {k.value for k in BoardNoteKind}
        note_kind = raw_kind if raw_kind in valid_kinds else BoardNoteKind.PROGRESS.value
        note = BoardNote(
            id=generate_uuidv7(),
            project_id=wf_run.project_id,
            kind=note_kind,
            title=title[:200] or "Nota de flujo",
            content=body or title or "(sin contenido)",
            author_type="system",
            author_id=None,
        )
        session.add(note)
        await session.flush()
        meta["board_note_id"] = note.id

    elif out_kind == "webhook":
        raw_url = render_template(
            str(data.get("webhookUrl") or "").strip(),
            input_text=input_text,
            node_outputs=node_outputs,
        )
        if not raw_url:
            raise ValueError("El nodo Salida Webhook requiere una URL de destino.")
        tool_gw = getattr(runtime, "_tool_gateway", None)
        http_transport = getattr(tool_gw, "_http_transport", None) if tool_gw else None
        target_url = await _validate_public_webhook_url(
            raw_url,
            allow_mock_http=http_transport is not None,
        )
        headers: dict[str, str] = {"User-Agent": "mb-ade-workflow/1.0"}
        cred_id = str(data.get("webhookCredentialId") or "").strip()
        vault = getattr(runtime, "_vault", None)
        if cred_id and vault is not None:
            cred = await session.get(SecretCredential, cred_id)
            if cred is not None and cred.project_id in (None, wf_run.project_id):
                headers["Authorization"] = f"Bearer {vault.decrypt(cred.encrypted_value)}"
        payload = {
            "workflow_id": wf_run.workflow_id,
            "workflow_name": workflow_name,
            "workflow_run_id": wf_run.id,
            "node_id": nid,
            "title": title,
            "body": body,
        }
        client_kwargs: dict[str, Any] = {"timeout": 15.0}
        if http_transport is not None:
            client_kwargs["transport"] = http_transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(target_url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(
                f"Webhook saliente respondió HTTP {resp.status_code}: {resp.text[:300]}"
            )
        meta["webhook_url"] = target_url
        meta["webhook_status_code"] = resp.status_code

    else:
        raise ValueError(f"Tipo de salida no soportado: '{out_kind}'")

    return meta


def _compose_upstream_input(
    node_id: str,
    incoming_edges: dict[str, list[dict[str, Any]]],
    node_outputs: dict[str, str],
    fallback_initial: str,
) -> str:
    edges = incoming_edges.get(node_id, [])
    if not edges:
        return fallback_initial
    parts: list[str] = []
    for e in edges:
        src = str(e.get("source") or "")
        out = node_outputs.get(src)
        if out:
            parts.append(out)
    if parts:
        return "\n\n".join(parts)
    return fallback_initial


async def _pick_project_agent_for_approval(
    session: AsyncSession,
    *,
    project_id: str,
    preferred_agent_id: str | None = None,
) -> AgentProfile | None:
    if preferred_agent_id:
        ag = await session.get(AgentProfile, preferred_agent_id)
        if ag is not None and ag.project_id == project_id:
            return ag
    return (
        await session.execute(
            select(AgentProfile)
            .where(AgentProfile.project_id == project_id)
            .order_by(AgentProfile.is_enabled.desc(), AgentProfile.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _fail_workflow_run(
    session: AsyncSession,
    runtime: Any,
    wf_run: WorkflowRun,
    wf: Workflow | None,
    message: str,
) -> WorkflowRun:
    wf_run.status = WorkflowRunStatus.FAILED.value
    wf_run.error_message = message[:2000]
    wf_run.finished_at = utcnow()
    if wf is not None:
        wf.last_status = WorkflowRunStatus.FAILED.value
        wf.last_run_at = wf_run.finished_at
    await _emit_workflow_event(session, runtime, event_type="workflow_updated", wf_run=wf_run)
    await session.commit()
    return wf_run


async def execute_workflow_run(
    session: AsyncSession,
    *,
    workflow_run_id: str,
    runtime: Any,
) -> WorkflowRun | None:
    """Ejecuta o reanuda un `WorkflowRun` recorriendo el grafo DAG en orden topológico."""
    wf_run = await session.get(WorkflowRun, workflow_run_id)
    if wf_run is None:
        return None
    if wf_run.status in (
        WorkflowRunStatus.COMPLETED.value,
        WorkflowRunStatus.FAILED.value,
        WorkflowRunStatus.CANCELLED.value,
    ):
        return wf_run

    wf = await session.get(Workflow, wf_run.workflow_id)
    graph = wf_run.graph_snapshot_json or (wf.graph_json if wf else {}) or {}
    nodes_by_id, edges = _functional_nodes_and_edges(graph)
    if not nodes_by_id:
        return await _fail_workflow_run(
            session, runtime, wf_run, wf, "El flujo no tiene nodos ejecutables."
        )

    try:
        topo_order = _topological_order(nodes_by_id, edges)
    except ValueError as exc:
        return await _fail_workflow_run(session, runtime, wf_run, wf, str(exc))

    wf_run.status = WorkflowRunStatus.RUNNING.value
    if wf is not None:
        wf.last_status = WorkflowRunStatus.RUNNING.value
        wf.last_run_at = utcnow()
    await _emit_workflow_event(session, runtime, event_type="workflow_updated", wf_run=wf_run)
    await session.commit()

    ctx = copy.deepcopy(wf_run.context_json or {})
    node_outputs: dict[str, str] = dict(ctx.get("node_outputs") or {})
    node_branches: dict[str, str] = dict(ctx.get("node_branches") or {})
    approval_decisions: dict[str, dict[str, Any]] = dict(ctx.get("approval_decisions") or {})
    initial_input = str(ctx.get("initial_input") or "")

    incoming_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in edges:
        incoming_edges[str(e["target"])].append(e)

    # Modo "Ejecutar paso" (un único nodo aislado usando la salida previa de sus entradas)
    if wf_run.trigger_mode == "single_node":
        target_id = str(wf_run.target_node_id or "")
        if target_id not in nodes_by_id:
            return await _fail_workflow_run(
                session, runtime, wf_run, wf, f"Nodo '{target_id}' no encontrado en el flujo."
            )
        upstream_ids = [str(e["source"]) for e in incoming_edges.get(target_id, [])]
        prev_outputs = await _resolve_previous_node_outputs(
            session, wf_run.workflow_id, upstream_ids
        )
        for uid, val in prev_outputs.items():
            node_outputs.setdefault(uid, val)
        exec_order = [target_id]
        enforce_edge_activation = False
    elif wf_run.trigger_mode == "from_node" and wf_run.target_node_id:
        if wf_run.target_node_id not in nodes_by_id:
            return await _fail_workflow_run(
                session,
                runtime,
                wf_run,
                wf,
                f"Nodo inicial '{wf_run.target_node_id}' no encontrado.",
            )
        reachable = _reachable_subgraph(wf_run.target_node_id, edges)
        exec_order = [nid for nid in topo_order if nid in reachable]
        enforce_edge_activation = True
    else:
        exec_order = topo_order
        enforce_edge_activation = True

    active_nodes: set[str] = set()
    if enforce_edge_activation:
        if wf_run.trigger_mode == "from_node" and wf_run.target_node_id:
            active_nodes.add(wf_run.target_node_id)
        else:
            for nid in exec_order:
                if not incoming_edges.get(nid):
                    active_nodes.add(nid)

    workflow_name = wf.name if wf else "Flujo de trabajo"
    last_agent_id: str | None = None

    for nid in exec_order:
        # Refrescar estado para respetar cancelación externa
        await session.refresh(wf_run)
        if wf_run.status == WorkflowRunStatus.CANCELLED.value:
            return wf_run

        node = nodes_by_id[nid]
        ntype = str(node.get("type") or "")
        data = node.get("data") or {}
        nr = await _get_or_create_node_run(session, wf_run=wf_run, node_id=nid, node_type=ntype)

        # Si ya completó (o falló pero ya fue manejado por rama on_error/continueOnError) antes
        # de una pausa por aprobación, conservar estado y propagar ramas activas.
        if nr.status == WorkflowNodeRunStatus.COMPLETED.value or (
            nr.status == WorkflowNodeRunStatus.FAILED.value
            and node_branches.get(nid) in ("error", "ok")
        ):
            if (
                nr.status == WorkflowNodeRunStatus.COMPLETED.value
                and ntype == "agent"
                and data.get("agentId")
            ):
                last_agent_id = str(data.get("agentId"))
            if nid in node_outputs or nr.output_text is not None:
                node_outputs[nid] = node_outputs.get(nid, nr.output_text or "")
            for e in edges:
                if str(e["source"]) == nid and _edge_matches_branch(
                    e, node, node_branches.get(nid)
                ):
                    active_nodes.add(str(e["target"]))
            continue

        # Si el nodo tiene entradas pero ninguna rama activa llegó a él, marcar como `skipped`
        if enforce_edge_activation and incoming_edges.get(nid) and nid not in active_nodes:
            nr.status = WorkflowNodeRunStatus.SKIPPED.value
            nr.finished_at = utcnow()
            await session.commit()
            continue

        input_text = _compose_upstream_input(nid, incoming_edges, node_outputs, initial_input)
        nr.input_text = input_text
        nr.status = WorkflowNodeRunStatus.RUNNING.value
        nr.started_at = nr.started_at or utcnow()
        nr.error_message = None
        await session.commit()
        await _emit_workflow_event(
            session,
            runtime,
            event_type="workflow_updated",
            wf_run=wf_run,
            extra={"node_id": nid, "node_status": nr.status},
        )
        await session.commit()

        node_t0 = time.monotonic()
        attempts_used = 1
        attempts_log: list[dict[str, Any]] = []

        try:
            if ntype == "trigger":
                t_kind = str(data.get("triggerKind") or "manual")
                if t_kind == "input":
                    out_text = initial_input or str(data.get("inputText") or "").strip()
                elif t_kind == "webhook":
                    out_text = initial_input or str(data.get("payloadText") or "").strip()
                else:
                    out_text = initial_input or str(data.get("payloadText") or "").strip()
                nr.output_text = out_text
                nr.metadata_json = {
                    "trigger_kind": t_kind,
                    "duration_ms": int((time.monotonic() - node_t0) * 1000),
                }
                nr.status = WorkflowNodeRunStatus.COMPLETED.value
                nr.finished_at = utcnow()

            elif ntype == "agent":
                agent_id = str(data.get("agentId") or "").strip()
                agent = await session.get(AgentProfile, agent_id) if agent_id else None
                if agent is None or agent.project_id != wf_run.project_id:
                    raise ValueError("El nodo Agente requiere un agente válido del proyecto.")
                last_agent_id = agent.id

                raw_prompt = str(data.get("prompt") or "").strip()
                raw_instr_path = str(data.get("instructionFilePath") or "").strip()
                linked_file_rel: str | None = None
                raw_file_text = ""

                if raw_instr_path:
                    settings = getattr(runtime, "_settings", None)
                    sandbox_root = (
                        Path(settings.sandbox_root) if settings else Path("sandbox_workspace")
                    )
                    linked_file_rel, raw_file_text = _load_linked_instruction_file(
                        sandbox_root, raw_instr_path
                    )

                rendered_file = (
                    render_template(
                        raw_file_text.strip(),
                        input_text=input_text,
                        node_outputs=node_outputs,
                    )
                    if raw_file_text.strip()
                    else ""
                )
                rendered_prompt = render_template(
                    raw_prompt, input_text=input_text, node_outputs=node_outputs
                )

                if rendered_file and rendered_prompt:
                    base_instruction = (
                        f"{rendered_file}\n\nInstrucciones adicionales del paso:\n{rendered_prompt}"
                    )
                else:
                    base_instruction = rendered_file or rendered_prompt

                used_upstream_placeholder = (
                    "{{input}}" in raw_prompt
                    or "{{node." in raw_prompt
                    or "{{input}}" in raw_file_text
                    or "{{node." in raw_file_text
                )
                if input_text and not used_upstream_placeholder:
                    instruction = (
                        f"{base_instruction}\n\nEntrada del paso anterior:\n{input_text}"
                        if base_instruction
                        else input_text
                    )
                else:
                    instruction = base_instruction or input_text or "Ejecutá este paso del flujo."

                run_input: dict[str, Any] = {
                    "workflow_id": wf_run.workflow_id,
                    "workflow_run_id": wf_run.id,
                    "workflow_node_id": nid,
                    "workflow_name": workflow_name,
                    "instruction": instruction,
                    "fast_mode": bool(data.get("fastMode", True)),
                }
                if linked_file_rel:
                    run_input["instruction_file_path"] = linked_file_rel
                model_override = str(data.get("modelOverride") or "").strip()
                if model_override:
                    run_input["model_override"] = model_override
                provider_override = str(data.get("providerConnectionId") or "").strip()
                if provider_override:
                    run_input["provider_connection_override"] = provider_override

                max_retries, retry_delay_s, timeout_s, _ = _parse_node_resilience(data)
                completed_agent_run: AgentRun | None = None
                last_err: Exception | None = None

                for attempt in range(1, max_retries + 2):
                    attempts_used = attempt
                    if attempt > 1:
                        if retry_delay_s > 0:
                            await asyncio.sleep(retry_delay_s)
                        await session.refresh(wf_run)
                        if wf_run.status == WorkflowRunStatus.CANCELLED.value:
                            return wf_run
                        nr.agent_run_id = None

                    agent_run: AgentRun | None = None
                    if attempt == 1 and nr.agent_run_id:
                        agent_run = await session.get(AgentRun, nr.agent_run_id)

                    if agent_run is None:
                        agent_run = AgentRun(
                            id=generate_uuidv7(),
                            project_id=wf_run.project_id,
                            agent_id=agent.id,
                            conversation_id=None,
                            status=RunStatus.QUEUED.value,
                            trigger_type=RunTriggerType.WORKFLOW_NODE.value,
                            input_json=run_input,
                        )
                        session.add(agent_run)
                        await session.flush()
                        nr.agent_run_id = agent_run.id
                        await session.commit()

                    if agent_run.status == RunStatus.QUEUED.value:
                        try:
                            await asyncio.wait_for(
                                runtime.execute_run(session, agent_run.id),
                                timeout=timeout_s,
                            )
                        except TimeoutError:
                            await session.refresh(agent_run)
                            agent_run.status = RunStatus.FAILED.value
                            agent_run.error_message = f"Tiempo agotado tras {timeout_s:g}s"
                            agent_run.finished_at = utcnow()
                            await session.commit()
                            last_err = TimeoutError(agent_run.error_message)
                            attempts_log.append(
                                {"attempt": attempt, "error": agent_run.error_message}
                            )
                            continue
                        except Exception as run_exc:
                            await session.refresh(agent_run)
                            if agent_run.status in (
                                RunStatus.QUEUED.value,
                                RunStatus.RUNNING.value,
                            ):
                                agent_run.status = RunStatus.FAILED.value
                                agent_run.error_message = str(run_exc)[:2000]
                                agent_run.finished_at = utcnow()
                                await session.commit()
                            last_err = run_exc
                            attempts_log.append(
                                {"attempt": attempt, "error": str(run_exc)[:500]}
                            )
                            continue
                        await session.refresh(agent_run)

                    if agent_run.status in (
                        RunStatus.AWAITING_SUBRUN.value,
                        RunStatus.AWAITING_APPROVAL.value,
                        RunStatus.AWAITING_INPUT.value,
                        RunStatus.QUEUED.value,
                        RunStatus.RUNNING.value,
                    ):
                        ctx["node_outputs"] = node_outputs
                        ctx["node_branches"] = node_branches
                        wf_run.context_json = ctx
                        is_approval_wait = agent_run.status == RunStatus.AWAITING_APPROVAL.value
                        nr.status = (
                            WorkflowNodeRunStatus.AWAITING_APPROVAL.value
                            if is_approval_wait
                            else WorkflowNodeRunStatus.RUNNING.value
                        )
                        nr.metadata_json = {
                            **(nr.metadata_json or {}),
                            "paused_on_agent_run": True,
                            "agent_run_status": agent_run.status,
                            "attempts": attempts_used,
                            "attempts_log": attempts_log,
                        }
                        wf_run.status = (
                            WorkflowRunStatus.AWAITING_APPROVAL.value
                            if is_approval_wait
                            else WorkflowRunStatus.RUNNING.value
                        )
                        if wf is not None:
                            wf.last_status = wf_run.status
                        await _emit_workflow_event(
                            session, runtime, event_type="workflow_updated", wf_run=wf_run
                        )
                        await session.commit()
                        return wf_run

                    if agent_run.status == RunStatus.COMPLETED.value:
                        completed_agent_run = agent_run
                        break

                    await session.refresh(wf_run)
                    if wf_run.status == WorkflowRunStatus.CANCELLED.value:
                        return wf_run

                    err_msg = (
                        agent_run.error_message
                        or f"La ejecución del agente finalizó con estado '{agent_run.status}'."
                    )
                    last_err = RuntimeError(err_msg)
                    attempts_log.append({"attempt": attempt, "error": err_msg[:500]})

                if completed_agent_run is None:
                    raise last_err or RuntimeError("La ejecución del agente falló.")

                cp_text = (completed_agent_run.checkpoint_json or {}).get("final_text")
                out_text = str(
                    cp_text if cp_text is not None else (completed_agent_run.result_text or "")
                )
                nr.output_text = out_text
                nr.metadata_json = {
                    "agent_id": agent.id,
                    "agent_slug": agent.slug,
                    "model_id": completed_agent_run.model_id,
                    "input_tokens": completed_agent_run.input_tokens,
                    "output_tokens": completed_agent_run.output_tokens,
                    "duration_ms": int((time.monotonic() - node_t0) * 1000),
                    "attempts": attempts_used,
                    "attempts_log": attempts_log,
                    "resolved_prompt": instruction[:4000],
                    **({"instruction_file_path": linked_file_rel} if linked_file_rel else {}),
                }
                nr.status = WorkflowNodeRunStatus.COMPLETED.value
                nr.finished_at = utcnow()

            elif ntype == "condition":
                op = str(data.get("operator") or "contains")
                val = str(data.get("value") or "")
                cs = bool(data.get("caseSensitive", False))
                matched = evaluate_condition(input_text, operator=op, value=val, case_sensitive=cs)
                branch = "true" if matched else "false"
                node_branches[nid] = branch
                nr.output_text = input_text
                nr.metadata_json = {
                    "matched": matched,
                    "branch": branch,
                    "operator": op,
                    "duration_ms": int((time.monotonic() - node_t0) * 1000),
                }
                nr.status = WorkflowNodeRunStatus.COMPLETED.value
                nr.finished_at = utcnow()

            elif ntype == "approval":
                decision_info = approval_decisions.get(nid)
                if decision_info is None:
                    title = str(data.get("title") or "Aprobación requerida").strip()
                    instructions = str(data.get("instructions") or "").strip()
                    preview_text = (
                        f"{instructions}\n\n{input_text}".strip() if instructions else input_text
                    )
                    appr_agent = await _pick_project_agent_for_approval(
                        session,
                        project_id=wf_run.project_id,
                        preferred_agent_id=last_agent_id,
                    )
                    approval_id: str | None = None
                    if appr_agent is not None:
                        linked_run = AgentRun(
                            id=generate_uuidv7(),
                            project_id=wf_run.project_id,
                            agent_id=appr_agent.id,
                            conversation_id=None,
                            status=RunStatus.AWAITING_APPROVAL.value,
                            trigger_type=RunTriggerType.WORKFLOW_NODE.value,
                            input_json={
                                "workflow_id": wf_run.workflow_id,
                                "workflow_run_id": wf_run.id,
                                "workflow_node_id": nid,
                                "workflow_name": workflow_name,
                                "instruction": title,
                            },
                        )
                        session.add(linked_run)
                        await session.flush()
                        args_payload = {
                            "workflow_id": wf_run.workflow_id,
                            "workflow_name": workflow_name,
                            "workflow_run_id": wf_run.id,
                            "node_id": nid,
                            "title": title,
                            "preview": preview_text[:1200],
                        }
                        te = ToolExecution(
                            id=generate_uuidv7(),
                            project_id=wf_run.project_id,
                            run_id=linked_run.id,
                            agent_id=appr_agent.id,
                            tool_name="workflow_approval",
                            action_name="approve_step",
                            idempotency_key=f"wf:{wf_run.id}:{nid}:{generate_uuidv7()}"[:160],
                            risk_level=RiskLevel.MEDIUM.value,
                            status=ToolExecutionStatus.PENDING_APPROVAL.value,
                            redacted_args_json=args_payload,
                        )
                        session.add(te)
                        await session.flush()
                        appr = Approval(
                            id=generate_uuidv7(),
                            project_id=wf_run.project_id,
                            run_id=linked_run.id,
                            tool_execution_id=te.id,
                            agent_id=appr_agent.id,
                            tool_name="workflow_approval",
                            action_name="approve_step",
                            risk_level=RiskLevel.MEDIUM.value,
                            args_sha256=canonical_args_sha256(
                                "workflow_approval", "approve_step", args_payload
                            ),
                            redacted_args_json=args_payload,
                            status=ApprovalStatus.PENDING.value,
                        )
                        session.add(appr)
                        await session.flush()
                        approval_id = appr.id
                        nr.agent_run_id = linked_run.id
                        nr.approval_id = approval_id

                    nr.status = WorkflowNodeRunStatus.AWAITING_APPROVAL.value
                    nr.metadata_json = {"title": title, "approval_id": approval_id}
                    wf_run.status = WorkflowRunStatus.AWAITING_APPROVAL.value
                    ctx["node_outputs"] = node_outputs
                    ctx["node_branches"] = node_branches
                    ctx["approval_decisions"] = approval_decisions
                    wf_run.context_json = ctx
                    if wf is not None:
                        wf.last_status = WorkflowRunStatus.AWAITING_APPROVAL.value
                    await notify_project_owner_push(
                        session,
                        project_id=wf_run.project_id,
                        title=f"Aprobación de flujo: {workflow_name}",
                        body=title[:200],
                        data={
                            "type": "workflow_approval",
                            "project_id": wf_run.project_id,
                            "workflow_id": wf_run.workflow_id,
                            "workflow_run_id": wf_run.id,
                            "node_id": nid,
                            "approval_id": approval_id,
                        },
                    )
                    await _emit_workflow_event(
                        session,
                        runtime,
                        event_type="workflow_updated",
                        wf_run=wf_run,
                        extra={"node_id": nid, "node_status": nr.status},
                    )
                    await session.commit()
                    return wf_run

                approved = bool(decision_info.get("approved"))
                branch = "approved" if approved else "rejected"
                node_branches[nid] = branch
                nr.output_text = input_text
                nr.metadata_json = {
                    **(nr.metadata_json or {}),
                    "approved": approved,
                    "branch": branch,
                    "note": decision_info.get("note") or "",
                    "duration_ms": int((time.monotonic() - node_t0) * 1000),
                }
                nr.status = WorkflowNodeRunStatus.COMPLETED.value
                nr.finished_at = utcnow()

            elif ntype == "output":
                out_kind = str(data.get("outputKind") or "notification")
                title = render_template(
                    str(data.get("title") or workflow_name).strip() or workflow_name,
                    input_text=input_text,
                    node_outputs=node_outputs,
                )
                raw_tpl = str(data.get("template") or "").strip()
                body = (
                    render_template(raw_tpl, input_text=input_text, node_outputs=node_outputs)
                    if raw_tpl
                    else input_text
                )
                max_retries, retry_delay_s, timeout_s, _ = _parse_node_resilience(data)
                meta: dict[str, Any] | None = None
                last_out_err: Exception | None = None

                for attempt in range(1, max_retries + 2):
                    attempts_used = attempt
                    if attempt > 1:
                        if retry_delay_s > 0:
                            await asyncio.sleep(retry_delay_s)
                        await session.refresh(wf_run)
                        if wf_run.status == WorkflowRunStatus.CANCELLED.value:
                            return wf_run
                    try:
                        meta = await asyncio.wait_for(
                            _execute_output_node_action(
                                session,
                                runtime=runtime,
                                wf_run=wf_run,
                                workflow_name=workflow_name,
                                nid=nid,
                                out_kind=out_kind,
                                title=title,
                                body=body,
                                data=data,
                                input_text=input_text,
                                node_outputs=node_outputs,
                            ),
                            timeout=timeout_s,
                        )
                        break
                    except TimeoutError:
                        err_msg = f"Tiempo agotado tras {timeout_s:g}s"
                        last_out_err = TimeoutError(err_msg)
                        attempts_log.append({"attempt": attempt, "error": err_msg})
                    except Exception as out_exc:
                        last_out_err = out_exc
                        attempts_log.append({"attempt": attempt, "error": str(out_exc)[:500]})

                if meta is None:
                    raise last_out_err or RuntimeError("Falló la ejecución del nodo Salida.")

                meta["duration_ms"] = int((time.monotonic() - node_t0) * 1000)
                meta["attempts"] = attempts_used
                meta["attempts_log"] = attempts_log
                nr.output_text = body or title
                nr.metadata_json = meta
                nr.status = WorkflowNodeRunStatus.COMPLETED.value
                nr.finished_at = utcnow()

            else:
                raise ValueError(f"Tipo de nodo no soportado: '{ntype}'")

            if ntype in ("agent", "output"):
                node_branches[nid] = "ok"

            node_outputs[nid] = nr.output_text or ""
            ctx["node_outputs"] = node_outputs
            ctx["node_branches"] = node_branches
            ctx["approval_decisions"] = approval_decisions
            wf_run.context_json = ctx

            if enforce_edge_activation:
                branch_val = node_branches.get(nid)
                for e in edges:
                    if str(e["source"]) == nid and _edge_matches_branch(e, node, branch_val):
                        active_nodes.add(str(e["target"]))

            await session.commit()
            await _emit_workflow_event(
                session,
                runtime,
                event_type="workflow_updated",
                wf_run=wf_run,
                extra={"node_id": nid, "node_status": nr.status},
            )
            await session.commit()

        except Exception as exc:
            nr.status = WorkflowNodeRunStatus.FAILED.value
            nr.error_message = str(exc)[:2000]
            nr.finished_at = utcnow()
            nr.metadata_json = {
                **(nr.metadata_json or {}),
                "duration_ms": int((time.monotonic() - node_t0) * 1000),
                "attempts": attempts_used,
                "attempts_log": attempts_log,
            }

            error_edges = [
                e
                for e in edges
                if str(e["source"]) == nid
                and str(e.get("sourceHandle") or "").strip().lower() == "error"
            ]
            if enforce_edge_activation and ntype in ("agent", "output") and error_edges:
                node_branches[nid] = "error"
                node_outputs[nid] = str(exc)[:2000]
                ctx["node_outputs"] = node_outputs
                ctx["node_branches"] = node_branches
                ctx["approval_decisions"] = approval_decisions
                wf_run.context_json = ctx
                for e in error_edges:
                    active_nodes.add(str(e["target"]))
                nr.metadata_json = {
                    **(nr.metadata_json or {}),
                    "handled_by_error_branch": True,
                }
                await session.commit()
                await _emit_workflow_event(
                    session,
                    runtime,
                    event_type="workflow_updated",
                    wf_run=wf_run,
                    extra={"node_id": nid, "node_status": nr.status},
                )
                await session.commit()
                continue

            if (
                enforce_edge_activation
                and ntype in ("agent", "output")
                and bool(data.get("continueOnError", False))
            ):
                node_branches[nid] = "ok"
                node_outputs[nid] = f"[ERROR] {str(exc)[:1900]}"
                ctx["node_outputs"] = node_outputs
                ctx["node_branches"] = node_branches
                ctx["approval_decisions"] = approval_decisions
                wf_run.context_json = ctx
                for e in edges:
                    if str(e["source"]) == nid and _edge_matches_branch(e, node, "ok"):
                        active_nodes.add(str(e["target"]))
                nr.metadata_json = {
                    **(nr.metadata_json or {}),
                    "continued_on_error": True,
                }
                await session.commit()
                await _emit_workflow_event(
                    session,
                    runtime,
                    event_type="workflow_updated",
                    wf_run=wf_run,
                    extra={"node_id": nid, "node_status": nr.status},
                )
                await session.commit()
                continue

            await session.commit()
            return await _fail_workflow_run(session, runtime, wf_run, wf, str(exc))

    wf_run.status = WorkflowRunStatus.COMPLETED.value
    wf_run.finished_at = utcnow()
    if wf is not None:
        wf.last_status = WorkflowRunStatus.COMPLETED.value
        wf.last_run_at = wf_run.finished_at
    await _emit_workflow_event(session, runtime, event_type="workflow_updated", wf_run=wf_run)
    await session.commit()
    return wf_run


async def resolve_workflow_approval(
    session: AsyncSession,
    *,
    workflow_run_id: str,
    node_id: str,
    approved: bool,
    note: str | None = None,
    sync_approval: bool = True,
    decided_by_user_id: str | None = None,
) -> WorkflowRun:
    """Registra la decisión humana sobre un nodo Aprobación y re-encola el flujo."""
    wf_run = await session.get(WorkflowRun, workflow_run_id)
    if wf_run is None:
        raise ValueError("Ejecución de flujo no encontrada")

    nr = (
        await session.execute(
            select(WorkflowNodeRun).where(
                WorkflowNodeRun.workflow_run_id == workflow_run_id,
                WorkflowNodeRun.node_id == node_id,
            )
        )
    ).scalar_one_or_none()
    if nr is None:
        raise ValueError("Nodo de ejecución no encontrado")

    if nr.approval_id:
        appr = await session.get(Approval, nr.approval_id)
        if appr is not None:
            if sync_approval and appr.status == ApprovalStatus.PENDING.value:
                appr.status = (
                    ApprovalStatus.APPROVED.value if approved else ApprovalStatus.REJECTED.value
                )
                appr.decision_note = note
                appr.decided_by_user_id = decided_by_user_id
                appr.decided_at = utcnow()
            if appr.tool_execution_id:
                te = await session.get(ToolExecution, appr.tool_execution_id)
                if te is not None:
                    te.status = (
                        ToolExecutionStatus.SUCCEEDED.value
                        if approved
                        else ToolExecutionStatus.REJECTED.value
                    )
            if appr.run_id:
                linked_run = await session.get(AgentRun, appr.run_id)
                if (
                    linked_run is not None
                    and linked_run.status == RunStatus.AWAITING_APPROVAL.value
                ):
                    linked_run.status = (
                        RunStatus.COMPLETED.value if approved else RunStatus.CANCELLED.value
                    )
                    linked_run.finished_at = utcnow()

    ctx = copy.deepcopy(wf_run.context_json or {})
    decisions = dict(ctx.get("approval_decisions") or {})
    decisions[node_id] = {
        "approved": bool(approved),
        "note": note or "",
        "decided_at": utcnow().isoformat(),
    }
    ctx["approval_decisions"] = decisions
    wf_run.context_json = ctx
    wf_run.status = WorkflowRunStatus.QUEUED.value
    nr.status = WorkflowNodeRunStatus.PENDING.value

    wf = await session.get(Workflow, wf_run.workflow_id)
    if wf is not None:
        wf.last_status = WorkflowRunStatus.QUEUED.value

    await enqueue_job(
        session,
        job_type="resume_workflow_run",
        payload={"workflow_run_id": wf_run.id},
    )
    await session.flush()
    return wf_run


async def maybe_resume_workflow_after_agent_run(
    session: AsyncSession, agent_run: AgentRun
) -> None:
    """Reanuda el `WorkflowRun` si un nodo de agente pausado (`awaiting_subrun`) ya terminó."""
    if agent_run.trigger_type != RunTriggerType.WORKFLOW_NODE.value:
        return
    meta = agent_run.input_json or {}
    wf_run_id = str(meta.get("workflow_run_id") or "").strip()
    node_id = str(meta.get("workflow_node_id") or "").strip()
    if not wf_run_id or not node_id:
        return

    wf_run = await session.get(WorkflowRun, wf_run_id)
    if wf_run is None or wf_run.status not in (
        WorkflowRunStatus.RUNNING.value,
        WorkflowRunStatus.AWAITING_APPROVAL.value,
    ):
        return

    nr = (
        await session.execute(
            select(WorkflowNodeRun).where(
                WorkflowNodeRun.workflow_run_id == wf_run_id,
                WorkflowNodeRun.node_id == node_id,
            )
        )
    ).scalar_one_or_none()
    if nr is None or nr.agent_run_id != agent_run.id:
        return
    if not (nr.metadata_json or {}).get("paused_on_agent_run"):
        return
    if nr.status not in (
        WorkflowNodeRunStatus.RUNNING.value,
        WorkflowNodeRunStatus.AWAITING_APPROVAL.value,
    ):
        return

    nr.metadata_json = {**(nr.metadata_json or {}), "paused_on_agent_run": False}
    wf_run.status = WorkflowRunStatus.QUEUED.value
    await enqueue_job(
        session,
        job_type="resume_workflow_run",
        payload={"workflow_run_id": wf_run.id},
    )
    await session.flush()
