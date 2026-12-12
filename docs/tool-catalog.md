# Catálogo de Herramientas — Multi-Bot ADE (`mb-ade`)

> **Fuente de verdad en código:** `backend/app/tools/gateway.py` (`build_default_tool_registry()`), `backend/app/tools/catalog_discovery.py` y `backend/app/tools/mcp_bridge.py`.

---

## 1. Principios y Ciclo de Vida

Toda herramienta —propia o MCP— pasa por el mismo flujo gobernado:

1. **Exposición filtrada y Catálogo Lazy:** Al modelo solo se le exponen las herramientas para las que el agente tiene permiso (las `critical` nunca se listan). Cuando `enable_lazy_tool_catalog = True`, el runtime expone las herramientas principales junto con los meta-tools `tools.search`, `tools.describe` y `tools.call` para descubrir e invocar el resto bajo demanda sin inflar los tokens de entrada.
2. **Validación de argumentos y truncamiento:** Si el modelo emite JSON inválido o truncado (`_parse_error`, por ejemplo al alcanzar `max_output_tokens`), el gateway/runner falla de inmediato con un error diagnóstico en lugar de ejecutar el handler con argumentos rotos o solicitar una aprobación inválida.
3. **Permisos, riesgo y aprobación:** `ToolGateway` verifica `ToolPermission` (con la excepción `low`/`medium` de `fast_mode`), evalúa `RiskLevel` (incluyendo la clasificación dinámica de `sandbox.run_command`) y pausa en `awaiting_approval` cuando corresponde.
4. **Auditoría y aislamiento:** Cada invocación genera un registro `ToolExecution` con `idempotency_key = "{run_id}:{step_index}:{tool_call_id}"`, argumentos redactados, estado final y duración. El resultado vuelve al modelo envuelto en `<untrusted_external_data>`.

Las herramientas externas vía **MCP Streamable HTTP** se registran dinámicamente como `mcp:<servidor>.<acción>` (riesgo `medium` por defecto) y pasan exactamente por las mismas reglas de permisos, cuotas y auditoría.

---

## 2. Inventario de Herramientas Registradas (43 acciones)

### 2.1 Orquestación y Conversación (7)

| Tool | Riesgo | Descripción |
|---|---|---|
| `orchestrator.delegate_task` | `medium` | Delega una subtarea acotada a otro agente del proyecto enviando únicamente un `ContextPacket` explícito (con control de profundidad y anti-ciclos). |
| `conversation.invite_agent` | `high` | Solicita autorización humana para sumar a otro agente del proyecto a la conversación actual (1:1 o grupal). |
| `conversation.reply_to_agent` | `medium` | Responde en chat grupal a un compañero para una pregunta puntual, corrección o acuerdo breve (máximo 2 intercambios por pedido). |
| `conversation.history` | `low` | Lee historial previo de la conversación actual (paginado por `before_sequence`, lectura parcial por `message_id` + `offset` o búsqueda por `query`). |
| `conversation.search_messages` | `low` | Busca por texto en mensajes anteriores de la conversación actual. |
| `conversation.remember` | `low` | Guarda un hecho o decisión compartida para todos los miembros de la sala (hasta 500 caracteres). |
| `conversation.forget_memory` | `low` | Elimina una memoria compartida de la sala mediante su `memory_id`. |

### 2.2 Tareas y Tablero (6)

| Tool | Riesgo | Descripción |
|---|---|---|
| `task.request_human_input` | `medium` | Pausa la corrida y crea una solicitud `human_input_request` en la bandeja del usuario. |
| `task.list` | `low` | Lista las tareas del proyecto (por defecto filtradas a las asignadas/creadas por el agente). |
| `task.create` | `medium` | Crea una nueva tarea en el proyecto con asignación opcional por `slug`. |
| `task.complete` | `medium` | Marca como completada una tarea asignada o creada por el agente y deja registro de resolución en el tablero. |
| `board.post_note` | `medium` | Publica una nota informativa (`finding`, `decision`, `blocker`, `progress`) en el tablero compartido. |
| `board.list_notes` | `low` | Consulta las notas recientes del tablero del proyecto. |

### 2.3 Memoria, Skills y Rutinas (5)

| Tool | Riesgo | Descripción |
|---|---|---|
| `memory.propose_fact` | `medium` | Propone un hecho o preferencia durable para la memoria privada del agente (queda `pending` hasta aprobación humana). |
| `skills.list` | `low` | Lista las skills dinámicas asignadas al agente y su modo de carga (`always` / `on_demand`). |
| `skills.load` | `low` | Carga el contenido Markdown completo de una skill bajo demanda por su `slug`. |
| `routines.list` | `low` | Lista las rutinas programadas del agente dentro del proyecto. |
| `routines.schedule_once` | `medium` | Agenda una rutina o recordatorio único (`once`) indicando `in_minutes` o `run_at_iso`. |

### 2.4 Sandbox y Terminal (9)

