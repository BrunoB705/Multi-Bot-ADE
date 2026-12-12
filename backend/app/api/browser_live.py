"""Endpoints para inspección y reinicio en vivo de la sesión del navegador (Playwright MCP)."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session, get_secret_vault
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.db.models import McpServerConfig, SecretCredential, User
from app.tools.mcp_bridge import McpBridge, build_mcp_bridge

router = APIRouter(prefix="/api/v1/projects/{project_id}/browser", tags=["browser"])

_URL_RE = re.compile(r"Page URL:\s*(.+)", re.IGNORECASE)
_TITLE_RE = re.compile(r"Page Title:\s*(.+)", re.IGNORECASE)


class BrowserLiveStateOut(BaseModel):
    connected: bool
    server_name: str | None = None
    url: str | None = None
    title: str | None = None
    screenshot_base64: str | None = None
    screenshot_mime: str = "image/png"
    snapshot_excerpt: str | None = None
    error: str | None = None


class BrowserResetOut(BaseModel):
    ok: bool
    message: str


async def _find_browser_mcp(session: AsyncSession, *, project_id: str) -> McpServerConfig | None:
    rows = (
        (
            await session.execute(
                select(McpServerConfig)
                .where(McpServerConfig.is_enabled.is_(True))
                .order_by(McpServerConfig.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    candidates = [
        r
        for r in rows
        if (r.project_id is None or r.project_id == project_id)
        and ("playwright" in r.name.lower() or "browser" in r.name.lower())
    ]
    return next(
        (c for c in candidates if c.project_id == project_id), candidates[0] if candidates else None
    )


async def _build_bridge(
    session: AsyncSession,
    *,
    cfg: McpServerConfig,
    vault: SecretVault,
    settings: Settings,
    request: Request,
) -> McpBridge:
    token: str | None = None
    if cfg.credential_id:
        cred = await session.get(SecretCredential, cfg.credential_id)
        if cred is not None:
            token = vault.decrypt(cred.encrypted_value)
    merged_env = {str(k): str(v) for k, v in (cfg.env_json or {}).items()}
    for env_var, cred_id in (cfg.env_secret_refs_json or {}).items():
        cred = await session.get(SecretCredential, cred_id)
        if cred is not None:
            merged_env[str(env_var)] = vault.decrypt(cred.encrypted_value)
    transport = getattr(request.app.state, "mcp_http_transport", None)
    return build_mcp_bridge(
        transport=cfg.transport,
        url=cfg.url,
        command=cfg.command,
        args=list(cfg.args_json or []),
        env=merged_env,
        bearer_token=token,
        allowed_stdio_binaries=settings.mcp_stdio_allowed_binary_set,
        timeout_seconds=min(12.0, settings.default_tool_timeout_seconds),
        http_transport=transport,
    )


def _extract_mcp_parts(result: dict[str, Any]) -> tuple[list[str], str | None, str]:
    texts: list[str] = []
    image_b64: str | None = None
    image_mime = "image/png"
    for item in result.get("content") or []:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "text" and isinstance(item.get("text"), str):
            texts.append(item["text"])
        elif itype == "image" and isinstance(item.get("data"), str) and image_b64 is None:
            image_b64 = item["data"]
            if isinstance(item.get("mimeType"), str):
                image_mime = item["mimeType"]
    return texts, image_b64, image_mime


@router.get("/state", response_model=BrowserLiveStateOut)
async def get_browser_live_state(
    project_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    vault: SecretVault = Depends(get_secret_vault),
) -> BrowserLiveStateOut:
    """Consulta snapshot y captura actual de la sesión Playwright MCP activa."""
    await get_owned_project(project_id, current_user, session)
    cfg = await _find_browser_mcp(session, project_id=project_id)
    if cfg is None:
        return BrowserLiveStateOut(
            connected=False,
            error="No hay servidor MCP de Playwright/Browser habilitado.",
        )

    bridge = await _build_bridge(session, cfg=cfg, vault=vault, settings=settings, request=request)
    try:
        try:
            tools = await bridge.list_tools()
        except Exception as exc:
            return BrowserLiveStateOut(
                connected=False,
                server_name=cfg.name,
                error=f"No se pudo conectar con {cfg.name}: {exc}",
            )

        tool_names = {str(t.get("name") or "") for t in tools}
        url: str | None = None
        title: str | None = None
        snapshot_excerpt: str | None = None
        screenshot_b64: str | None = None
        screenshot_mime = "image/png"

        if "browser_snapshot" in tool_names:
            try:
                snap_res = await bridge.call_tool("browser_snapshot", {})
                texts, _, _ = _extract_mcp_parts(snap_res)
                joined = "\n".join(texts).strip()
                if joined:
                    snapshot_excerpt = joined[:2000]
                    m_url = _URL_RE.search(joined)
                    m_title = _TITLE_RE.search(joined)
                    if m_url:
                        url = m_url.group(1).strip()
                    if m_title:
                        title = m_title.group(1).strip()
            except Exception:
                pass

        if "browser_take_screenshot" in tool_names:
            try:
                shot_res = await bridge.call_tool("browser_take_screenshot", {})
                _, screenshot_b64, screenshot_mime = _extract_mcp_parts(shot_res)
            except Exception:
                pass

        return BrowserLiveStateOut(
            connected=True,
            server_name=cfg.name,
            url=url,
            title=title,
            screenshot_base64=screenshot_b64,
            screenshot_mime=screenshot_mime,
            snapshot_excerpt=snapshot_excerpt,
        )
    finally:
        await bridge.aclose()


@router.post("/reset", response_model=BrowserResetOut)
async def reset_browser_session(
    project_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    vault: SecretVault = Depends(get_secret_vault),
) -> BrowserResetOut:
    """Cierra/reinicia la sesión actual del navegador en Playwright MCP."""
    await get_owned_project(project_id, current_user, session)
    cfg = await _find_browser_mcp(session, project_id=project_id)
    if cfg is None:
        return BrowserResetOut(ok=False, message="No hay servidor MCP Playwright configurado.")

    bridge = await _build_bridge(session, cfg=cfg, vault=vault, settings=settings, request=request)
    try:
        await bridge.call_tool("browser_close", {})
        return BrowserResetOut(ok=True, message=f"Sesión reiniciada en {cfg.name}.")
    except Exception as exc:
        return BrowserResetOut(ok=False, message=f"No se pudo reiniciar la sesión: {exc}")
    finally:
        await bridge.aclose()
