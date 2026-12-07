<div align="center">
  <img src="assets/icon.png" alt="Multi-Bot ADE" width="120" height="120" />
  <h1>Multi-Bot ADE (<code>mb-ade</code>)</h1>
  <p>Plataforma personal de orquestación y operación de agentes de IA persistentes con roles especializados, memoria durable, aprobaciones humanas, ejecución asíncrona verificable, integración MCP (Playwright, GitHub, HTTP) y soporte nativo para <code>opencode_cli</code> con Git worktrees aislados.</p>
  <p>
    <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+" height="20" />
    <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" height="20" />
    <img src="https://img.shields.io/badge/Next.js-16-000000?style=flat-square&logo=nextdotjs&logoColor=white" alt="Next.js 16" height="20" />
    <img src="https://img.shields.io/badge/PostgreSQL-18-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL 18" height="20" />
    <img src="https://img.shields.io/badge/Docker%20Compose-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose" height="20" />
  </p>
</div>

---

## Capturas de pantalla

<table>
  <tr>
    <td width="50%" align="center">
      <img src="assets/screenshots/workspace-dark-chat.png" alt="Chat editorial, avatares de bots y tablero derecho" />
      <br />
      <sub><strong>Workspace Dark:</strong> sidebar escaneable, avatares de bots, chat editorial y panel derecho redimensionable</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/screenshots/workspace-activity.png" alt="Observabilidad en Activity y Métricas" />
      <br />
      <sub><strong>Activity & Métricas:</strong> corridas, tokens, cache hit, TTFT, latencia y traza de tool calls</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="assets/screenshots/workspace-settings.png" alt="Configuración de secretos, proveedores LLM, MCP y permisos" />
      <br />
      <sub><strong>Configurar:</strong> secretos cifrados globales, proveedores (<code>opencode_cli</code> / API), MCP y permisos</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/screenshots/workspace-aurora.png" alt="Tema Aurora UI en Multi-Bot ADE" />
      <br />
      <sub><strong>Temas adaptables:</strong> <em>AI-Native</em> (claro), <em>Swiss Dark</em> y <em>Aurora UI</em></sub>
    </td>
  </tr>
</table>

---

## Características principales

- **Bots persistentes con personalidad y presets (`SKILL.md`):** creá agentes con rol (`@coder`, `@frontend`, `@backend`, `@reviewer`, `@qa`, `@researcher`, `@coordinator`), avatar personalizable (`BotAvatar`), presupuesto diario de tokens y modelo/proveedor independiente.
- **Chats 1:1 y Salas grupales orquestadas:** menciones `@slug` y `@todos`, respuestas citadas, modos *Equipo natural* y *Debate guiado* (Turn Director), diálogo controlado entre agentes (`max_agent_hops`) y botón de detención inmediata.
- **Panel derecho operativo y redimensionable:** alterná entre **Tareas & Aprobaciones**, **Board** (notas pasivas), **Memoria** (propuestas aprobables por humanos), **Activity**, **Rutinas** y **Voz** sin salir de la conversación.
- **Motor dual (API LLM + `opencode_cli` nativo):** conectá proveedores OpenAI-compatible/OpenCode Go o ejecutá `opencode` real en el worker con sesiones persistentes, `--variant` (`reasoning_effort`) y **Git worktrees aislados** por agente con diff, resumen automático y merge a `main`.
- **Capa gobernada de herramientas y MCP:** política *deny-by-default* con permisos granulares (`allow_auto`, `require_approval`, `deny`), secretos cifrados con Fernet, redacción automática de tokens y cliente **MCP Streamable HTTP** (`playwright-mcp` incluido en Docker).
- **Rutinas y Bandeja Activa global:** automatizaciones periódicas con publicación directa en el chat 1:1 del bot, contador de ejecuciones y notificaciones en tiempo real vía SSE (`Last-Event-ID`).

---

## Arquitectura

```mermaid
flowchart LR
  Web["Next.js 16 + Tailwind v4<br/>(/workspace · SSE)"] -->|REST + SSE| API["FastAPI + SQLAlchemy 2.0<br/>(Auth · ToolGateway · Vault)"]
  API --> DB[("PostgreSQL 18<br/>Estado + Cola SKIP LOCKED")]
  Worker["Worker Asíncrono<br/>(LLM + opencode_cli + Rutinas)"] <--> DB
  Worker --> MCP["MCP Streamable HTTP<br/>(playwright-mcp / externos)"]
  Worker --> Git["Git Worktrees Aislados"]
```

