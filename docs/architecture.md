# Arquitectura — Multi-Bot ADE (`mb-ade`)

Este documento describe la arquitectura actual de **Multi-Bot ADE**, sus servicios desplegables, las fronteras entre módulos del backend y los flujos principales de ejecución en tiempo real.

---

## 1. Topología de Servicios

```mermaid
flowchart LR
  Web["Web UI · Next.js 16<br/>(Tailwind v4 · React Flow · SSE)"] -->|REST + SSE| API["API · FastAPI ASGI<br/>(Auth · Orchestrator · ToolGateway · Vault)"]
  Desktop["Desktop · Tauri v2<br/>(Tray · Docker Auto-Start · Push)"] -.->|Webview| Web
  Mobile["Mobile · Expo / RN<br/>(Bandeja · Aprobaciones)"] -->|REST| API
  API <--> DB[("PostgreSQL 18<br/>Estado · Cola SKIP LOCKED · LISTEN/NOTIFY")]
  Worker["Worker Asíncrono<br/>(LLM · CLI/ACP · Rutinas · Workflows)"] <--> DB
  Worker --> MCP["playwright-mcp<br/>(Streamable HTTP · CDP opcional al Chrome del host)"]
  Worker --> Git["Git Worktrees Aislados<br/>(sandbox_workspace/)"]
```

- **`db` (PostgreSQL 18):** Motor único de persistencia relacional, `uuidv7()`, cola transaccional durable (`job_queue` con `FOR UPDATE SKIP LOCKED` y leases) y señalización cross-process vía `LISTEN/NOTIFY` (`RealtimeBus`).
- **`api` (FastAPI ASGI):** API REST v1 con soporte de `Idempotency-Key`, autenticación single-owner por cookie `HttpOnly`, búsqueda global (`GET /api/v1/search`), carga de adjuntos, vista de archivos/reportes, LiveKit tokens y stream SSE (`GET /api/v1/projects/{id}/events/stream`) con replay por `Last-Event-ID`.
- **`worker` (Python Async Worker):** Comparte imagen con `api` (`python -m app.worker`). Ejecuta corridas de agentes (`AgentRuntime`), sesiones CLI/ACP (`cli_session_runner`), el motor visual de flujos (`workflow_engine`), el planificador de rutinas (`scheduler`), compactación de contexto, consolidación de diario episódico y reconciliación de leases huérfanos.
- **`web` (Next.js 16 + TypeScript + Tailwind v4):** Workspace operativo con chats 1:1 y grupales, panel derecho modular (`Tareas`, `Board`, `Memoria`, `Activity`, `Archivos`, `Browser en Vivo`, `Rutinas`, `Voz`, `Settings`) y editor visual **Workflows Studio** (React Flow).
- **`playwright-mcp`:** Servidor MCP Streamable HTTP (`:8931/mcp`) publicado solo en `127.0.0.1`. Usa el Chromium embebido por defecto o se conecta por CDP al Google Chrome del host (`127.0.0.1:9222`) cuando está activo (ver [ADR-2026-11-29](decisions/2026-11-29-playwright-chrome-del-host.md)).
- **Clientes adicionales:**
  - **`desktop/` (Tauri v2 / Rust):** Envuelve el frontend web con System Tray, notificaciones nativas y auto-arranque del stack Docker.
  - **`mobile/` (Expo / React Native):** Cliente liviano conectado a la API REST para revisar estado de bots, aprobar acciones sensibles y responder solicitudes humanas.

---

## 2. Flujo de Ejecución y Tiempo Real

1. **Encolado transaccional:** Al enviar un mensaje, disparar una rutina o iniciar un workflow, la API persiste el registro de dominio (`Message`, `AgentRun` o `WorkflowRun`) y el item de `job_queue` en la misma transacción, notificando el canal `ade_jobs`.
2. **Concurrencia y serialización por lane:** El worker ejecuta hasta `worker_max_concurrency` (por defecto `6`) trabajos concurrentes, pero aplica un `asyncio.Lock` por `lane:{conversation_id}:{agent_id}` para evitar que el mismo agente pise su propio estado dentro de una misma conversación.
3. **Streaming y eventos (`RealtimeBus` + `DeltaBuffer`):**
   - En PostgreSQL, `RealtimeBus` usa `LISTEN/NOTIFY` en los canales `ade_events` y `ade_jobs` (con fallback pub/sub in-process para tests en SQLite).
   - `DeltaBuffer` agrupa deltas de texto durante el streaming del LLM y los publica sin saturar el límite de 8 KB de `NOTIFY`, persistiendo checkpoints periódicos.
   - El stream SSE entrega replay inicial desde `ExecutionEvent` usando `Last-Event-ID`, continúa por suscripción reactiva y hace reconciliación periódica cada 15 s como red de seguridad ante cortes.
4. **Pausas sin bloquear el worker:** Cuando una corrida entra en `awaiting_approval`, `awaiting_input` o `awaiting_subrun`, persiste su `checkpoint_json` y libera inmediatamente el slot del worker; al resolverse el bloqueo se encola `resume_run`.

---

## 3. Motores de Agentes (API LLM + CLI / ACP)

