from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any

import httpx

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.channels.base import (
    TELEGRAM_MAX_LEN,
    build_status_summary,
    chunk_text_for_platform,
    dispatch_external_user_message,
    is_external_user_allowed,
    parse_approval_callback,
    resolve_external_approval,
    resolve_target_conversation,
)

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"


async def test_telegram_bot_token(
    token: str,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Verifica el token del bot de Telegram llamando a `/getMe`."""
    clean = (token or "").strip()
    if not clean:
        raise ValueError("Token de Telegram vacío")
    kwargs: dict[str, Any] = {"timeout": 10.0}
    if http_transport is not None:
        kwargs["transport"] = http_transport
    async with httpx.AsyncClient(**kwargs) as client:
        resp = await client.get(f"{TELEGRAM_API_BASE}/bot{clean}/getMe")
        resp.raise_for_status()
        payload = resp.json()
    if not isinstance(payload, dict) or not payload.get("ok"):
        raise RuntimeError(f"Telegram rechazó el token: {payload}")
    result = payload.get("result") or {}
    return {
        "ok": True,
        "id": str(result.get("id") or ""),
        "username": str(result.get("username") or ""),
        "first_name": str(result.get("first_name") or ""),
    }


class TelegramBridge:
    """Puente bidireccional por long-polling con la API oficial de Telegram Bot."""

    def __init__(
        self,
        *,
        token: str,
        session_factory: Any,
        allowed_user_ids: Sequence[str],
        default_project_id: str | None = None,
        default_conversation_id: str | None = None,
        settings: Settings | None = None,
        secret_vault: SecretVault | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token.strip()
        self._session_factory = session_factory
        self._allowed_user_ids = [str(u).strip() for u in allowed_user_ids if str(u).strip()]
        self._default_project_id = default_project_id
        self._default_conversation_id = default_conversation_id
        self._settings = settings
        self._vault = secret_vault
        self._transport = http_transport
        self._offset: int = 0

    def _client_kwargs(self, *, timeout: float = 35.0) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return kwargs

    async def _api_post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{TELEGRAM_API_BASE}/bot{self._token}/{method}"
        async with httpx.AsyncClient(**self._client_kwargs(timeout=35.0)) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data if isinstance(data, dict) else {"ok": False}

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        parts = chunk_text_for_platform(text, max_len=TELEGRAM_MAX_LEN)
        for idx, part in enumerate(parts):
            body: dict[str, Any] = {
                "chat_id": chat_id,
                "text": part,
            }
            if reply_markup is not None and idx == len(parts) - 1:
                body["reply_markup"] = reply_markup
            try:
                await self._api_post("sendMessage", body)
            except Exception:
                logger.warning("telegram_send_message_failed", exc_info=True)

    async def send_approval_card(
        self,
        chat_id: str,
        *,
        approval_id: str,
        tool_label: str,
        preview: str,
    ) -> None:
        text = f"🛡️ Aprobación requerida\n• Herramienta: {tool_label}\n{preview[:800]}".strip()
        markup = {
            "inline_keyboard": [
                [
                    {"text": "✅ Aprobar", "callback_data": f"appr:approve:{approval_id}"},
                    {"text": "❌ Rechazar", "callback_data": f"appr:reject:{approval_id}"},
                ]
            ]
        }
        await self.send_message(chat_id, text, reply_markup=markup)

    async def handle_update(self, update: dict[str, Any]) -> str | None:
        """Procesa un update de Telegram. Devuelve acción resumida (útil para tests)."""
        if "callback_query" in update and isinstance(update["callback_query"], dict):
            cq = update["callback_query"]
            from_user = cq.get("from") or {}
            uid = str(from_user.get("id") or "")
            if not is_external_user_allowed(uid, self._allowed_user_ids):
                return "ignored_unauthorized"
            parsed = parse_approval_callback(str(cq.get("data") or ""))
            if parsed is None:
                return "ignored_callback"
            decision, approval_id = parsed
            async with self._session_factory() as session:
                ok, feedback = await resolve_external_approval(
                    session,
                    approval_id=approval_id,
                    decision=decision,
                    note=f"Resuelto vía Telegram por {uid}",
                )
            cq_id = str(cq.get("id") or "")
            if cq_id:
                try:
                    await self._api_post(
                        "answerCallbackQuery",
                        {"callback_query_id": cq_id, "text": feedback[:190]},
                    )
                except Exception:
                    pass
            msg_obj = cq.get("message") or {}
            chat_id = str((msg_obj.get("chat") or {}).get("id") or "")
            if chat_id:
                await self.send_message(chat_id, feedback)
            return "approval_resolved" if ok else "approval_failed"

        msg = update.get("message")
        if not isinstance(msg, dict):
            return None
        from_user = msg.get("from") or {}
        uid = str(from_user.get("id") or "")
        if not is_external_user_allowed(uid, self._allowed_user_ids):
            return "ignored_unauthorized"

        chat_id = str((msg.get("chat") or {}).get("id") or "")
        text = str(msg.get("text") or "").strip()
        if not chat_id or not text:
            return None

        async with self._session_factory() as session:
            target = await resolve_target_conversation(
                session,
                platform="telegram",
                external_chat_id=chat_id,
                default_project_id=self._default_project_id,
                default_conversation_id=self._default_conversation_id,
            )
            if target is None:
                await self.send_message(
                    chat_id,
                    "⚠️ No hay proyecto o sala vinculada a este chat. "
                    "Configuralo en Settings → Canales Externos.",
                )
                return "no_binding"
            project_id, conversation_id = target

            low = text.lower()
            if low.startswith("/help") or low.startswith("/start"):
                await self.send_message(
                    chat_id,
                    "Comandos:\n"
                    "• /status — estado de bots y aprobaciones\n"
                    "• /pending — aprobaciones pendientes\n"
                    "• Escribí normal o usá @slug para hablar con tus bots.",
                )
                return "help"

            if low.startswith("/status") or low.startswith("/pending"):
                summary = await build_status_summary(session, project_id=project_id)
                await self.send_message(chat_id, summary)
                return "status"

            _, runs = await dispatch_external_user_message(
                session,
                project_id=project_id,
                conversation_id=conversation_id,
                content=text,
                platform="telegram",
                external_user_id=uid,
                external_chat_id=chat_id,
                external_message_id=str(msg.get("message_id") or ""),
                settings=self._settings,
                secret_vault=self._vault,
            )
        return f"dispatched:{len(runs)}"

    async def poll_once(self) -> int:
        data = await self._api_post(
            "getUpdates",
            {
                "offset": self._offset,
                "timeout": 25,
                "allowed_updates": ["message", "callback_query"],
            },
        )
        updates = data.get("result") or []
        count = 0
        for upd in updates:
            if not isinstance(upd, dict):
                continue
            upd_id = upd.get("update_id")
            if isinstance(upd_id, int):
                self._offset = max(self._offset, upd_id + 1)
            await self.handle_update(upd)
            count += 1
        return count

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        logger.info("telegram_bridge_started")
        while not stop_event.is_set():
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.warning("telegram_poll_error", exc_info=True)
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=5.0)
                except TimeoutError:
                    continue
        logger.info("telegram_bridge_stopped")
