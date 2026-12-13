from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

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
from app.tools.mcp_bridge import McpClientError, build_mcp_bridge, validate_stdio_command

router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["integrations"])


class ToolCatalogItem(BaseModel):
    tool_name: str
    action_name: str
    full_name: str
    description: str
    risk_level: str


class McpServerCreate(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,62}$")
    transport: Literal["streamable_http", "stdio"] = "streamable_http"
    url: str | None = Field(default=None, max_length=512)
    command: str | None = Field(default=None, max_length=255)
    args_json: list[str] = Field(default_factory=list)
    env_json: dict[str, str] = Field(default_factory=dict)
    env_secret_refs_json: dict[str, str] = Field(default_factory=dict)
    credential_id: str | None = None


class McpServerOut(BaseModel):
    id: str
    project_id: str | None = None
    name: str
    transport: str
    url: str | None
    command: str | None = None
    args_json: list[str] = Field(default_factory=list)
    env_json: dict[str, str] = Field(default_factory=dict)
    env_secret_refs_json: dict[str, str] = Field(default_factory=dict)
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
    settings: Settings = Depends(get_app_settings),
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
    for env_key, cred_id in (payload.env_secret_refs_json or {}).items():
        if not str(env_key).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Nombre de variable de entorno secreto inválido",
            )
        cred = await session.get(SecretCredential, cred_id)
        if not cred:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Credencial inválida para '{env_key}'",
            )

    clean_url: str | None = payload.url.strip() if payload.url else None
    clean_cmd: str | None = payload.command.strip() if payload.command else None
    if payload.transport == "streamable_http":
        if not clean_url or len(clean_url) < 4:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El transporte streamable_http requiere una URL válida",
            )
        clean_cmd = None
    else:
        if not clean_cmd:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El transporte stdio requiere un comando permitido (ej. npx, uvx, python)",
            )
        try:
            clean_cmd = validate_stdio_command(
                clean_cmd, settings.mcp_stdio_allowed_binary_set
            )
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        clean_url = None

    server = McpServerConfig(
        project_id=None,
        name=clean_name,
        transport=payload.transport,
        url=clean_url,
        command=clean_cmd,
        args_json=[str(a) for a in (payload.args_json or [])],
        env_json={str(k): str(v) for k, v in (payload.env_json or {}).items()},
        env_secret_refs_json={
            str(k): str(v) for k, v in (payload.env_secret_refs_json or {}).items()
        },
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

    merged_env: dict[str, str] = {str(k): str(v) for k, v in (server.env_json or {}).items()}
    for env_var, cred_id in (server.env_secret_refs_json or {}).items():
        cred = await session.get(SecretCredential, cred_id)
        if cred:
            merged_env[str(env_var)] = vault.decrypt(cred.encrypted_value)

    http_transport = getattr(request.app.state, "mcp_http_transport", None)
    try:
        bridge = build_mcp_bridge(
            transport=server.transport,
            url=server.url,
            command=server.command,
            args=list(server.args_json or []),
            env=merged_env,
            bearer_token=token,
            allowed_stdio_binaries=settings.mcp_stdio_allowed_binary_set,
            timeout_seconds=settings.default_tool_timeout_seconds,
            http_transport=http_transport,
        )
        tools = await bridge.list_tools()
    except (McpClientError, PermissionError, Exception) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo consultar el servidor MCP '{server.name}': {exc}",
        ) from exc
    finally:
        if "bridge" in locals():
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
