from __future__ import annotations

import asyncio
import json
import logging
from contextlib import suppress
from typing import Any

from sqlalchemy import select

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import MessageSenderType, MessageType
from app.infrastructure.channels.discord_bridge import DiscordBridge
from app.infrastructure.channels.telegram_bridge import TelegramBridge
from app.infrastructure.db.models import (
    AgentProfile,
    Approval,
    ChannelBinding,
    ChannelBridgeConfig,
    Message,
)
from app.infrastructure.realtime.bus import RealtimeBus

logger = logging.getLogger(__name__)


class ChannelBridgeManager:
    """Supervisa los puentes Discord/Telegram y reenvía eventos desde RealtimeBus."""

    def __init__(
        self,
        *,
        session_factory: Any,
        settings: Settings,
        secret_vault: SecretVault,
        realtime_bus: RealtimeBus,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._vault = secret_vault
        self._bus = realtime_bus
        self._telegram: TelegramBridge | None = None
        self._discord: DiscordBridge | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._stop_event = asyncio.Event()

    async def _load_bridges(self) -> None:
        async with self._session_factory() as session:
            configs = (
                (
                    await session.execute(
                        select(ChannelBridgeConfig).where(
                            ChannelBridgeConfig.is_enabled.is_(True)
                        )
                    )
                )
                .scalars()
                .all()
            )
            for cfg in configs:
                if not cfg.bot_token_credential_id:
                    continue
                from app.infrastructure.db.models import SecretCredential

                cred = await session.get(SecretCredential, cfg.bot_token_credential_id)
                if cred is None:
                    continue
                token = self._vault.decrypt(cred.encrypted_value)
                if cfg.platform == "telegram" and self._telegram is None:
                    self._telegram = TelegramBridge(
                        token=token,
                        session_factory=self._session_factory,
                        allowed_user_ids=cfg.allowed_external_user_ids_json or [],
                        default_project_id=cfg.default_project_id,
                        default_conversation_id=cfg.default_conversation_id,
                        settings=self._settings,
                        secret_vault=self._vault,
                    )
                elif cfg.platform == "discord" and self._discord is None:
                    self._discord = DiscordBridge(
                        token=token,
                        session_factory=self._session_factory,
                        allowed_user_ids=cfg.allowed_external_user_ids_json or [],
                        default_project_id=cfg.default_project_id,
                        default_conversation_id=cfg.default_conversation_id,
                        settings=self._settings,
                        secret_vault=self._vault,
                    )

    async def _targets_for_conversation(
        self, session: Any, *, project_id: str, conversation_id: str
    ) -> list[tuple[str, str]]:
        bindings = (
            (
                await session.execute(
                    select(ChannelBinding).where(ChannelBinding.conversation_id == conversation_id)
                )
            )
            .scalars()
            .all()
        )
        targets = [(b.platform, b.external_chat_id) for b in bindings]
        if targets:
            return targets
        # Fallback: último chat registrado en bindings para el proyecto si es la sala default
        configs = (
            (
                await session.execute(
                    select(ChannelBridgeConfig).where(
                        ChannelBridgeConfig.is_enabled.is_(True),
                        ChannelBridgeConfig.default_project_id == project_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        for cfg in configs:
            if cfg.default_conversation_id in (None, conversation_id):
                first_binding = (
                    await session.execute(
                        select(ChannelBinding)
                        .where(ChannelBinding.bridge_id == cfg.id)
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if first_binding is not None:
                    targets.append((cfg.platform, first_binding.external_chat_id))
        return targets

    async def _handle_bus_event(self, payload: dict[str, Any]) -> None:
        event_type = str(payload.get("event_type") or "")
        project_id = str(payload.get("project_id") or "")
        inner = payload.get("payload") or {}
        if not isinstance(inner, dict):
            return

        if event_type == "message_created":
            msg_id = str(inner.get("message_id") or "")
            conv_id = str(inner.get("conversation_id") or "")
            if not msg_id or not conv_id:
                return
            async with self._session_factory() as session:
                msg = await session.get(Message, msg_id)
                if (
                    msg is None
                    or msg.sender_type != MessageSenderType.AGENT.value
                    or msg.message_type != MessageType.RESULT.value
                ):
                    return
                ag = await session.get(AgentProfile, msg.sender_id) if msg.sender_id else None
                prefix = f"**@{ag.slug}**:\n" if ag else ""
                targets = await self._targets_for_conversation(
                    session, project_id=project_id, conversation_id=conv_id
                )
            text = f"{prefix}{msg.content}"
            for platform, chat_id in targets:
                if platform == "telegram" and self._telegram is not None:
                    await self._telegram.send_message(chat_id, text)
                elif platform == "discord" and self._discord is not None:
                    await self._discord.send_message(chat_id, text)

        elif event_type == "approval_requested":
            approval_id = str(inner.get("approval_id") or "")
            if not approval_id:
                return
            async with self._session_factory() as session:
                appr = await session.get(Approval, approval_id)
                if appr is None:
                    return
                tool_label = f"{appr.tool_name}.{appr.action_name}"
                preview = json.dumps(appr.redacted_args_json or {}, ensure_ascii=False)[:600]
                configs = (
                    (
                        await session.execute(
                            select(ChannelBridgeConfig).where(
                                ChannelBridgeConfig.is_enabled.is_(True),
                                ChannelBridgeConfig.notify_approvals.is_(True),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for cfg in configs:
                    bindings = (
                        (
                            await session.execute(
                                select(ChannelBinding).where(
                                    ChannelBinding.bridge_id == cfg.id,
                                    ChannelBinding.project_id == project_id,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for b in bindings:
                        if b.platform == "telegram" and self._telegram is not None:
                            await self._telegram.send_approval_card(
                                b.external_chat_id,
                                approval_id=appr.id,
                                tool_label=tool_label,
                                preview=preview,
                            )
                        elif b.platform == "discord" and self._discord is not None:
                            await self._discord.send_approval_card(
                                b.external_chat_id,
                                approval_id=appr.id,
                                tool_label=tool_label,
                                preview=preview,
                            )

    async def _listen_realtime_events(self) -> None:
        async for raw in self._bus.subscribe("ade_events", timeout_seconds=2.0):
            if self._stop_event.is_set():
                break
            if not raw:
                continue
            if isinstance(raw, dict):
                with suppress(Exception):
                    await self._handle_bus_event(raw)

    async def start(self) -> None:
        await self._load_bridges()
        if self._telegram is not None:
            self._tasks.append(
                asyncio.create_task(self._telegram.run_forever(self._stop_event))
            )
        if self._discord is not None:
            self._tasks.append(
                asyncio.create_task(self._discord.run_forever(self._stop_event))
            )
        if self._telegram is not None or self._discord is not None:
            self._tasks.append(asyncio.create_task(self._listen_realtime_events()))

    async def stop(self) -> None:
        self._stop_event.set()
        for t in self._tasks:
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
