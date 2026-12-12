# ADR-001: PostgreSQL 18 como único motor de persistencia, cola y pub/sub en el MVP

- **Estado:** Reemplazada (pub/sub) por [ADR-2026-11-24](2026-11-24-notificaciones-por-polling.md) — vigente para persistencia y cola durable
- **Contexto:** Un entorno personal/VPS debe minimizar piezas operativas sin sacrificar durabilidad ni atomicidad.
- **Decisión:** Utilizar PostgreSQL 18 para tablas de dominio, `uuidv7()`, cola durable (`job_queue` con `FOR UPDATE SKIP LOCKED` + leases) y notificaciones en tiempo real (`LISTEN/NOTIFY`), prescindiendo de Redis, Celery y Temporal en el MVP.
- **Consecuencias:** Encolado transaccional exacto junto al guardado de mensajes/corridas y despliegue de solo 3 servicios base (`db`, `api`/`worker`, `web`). Si en el futuro el volumen crece drásticamente, la interfaz `JobQueue` permite cambiar el backend sin tocar el dominio.
