from __future__ import annotations

import logging
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.models import Project, PushDeviceToken

logger = logging.getLogger(__name__)

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"


async def send_expo_push_notifications(
    tokens: list[str],
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Envía notificaciones push vía Expo Push API (no lanza excepciones fatales)."""
    valid_tokens = [
        t.strip()
        for t in tokens
        if t and (t.startswith("ExponentPushToken[") or t.startswith("ExpoPushToken["))
    ]
    if not valid_tokens:
        return 0

    messages = [
        {
            "to": tok,
            "sound": "default",
            "title": title[:120],
            "body": body[:240],
            "data": data or {},
        }
        for tok in valid_tokens
    ]
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                EXPO_PUSH_URL,
                json=messages,
                headers={"Accept": "application/json", "Content-Type": "application/json"},
            )
            if resp.status_code >= 400:
                logger.warning("Expo push API devolvió HTTP %s: %s", resp.status_code, resp.text)
                return 0
            return len(valid_tokens)
    except Exception as exc:
        logger.warning("No se pudo enviar notificación Expo Push: %s", exc)
        return 0


async def notify_project_owner_push(
    session: AsyncSession,
    *,
    project_id: str,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Busca los tokens activos del dueño del proyecto y despacha push si existen."""
    project = await session.get(Project, project_id)
    if project is None:
        return 0
    tokens = list(
        (
            await session.execute(
                select(PushDeviceToken.token).where(
                    PushDeviceToken.user_id == project.owner_user_id,
                    PushDeviceToken.is_enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    if not tokens:
        return 0
    return await send_expo_push_notifications(tokens, title=title, body=body, data=data)
