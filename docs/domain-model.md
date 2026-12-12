# Modelo de Dominio — Multi-Bot ADE (`mb-ade`)

> **Fuente de verdad en código:** `backend/app/infrastructure/db/models.py` y `backend/app/domain/enums.py`.

---

## 1. Entidades Principales

### 1.1 Identidad, Proyecto y Conectividad

- **`User` (`users`):** Cuenta owner del despliegue (preparada para extensión multi-usuario sin migraciones destructivas).
- **`Project` (`projects`):** Espacio de trabajo raíz que aísla agentes, conversaciones, tareas, tablero, workflows, rutinas y configuración (`response_style`: `warm | direct | detailed`, repo Git anclado opcional).
- **`SecretCredential` (`secret_credentials`):** Secretos cifrados en reposo con `ADE_MASTER_KEY` (Fernet). Pueden ser globales o acotados a un proyecto; nunca se exponen en texto plano ni al LLM.
- **`ProviderConnection` (`provider_connections`):** Conexión de proveedor LLM o CLI/ACP (`openai_compatible`, `openrouter`, `opencode`, `opencode_cli`, `gemini_acp`, `antigravity_acp`), con `base_url`, `credential_id` opcional y alcance global o por proyecto.
- **`ProviderSession` (`provider_sessions`):** Sesión persistente asociada a un proveedor CLI/ACP (`opencode_cli`, `gemini_acp`, `antigravity_acp`) por agente y conversación/contexto.
- **`McpServerConfig` (`mcp_server_configs`):** Configuración de servidores MCP Streamable HTTP (globales o por proyecto), con URL, credencial opcional y estado activo.
- **`PushDeviceToken` (`push_device_tokens`):** Tokens de dispositivos registrados (por ejemplo Expo en cliente móvil) para alertas de aprobaciones o resúmenes de worktree.

### 1.2 Agentes, Skills y Memoria

- **`AgentProfile` (`agent_profiles`):** Identidad persistente del bot (`slug` único por proyecto, `name`, `avatar_color`, `avatar_shape`, `system_instructions`, `provider_connection_id`, `model_id`, `talker_model_id` opcional, `max_steps`, presupuesto diario de tokens, `config_json` con `reasoning_effort`, `max_output_tokens`, `acp_permission_mode`, `is_enabled`).
- **`SkillPack` (`skill_packs`) y `AgentSkillLink` (`agent_skills`):** Paquetes `SKILL.md` reutilizables (importados manualmente, por URL o desde sandbox) vinculados a cada agente en modo `always` o `on_demand`.
- **`AgentMemoryEntry` (`agent_memory_entries`):** Memoria privada explícita por agente con origen (`manual | agent_proposal`) y estado (`pending | approved`). Las propuestas generadas por el agente no se activan hasta aprobación humana.
- **`AgentEpisodicNote` (`agent_episodic_notes`):** Diario episódico diario consolidado por agente para preservar continuidad entre sesiones y conversaciones.
- **`AgentWorktree` (`agent_worktrees`):** Rama y Git worktree aislado asignado a un agente sobre el repositorio del proyecto (`active | merged | discarded`), con `diff_stat`, `files_changed_json` y resumen en lenguaje natural (`change_summary`).

### 1.3 Conversaciones y Orquestación

- **`Conversation` (`conversations`):** Sala `direct` o `group`, con `coordinator_agent_id` opcional, modo grupal (`natural | guided_debate`) y resumen incremental persistido para compactación de contexto.
- **`ConversationParticipant` (`conversation_participants`):** Miembros (`user` o `agent`) que participan en una conversación.
- **`ConversationAgentCursor` (`conversation_agent_cursors`):** Cursor de lectura por agente dentro de una conversación para evitar reprocesar mensajes ya vistos.
- **`ConversationMemory` (`conversation_memories`):** Hechos o decisiones compartidas dentro de una sala específica (gestionables vía `conversation.remember` / `conversation.forget_memory`).
- **`Message` (`messages`):** Mensajes persistidos (`sender_type`: `user | agent | system`, `message_type`: `chat | progress_ack | result | error`, secuencia monotónica y metadatos de adjuntos/citas/streaming).
- **`HandoffRule` (`handoff_rules`):** Reglas declarativas de traspaso entre agentes con condición (`always | keyword_match | approved | on_changes`) y aprobación humana opcional.
- **`VoiceSession` (`voice_sessions`):** Sesiones de voz vinculadas a una conversación (LiveKit o `local_sim`).

### 1.4 Ejecución, Cola y Auditoría

