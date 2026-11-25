from __future__ import annotations

import asyncio
import ipaddress
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.security import redact_text
from app.tools.github_adapter import ToolExecutionContext

POSTHOG_DEFAULT_BASE_URL = "https://app.posthog.com"


def _client(ctx: ToolExecutionContext, headers: dict[str, str] | None = None) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "headers": headers or {"User-Agent": "mb-ade-ops/0.1"},
        "timeout": ctx.settings.default_tool_timeout_seconds,
    }
    if ctx.http_transport is not None:
        kwargs["transport"] = ctx.http_transport
    return httpx.AsyncClient(**kwargs)


async def _validate_public_allowed_url(
    url: str,
    ctx: ToolExecutionContext,
    *,
    tool_label: str,
    require_https: bool = False,
) -> str:
    parsed = urlparse(url)
    allowed_schemes = ("https",) if require_https else ("http", "https")
    if parsed.scheme not in allowed_schemes or not parsed.hostname:
        expected = "https válido" if require_https else "http o https válido"
        raise ValueError(f"url debe ser {expected}")

    allowed = (ctx.constraints or {}).get("allowed_domains")
    if not isinstance(allowed, list) or not allowed:
        raise PermissionError(
            f"{tool_label} requiere allowed_domains explícitos en constraints_json"
        )

    host = parsed.hostname.lower()
    normalized = {str(d).strip().lower() for d in allowed}
    if host not in normalized:
        raise PermissionError(f"Dominio '{host}' fuera de allowed_domains permitidos")

    # Una regla de allowlist por hostname no alcanza: el nombre puede resolver a loopback,
    # a rangos privados o al propio metadata endpoint del proveedor cloud.
    if host == "localhost":
        raise PermissionError("Destino 'localhost' no permitido")
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address]
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            resolved = await asyncio.get_running_loop().getaddrinfo(host, None)
        except OSError:
            resolved = []
        addresses = [ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in resolved]
    for address in addresses:
        if not address.is_global:
            raise PermissionError(f"Destino '{host}' resuelve a una dirección no pública")
    return url


async def http_probe(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    """Consulta HTTP GET acotada a `allowed_domains` y a destinos públicos."""
    url = await _validate_public_allowed_url(
        str(args.get("url", "")).strip(),
        ctx,
        tool_label="http.probe",
        require_https=False,
    )
    async with _client(ctx) as client:
        resp = await client.get(url)
    return {
        "url": url,
        "status_code": resp.status_code,
        "body_preview": resp.text[:2000],
    }


async def http_request(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    """Ejecuta una petición HTTP acotada a `allowed_domains` (requiere aprobación humana)."""
    method = str(args.get("method", "GET") or "GET").strip().upper()
    if method not in {"GET", "POST", "PUT", "PATCH"}:
        raise ValueError("method debe ser GET, POST, PUT o PATCH")

    url = await _validate_public_allowed_url(
        str(args.get("url", "")).strip(),
        ctx,
        tool_label="http.request",
        require_https=True,
    )

    raw_headers = args.get("headers")
    headers: dict[str, str] = {"User-Agent": "mb-ade-ops/0.1"}
    if isinstance(raw_headers, dict):
        for k, v in raw_headers.items():
            key_str = str(k).strip()
            if not key_str:
                continue
            if ctx.secret_value and key_str.lower() == "authorization":
                continue
            headers[key_str] = str(v)
    if ctx.secret_value:
        headers["Authorization"] = f"Bearer {ctx.secret_value}"

    raw_body = args.get("body")
    content: bytes | None = None
    if raw_body is not None:
        body_str = str(raw_body)
        if len(body_str) > 32_768:
            raise ValueError("body supera el máximo de 32768 caracteres")
        content = body_str.encode("utf-8")

    raw_timeout = float(args.get("timeout_seconds", 10.0) or 10.0)
    timeout = min(max(raw_timeout, 1.0), ctx.settings.default_tool_timeout_seconds)

    kwargs: dict[str, Any] = {
        "headers": headers,
        "timeout": timeout,
        "follow_redirects": False,
    }
    if ctx.http_transport is not None:
        kwargs["transport"] = ctx.http_transport

    async with httpx.AsyncClient(**kwargs) as client:
        resp = await client.request(method, url, content=content)

    selected_headers = {
        k: v
        for k, v in resp.headers.items()
        if k.lower() in {"content-type", "location", "x-request-id"}
    }
    return {
        "url": url,
        "method": method,
        "status_code": resp.status_code,
        "headers": selected_headers,
        "body_preview": redact_text(resp.text[:4096]),
    }


async def posthog_query_events(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    """Consulta de solo lectura de eventos recientes en PostHog.

    El bearer del agente solo puede viajar al default fijo o a un host declarado en
    `constraints_json.allowed_domains`: el override no habilita destinos por sí mismo.
    """
    constraints = ctx.constraints or {}
    override = str(constraints.get("posthog_base_url") or "").strip().rstrip("/")
    if not override:
        base_url = POSTHOG_DEFAULT_BASE_URL
    else:
        parsed = urlparse(override)
        if parsed.scheme != "https" or not parsed.hostname:
            raise PermissionError("posthog_base_url debe ser una URL https válida")
        allowed_domains = constraints.get("allowed_domains")
        if not isinstance(allowed_domains, list) or not allowed_domains:
            raise PermissionError(
                "posthog_base_url requiere allowed_domains explícitos en constraints_json"
            )
        posthog_host = parsed.hostname.lower()
        if posthog_host not in {str(d).strip().lower() for d in allowed_domains}:
            raise PermissionError(f"Host '{posthog_host}' fuera de allowed_domains permitidos")
        base_url = override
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
    if not isinstance(allowed_zones, list) or not allowed_zones:
        raise PermissionError(
            "cloudflare.purge_cache requiere allowed_zones explícitos en constraints_json"
        )
    if zone_id not in {str(zone).strip() for zone in allowed_zones}:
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
    return {"zone_id": zone_id, "success": bool(data.get("success", False))}