| Tool | Riesgo | Descripción |
|---|---|---|
| `sandbox.read_file` | `low` | Lee un archivo dentro del sandbox o worktree (hasta 24 000 caracteres; soporta `start_line` y `end_line`). |
| `sandbox.list_files` | `low` | Lista archivos dentro del sandbox o worktree autorizado. |
| `sandbox.search_text` | `low` | Busca texto case-insensitive en archivos del sandbox/worktree. |
| `sandbox.write_file` | `medium` | Crea o sobrescribe un archivo dentro del sandbox o worktree aislado. |
| `sandbox.edit_file` | `medium` | Reemplaza un bloque exacto de texto en un archivo del sandbox o worktree. |
| `sandbox.write_report` | `medium` | Guarda un archivo o reporte (`.md`, `.html`, `.json`, `.txt`, etc.) en `sandbox_workspace/reports/` para verlo en la pestaña **Archivos**. |
| `sandbox.write_draft_report` | `high` | Escribe un borrador `.md` en `sandbox_workspace/drafts/` (requiere aprobación humana). |
| `sandbox.run_command` | `medium` / `high` / `critical`* | Ejecuta comandos shell en el workspace/worktree. *Clasificación dinámica: verificación segura = `medium`, comandos arbitrarios/pipes = `high`, destructivos = `critical` (bloqueado). |
| `sandbox.delete_all` | `critical` | Operación destructiva bloqueada incondicionalmente en código. |

### 2.5 Git Local / Worktree (4)

| Tool | Riesgo | Descripción |
|---|---|---|
| `git.status` | `low` | Muestra la rama y archivos modificados en el repo o worktree del agente. |
| `git.diff` | `low` | Muestra el diff actual en el repo o worktree del agente. |
| `git.log` | `low` | Lista los últimos commits del repo o worktree actual. |
| `git.commit` | `medium` | Crea un commit local en la rama/worktree del agente (sin `push`). |

### 2.6 GitHub (8)

Todas las acciones de GitHub validan `constraints_json.allowed_repos` (fail-closed) y resuelven el token desde `SecretCredential`.

| Tool | Riesgo | Descripción |
|---|---|---|
| `github.list_issues` | `low` | Lista issues de un repositorio permitido. |
| `github.get_issue` | `low` | Obtiene el detalle de un issue. |
| `github.list_prs` | `low` | Lista Pull Requests de un repositorio permitido. |
| `github.get_pr` | `low` | Obtiene el detalle de un Pull Request. |
| `github.read_file` | `low` | Lee un archivo de un repositorio permitido. |
| `github.create_issue` | `high` | Crea un issue en GitHub (aprobación humana obligatoria). |
| `github.add_issue_comment` | `high` | Comenta en un issue o PR de GitHub (aprobación humana obligatoria). |
| `github.delete_repo` | `critical` | Operación destructiva bloqueada incondicionalmente en código. |

### 2.7 Operaciones, HTTP y Analítica (4)

| Tool | Riesgo | Descripción |
|---|---|---|
| `http.probe` | `low` | Consulta HTTP `GET` acotada a `constraints_json.allowed_domains`, bloqueando IPs privadas. |
| `http.request` | `high` | Petición HTTP (`GET`/`POST`/`PUT`/`PATCH`) sobre HTTPS a `allowed_domains`, con credencial inyectada opcional y aprobación humana obligatoria. |
| `posthog.query_events` | `low` | Consulta de solo lectura de eventos recientes en PostHog. |
| `cloudflare.purge_cache` | `high` | Purga de caché de una zona en `constraints_json.allowed_zones` (aprobación humana obligatoria). |

---

## 3. Meta-Tools del Catálogo Lazy (3)

Cuando `enable_lazy_tool_catalog` está activo y el agente dispone de herramientas diferidas, el runtime agrega automáticamente:
- `tools.search` — busca herramientas disponibles del agente por palabra clave.
- `tools.describe` — devuelve el esquema de parámetros completo de las herramientas consultadas.
- `tools.call` — invoca una herramienta diferida manteniendo exactamente los mismos controles de `ToolGateway`.

---

## 4. Contexto Inyectado por `ContextBuilder`

Además de las herramientas explícitas, `ContextBuilder` inyecta de forma estructurada y acotada en el prompt de sistema:
- Identidad del agente, estilo de respuesta del proyecto y skills con modo `always`.
- Memoria privada aprobada (`AgentMemoryEntry`) y notas recientes del diario episódico (`AgentEpisodicNote`).
- Memorias compartidas de la conversación (`ConversationMemory`) y resumen incremental si la sala fue compactada.
- Lista de compañeros del proyecto (`slug`, nombre, estado) y tareas abiertas asignadas al agente.
- Fecha y hora actual (para razonar sobre plazos, reportes y rutinas).

---

## 5. Checklist para Agregar una Nueva Herramienta

1. Definir `ToolSpec` en `build_default_tool_registry()` con `RiskLevel` acorde a [security-model.md](security-model.md).
2. Validar argumentos explícitamente y aplicar constraints **fail-closed** (`allowed_domains`, `allowed_repos`, etc.).
3. Nunca exponer secretos al modelo: resolverlos vía `ctx` / `SecretCredential` dentro del adaptador.
4. Aplicar timeouts explícitos y devolver errores claros (`failed`), nunca éxito silencioso.
5. Verificar redacción de argumentos y salida con `SecretRedactor`.
6. Agregar tests cubriendo caso permitido, sin permiso, constraint violada y aprobación (si aplica).
7. Actualizar el preset/checklist en `frontend/src/features/settings/AgentToolsChecklist.tsx` y este catálogo.