- **`AgentRun` (`agent_runs`):** Ejecución auditable de un agente. Guarda `status`, `trigger_type`, `parent_run_id` y `delegation_depth` para delegaciones, `checkpoint_json` para reanudación, prioridad/cola FIFO, tokens (`input`, `output`, `cached`, `reasoning`), `ttft_ms`, `provider_name`, `model_id` y `error_message`.
- **`ExecutionEvent` (`execution_events`):** Traza inmutable y ordenada paso a paso (`run_queued`, `run_started`, `model_request_started`, `model_response_received`, `tool_call_requested`, `approval_requested`, `tool_call_succeeded`, `tool_call_failed`, `worktree_summary_ready`, `run_completed`, `run_failed`, `run_cancelled`). Sirve como cursor `Last-Event-ID` para SSE.
- **`JobQueueItem` (`job_queue`):** Cola durable en PostgreSQL (`pending | running | completed | failed | dead`) con `lease_expires_at`, `worker_id`, reintentos y recuperación automática de huérfanos.
- **`IdempotencyRecord` (`idempotency_records`):** Registro de claves `Idempotency-Key` para garantizar mutaciones HTTP seguras ante reintentos.
- **`ToolPermission` (`tool_permissions`):** Permiso granular por `(project_id, agent_id, tool_name, action_name)` con política (`deny | allow_auto | require_approval`) y `constraints_json` (`allowed_domains`, `allowed_repos`, `allowed_zones`, etc.).
- **`ToolExecution` (`tool_executions`):** Auditoría de cada invocación de herramienta con `idempotency_key`, `risk_level`, `status`, `redacted_args_json`, resultado redactado, duración y error.
- **`Approval` (`approvals`):** Solicitud de aprobación humana de uso único (`pending | approved | rejected | expired`), atada a `args_sha256`, con `expires_at` y `consumed_at`.

### 1.5 Supervisión, Rutinas y Workflows

- **`Task` (`tasks`):** Unidad de trabajo o pedido humano (`normal | human_input_request | approval_link`), con prioridad (`low | medium | high | urgent`) y estado (`pending | in_progress | awaiting_input | awaiting_approval | done | blocked | failed | cancelled`).
- **`BoardNote` (`board_notes`):** Notas pasivas compartidas del proyecto (`finding | decision | blocker | progress`). Nunca disparan ejecución automática.
- **`Routine` (`routines`), `GlobalRoutine` (`global_routines`) y `RoutineExecution` (`routine_executions`):** Automatizaciones programadas por intervalo, expresión Cron (con zona horaria IANA) o disparo único (`once`), con soporte de `fast_mode`, contador de ejecuciones y pausa automática ante fallos consecutivos.
- **`Workflow` (`workflows`), `WorkflowRun` (`workflow_runs`) y `WorkflowNodeRun` (`workflow_node_runs`):** Definición y trazabilidad nodo a nodo de pipelines visuales construidos en **Workflows Studio**.

---

## 2. Estado Observable Derivado del Agente

El estado visible en la interfaz (`AgentObservableStatus`) siempre se deriva del estado real de las entidades persistidas, nunca de un booleano mantenido manualmente:

1. `disabled` — si `agent.is_enabled == false`.
2. `failed` — si la última corrida reciente falló sin resolución posterior.
3. `awaiting_approval` — si existe al menos una corrida en `awaiting_approval`.
4. `waiting_for_input` — si existe al menos una corrida en `awaiting_input`.
5. `in_call` — si el agente participa en una `VoiceSession` activa.
6. `working` / `thinking` — si existe una corrida en `running` (según etapa/tool activa).
7. `idle` — en cualquier otro caso.

---

## 3. Máquinas de Estado Clave

- **`RunStatus`:** `queued` → `running` → (`awaiting_approval` | `awaiting_input` | `awaiting_subrun` → `running`) → `completed` | `failed` | `cancelled`.
- **`RunTriggerType`:** `user_message`, `mention`, `entry_router`, `agent_reply`, `agent_mention`, `agent_director`, `delegation`, `manual_task`, `scheduled_routine`, `workflow_node`.
- **`ToolExecutionStatus`:** `pending_approval`, `running`, `succeeded`, `failed`, `permission_denied`, `rejected`.
- **`WorkflowRunStatus`:** `queued`, `running`, `awaiting_approval`, `completed`, `failed`, `cancelled`.
- **`WorkflowNodeRunStatus`:** `pending`, `running`, `awaiting_approval`, `completed`, `failed`, `skipped`.
