from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session, get_secret_vault
from app.core.config import Settings
from app.core.network import resolve_container_url_for_host
from app.core.security import SecretVault
from app.domain.enums import (
    ANTIGRAVITY_ACP_PROVIDER_TYPE,
    CLAUDE_CODE_CLI_PROVIDER_TYPE,
    CODEX_CLI_PROVIDER_TYPE,
    GEMINI_ACP_PROVIDER_TYPE,
    ProjectResponseStyle,
)
from app.infrastructure.db.models import Project, ProviderConnection, SecretCredential, User
from app.infrastructure.llm.gemini_acp import list_antigravity_cli_models

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = ""
    response_style: ProjectResponseStyle = ProjectResponseStyle.WARM


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = None
    status: str | None = None
    turn_director_provider_connection_id: str | None = None
    turn_director_model_id: str | None = Field(default=None, max_length=160)
    response_style: ProjectResponseStyle | None = None


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    status: str
    turn_director_provider_connection_id: str | None = None
    turn_director_model_id: str | None = None
    response_style: str = ProjectResponseStyle.WARM.value
    git_repo_url: str | None = None
    git_default_branch: str = "main"
    git_local_path: str | None = None
    created_at: datetime
    updated_at: datetime


class SecretCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="api_key", max_length=64)
    value: str = Field(min_length=1)


class SecretOut(BaseModel):
    id: str
    project_id: str | None = None
    name: str
    kind: str
    created_at: datetime


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider_type: str = Field(default="openai_compatible", max_length=64)
    base_url: str = Field(default="", max_length=512)
    credential_id: str | None = None


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    provider_type: str | None = Field(default=None, max_length=64)
    base_url: str | None = Field(default=None, max_length=512)
    credential_id: str | None = None
    is_enabled: bool | None = None


class ProviderOut(BaseModel):
    id: str
    project_id: str | None = None
    name: str
    provider_type: str
    base_url: str
    credential_id: str | None
    is_enabled: bool


class ProviderModelOut(BaseModel):
    id: str
    owned_by: str | None = None


class LocalProviderDiscoveryOut(BaseModel):
    name: str
    provider_type: str
    base_url: str
    models: list[str]
    reachable: bool
    source: str


_GEMINI_ACP_MODELS: tuple[ProviderModelOut, ...] = (
    ProviderModelOut(id="auto", owned_by="google-gemini-cli"),
    ProviderModelOut(id="gemini-2.5-pro", owned_by="google-gemini-cli"),
    ProviderModelOut(id="gemini-2.5-flash", owned_by="google-gemini-cli"),
    ProviderModelOut(id="gemini-2.5-flash-lite", owned_by="google-gemini-cli"),
)

_CLAUDE_CODE_MODELS: tuple[ProviderModelOut, ...] = (
    ProviderModelOut(id="sonnet", owned_by="anthropic-claude-code"),
    ProviderModelOut(id="opus", owned_by="anthropic-claude-code"),
    ProviderModelOut(id="haiku", owned_by="anthropic-claude-code"),
    ProviderModelOut(id="claude-sonnet-4-5", owned_by="anthropic-claude-code"),
    ProviderModelOut(id="claude-opus-4-1", owned_by="anthropic-claude-code"),
)

_CODEX_CLI_MODELS: tuple[ProviderModelOut, ...] = (
    ProviderModelOut(id="gpt-5-codex", owned_by="openai-codex-cli"),
    ProviderModelOut(id="gpt-5", owned_by="openai-codex-cli"),
    ProviderModelOut(id="o4-mini", owned_by="openai-codex-cli"),
    ProviderModelOut(id="o3", owned_by="openai-codex-cli"),
)


async def get_owned_project(
    project_id: str,
    current_user: User,
    session: AsyncSession,
) -> Project:
    project = await session.get(Project, project_id)
    if not project or project.owner_user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proyecto no encontrado")
    return project


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectOut:
    project = Project(
        owner_user_id=current_user.id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        response_style=payload.response_style.value,
    )
    session.add(project)
    await session.commit()
    await session.refresh(project)
    return ProjectOut.model_validate(project, from_attributes=True)


