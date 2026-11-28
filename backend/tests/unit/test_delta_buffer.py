from __future__ import annotations

import asyncio

from app.infrastructure.realtime.bus import RealtimeBus, chunk_utf8_text
from app.runtime.delta_buffer import DeltaBuffer, DeltaEmission


def test_chunk_utf8_text_preserves_multibyte_characters() -> None:
    text = "Hola 🚀 café ñ " * 400
    chunks = chunk_utf8_text(text, max_bytes=128)
    assert len(chunks) > 1
    assert "".join(chunks) == text
    assert all(len(c.encode("utf-8")) <= 128 for c in chunks)


async def test_delta_buffer_batches_by_time_and_flushes_on_close() -> None:
    emissions: list[DeltaEmission] = []
    persisted: list[str] = []

    async def _on_emit(em: DeltaEmission) -> None:
        emissions.append(em)

    async def _on_persist(full_text: str) -> None:
        persisted.append(full_text)

    buf = DeltaBuffer(
        bus=None,
        project_id="p1",
        conversation_id="c1",
        run_id="r1",
        message_id="m1",
        agent_id="a1",
        flush_interval_ms=40,
        persist_interval_ms=100,
        immediate_flush_bytes=4096,
        on_emit=_on_emit,
        on_persist=_on_persist,
    )

    await buf.push("Hola ")
    await buf.push("mundo")
    # Todavía está batched esperando el timer
    assert emissions == []

    await asyncio.sleep(0.08)
    assert len(emissions) == 1
    assert emissions[0].delta == "Hola mundo"
    assert emissions[0].done is False
    assert emissions[0].seq == 1

    await buf.push("!")
    await buf.close()
    assert len(emissions) == 2
    assert emissions[1].delta == "!"
    assert emissions[1].done is True
    assert emissions[1].seq == 2
    assert buf.accumulated_text == "Hola mundo!"
    assert persisted[-1] == "Hola mundo!"


async def test_delta_buffer_flushes_immediately_on_size_threshold_and_notifies_bus() -> None:
    bus = RealtimeBus(database_url="sqlite+aiosqlite:///:memory:")
    received: list[dict] = []

    async def _consumer() -> None:
        async for ev in bus.subscribe("ade_events", timeout_seconds=0.5):
            if ev is None:
                break
            received.append(ev)
            if ev.get("done"):
                break

    consumer_task = asyncio.create_task(_consumer())
    await asyncio.sleep(0.02)

    buf = DeltaBuffer(
        bus=bus,
        project_id="p1",
        conversation_id="c1",
        run_id="r1",
        message_id="m1",
        agent_id="a1",
        flush_interval_ms=500,
        immediate_flush_bytes=300,
    )
    big_chunk = "A" * 350
    await buf.push(big_chunk)
    await buf.close()
    await consumer_task

    assert any(ev["event_type"] == "message_delta" and ev["delta"] == big_chunk for ev in received)
    assert received[-1]["done"] is True
