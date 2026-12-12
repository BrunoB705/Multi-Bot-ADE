# ADR-2026-12-12: `RealtimeBus` sobre PostgreSQL `LISTEN/NOTIFY` con streaming en vivo y fallback de reconciliación

- **Estado:** Aceptada
- **Fecha:** 2026-12-12
- **Decisores:** Equipo / Owner
- **Reemplaza a:** ADR-2026-11-24 (`2026-11-24-notificaciones-por-polling.md`)
- **Reemplazado por:** N/A

## Contexto

ADR-2026-11-24 formalizó el polling como mecanismo interino del MVP mientras no existía un consumidor `LISTEN` real. Al incorporar streaming de deltas de texto en vivo (`DeltaBuffer`), cola FIFO visible por agente y múltiples corridas concurrentes en el worker, el polling exclusivo de 1 s agregaba latencia perceptible en la escritura en tiempo real y en el despertar del worker.

El sistema ahora implementa un consumidor y publicador real en `backend/app/infrastructure/realtime/bus.py` (`RealtimeBus`), consumido tanto por el stream SSE (`backend/app/api/runs_and_approvals.py`) como por el loop del worker (`backend/app/worker.py`).

## Decisión

Utilizar **`RealtimeBus`** sobre PostgreSQL `LISTEN/NOTIFY` (canales `ade_events` y `ade_jobs`, respetando el tope de 8 KB por payload con chunking UTF-8 en `DeltaBuffer`) como mecanismo principal de entrega en tiempo real, conservando:

1. **Replay inicial desde PostgreSQL** por cursor monotónico `ExecutionEvent.id` (`Last-Event-ID`).
2. **Reconciliación periódica** cada 15 s (keepalive) ante cualquier pérdida transitoria de notificación.
3. **Fallback pub/sub in-process** cuando se ejecuta sobre SQLite en tests locales.

## Alternativas consideradas

1. **Mantener solo polling.** Descartada para streaming token-a-token porque obliga a elegir entre latencia visible (> 500 ms) o consultas excesivas a la base.
2. **Introducir Redis Streams / NATS.** Descartada: agrega un servicio extra innecesario cuando PostgreSQL 18 ya cubre pub/sub con el volumen de un despliegue personal/VPS.
3. **`RealtimeBus` sobre PostgreSQL `LISTEN/NOTIFY` + reconciliación SSE (elegida).** Mantiene PostgreSQL 18 como único motor de estado y mensajería.

## Consecuencias

- **Positivas:** latencia sub-100 ms para despertar al worker y transmitir deltas de texto en vivo; cero brokers externos; los tests en SQLite siguen corriendo sin PostgreSQL.
- **Negativas:** `NOTIFY` tiene un límite duro de 8 000 bytes por mensaje (mitigado fragmentando chunks UTF-8 a ≤ 4 000 bytes en `DeltaBuffer` y emitiendo referencias livianas para eventos persistidos).
- **Riesgos:** si un corte de red interrumpe la conexión `LISTEN`, las notificaciones efímeras en vuelo se pierden; el replay por `Last-Event-ID` y la reconciliación periódica cada 15 s cubren todos los eventos persistidos.

## Agent Guidance

Al emitir eventos persistidos o despertar jobs, usá `RealtimeBus` (`ade_events` / `ade_jobs`) y nunca superes `MAX_PG_NOTIFY_BYTES` (7 000 bytes). Toda recuperación ante desconexión debe seguir apoyándose en `ExecutionEvent` y `Last-Event-ID`.

## Do Not Change

- **El cursor de replay es `ExecutionEvent.id` monotónico con `Last-Event-ID`** (ADR-003).
- **PostgreSQL 18 sigue siendo el único motor de estado y señalización** (sin introducir Redis ni brokers externos sin un ADR nuevo).
- **Los tests sobre SQLite deben seguir funcionando** mediante el fallback in-process de `RealtimeBus`.

## Aprobación

Refleja la arquitectura implementada y verificada en `backend/app/infrastructure/realtime/bus.py`, `backend/app/runtime/delta_buffer.py`, `backend/app/api/runs_and_approvals.py` y `backend/app/worker.py`.
