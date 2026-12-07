from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_app_settings,
    get_current_user,
    get_db_session,
    get_secret_vault,
)
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.db.models import McpServerConfig, SecretCredential, User
from app.tools.gateway import ToolGateway
from app.tools.mcp_bridge import McpClientError, McpHttpBridge

router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["integrations"])


class ToolCatalogItem(BaseModel):
    tool_name: str
    action_name: str
    full_name: str
    description: str
    risk_level: str


class McpServerCreate(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,62}$")
    transport: str = Field(default="streamable_http", max_length=32)
    url: str = Field(min_length=4, max_length=512)
    credential_id: str | None = None


class McpServerOut(BaseModel):
    id: str
    project_id: str | None = None
    name: str
    transport: str
    url: str
    credential_id: str | None
    is_enabled: bool
    created_at: datetime


@router.get("/tools/catalog", response_model=list[ToolCatalogItem])
async def get_tools_catalog(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> list[ToolCatalogItem]:
    await get_owned_project(project_id, current_user, session)
    gw = ToolGateway(settings)
    return [ToolCatalogItem.model_validate(item) for item in gw.catalog()]


@router.post(
    "/mcp-servers",
    response_model=McpServerOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_mcp_server(
    project_id: str,
    payload: McpServerCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> McpServerOut:
    await get_owned_project(project_id, current_user, session)
    clean_name = payload.name.lower().strip()
    existing = (
        await session.execute(
            select(McpServerConfig).where(McpServerConfig.name == clean_name)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un servidor MCP global llamado '{clean_name}'",
        )
    if payload.credential_id:
        cred = await session.get(SecretCredential, payload.credential_id)
        if not cred:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Credencial inválida",
            )
    server = McpServerConfig(
        project_id=None,
        name=clean_name,
        transport=payload.transport,
        url=payload.url.strip(),
        credential_id=payload.credential_id,
    )
    session.add(server)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un servidor MCP global llamado '{clean_name}'",
        ) from exc
    await session.refresh(server)
    return McpServerOut.model_validate(server, from_attributes=True)


@router.get("/mcp-servers", response_model=list[McpServerOut])
async def list_mcp_servers(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[McpServerOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(McpServerConfig).order_by(McpServerConfig.created_at.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [McpServerOut.model_validate(r, from_attributes=True) for r in rows]


@router.delete("/mcp-servers/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mcp_server(
    project_id: str,
    server_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    server = await session.get(McpServerConfig, server_id)
    if not server:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Servidor MCP no encontrado"
        )
    await session.delete(server)
    await session.commit()


@router.get("/mcp-servers/{server_id}/tools")
async def discover_mcp_server_tools(
    project_id: str,
    server_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    vault: SecretVault = Depends(get_secret_vault),
    settings: Settings = Depends(get_app_settings),
) -> list[dict[str, Any]]:
    await get_owned_project(project_id, current_user, session)
    server = await session.get(McpServerConfig, server_id)
    if not server:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Servidor MCP no encontrado"
        )
    token: str | None = None
    if server.credential_id:
        cred = await session.get(SecretCredential, server.credential_id)
        if cred:
            token = vault.decrypt(cred.encrypted_value)

    http_transport = getattr(request.app.state, "mcp_http_transport", None)
    bridge = McpHttpBridge(
        url=server.url,
        bearer_token=token,
        timeout_seconds=settings.default_tool_timeout_seconds,
        http_transport=http_transport,
    )
    try:
        tools = await bridge.list_tools()
    except (McpClientError, Exception) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo consultar el servidor MCP '{server.name}': {exc}",
        ) from exc
    finally:
        await bridge.aclose()

    return [
        {
            "tool_name": f"mcp:{server.name}",
            "action_name": t.get("name", ""),
            "full_name": f"mcp:{server.name}.{t.get('name', '')}",
            "description": t.get("description", ""),
            "input_schema": (
                t.get("inputSchema")
                if isinstance(t.get("inputSchema"), dict)
                else {"type": "object", "properties": {}}
            ),
        }
        for t in tools
        if t.get("name")
    ]
