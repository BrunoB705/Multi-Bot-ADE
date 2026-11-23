from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import SecretVault, SessionManager, hash_password
from app.infrastructure.db.models import User


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_session_manager(request: Request) -> SessionManager:
    return request.app.state.session_manager


def get_secret_vault(request: Request) -> SecretVault:
    return request.app.state.secret_vault


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


async def get_current_user(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    session_manager: SessionManager = Depends(get_session_manager),
    settings: Settings = Depends(get_app_settings),
    mb_ade_session: str | None = Cookie(default=None),
) -> User:
    token = mb_ade_session or request.cookies.get(settings.session_cookie_name)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesión requerida",
        )
    payload = session_manager.verify_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesión inválida o expirada",
        )
    user = await session.get(User, payload["sub"])
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no habilitado",
        )
    return user


async def bootstrap_owner_user(session: AsyncSession, settings: Settings) -> User:
    """Crea de forma idempotente la cuenta owner inicial desde configuración."""
    stmt = select(User).where(User.email == settings.owner_email)
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing:
        return existing
    owner = User(
        email=settings.owner_email,
        display_name="Owner",
        password_hash=hash_password(settings.owner_password),
        is_owner=True,
        is_active=True,
    )
    session.add(owner)
    await session.commit()
    await session.refresh(owner)
    return owner