- **Backend (`backend/`):** Python 3.12+ · FastAPI · SQLAlchemy 2.0 Async · Alembic · Cola transaccional sobre PostgreSQL 18 (`SKIP LOCKED`).
- **Frontend (`frontend/`):** Next.js 16 (App Router, TypeScript) · Tailwind CSS v4 · Componentes modulares + `EventSource` SSE.
- **Infraestructura (`docker-compose.yml`):** `db` (Postgres 18), `api`, `worker`, `web` y `playwright-mcp` listos para levantar con un comando.

---

## Arranque rápido con Docker Compose

1. Copiá el archivo de entorno y configurá tus claves locales:

```bash
cp .env.example .env
# Editá ADE_MASTER_KEY, ADE_SESSION_SECRET y ADE_OWNER_PASSWORD en .env
```

2. Levantá toda la plataforma:

```bash
docker compose up --build -d
```

3. Accesos:
   - **Web UI:** `http://localhost:3000`
   - **API Healthcheck:** `http://localhost:8000/healthz` (o el puerto configurado en `ADE_API_PORT`)
   - **Playwright MCP:** `http://localhost:8931/mcp` (solo loopback; desde los contenedores: `http://playwright-mcp:8931/mcp`)

### Navegador real del host (CDP y sesiones persistentes)

El servicio `playwright-mcp` usa por defecto el Chromium incluido en la imagen. Para flujos interactivos o sitios que requieran sesiones persistentes, el MCP puede conectarse al Google Chrome instalado en el host mediante Chrome DevTools Protocol (CDP):

```powershell
.\scripts\start-agent-browser.ps1 -Url "https://ejemplo.com"
```

El script inicia Chrome con un perfil exclusivo para agentes (`%LOCALAPPDATA%\MultiBotADE\chrome-agent-profile`), habilita CDP únicamente en `127.0.0.1:9222`, espera a que la página cargue y recrea `playwright-mcp` conectado al Chrome del host.

`scripts/start-native.ps1` ejecuta este paso automáticamente antes de levantar `playwright-mcp`, porque el MCP solo detecta el Chrome del host al arrancar. Si no querés el navegador de agentes, pasá `-NoAgentBrowser`.

Por defecto corre **headless** (sin ventana visible, en segundo plano) y el perfil conserva la sesión entre ejecuciones.

- Si necesitás interactuar manualmente con una página, ejecutá el script con `-Visible`.
- No inicies sesión con cuentas personales en el perfil de agentes.
- Si no hay Chrome del host disponible, `playwright-mcp` usa automáticamente el Chromium incluido en el contenedor.

---

## Desarrollo local (sin Docker para API/Web)

```bash
# Backend
cd backend
uv sync
uv run pytest

# Frontend
cd frontend
pnpm install
pnpm typecheck
pnpm dev
```

---

## Estructura del repositorio

```text
├── assets/
│   ├── icon.png          # Icono oficial del proyecto
│   └── screenshots/      # Capturas de pantalla para documentación
├── backend/
│   ├── app/
│   │   ├── api/          # Endpoints REST y stream SSE
│   │   ├── core/         # Configuración, seguridad, cifrado y redacción
│   │   ├── infrastructure/ # DB (SQLAlchemy/Alembic), Git worktrees y LiveKit
│   │   ├── presets/skills/ # Plantillas SKILL.md por rol
│   │   ├── runtime/      # Scheduler, context builder, runners LLM y opencode_cli
│   │   └── tools/        # ToolGateway y bridge MCP Streamable HTTP
│   └── tests/            # Tests unitarios y de integración
├── frontend/
│   ├── src/
│   │   ├── app/          # Rutas Next.js (/login, /workspace)
│   │   ├── components/   # BotAvatar, sidebar, chat editorial, composer y panel derecho
│   │   └── features/     # Activity, Memory, Settings, Voice & Routines
│   └── tests/e2e/        # Suite E2E con Playwright
└── docker-compose.yml
```
