from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session, get_secret_vault
from app.core.security import SecretVault
from app.infrastructure.channels import test_discord_bot_token, test_telegram_bot_token
from app.infrastructure.db.models import (
    ChannelBinding,
    ChannelBridgeConfig,
    Conversation,
    Project,
    SecretCredential,
    User,
)

router = APIRouter(prefix="/api/v1/channels", tags=["channels"])


class ChannelBridgeOut(BaseModel):
    id: str
    platform: str
    is_enabled: bool
    bot_token_credential_id: str | None
    allowed_external_user_ids_json: list[str]
    default_project_id: str | None
    default_conversation_id: str | None
    notify_approvals: bool
    last_status: str | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class ChannelBridgeUpsert(BaseModel):
    is_enabled: bool = False
    bot_token_credential_id: str | None = None
    allowed_external_user_ids_json: list[str] = Field(default_factory=list)
    default_project_id: str | None = None
    default_conversation_id: str | None = None
    notify_approvals: bool = True


class ChannelBridgeTestRequest(BaseModel):
    bot_token_credential_id: str | None = None


class ChannelBindingOut(BaseModel):
    id: str
    bridge_id: str
    platform: str
    external_chat_id: str
    external_label: str
    project_id: str
    conversation_id: str
    created_at: datetime


class ChannelBindingCreate(BaseModel):
    platform: Literal["telegram", "discord"]
    external_chat_id: str = Field(min_length=1, max_length=120)
    external_label: str = Field(default="", max_length=160)
    project_id: str
    conversation_id: str


@router.get("/bridges", response_model=list[ChannelBridgeOut])
async def list_channel_bridges(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ChannelBridgeOut]:
    del current_user
    rows = (
        (await session.execute(select(ChannelBridgeConfig).order_by(ChannelBridgeConfig.platform)))
        .scalars()
        .all()
    )
    return [ChannelBridgeOut.model_validate(r, from_attributes=True) for r in rows]


@router.put("/bridges/{platform}", response_model=ChannelBridgeOut)
async def upsert_channel_bridge(
    platform: Literal["telegram", "discord"],
    payload: ChannelBridgeUpsert,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ChannelBridgeOut:
    del current_user
    if payload.bot_token_credential_id:
        cred = await session.get(SecretCredential, payload.bot_token_credential_id)
        if cred is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Credencial de bot inválida."
            )
    if payload.default_project_id:
        proj = await session.get(Project, payload.default_project_id)
        if proj is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Proyecto por defecto inválido."
            )
    if payload.default_conversation_id:
        conv = await session.get(Conversation, payload.default_conversation_id)
        if conv is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Sala por defecto inválida."
            )

    clean_users = sorted(
        {str(u).strip() for u in payload.allowed_external_user_ids_json if str(u).strip()}
    )
    if payload.is_enabled and not clean_users:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Debés indicar al menos un User ID autorizado antes de habilitar el puente.",
        )

    cfg = (
        await session.execute(
            select(ChannelBridgeConfig).where(ChannelBridgeConfig.platform == platform)
        )
    ).scalar_one_or_none()
    if cfg is None:
        cfg = ChannelBridgeConfig(platform=platform)
        session.add(cfg)

    cfg.is_enabled = payload.is_enabled
    cfg.bot_token_credential_id = payload.bot_token_credential_id
    cfg.allowed_external_user_ids_json = clean_users
    cfg.default_project_id = payload.default_project_id
    cfg.default_conversation_id = payload.default_conversation_id
    cfg.notify_approvals = payload.notify_approvals
    await session.commit()
    await session.refresh(cfg)
    return ChannelBridgeOut.model_validate(cfg, from_attributes=True)


@router.post("/bridges/{platform}/test")
async def test_channel_bridge(
    platform: Literal["telegram", "discord"],
    request: Request,
    payload: ChannelBridgeTestRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    vault: SecretVault = Depends(get_secret_vault),
) -> dict[str, Any]:
    del current_user
    cfg = (
        await session.execute(
            select(ChannelBridgeConfig).where(ChannelBridgeConfig.platform == platform)
        )
    ).scalar_one_or_none()
    cred_id = (payload.bot_token_credential_id if payload else None) or (
        cfg.bot_token_credential_id if cfg else None
    )
    if not cred_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Seleccioná un secreto con el token del bot para probar la conexión.",
        )
    cred = await session.get(SecretCredential, cred_id)
    if cred is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Credencial no encontrada."
        )
    token = vault.decrypt(cred.encrypted_value)
    transport = getattr(request.app.state, "channel_http_transport", None)
    try:
        if platform == "telegram":
            info = await test_telegram_bot_token(token, http_transport=transport)
        else:
            info = await test_discord_bot_token(token, http_transport=transport)
        if cfg is not None:
            cfg.last_status = "connected"
            cfg.last_error = None
            await session.commit()
        return {"platform": platform, **info}
    except Exception as exc:
        if cfg is not None:
            cfg.last_status = "error"
            cfg.last_error = str(exc)[:500]
            await session.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Error al probar conexión con {platform}: {exc}",
        ) from exc


@router.get("/bindings", response_model=list[ChannelBindingOut])
async def list_channel_bindings(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ChannelBindingOut]:
    del current_user
    rows = (
        (await session.execute(select(ChannelBinding).order_by(ChannelBinding.created_at.desc())))
        .scalars()
        .all()
    )
    return [ChannelBindingOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/bindings", response_model=ChannelBindingOut, status_code=status.HTTP_201_CREATED)
async def create_channel_binding(
    payload: ChannelBindingCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ChannelBindingOut:
    del current_user
    conv = await session.get(Conversation, payload.conversation_id)
    if conv is None or conv.project_id != payload.project_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La sala indicada no pertenece al proyecto.",
        )

    cfg = (
        await session.execute(
            select(ChannelBridgeConfig).where(ChannelBridgeConfig.platform == payload.platform)
        )
    ).scalar_one_or_none()
    if cfg is None:
        cfg = ChannelBridgeConfig(platform=payload.platform, is_enabled=False)
        session.add(cfg)
        await session.flush()

    binding = ChannelBinding(
        bridge_id=cfg.id,
        platform=payload.platform,
        external_chat_id=payload.external_chat_id.strip(),
        external_label=payload.external_label.strip(),
        project_id=payload.project_id,
        conversation_id=payload.conversation_id,
    )
    session.add(binding)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ese chat/canal externo ya está vinculado a una sala.",
        ) from exc
    await session.refresh(binding)
    return ChannelBindingOut.model_validate(binding, from_attributes=True)


@router.delete("/bindings/{binding_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel_binding(
    binding_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    del current_user
    binding = await session.get(ChannelBinding, binding_id)
    if binding is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Vinculación de canal no encontrada."
        )
    await session.delete(binding)
    await session.commit()
