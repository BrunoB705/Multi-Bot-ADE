# Estrategia de Testing — Multi-Bot ADE (`mb-ade`)

---

## 1. Principio Central

Todas las invariantes críticas del sistema —permisos *deny-by-default*, aprobaciones con `args_sha256` y expiración, máquinas de estado, idempotencia, turnos grupales, anti-ciclos de delegación, cola FIFO, workflows, rutinas Cron, redacción de secretos y recuperación de fallos— se verifican de forma **100 % determinista** mediante `DeterministicMockAdapter` y adaptadores simulados, sin depender de LLMs externos ni de red.

---

## 2. Niveles de Prueba

### 2.1 Pruebas Unitarias (`backend/tests/unit/`)

16 módulos enfocados en lógica pura sin dependencia de infraestructura pesada:
- Orquestación y turnos: `test_orchestration_policies.py`, `test_delegation_rules.py`, `test_entry_router.py`, `test_turn_director.py`, `test_agent_chat_policies.py`.
- Runtime, contexto y memoria: `test_context_builder.py`, `test_delta_buffer.py`, `test_memory_attribution.py`.
- Gateway LLM y CLI/ACP: `test_model_gateway.py`, `test_opencode_cli.py`, `test_gemini_acp.py`.
- Seguridad, herramientas y MCP: `test_security_and_domain.py`, `test_tool_allowlists.py`, `test_lazy_tool_catalog.py`, `test_mcp_bridge_and_sandbox.py`, `test_healthz.py`.

### 2.2 Pruebas de Integración (`backend/tests/integration/` + `backend/tests/test_*.py`)

Más de 25 módulos que ejercitan la API FastAPI, SQLAlchemy Async, el worker y los servicios reales de punta a punta:
- Autenticación, proyectos, agentes, presets y formas de avatar (`test_auth.py`, `test_projects_and_agents.py`, `test_group_participants_and_presets.py`, `test_files_and_avatar_shapes.py`).
- Flujos completos de chat, streaming, adjuntos, memoria y compactación (`test_first_increment_e2e.py`, `test_streaming_and_natural_group.py`, `test_fluid_agent_chat.py`, `test_attachments_and_browser_live.py`, `test_context_and_episodic_memory.py`, `test_memory_and_continuity.py`).
- Orquestación multi-agente, cola FIFO y herramientas (`test_multi_agent_orchestration.py`, `test_agent_fifo_queue.py`, `test_multi_tool_and_crud.py`, `test_essential_tools.py`, `test_approval_expiry.py`, `test_medium_tool_quota.py`).
- Proveedores CLI/ACP, GitHub, MCP, skills, voz, rutinas y workflows (`test_phase3_workspace_and_opencode.py`, `test_phase4_github_and_mcp.py`, `test_phase5_voice_sessions.py`, `test_phase6_automation_and_budgets.py`, `test_gemini_acp_and_local_discovery.py`, `test_global_providers.py`, `test_skills_system.py`, `test_cron_and_oneshot_routines.py`, `test_global_routines.py`, `test_fast_mode_and_live_activity.py`, `test_workflows.py`, `test_ideas_features.py`).
- Compatibilidad real con PostgreSQL 18 (`test_postgres18_real.py`).

### 2.3 Pruebas de Fallos y Resiliencia (`backend/tests/failure/`)

4 módulos dedicados a escenarios adversos:
- `test_double_execution.py` — idempotencia y protección frente a doble ejecución.
- `test_lease_heartbeat.py` — expiración y renovación de leases del worker.
- `test_queue_recovery.py` — recuperación de jobs huérfanos tras reinicio abrupto.
- `test_phase3_failure_modes.py` — caídas de proveedor, timeouts, aprobaciones expiradas/adulteradas y reconexión SSE con `Last-Event-ID`.

### 2.4 Frontend: Typecheck, Build y E2E (`frontend/`)

- **Chequeo de tipos y build:** `pnpm typecheck` (`tsc --noEmit`) y `pnpm build`.
- **End-to-End con Playwright (`frontend/tests/e2e/workspace.spec.ts`):** valida login, creación de proyecto/agentes, chat, bandeja de aprobaciones y flujo operativo en navegador real.

---

## 3. Comandos de Ejecución

```bash
# Backend: suite completa
cd backend
uv run pytest

# Backend: solo unitarias / fallos / integración
uv run pytest tests/unit
uv run pytest tests/failure
uv run pytest tests/integration

# Backend: lint
uv run ruff check .

# Frontend: tipos, build y E2E
cd frontend
pnpm typecheck
pnpm build
pnpm test:e2e
```
