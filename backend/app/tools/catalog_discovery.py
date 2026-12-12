from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Herramientas que siempre se exponen directo si están habilitadas para el agente.
# Mantener este set pequeño ahorra 1500-4000 tokens de input por turno.
DIRECT_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "conversation.reply_to_agent",
        "conversation.remember",
        "conversation.history",
        "conversation.search_messages",
        "sandbox.read_file",
        "sandbox.search_text",
        "skills.list",
        "skills.load",
        "task.list",
        "task.request_human_input",
    }
)

# Herramientas pasivas de conversación que NO deben desactivar `talker_model_id`.
PASSIVE_CONVERSATION_TOOLS: frozenset[str] = frozenset(
    {
        "conversation.invite_agent",
        "conversation.reply_to_agent",
        "conversation.remember",
        "conversation.forget_memory",
        "conversation.history",
        "conversation.search_messages",
        "skills.list",
        "skills.load",
        "library.search",
        "library.list_documents",
        "routines.list",
        "routines.schedule_once",
        "tools.search",
        "tools.describe",
        "tools.call",
    }
)

DISCOVERY_TOOL_NAMES: frozenset[str] = frozenset({"tools.search", "tools.describe", "tools.call"})

_WORD_SPLIT_RE = re.compile(r"[^a-z0-9áéíóúüñ]+", re.IGNORECASE)


def _tokenize(text: str) -> set[str]:
    return {w for w in _WORD_SPLIT_RE.split((text or "").lower()) if w}


@dataclass(slots=True)
class PreparedToolSurface:
    exposed_tools: list[dict[str, Any]]
    deferred_by_name: dict[str, dict[str, Any]]
    has_lazy_catalog: bool
    has_action_tools: bool


def _summarize_catalog_names(deferred_tools: list[dict[str, Any]]) -> str:
    groups: dict[str, list[str]] = {}
    for tool in deferred_tools:
        full_name = str(tool.get("function", {}).get("name", ""))
        if not full_name:
            continue
        ns, _, action = full_name.partition(".")
        if action:
            groups.setdefault(ns, []).append(action)
        else:
            groups.setdefault("other", []).append(full_name)
    parts = [f"{ns}.{{{', '.join(actions)}}}" for ns, actions in sorted(groups.items())]
    return "; ".join(parts)


def prepare_tool_surface(
    all_allowed_tools: list[dict[str, Any]],
    *,
    enable_lazy_catalog: bool,
    always_direct_names: set[str] | None = None,
) -> PreparedToolSurface:
    """Divide las tools permitidas en set directo + catálogo diferido (estilo OpenBot).

    - Si `enable_lazy_catalog` es False o hay <= 6 tools en total, expone todo directo.
    - Si hay tools diferidas, agrega únicamente `tools.search`, `tools.describe` y `tools.call`
      junto con la lista compacta de nombres disponibles.
    """
    all_names = [str(t.get("function", {}).get("name", "")) for t in all_allowed_tools]
    has_action_tools = any(name and name not in PASSIVE_CONVERSATION_TOOLS for name in all_names)

    if not enable_lazy_catalog or len(all_allowed_tools) <= 6:
        return PreparedToolSurface(
            exposed_tools=list(all_allowed_tools),
            deferred_by_name={},
            has_lazy_catalog=False,
            has_action_tools=has_action_tools,
        )

    direct_set = set(DIRECT_TOOL_NAMES)
    if always_direct_names:
        direct_set.update(always_direct_names)

    direct_tools: list[dict[str, Any]] = []
    deferred_tools: list[dict[str, Any]] = []
    for tool in all_allowed_tools:
        name = str(tool.get("function", {}).get("name", ""))
        if name in direct_set:
            direct_tools.append(tool)
        else:
            deferred_tools.append(tool)

    if not deferred_tools:
        return PreparedToolSurface(
            exposed_tools=direct_tools,
            deferred_by_name={},
            has_lazy_catalog=False,
            has_action_tools=has_action_tools,
        )

    catalog_summary = _summarize_catalog_names(deferred_tools)[:1200]
    meta_tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "tools.search",
                "description": (
                    "Busca herramientas adicionales permitidas por palabra clave y devuelve "
                    f"sus descripciones y parámetros. Catálogo: {catalog_summary}"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Palabras clave o nombre."},
                        "limit": {"type": "integer", "description": "Máximo de resultados (1-10)."},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "tools.describe",
                "description": "Devuelve el schema completo de hasta 10 herramientas del catálogo.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "names": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Nombres completos (ej. ['github.list_issues']).",
                        }
                    },
                    "required": ["names"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "tools.call",
                "description": (
                    "Ejecuta una herramienta del catálogo diferido por nombre exacto y argumentos "
                    "JSON. Aplica los mismos permisos, cuotas y aprobaciones humanas."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Nombre completo namespace.action.",
                        },
                        "arguments": {
                            "type": "object",
                            "description": "Argumentos JSON de la tool.",
                        },
                    },
                    "required": ["name", "arguments"],
                },
            },
        },
    ]

    deferred_by_name = {
        str(t["function"]["name"]): t
        for t in deferred_tools
        if isinstance(t.get("function"), dict) and t["function"].get("name")
    }
    return PreparedToolSurface(
        exposed_tools=[*direct_tools, *meta_tools],
        deferred_by_name=deferred_by_name,
        has_lazy_catalog=True,
        has_action_tools=has_action_tools,
    )


def search_deferred_tools(
    deferred_by_name: dict[str, dict[str, Any]],
    *,
    query: str,
    limit: int = 5,
) -> dict[str, Any]:
    """Busca herramientas diferidas por coincidencia de tokens y devuelve schemas de las top 3."""
    q = (query or "").strip().lower()
    q_tokens = _tokenize(q)
    cap = min(max(int(limit or 5), 1), 10)

    scored: list[tuple[int, str, dict[str, Any]]] = []
    for name, tool in deferred_by_name.items():
        fn = tool.get("function", {})
        desc = str(fn.get("description", ""))
        haystack = f"{name} {desc}".lower()
        score = 0
        if q and q in name.lower():
            score += 10
        if q and q in haystack:
            score += 4
        name_tokens = _tokenize(name)
        desc_tokens = _tokenize(desc)
        score += 3 * len(q_tokens & name_tokens)
        score += len(q_tokens & desc_tokens)
        if score > 0 or not q:
            scored.append((score, name, tool))

    scored.sort(key=lambda item: (-item[0], item[1]))
    top = scored[:cap]
    results: list[dict[str, Any]] = []
    for idx, (_score, name, tool) in enumerate(top):
        fn = tool.get("function", {})
        item: dict[str, Any] = {
            "name": name,
            "description": str(fn.get("description", "")),
        }
        if idx < 3:
            item["parameters"] = fn.get("parameters", {"type": "object", "properties": {}})
        results.append(item)

    return {
        "query": query,
        "matches": results,
        "note": (
            "Ejecutá cualquier herramienta encontrada usando `tools.call` con su `name` exacto."
        ),
    }


def describe_deferred_tools(
    deferred_by_name: dict[str, dict[str, Any]],
    *,
    names: list[str],
) -> dict[str, Any]:
    found: list[dict[str, Any]] = []
    missing: list[str] = []
    for raw in names[:10]:
        key = str(raw).strip()
        tool = deferred_by_name.get(key)
        if tool is None:
            missing.append(key)
            continue
        fn = tool.get("function", {})
        found.append(
            {
                "name": key,
                "description": str(fn.get("description", "")),
                "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            }
        )
    return {"tools": found, "not_found": missing}
