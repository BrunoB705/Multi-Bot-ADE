# Índice de Decisiones de Arquitectura

Una fila por ADR, ordenado por fecha descendente. Leer este índice antes de proponer un cambio de arquitectura: cada ADR registra qué restricciones deben preservarse y por qué.

| ID | Título | Estado | Fecha |
|---|---|---|---|
| [2026-12-12-realtime-bus-listen-notify](2026-12-12-realtime-bus-listen-notify.md) | `RealtimeBus` sobre PostgreSQL `LISTEN/NOTIFY` con streaming en vivo y reconciliación SSE | Aceptada | 2026-12-12 |
| [2026-11-29-playwright-chrome-del-host](2026-11-29-playwright-chrome-del-host.md) | Chrome del host por CDP para el MCP de Playwright en sitios con Cloudflare | Aceptada | 2026-11-29 |
| [2026-11-24-notificaciones-por-polling](2026-11-24-notificaciones-por-polling.md) | Entrega de eventos por polling, sin consumidor de `LISTEN/NOTIFY` | Reemplazada | 2026-11-24 |
| [003-sse-realtime](003-sse-realtime.md) | Server-Sent Events (SSE) + REST idempotente para tiempo real | Aceptada | 2026-11-23 |
| [002-custom-runtime-and-model-gateway](002-custom-runtime-and-model-gateway.md) | Runtime propio explícito y ModelGateway liviano antes que LangGraph/LiteLLM | Aceptada | 2026-11-23 |
| [001-postgres-single-engine](001-postgres-single-engine.md) | PostgreSQL 18 como único motor de persistencia, cola y pub/sub | Vigente (persistencia/cola) | 2026-11-23 |

## Resumen del estado actual

- **Persistencia, cola y tiempo real:** PostgreSQL 18 cubre tablas relacionales, cola durable (`FOR UPDATE SKIP LOCKED`) y señalización reactiva vía `RealtimeBus` (`LISTEN/NOTIFY`), con replay SSE por `Last-Event-ID` y reconciliación periódica (**ADR-001**, **ADR-003**, **ADR-2026-12-12**).
- **Runtime y proveedores:** `AgentRuntime` propio y `ModelGateway` liviano + adaptadores CLI/ACP (`opencode_cli`, `gemini_acp`, `antigravity_acp`) (**ADR-002**).
- **Playwright MCP:** Usa el Chrome del host por CDP en `127.0.0.1:9222` cuando está disponible (`scripts/start-agent-browser.ps1` / `scripts/start-native.ps1`), con fallback automático al Chromium embebido (**ADR-2026-11-29**).
