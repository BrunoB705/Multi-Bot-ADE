# ADR-2026-11-24: Entrega de eventos por polling, sin consumidor de `LISTEN/NOTIFY`

- **Estado:** Reemplazada por [ADR-2026-12-12](2026-12-12-realtime-bus-listen-notify.md)
- **Fecha:** 2026-11-24
- **Decisores:** Owner — aprobado el 2026-11-24
- **Reemplaza a:** ADR-001 (`001-postgres-single-engine.md`), solo en su parte de pub/sub
- **Reemplazado por:** ADR-2026-12-12 (`2026-12-12-realtime-bus-listen-notify.md`)

## Contexto

ADR-001 aceptó PostgreSQL como único motor también para pub/sub, mediante `LISTEN/NOTIFY`.

El código no implementaba esa parte:

- `backend/app/infrastructure/queue/postgres_queue.py` (y los puntos de emisión en API y runtime) **emitían** `pg_notify` mediante `notify_channel`.
- Ningún proceso abría un `LISTEN`. No existía `add_listener` ni equivalente en el backend.
- El worker reclama jobs por polling cada `worker_poll_interval_seconds` (0.5 s por defecto,
  `backend/app/core/config.py:50`).
- El stream SSE consulta `ExecutionEvent` por cursor cada 1 s
  (`backend/app/api/runs_and_approvals.py:433-459`).

Es decir: la entrega real es por polling y `pg_notify` era una emisión sin consumidor. La
documentación que describía "notificaciones en tiempo real por `LISTEN/NOTIFY`" no coincidía
con el sistema.

## Decisión

Aceptar el **polling** como mecanismo de entrega del MVP para los dos consumidores (worker y
stream SSE), y retirar `notify_channel` / la emisión de `pg_notify` mientras no exista un
consumidor real.

Latencia aceptada: hasta 0.5 s para que el worker tome un job y hasta 1 s para que la UI vea
un evento nuevo.

## Alternativas consideradas

1. **Implementar `LISTEN/NOTIFY` ahora.** Menor latencia, pero exige una conexión dedicada
   con reconexión, canal por proyecto y pruebas de entrega que un despliegue single-owner no
   necesita. Se puede adoptar después sin tocar el dominio.
2. **WebSocket.** Descartado en ADR-003 por reemplazar una conexión persistente y un protocolo
   más complejo cuando el cliente solo necesita lectura de eventos.
3. **Polling (elegida).** Una sola ruta de entrega, testeable sin PostgreSQL y sin conexiones
   adicionales.

## Consecuencias

- **Positivas:** menos piezas y menos modos de fallo; el replay por `Last-Event-ID` ya cubre
  las reconexiones; no hay una segunda ruta de eventos que mantener ni código muerto de `pg_notify`.
- **Negativas:** latencia de hasta 1 s en la UI y 0.5 s en el worker; consultas periódicas
  contra la base.
- **Riesgos:** si el volumen de eventos o de proyectos crece, el costo de polling deja de ser
  despreciable y `LISTEN/NOTIFY` vuelve a ser la opción natural. La interfaz `JobQueue` y el
  cursor por `ExecutionEvent.id` permiten adoptarlo sin cambiar el dominio.

## Agent Guidance

Al tocar entrega de eventos, asumí polling: el worker reclama por intervalo y SSE consulta por
cursor. No documentes ni emitas `LISTEN/NOTIFY` (`pg_notify`) hasta que un nuevo ADR reemplace
esta decisión y exista un listener real.

## Do Not Change

- **El cursor de replay es `ExecutionEvent.id` monotónico con `Last-Event-ID`** (ADR-003).
  Cambiarlo rompe la reconexión del cliente.
- **La latencia aceptada es 1 s en la UI y 0.5 s en el worker.** No la reduzcas con un loop sin
  espera: martilla la base y no mejora la experiencia.
- **No introduzcas un segundo sistema de pub/sub** (Redis Streams, broker externo) sin
  reemplazar este ADR.

## Aprobación

Aprobada por Bruno (humano) el 2026-11-24. Reemplaza la parte de pub/sub de ADR-001
(actualizado a `Reemplazada (pub/sub)` en `index.md`).
