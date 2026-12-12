from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.channels.base import (
    DISCORD_MAX_LEN,
    build_status_summary,
    chunk_text_for_platform,
    dispatch_external_user_message,
    is_external_user_allowed,
    parse_approval_callback,
    resolve_external_approval,
    resolve_target_conversation,
)

logger = logging.getLogger(__name__)

DISCORD_API_BASE = "https://discord.com/api/v10"


async def test_discord_bot_token(
    token: str,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Verifica el token del bot de Discord consultando `/users/@me`."""
    clean = (token or "").strip()
    if not clean:
        raise ValueError("Token de Discord vacío")
    kwargs: dict[str, Any] = {"timeout": 10.0}
    if http_transport is not None:
        kwargs["transport"] = http_transport
    async with httpx.AsyncClient(**kwargs) as client:
        resp = await client.get(
            f"{DISCORD_API_BASE}/users/@me",
            headers={"Authorization": f"Bot {clean}"},
        )
        resp.raise_for_status()
        payload = resp.json()
    if not isinstance(payload, dict) or not payload.get("id"):
        raise RuntimeError(f"Discord rechazó el token: {payload}")
    return {
        "ok": True,
        "id": str(payload.get("id") or ""),
        "username": str(payload.get("username") or ""),
    }


def build_discord_approval_view(
    approval_id: str,
    on_decide: Callable[[str, str], Awaitable[tuple[bool, str]]],
) -> Any:
    """Construye una `discord.ui.View` con botones Aprobar/Rechazar para una aprobación."""
    import discord

    class _ApprovalView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)

        @discord.ui.button(
            label="Aprobar",
            style=discord.ButtonStyle.success,
            custom_id=f"appr:approve:{approval_id}",
        )
        async def approve_btn(
            self, interaction: discord.Interaction, button: discord.ui.Button[Any]
        ) -> None:
            del button
            ok, feedback = await on_decide(str(interaction.user.id), f"appr:approve:{approval_id}")
            if not ok and feedback == "unauthorized":
                await interaction.response.send_message(
                    "No estás autorizado para decidir aprobaciones.", ephemeral=True
                )
                return
            await interaction.response.send_message(feedback)

        @discord.ui.button(
            label="Rechazar",
            style=discord.ButtonStyle.danger,
            custom_id=f"appr:reject:{approval_id}",
        )
        async def reject_btn(
            self, interaction: discord.Interaction, button: discord.ui.Button[Any]
        ) -> None:
            del button
            ok, feedback = await on_decide(str(interaction.user.id), f"appr:reject:{approval_id}")
            if not ok and feedback == "unauthorized":
                await interaction.response.send_message(
                    "No estás autorizado para decidir aprobaciones.", ephemeral=True
                )
                return
            await interaction.response.send_message(feedback)

    return _ApprovalView()


class DiscordBridge:
    """Puente bidireccional vía Gateway WebSocket oficial de Discord (`discord.py`)."""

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
    ) -> None:
        self._token = token.strip()
        self._session_factory = session_factory
        self._allowed_user_ids = [str(u).strip() for u in allowed_user_ids if str(u).strip()]
        self._default_project_id = default_project_id
        self._default_conversation_id = default_conversation_id
        self._settings = settings
        self._vault = secret_vault
        self._client: Any | None = None

    async def handle_incoming_message(
        self,
        *,
        author_id: str,
        channel_id: str,
        content: str,
        external_message_id: str = "",
        is_bot: bool = False,
    ) -> tuple[str, str | None]:
        """Procesa un mensaje entrante de Discord (lógica pura testeable sin Gateway)."""
        if is_bot:
            return "ignored_bot", None
        if not is_external_user_allowed(author_id, self._allowed_user_ids):
            return "ignored_unauthorized", None
        clean_text = (content or "").strip()
        if not clean_text or not channel_id:
            return "ignored_empty", None

        async with self._session_factory() as session:
            target = await resolve_target_conversation(
                session,
                platform="discord",
                external_chat_id=str(channel_id),
                default_project_id=self._default_project_id,
                default_conversation_id=self._default_conversation_id,
            )
            if target is None:
                return (
                    "no_binding",
                    "⚠️ No hay sala vinculada a este canal. "
                    "Configuralo en Settings → Canales Externos.",
                )
            project_id, conversation_id = target

            low = clean_text.lower()
            if low.startswith("!help"):
                return (
                    "help",
                    "Comandos: `!status` / `!pending`, o escribí normal / `@slug` "
                    "para hablar con tus bots.",
                )
            if low.startswith("!status") or low.startswith("!pending"):
                summary = await build_status_summary(session, project_id=project_id)
                return "status", summary

            _, runs = await dispatch_external_user_message(
                session,
                project_id=project_id,
                conversation_id=conversation_id,
                content=clean_text,
                platform="discord",
                external_user_id=str(author_id),
                external_chat_id=str(channel_id),
                external_message_id=external_message_id or None,
                settings=self._settings,
                secret_vault=self._vault,
            )
        return f"dispatched:{len(runs)}", None

    async def handle_approval_button(self, user_id: str, custom_id: str) -> tuple[bool, str]:
        if not is_external_user_allowed(user_id, self._allowed_user_ids):
            return False, "unauthorized"
        parsed = parse_approval_callback(custom_id)
        if parsed is None:
            return False, "Acción inválida."
        decision, approval_id = parsed
        async with self._session_factory() as session:
            return await resolve_external_approval(
                session,
                approval_id=approval_id,
                decision=decision,
                note=f"Resuelto vía Discord por {user_id}",
            )

    async def send_message(self, channel_id: str, text: str) -> None:
        if self._client is None:
            return
        try:
            chan = self._client.get_channel(int(channel_id))
            if chan is None:
                chan = await self._client.fetch_channel(int(channel_id))
            for part in chunk_text_for_platform(text, max_len=DISCORD_MAX_LEN):
                await chan.send(part)
        except Exception:
            logger.warning("discord_send_message_failed", exc_info=True)

    async def send_approval_card(
        self,
        channel_id: str,
        *,
        approval_id: str,
        tool_label: str,
        preview: str,
    ) -> None:
        if self._client is None:
            return
        try:
            chan = self._client.get_channel(int(channel_id))
            if chan is None:
                chan = await self._client.fetch_channel(int(channel_id))
            view = build_discord_approval_view(approval_id, self.handle_approval_button)
            body = f"🛡️ **Aprobación requerida**\n• Herramienta: `{tool_label}`\n{preview[:800]}"
            await chan.send(body[:DISCORD_MAX_LEN], view=view)
        except Exception:
            logger.warning("discord_send_approval_failed", exc_info=True)

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        import discord

        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        intents.dm_messages = True

        bridge = self

        class _AdeDiscordClient(discord.Client):
            async def on_ready(self) -> None:
                logger.info("discord_bridge_ready user=%s", self.user)

            async def on_message(self, message: discord.Message) -> None:
                _status, reply = await bridge.handle_incoming_message(
                    author_id=str(message.author.id),
                    channel_id=str(message.channel.id),
                    content=message.content,
                    external_message_id=str(message.id),
                    is_bot=bool(message.author.bot),
                )
                if reply:
                    for part in chunk_text_for_platform(reply, max_len=DISCORD_MAX_LEN):
                        await message.channel.send(part)

        client = _AdeDiscordClient(intents=intents)
        self._client = client
        client_task = asyncio.create_task(client.start(self._token))
        try:
            await stop_event.wait()
        finally:
            await client.close()
            client_task.cancel()
            await asyncio.gather(client_task, return_exceptions=True)
            self._client = None
