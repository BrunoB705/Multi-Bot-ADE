# ADR-003: Server-Sent Events (SSE) + REST idempotente para tiempo real en el MVP

- **Estado:** Aceptada
- **Contexto:** En el MVP de texto y supervisión, el cliente envía acciones discretas (mensajes, aprobaciones, cancelaciones) y necesita recibir eventos en vivo de ejecuciones y estados de agentes.
- **Decisión:** Usar REST HTTP con `Idempotency-Key` para mutaciones y SSE (`GET /api/v1/projects/{id}/events/stream`) con soporte de `Last-Event-ID` para streaming y recuperación ante cortes.
- **Consecuencias:** Reconexión nativa en navegador, depuración directa en DevTools y compatibilidad limpia con proxies TLS (Caddy). Cuando llegue voz en Fase 5, el audio bidireccional correrá sobre WebRTC (LiveKit).
