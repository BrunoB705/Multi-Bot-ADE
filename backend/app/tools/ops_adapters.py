from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

from app.tools.github_adapter import ToolExecutionContext


def _client(ctx: ToolExecutionContext, headers: dict[str, str] | None = None) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "headers": headers or {"User-Agent": "mb-ade-ops/0.1"},
        "timeout": ctx.settings.default_tool_timeout_seconds,
    }
    if ctx.http_transport is not None:
        kwargs["transport"] = ctx.http_transport
    return httpx.AsyncClient(**kwargs)


async def http_probe(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    """Consulta HTTP GET acotada exclusivamente a `constraints_json.allowed_domains`."""
    url = str(args.get("url", "")).strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("url debe ser http o https válido")

    allowed = (ctx.constraints or {}).get("allowed_domains")
    if not isinstance(allowed, list) or not allowed:
        raise PermissionError("http.probe requiere allowed_domains explícitos en constraints_json")

    host = parsed.hostname.lower()
    normalized = {str(d).strip().lower() for d in allowed}
    if host not in normalized:
        raise PermissionError(f"Dominio '{host}' fuera de allowed_domains permitidos")

    async with _client(ctx) as client:
        resp = await client.get(url)
    return {
        "url": url,
        "status_code": resp.status_code,
        "body_preview": resp.text[:2000],
    }


async def posthog_query_events(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    """Consulta de solo lectura de eventos recientes en PostHog."""
    base_url = str(
        (ctx.constraints or {}).get("posthog_base_url", "https://app.posthog.com")
    ).rstrip("/")
    ph_project_id = str(args.get("posthog_project_id", "")).strip()
    if not ph_project_id:
        raise ValueError("posthog_project_id es obligatorio")
    limit = min(max(int(args.get("limit", 10) or 10), 1), 50)
    headers = {"Accept": "application/json"}
    if ctx.secret_value:
        headers["Authorization"] = f"Bearer {ctx.secret_value}"

    async with _client(ctx, headers=headers) as client:
        resp = await client.get(
            f"{base_url}/api/projects/{ph_project_id}/events/",
            params={"limit": limit},
        )
        resp.raise_for_status()
        data = resp.json()
    results = data.get("results", []) if isinstance(data, dict) else []
    return {
        "count": len(results),
        "events": [
            {"event": ev.get("event"), "timestamp": ev.get("timestamp")}
            for ev in results
            if isinstance(ev, dict)
        ],
    }


async def cloudflare_purge_cache(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    """Purga de caché de zona Cloudflare (Riesgo Alto -> requiere aprobación humana)."""
    zone_id = str(args.get("zone_id", "")).strip()
    if not zone_id:
        raise ValueError("zone_id es obligatorio")
    allowed_zones = (ctx.constraints or {}).get("allowed_zones")
    if isinstance(allowed_zones, list) and allowed_zones and zone_id not in allowed_zones:
        raise PermissionError(f"Zona '{zone_id}' fuera de allowed_zones permitidas")

    headers = {"Content-Type": "application/json"}
    if ctx.secret_value:
        headers["Authorization"] = f"Bearer {ctx.secret_value}"
    payload = (
        {"files": args["files"]}
        if isinstance(args.get("files"), list) and args["files"]
        else {"purge_everything": True}
    )

    async with _client(ctx, headers=headers) as client:
        resp = await client.post(
            f"https://api.cloudflare.com/client/v4/zones/{zone_id}/purge_cache",
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
    return {"zone_id": zone_id, "success": bool(data.get("success", True))}