@router.get("", response_model=list[ProjectOut])
async def list_projects(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ProjectOut]:
    stmt = (
        select(Project)
        .where(Project.owner_user_id == current_user.id)
        .order_by(Project.created_at.desc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [ProjectOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectOut:
    project = await get_owned_project(project_id, current_user, session)
    return ProjectOut.model_validate(project, from_attributes=True)


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: str,
    payload: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectOut:
    project = await get_owned_project(project_id, current_user, session)
    if payload.name is not None:
        project.name = payload.name.strip()
    if payload.description is not None:
        project.description = payload.description.strip()
    if payload.status is not None:
        project.status = payload.status
    if "turn_director_provider_connection_id" in payload.model_fields_set:
        prov_id = (payload.turn_director_provider_connection_id or "").strip() or None
        if prov_id is not None:
            provider = await session.get(ProviderConnection, prov_id)
            if provider is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="El proveedor del Director de Turnos no existe",
                )
        project.turn_director_provider_connection_id = prov_id
    if "turn_director_model_id" in payload.model_fields_set:
        model_id = (payload.turn_director_model_id or "").strip() or None
        project.turn_director_model_id = model_id
    if payload.response_style is not None:
        project.response_style = payload.response_style.value
    await session.commit()
    await session.refresh(project)
    return ProjectOut.model_validate(project, from_attributes=True)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    project = await get_owned_project(project_id, current_user, session)
    await session.delete(project)
    await session.commit()


@router.post(
    "/{project_id}/secrets",
    response_model=SecretOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_secret(
    project_id: str,
    payload: SecretCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    vault: SecretVault = Depends(get_secret_vault),
) -> SecretOut:
    await get_owned_project(project_id, current_user, session)
    clean_name = payload.name.strip()
    existing = (
        await session.execute(select(SecretCredential).where(SecretCredential.name == clean_name))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una credencial global con ese nombre",
        )
    secret = SecretCredential(
        project_id=None,
        name=clean_name,
        kind=payload.kind,
        encrypted_value=vault.encrypt(payload.value),
    )
    session.add(secret)
    await session.commit()
    await session.refresh(secret)
    return SecretOut.model_validate(secret, from_attributes=True)


@router.get("/{project_id}/secrets", response_model=list[SecretOut])
async def list_secrets(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[SecretOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(SecretCredential).order_by(SecretCredential.created_at.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [SecretOut.model_validate(r, from_attributes=True) for r in rows]


@router.delete("/{project_id}/secrets/{secret_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_secret(
    project_id: str,
    secret_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    secret = await session.get(SecretCredential, secret_id)
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Credencial no encontrada"
        )
    await session.delete(secret)
    await session.commit()


@router.post(
    "/{project_id}/providers",
    response_model=ProviderOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_provider(
    project_id: str,
    payload: ProviderCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProviderOut:
    await get_owned_project(project_id, current_user, session)
    if payload.credential_id:
        cred = await session.get(SecretCredential, payload.credential_id)
        if not cred:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Credencial inválida",
            )
    clean_name = payload.name.strip()
    existing = (
        await session.execute(
            select(ProviderConnection).where(ProviderConnection.name == clean_name)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un proveedor global llamado '{clean_name}'",
        )
    clean_base_url = payload.base_url.strip()
    if payload.provider_type == GEMINI_ACP_PROVIDER_TYPE:
        if not clean_base_url:
            clean_base_url = "acp://gemini-cli"
    elif payload.provider_type == ANTIGRAVITY_ACP_PROVIDER_TYPE:
        if not clean_base_url:
            clean_base_url = "acp://antigravity-cli"
    elif payload.provider_type == CLAUDE_CODE_CLI_PROVIDER_TYPE:
        if not clean_base_url:
            clean_base_url = "cli://claude-code"
    elif payload.provider_type == CODEX_CLI_PROVIDER_TYPE:
        if not clean_base_url:
            clean_base_url = "cli://codex"
    elif not clean_base_url:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="El campo base_url es obligatorio para este proveedor",
        )
    provider = ProviderConnection(
        project_id=None,
        name=clean_name,
        provider_type=payload.provider_type,
        base_url=clean_base_url,
        credential_id=payload.credential_id,
    )
    session.add(provider)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un proveedor con ese nombre",
        ) from exc
    await session.refresh(provider)
    return ProviderOut.model_validate(provider, from_attributes=True)


@router.get("/{project_id}/providers", response_model=list[ProviderOut])
async def list_providers(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ProviderOut]:
    await get_owned_project(project_id, current_user, session)
    stmt = select(ProviderConnection).order_by(ProviderConnection.created_at.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [ProviderOut.model_validate(r, from_attributes=True) for r in rows]


@router.patch("/{project_id}/providers/{provider_id}", response_model=ProviderOut)
async def update_provider(
    project_id: str,
    provider_id: str,
    payload: ProviderUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ProviderOut:
    await get_owned_project(project_id, current_user, session)
    provider = await session.get(ProviderConnection, provider_id)
    if not provider:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proveedor no encontrado")
    if payload.name is not None:
        provider.name = payload.name.strip()
    if payload.provider_type is not None:
        provider.provider_type = payload.provider_type.strip()
    if payload.base_url is not None:
        provider.base_url = payload.base_url.strip()
    if "credential_id" in payload.model_fields_set:
        cred_id = (payload.credential_id or "").strip() or None
        if cred_id is not None:
            cred = await session.get(SecretCredential, cred_id)
            if not cred:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Credencial inválida",
                )
        provider.credential_id = cred_id
    if payload.is_enabled is not None:
        provider.is_enabled = payload.is_enabled
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un proveedor con ese nombre en el proyecto",
        ) from exc
    await session.refresh(provider)
    return ProviderOut.model_validate(provider, from_attributes=True)


@router.delete("/{project_id}/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(
    project_id: str,
    provider_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    provider = await session.get(ProviderConnection, provider_id)
    if not provider:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proveedor no encontrado")
    await session.delete(provider)
    await session.commit()


@router.get(
    "/{project_id}/providers/{provider_id}/models",
    response_model=list[ProviderModelOut],
)
async def list_provider_models(
    project_id: str,
    provider_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    vault: SecretVault = Depends(get_secret_vault),
    settings: Settings = Depends(get_app_settings),
) -> list[ProviderModelOut]:
    """Consulta el endpoint /models del proveedor usando el secreto cifrado en servidor."""
    await get_owned_project(project_id, current_user, session)
    provider = await session.get(ProviderConnection, provider_id)
    if not provider:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proveedor no encontrado")

    if provider.provider_type == GEMINI_ACP_PROVIDER_TYPE:
        return list(_GEMINI_ACP_MODELS)
    if provider.provider_type == CLAUDE_CODE_CLI_PROVIDER_TYPE:
        return list(_CLAUDE_CODE_MODELS)
    if provider.provider_type == CODEX_CLI_PROVIDER_TYPE:
        return list(_CODEX_CLI_MODELS)
    if provider.provider_type == ANTIGRAVITY_ACP_PROVIDER_TYPE:
        agy_models = await list_antigravity_cli_models(settings.antigravity_cli_binary or None)
        return [
            ProviderModelOut(id=model_id, owned_by="antigravity-cli")
            for model_id, _label in agy_models
        ]

    headers = {"Accept": "application/json"}
    if provider.credential_id:
        cred = await session.get(SecretCredential, provider.credential_id)
        if cred:
            api_key = vault.decrypt(cred.encrypted_value)
            headers["Authorization"] = f"Bearer {api_key}"

    resolved_base = resolve_container_url_for_host(provider.base_url).rstrip("/")
    url = f"{resolved_base}/models"
    transport = getattr(request.app.state, "provider_http_transport", None)
    client_kwargs: dict[str, Any] = {"timeout": 10.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudieron listar modelos desde {url}: {exc}",
        ) from exc

    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        raw_items = payload.get("data") or payload.get("models") or []
    else:
        raw_items = []
    models: list[ProviderModelOut] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        if isinstance(item, str) and item.strip():
            mid = item.strip()
            if mid not in seen_ids:
                seen_ids.add(mid)
                models.append(ProviderModelOut(id=mid, owned_by=None))
        elif isinstance(item, dict) and item.get("id"):
            mid = str(item["id"]).strip()
            if mid and mid not in seen_ids:
                seen_ids.add(mid)
                models.append(
                    ProviderModelOut(
                        id=mid,
                        owned_by=str(item["owned_by"]) if item.get("owned_by") else None,
                    )
                )
    models.sort(key=lambda m: m.id.lower())
    return models


@router.get(
    "/{project_id}/providers/discover-local",
    response_model=list[LocalProviderDiscoveryOut],
)
async def discover_local_providers(
    project_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> list[LocalProviderDiscoveryOut]:
    """Detecta servidores locales Ollama y LM Studio alcanzables y lista sus modelos."""
    await get_owned_project(project_id, current_user, session)
    hosts = [h.strip() for h in settings.local_discovery_hosts.split(",") if h.strip()]
    if not hosts:
        hosts = ["127.0.0.1"]
    transport = getattr(request.app.state, "provider_http_transport", None)
    timeout = max(0.3, float(settings.local_discovery_timeout_seconds))

    async def _probe_ollama(
        client: httpx.AsyncClient, host: str
    ) -> LocalProviderDiscoveryOut | None:
        url = f"http://{host}:11434/api/tags"
        try:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            data = resp.json()
            raw_models = data.get("models") if isinstance(data, dict) else []
            names = [
                str(item["name"]).strip()
                for item in (raw_models or [])
                if isinstance(item, dict) and item.get("name")
            ]
            return LocalProviderDiscoveryOut(
                name=f"Ollama ({host})",
                provider_type="openai_compatible",
                base_url=f"http://{host}:11434/v1",
                models=sorted(set(names)),
                reachable=True,
                source="ollama",
            )
        except Exception:
            return None

    async def _probe_lmstudio(
        client: httpx.AsyncClient, host: str
    ) -> LocalProviderDiscoveryOut | None:
        url = f"http://{host}:1234/v1/models"
        try:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            data = resp.json()
            raw_models = data.get("data") if isinstance(data, dict) else []
            names = [
                str(item["id"]).strip()
                for item in (raw_models or [])
                if isinstance(item, dict) and item.get("id")
            ]
            return LocalProviderDiscoveryOut(
                name=f"LM Studio ({host})",
                provider_type="openai_compatible",
                base_url=f"http://{host}:1234/v1",
                models=sorted(set(names)),
                reachable=True,
                source="lmstudio",
            )
        except Exception:
            return None

    client_kwargs: dict[str, Any] = {"timeout": timeout}
    if transport is not None:
        client_kwargs["transport"] = transport

    async with httpx.AsyncClient(**client_kwargs) as client:
        tasks: list[Any] = []
        for host in hosts:
            tasks.append(_probe_ollama(client, host))
            tasks.append(_probe_lmstudio(client, host))
        results = await asyncio.gather(*tasks)

    discovered: list[LocalProviderDiscoveryOut] = []
    seen_sources: set[str] = set()
    for item in results:
        if item is None:
            continue
        # Evita duplicados cuando localhost y host.docker.internal apuntan al mismo servidor.
        if item.source in seen_sources:
            continue
        seen_sources.add(item.source)
        discovered.append(item)
    return discovered