Cada `AgentProfile` selecciona su `ProviderConnection` de forma independiente:

- **Proveedores API (`openai_compatible`, `openrouter`, `opencode`, etc.):** Ejecutan el loop multi-paso de `AgentRuntime` usando `OpenAICompatibleAdapter` (SDK `AsyncOpenAI` con pool de conexiones), streaming de texto, `reasoning_effort`, captura de `finish_reason`, métricas (`input_tokens`, `output_tokens`, `cached_input_tokens`, `reasoning_tokens`, `ttft_ms`) y catálogo lazy de herramientas (`tools.search` / `tools.describe` / `tools.call`). Incluye autodescubrimiento local de **Ollama** (`:11434`) y **LM Studio** (`:1234`).
- **Proveedores CLI / ACP nativos (`opencode_cli`, `gemini_acp`, `antigravity_acp`):** Ejecutan el agente real desde el worker mediante `cli_session_runner.py`, conservando sesiones persistentes en `provider_sessions`, trabajando sobre **Git worktrees aislados** (`agent_worktrees`) y aplicando políticas de permisos ACP (`balanced`, `strict`, `auto`).
- **Mock determinista (`DeterministicMockAdapter`):** Activo cuando no hay proveedor configurado; garantiza reproducibilidad en demos y tests automatizados.

---

## 4. Fronteras de Módulos Internos (`backend/app/`)

| Módulo | Responsabilidad | Regla de dependencia |
|---|---|---|
| `core/` | Configuración (`pydantic-settings`), autenticación single-owner, cifrado Fernet, `SecretRedactor` y resolución de URLs host/contenedor. | Sin lógica de dominio de agentes. |
| `domain/` | Enums de estado (`AgentObservableStatus`, `RunStatus`, `RiskLevel`, etc.), contratos y excepciones puras. | **Cero imports** de `infrastructure` o `api`. |
| `orchestration/` | Parser de `@menciones` (`@slug`, `@todos`), política grupal determinista, control de profundidad (`max_delegation_depth`) y detección de ciclos. | Reglas puras testeables sin DB ni red. |
| `runtime/` | `ContextBuilder`, `AgentRuntime`, `cli_session_runner`, `workflow_engine`, `scheduler`, `entry_router`, `turn_director`, `agent_chat_service`, `handoff_rules_engine`, `delegation_service`, `acp_permissions`, `memory` (resumen + diario episódico) y `delta_buffer`. | Orquesta estado persistido y delega I/O externo a `tools/` e `infrastructure/`. |
| `tools/` | `ToolGateway` (43 herramientas base), `catalog_discovery` (catálogo lazy), `mcp_bridge` (MCP Streamable HTTP), `github_adapter` y `ops_adapters`. | Punto único y auditado de salida hacia sistemas externos. |
| `infrastructure/` | Modelos SQLAlchemy 2.0 y migraciones Alembic (`db/`), cola `job_queue` (`queue/`), `RealtimeBus` (`realtime/`), adaptadores LLM/CLI/ACP (`llm/`), gestión de repos y worktrees (`git/`), tokens LiveKit (`voice/`), push (`notifications/`) y observabilidad. | Implementa los adaptadores técnicos. |
| `api/` | Routers FastAPI v1 (`auth`, `projects`, `agents`, `conversations`, `runs_and_approvals`, `workspace`, `workflows`, `automation`, `skills`, `files`, `browser_live`, `git_workspace`, `handoff_rules`, `integrations`, `inbox_and_push`, `search`, `voice`). | Valida HTTP/auth y delega en servicios/runtime. |
| `presets/skills/` | Plantillas base `SKILL.md` por rol (`coder`, `frontend`, `backend`, `reviewer`, `qa`, `researcher`, `coordinator`, `monitor`, `instructor`). | Contenido declarativo reutilizable. |

---

## 5. Estructura del Frontend (`frontend/src/`)

- **`app/`:** Rutas App Router (`/login`, `/workspace`).
- **`components/`:** Componentes reutilizables (`BotAvatar`, sidebar del workspace, chat editorial, compositor con adjuntos y monitor de contexto, `GlobalSearchModal` con `Ctrl+K`, diálogos y notificaciones).
- **`features/`:** Módulos funcionales desacoplados:
  - `activity/` — Métricas, traza de corridas/tool calls y control de cola FIFO por agente.
  - `files/` — Visor de archivos/reportes del sandbox (Markdown y HTML seguro en `iframe` con lightbox) y **Browser en Vivo** sobre Playwright MCP.
  - `memory/` — Propuestas de memoria pendientes, hechos aprobados y diario episódico.
  - `settings/` — Secretos cifrados, proveedores globales/por proyecto, descubrimiento local, skills dinámicas, servidores MCP, checklist de permisos y rutinas.
  - `voice/` — Sesiones de voz (LiveKit o `local_sim`) con barge-in.
  - `workflows/` — **Workflows Studio** (editor visual de nodos con React Flow y galería de plantillas).

---

## 6. Decisiones de Arquitectura

El historial de decisiones técnicas que fijan límites y trade-offs está indexado en [docs/decisions/index.md](decisions/index.md).
