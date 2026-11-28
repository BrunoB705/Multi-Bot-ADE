from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.infrastructure.realtime.bus import MAX_DELTA_CHUNK_BYTES, RealtimeBus, chunk_utf8_text

DEFAULT_FLUSH_INTERVAL_MS = 120
MAX_FLUSH_INTERVAL_MS = 300
IMMEDIATE_FLUSH_BYTES = 4096
DEFAULT_PERSIST_INTERVAL_MS = 800


@dataclass(slots=True)
class DeltaEmission:
    project_id: str
    conversation_id: str
    run_id: str
    message_id: str
    agent_id: str
    seq: int
    delta: str
    done: bool


class DeltaBuffer:
    """Agrupa chunks de streaming del LLM antes de emitirlos por RealtimeBus y persistirlos.

    Inspirado en `DeltaBuffer` de openbot:
    - Batching temporal adaptativo (120ms-300ms) para no inundar PG NOTIFY ni el DOM.
    - Flush inmediato cuando se acumulan >= 4 KB.
    - Persistencia periódica desacoplada (~800ms) para no hacer un UPDATE SQL por token.
    """

    def __init__(
        self,
        *,
        bus: RealtimeBus | None,
        project_id: str,
        conversation_id: str,
        run_id: str,
        message_id: str,
        agent_id: str,
        flush_interval_ms: int = DEFAULT_FLUSH_INTERVAL_MS,
        persist_interval_ms: int = DEFAULT_PERSIST_INTERVAL_MS,
        immediate_flush_bytes: int = IMMEDIATE_FLUSH_BYTES,
        on_persist: Callable[[str], Awaitable[None]] | None = None,
        on_emit: Callable[[DeltaEmission], Awaitable[None]] | None = None,
    ) -> None:
        self._bus = bus
        self._project_id = project_id
        self._conversation_id = conversation_id
        self._run_id = run_id
        self._message_id = message_id
        self._agent_id = agent_id
        self._base_flush_ms = max(20, flush_interval_ms)
        self._persist_interval_s = max(0.1, persist_interval_ms / 1000.0)
        self._immediate_flush_bytes = max(256, immediate_flush_bytes)
        self._on_persist = on_persist
        self._on_emit = on_emit

        self._pending_parts: list[str] = []
        self._pending_bytes: int = 0
        self._accumulated_parts: list[str] = []
        self._seq: int = 0
        self._last_flush_at: float = time.monotonic()
        self._last_persist_at: float = time.monotonic()
        self._recent_flushes: int = 0
        self._timer_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def accumulated_text(self) -> str:
        return "".join(self._accumulated_parts)

    @property
    def sequence(self) -> int:
        return self._seq

    def _adaptive_interval_s(self) -> float:
        ms = min(MAX_FLUSH_INTERVAL_MS, self._base_flush_ms + self._recent_flushes * 15)
        return ms / 1000.0

    async def push(self, text_chunk: str) -> None:
        """Agrega un chunk de texto; dispara flush inmediato si supera el umbral de bytes."""
        if not text_chunk or self._closed:
            return
        should_flush_now = False
        async with self._lock:
            self._pending_parts.append(text_chunk)
            self._accumulated_parts.append(text_chunk)
            self._pending_bytes += len(text_chunk.encode("utf-8"))
            if self._pending_bytes >= self._immediate_flush_bytes:
                should_flush_now = True
            elif self._timer_task is None or self._timer_task.done():
                self._timer_task = asyncio.create_task(self._delayed_flush())

        if should_flush_now:
            await self.flush(done=False)

    async def _delayed_flush(self) -> None:
        try:
            await asyncio.sleep(self._adaptive_interval_s())
            await self.flush(done=False)
        except asyncio.CancelledError:
            return

    async def flush(self, *, done: bool = False) -> None:
        """Emite los deltas pendientes y opcionalmente persiste el estado acumulado."""
        async with self._lock:
            if self._timer_task is not None and not self._timer_task.done():
                current = asyncio.current_task()
                if self._timer_task is not current:
                    self._timer_task.cancel()
                self._timer_task = None

            delta_text = "".join(self._pending_parts)
            self._pending_parts.clear()
            self._pending_bytes = 0
            if done:
                self._closed = True

            if not delta_text and not done:
                return

            now = time.monotonic()
            if now - self._last_flush_at <= (MAX_FLUSH_INTERVAL_MS / 1000.0):
                self._recent_flushes = min(self._recent_flushes + 1, 10)
            else:
                self._recent_flushes = 0
            self._last_flush_at = now

            chunks = chunk_utf8_text(delta_text, MAX_DELTA_CHUNK_BYTES) if delta_text else [""]
            emissions: list[DeltaEmission] = []
            for idx, piece in enumerate(chunks):
                self._seq += 1
                is_last = idx == len(chunks) - 1
                emissions.append(
                    DeltaEmission(
                        project_id=self._project_id,
                        conversation_id=self._conversation_id,
                        run_id=self._run_id,
                        message_id=self._message_id,
                        agent_id=self._agent_id,
                        seq=self._seq,
                        delta=piece,
                        done=done and is_last,
                    )
                )

            should_persist = bool(
                self._on_persist
                and (done or (now - self._last_persist_at >= self._persist_interval_s))
            )
            full_text = "".join(self._accumulated_parts) if should_persist else ""
            if should_persist:
                self._last_persist_at = now

        for em in emissions:
            payload = {
                "event_type": "message_delta",
                "project_id": em.project_id,
                "conversation_id": em.conversation_id,
                "run_id": em.run_id,
                "message_id": em.message_id,
                "agent_id": em.agent_id,
                "seq": em.seq,
                "delta": em.delta,
                "done": em.done,
            }
            if self._on_emit is not None:
                await self._on_emit(em)
            if self._bus is not None:
                await self._bus.notify("ade_events", payload)

        if should_persist and self._on_persist is not None:
            await self._on_persist(full_text)

    async def close(self) -> None:
        """Garantiza cancelar timers pendientes y emitir el cierre si no se emitió."""
        if not self._closed:
            await self.flush(done=True)
        elif self._timer_task is not None and not self._timer_task.done():
            self._timer_task.cancel()
            self._timer_task = None
