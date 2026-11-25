# Multi-Bot ADE (`mb-ade`)

Plataforma personal de coordinación y operación de agentes de IA persistentes con contextos aislados, orquestación determinista, ejecución asíncrona verificable y capa gobernada de herramientas con aprobaciones humanas.

> **Nota de marca:** `Multi-Bot ADE` (`mb-ade`) es el identificador provisorio neutral hasta definir el nombre definitivo. El nombre visible se configura desde `ADE_APP_DISPLAY_NAME` / `NEXT_PUBLIC_APP_DISPLAY_NAME`.

## Arquitectura resumida

- **Backend (`backend/`):** Python 3.12+ · FastAPI · SQLAlchemy 2.0 Async · Alembic · Worker asíncrono sobre PostgreSQL 18 (`SKIP LOCKED` + polling).
- **Frontend (`frontend/`):** Next.js 16 (App Router, TypeScript) · Tailwind CSS · estado local de React (`useState`) · SSE con reconexión `Last-Event-ID`.
- **Persistencia (`db`):** PostgreSQL 18 (único motor de estado y cola en el MVP; la entrega de eventos es por polling).

## Arranque rápido con Docker Compose

```bash
cp .env.example .env
# Editá ADE_MASTER_KEY, ADE_SESSION_SECRET y ADE_OWNER_PASSWORD en .env
docker compose up --build -d
```

- Web UI: `http://localhost:3000`
- API Healthcheck: `http://localhost:8000/healthz`

## Desarrollo local (sin Docker para API/Web)

```bash
# Backend
cd backend
uv sync
uv run pytest

# Frontend
cd frontend
pnpm install
pnpm dev
```

Para regenerar el PDF de la guía: `node scripts/build-guide-pdf.mjs`. Usa el Playwright
instalado en `frontend/`.

## Documentación técnica

- [Guía de uso](docs/guia-de-uso.md) · [PDF en Releases](/releases/latest)
- [Plan de implementación](docs/implementation-plan.md)
- [Arquitectura](docs/architecture.md)
- [Modelo de dominio](docs/domain-model.md)
- [Modelo de seguridad](docs/security-model.md)
- [Estrategia de testing](docs/testing-strategy.md)
- [Riesgos y spikes](docs/risks-and-spikes.md)
- [Decisiones de arquitectura (ADRs)](docs/decisions/)
