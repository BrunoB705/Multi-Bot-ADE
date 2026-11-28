from __future__ import annotations

from app.tools.catalog_discovery import (
    describe_deferred_tools,
    prepare_tool_surface,
    search_deferred_tools,
)


def _fake_tool(full_name: str, description: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": full_name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {"arg": {"type": "string"}},
                "required": ["arg"],
            },
        },
    }


def test_lazy_tool_surface_splits_direct_and_deferred_tools() -> None:
    tools = [
        _fake_tool("conversation.reply_to_agent", "Responder a un compañero"),
        _fake_tool("conversation.remember", "Guardar memoria de sala"),
        _fake_tool("conversation.history", "Leer historial"),
        _fake_tool("sandbox.read_file", "Leer archivo"),
        _fake_tool("sandbox.write_file", "Escribir archivo"),
        _fake_tool("github.list_issues", "Listar issues de GitHub"),
        _fake_tool("github.create_issue", "Crear issue en GitHub"),
        _fake_tool("cloudflare.purge_cache", "Purgar caché Cloudflare"),
    ]
    surface = prepare_tool_surface(tools, enable_lazy_catalog=True)
    exposed_names = {t["function"]["name"] for t in surface.exposed_tools}

    assert surface.has_lazy_catalog is True
    assert surface.has_action_tools is True
    assert "conversation.reply_to_agent" in exposed_names
    assert "sandbox.read_file" in exposed_names
    assert {"tools.search", "tools.describe", "tools.call"}.issubset(exposed_names)
    # Las diferidas no inflan el array `tools`
    assert "github.create_issue" not in exposed_names
    assert "cloudflare.purge_cache" not in exposed_names
    assert "github.create_issue" in surface.deferred_by_name

    # Búsqueda devuelve schemas de las mejores coincidencias
    search_res = search_deferred_tools(surface.deferred_by_name, query="github issue", limit=5)
    found_names = [m["name"] for m in search_res["matches"]]
    assert "github.list_issues" in found_names
    assert "github.create_issue" in found_names
    assert "parameters" in search_res["matches"][0]

    # Describe devuelve schema completo y reporta inexistentes
    desc_res = describe_deferred_tools(
        surface.deferred_by_name,
        names=["cloudflare.purge_cache", "inexistente.tool"],
    )
    assert [t["name"] for t in desc_res["tools"]] == ["cloudflare.purge_cache"]
    assert desc_res["not_found"] == ["inexistente.tool"]


def test_passive_conversation_tools_do_not_mark_has_action_tools() -> None:
    passive_only = [
        _fake_tool("conversation.invite_agent", "Invitar agente"),
        _fake_tool("conversation.reply_to_agent", "Responder agente"),
        _fake_tool("conversation.remember", "Guardar memoria"),
        _fake_tool("conversation.history", "Leer historial"),
    ]
    surface = prepare_tool_surface(passive_only, enable_lazy_catalog=True)
    assert surface.has_action_tools is False
