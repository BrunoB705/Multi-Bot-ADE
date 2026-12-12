# Modelo de Seguridad — Multi-Bot ADE (`mb-ade`)

> **Fuentes de verdad en código:** `backend/app/tools/gateway.py`, `backend/app/runtime/acp_permissions.py`, `backend/app/core/security.py` y `backend/app/core/config.py`.

---

## 1. Principio *Deny by Default*

Un agente recién creado (sin presets aplicados) posee **cero permisos** sobre herramientas externas. Toda acción ejecutada a través de `ToolGateway` requiere un registro explícito `ToolPermission(project_id, agent_id, tool_name, action_name, policy, constraints_json)`.

### Excepción controlada: `fast_mode` (rutinas y nodos de workflow)

En corridas con `fast_mode=True` (rutinas en modo directo o nodos de workflow marcados con `fastMode`), `ToolGateway` auto-permite herramientas de riesgo **`low`** y **`medium`** siempre que no exista un `ToolPermission` explícito con política `deny`.
- Las herramientas **`high`** siguen exigiendo aprobación humana obligatoria.
- Las herramientas **`critical`** siguen bloqueadas incondicionalmente en código.

---

## 2. Matriz de Riesgo y Cuotas

| Nivel | Ejemplos | Política por defecto |
|---|---|---|
| **`low`** | Lectura de sandbox (`sandbox.read_file`, `list_files`, `search_text`), lectura de Git/GitHub, `http.probe`, `board.list_notes`, `task.list`, `skills.list/load` | `allow_auto` con permiso explícito + auditoría en `ToolExecution`. |
| **`medium`** | `board.post_note`, `task.create/complete`, `orchestrator.delegate_task`, `memory.propose_fact`, `sandbox.write_file/edit_file/write_report`, `git.commit`, `mcp:*`, comandos shell de verificación segura | `allow_auto` con cuota compartida por corrida (`max_medium_tool_calls_per_run = 100`) + auditoría. |
| **`high`** | `github.create_issue`, `github.add_issue_comment`, `http.request`, `cloudflare.purge_cache`, `sandbox.write_draft_report`, `conversation.invite_agent`, comandos shell arbitrarios o con pipes/redirección | **`require_approval` obligatorio** mediante `Approval` de uso único. |
| **`critical`** | `sandbox.delete_all`, `github.delete_repo`, comandos shell destructivos (`rm -rf /`, `git push --force`, etc.) | **Bloqueado incondicionalmente en código** antes de consultar permisos. |

### Clasificación dinámica de `sandbox.run_command`

En lugar de asignar un nivel fijo a la terminal, `classify_shell_command_risk()` inspecciona cada comando antes de evaluar permisos:
- Patrones destructivos o comando vacío → **`critical`** (bloqueado).
- Pipes (`|`), redirecciones (`>`), sustitución de comandos (`` ` ``, `$(`), encadenamiento (`;`) o comandos fuera de la lista segura → **`high`** (aprobación humana obligatoria).
- Comandos de verificación seguros (`pytest`, `ruff`, `git status`, `git diff`, `pnpm typecheck`, etc.) → **`medium`**.

---

## 3. Aprobaciones Humanas de Uso Único

Cuando una acción requiere aprobación (`risk_level == high` o `policy == require_approval`):

1. `ToolGateway` calcula un hash determinista de los argumentos canónicos:
   `args_sha256 = sha256(canonical_json(tool_name, action_name, arguments))`.
2. Crea una `ToolExecution` en `pending_approval` y un registro `Approval(status="pending", args_sha256=..., redacted_args_json=..., expires_at=now + approval_ttl_seconds)` (por defecto `approval_ttl_seconds = 3600`, 1 hora).
3. El `AgentRun` guarda `checkpoint_json` y pausa en `awaiting_approval` liberando el slot del worker.
4. Al aprobarse y reanudarse la corrida, `ToolGateway` verifica que:
   - `approval.status == "approved"`,
   - `approval.consumed_at IS NULL`,
   - `now < approval.expires_at` (la expiración gana siempre sobre `approved`),
   - y `args_sha256` coincide exactamente con la invocación a ejecutar.
5. Marca `consumed_at = now()` en la misma ejecución para garantizar **uso único**.

---

## 4. Políticas de Permisos para Proveedores CLI / ACP

Para agentes que ejecutan herramientas nativas vía ACP (`gemini_acp` / `antigravity_acp`), `acp_permissions.py` aplica una política configurable por agente en `agent.config_json["acp_permission_mode"]`:

- **`balanced` (por defecto):** auto-aprueba lecturas/búsquedas/razonamiento, ediciones dentro del workspace o worktree aislado del agente y comandos de verificación seguros; pide aprobación humana para comandos riesgosos o rutas fuera del workspace; rechaza comandos críticos.
- **`strict`:** cualquier acción que no sea solo lectura, búsqueda o razonamiento pide aprobación humana.
- **`auto`:** aprueba operaciones automáticamente salvo comandos críticos destructivos, que siempre se rechazan.

---

## 5. Aislamiento de Archivos, Red y Navegador

- **Sandbox de archivos:** Todas las rutas de `sandbox.*` se resuelven con validación anti-traversal (rechazo de `..` y escapes fuera de la raíz autorizada o del Git worktree del agente). `sandbox.write_report` escribe exclusivamente dentro de `sandbox_workspace/reports/`.
- **Git worktrees aislados:** Los agentes que editan un repositorio anclado trabajan en ramas/worktrees dedicados (`AgentWorktree`), evitando conflictos con `main` o entre agentes hasta que el usuario revisa el diff y aprueba el merge.
- **Allowlists fail-closed en red:**
  - `http.probe` y `http.request` requieren `constraints_json.allowed_domains`, bloquean IPs privadas/no globales y `http.request` exige HTTPS sin seguir redirecciones.
  - `github.*` exige `constraints_json.allowed_repos`.
  - `cloudflare.purge_cache` exige `constraints_json.allowed_zones`.
- **Playwright MCP y Chrome del host:**
  - El servicio `playwright-mcp` se publica únicamente en `127.0.0.1:8931` y valida el header `Host` con `--allowed-hosts` para prevenir DNS rebinding.
  - El Chrome del host para agentes (ver [ADR-2026-11-29](decisions/2026-11-29-playwright-chrome-del-host.md)) escucha CDP solo en `127.0.0.1:9222` y utiliza un perfil dedicado separado del perfil personal del usuario.

---

## 6. Protección frente a Prompt Injection y Fuga de Secretos

1. **Delimitación estricta de datos externos:** Los resultados de herramientas y fuentes externas se devuelven envueltos en `<untrusted_external_data>`, nunca como instrucciones de sistema.
2. **Invariante de permisos:** Ningún contenido externo ni el prompt del modelo puede ampliar `ToolPermission`, modificar `constraints_json` ni saltear `ToolGateway`.
3. **Secretos cifrados en reposo:** Las credenciales (`SecretCredential`) se cifran con Fernet usando `ADE_MASTER_KEY` y se resuelven en el adaptador justo antes de la llamada externa; jamás se entregan al LLM ni se devuelven en endpoints `GET`.
4. **Redacción automática (`SecretRedactor`):** Antes de persistir logs, `ExecutionEvent`, `ToolExecution.redacted_args_json` o `Approval.redacted_args_json`, se redactan patrones de tokens (`sk-*`, `ghp_*`, `Bearer ...`, etc.).
5. **Argumentos JSON truncados o malformados:** Si un tool call llega con `_parse_error`, `ToolGateway` aborta antes de crear aprobaciones o invocar el handler y registra la falla con diagnóstico explícito.
