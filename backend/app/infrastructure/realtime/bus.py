from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = structlog.get_logger("mb_ade.realtime")

# PostgreSQL NOTIFY tiene un límite duro de 8000 bytes; dejamos margen para el sobre JSON.
MAX_PG_NOTIFY_BYTES = 7000
MAX_DELTA_CHUNK_BYTES = 4000


def _to_psycopg_dsn(database_url: str) -> str | None:
    """Convierte una URL SQLAlchemy postgresql+psycopg:// en DSN psycopg estándar."""
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+psycopg://")
    if database_url.startswith("postgresql://") or database_url.startswith("postgres://"):
        return database_url
    return None


def chunk_utf8_text(value: str, max_bytes: int = MAX_DELTA_CHUNK_BYTES) -> list[str]:
    """Divide texto UTF-8 en trozos que nunca superen `max_bytes` ni partan caracteres."""
    if not value:
        return []
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return [value]
    chunks: list[str] = []
    start = 0
    total = len(value)
    while start < total:
        # Estimación segura y ajuste fino por bytes UTF-8
        end = min(total, start + max_bytes)
        piece = value[start:end]
        while len(piece.encode("utf-8")) > max_bytes and end > start + 1:
            end = start + max(1, (end - start) // 2)
            piece = value[start:end]
        chunks.append(piece)
        start = end
    return chunks


class RealtimeBus:
    """Bus pub/sub cross-process con PostgreSQL LISTEN/NOTIFY y fallback in-process para SQLite."""

    def __init__(self, database_url: str = "") -> None:
        self._database_url = database_url
        self._pg_dsn = _to_psycopg_dsn(database_url)
        self._local_subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    @property
    def is_postgres(self) -> bool:
        return self._pg_dsn is not None

    def _publish_local(self, channel: str, payload: dict[str, Any]) -> None:
        queues = list(self._local_subscribers.get(channel, ()))
        for q in queues:
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                # Si un consumidor local está saturado, descartamos el más viejo para no bloquear
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
                with suppress(asyncio.QueueFull):
                    q.put_nowait(payload)

    async def notify_in_session(
        self,
        session: AsyncSession,
        channel: str,
        payload: dict[str, Any],
    ) -> None:
        """Emite pg_notify dentro de la transacción activa (o pub/sub local en SQLite)."""
        self._publish_local(channel, payload)
        bind = session.get_bind()
        if bind is None or bind.dialect.name != "postgresql":
            return
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > MAX_PG_NOTIFY_BYTES:
            # Recorte defensivo si un evento excediera el límite de PG NOTIFY
            truncated_payload: dict[str, Any] = {
                "event_type": payload.get("event_type", "truncated"),
                "project_id": payload.get("project_id"),
                "run_id": payload.get("run_id"),
                "truncated": True,
            }
            if "task_id" in payload:
                truncated_payload["task_id"] = payload.get("task_id")
            if "status" in payload:
                truncated_payload["status"] = payload.get("status")
            raw = json.dumps(
                truncated_payload,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        await session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": channel, "payload": raw},
        )

    async def notify(self, channel: str, payload: dict[str, Any]) -> None:
        """Emite una notificación efímera (ej. message_delta) sin abrir transacción ORM."""
        self._publish_local(channel, payload)
        if not self._pg_dsn:
            return
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > MAX_PG_NOTIFY_BYTES:
            logger.warning("pg_notify_payload_too_large", channel=channel, size=len(raw))
            return
        try:
            import psycopg

            async with await psycopg.AsyncConnection.connect(
                self._pg_dsn, autocommit=True
            ) as conn:
                await conn.execute("SELECT pg_notify(%s, %s)", (channel, raw))
        except Exception:
            logger.warning("pg_notify_failed", channel=channel, exc_info=True)

    async def subscribe(
        self,
        channel: str,
        *,
        timeout_seconds: float | None = None,
    ) -> AsyncIterator[dict[str, Any] | None]:
        """Suscribe a un canal. Si `timeout_seconds` vence sin eventos, emite `None` (tick)."""
        if self._pg_dsn:
            async for item in self._subscribe_postgres(channel, timeout_seconds=timeout_seconds):
                yield item
            return

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=512)
        self._local_subscribers[channel].add(queue)
        try:
            while True:
                if timeout_seconds is None:
                    yield await queue.get()
                else:
                    try:
                        yield await asyncio.wait_for(queue.get(), timeout=timeout_seconds)
                    except TimeoutError:
                        yield None
        finally:
            self._local_subscribers[channel].discard(queue)
            if not self._local_subscribers[channel]:
                self._local_subscribers.pop(channel, None)

    async def _subscribe_postgres(
        self,
        channel: str,
        *,
        timeout_seconds: float | None = None,
    ) -> AsyncIterator[dict[str, Any] | None]:
        assert self._pg_dsn is not None
        import psycopg

        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    self._pg_dsn, autocommit=True
                ) as conn:
                    # Identificador validado: solo letras, números y guiones bajos
                    safe_ch = "".join(c for c in channel if c.isalnum() or c == "_")
                    await conn.execute(f"LISTEN {safe_ch}")
                    gen = conn.notifies(timeout=timeout_seconds)
                    async for notify_msg in gen:
                        try:
                            parsed = json.loads(notify_msg.payload)
                            if isinstance(parsed, dict):
                                yield parsed
                            else:
                                yield {"raw": parsed}
                        except json.JSONDecodeError:
                            yield {"raw": notify_msg.payload}
                    # Cuando `notifies(timeout=...)` termina por timeout, emitimos None y seguimos
                    yield None
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("pg_listen_reconnecting", channel=channel, exc_info=True)
                await asyncio.sleep(1.0)
                yield None


_BUS_BY_URL: dict[str, RealtimeBus] = {}


def get_realtime_bus(database_url: str) -> RealtimeBus:
    bus = _BUS_BY_URL.get(database_url)
    if bus is None:
        bus = RealtimeBus(database_url=database_url)
        _BUS_BY_URL[database_url] = bus
    return bus


def reset_realtime_bus() -> None:
    _BUS_BY_URL.clear()
