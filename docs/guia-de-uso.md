# Multi-Bot ADE — Guía de uso

Esta guía muestra qué hay en pantalla y cómo se usa el proyecto de punta a punta. No explica
la arquitectura: para eso está `docs/architecture.md`.

## Qué es

Un tablero personal para operar varios agentes de IA sobre un mismo proyecto. Cada agente
tiene su propio contexto, su memoria y sus permisos. Vos coordinás desde un workspace:
conversás, asignás tareas, aprobás acciones sensibles y ves la traza de todo lo que pasa.

Hoy corre con una sola cuenta owner, en local o en un VPS con Docker Compose.

## Entrar

- Web local: `http://localhost:3000`. En VPS, el dominio que configures.
- Una sola cuenta: el email y la contraseña salen de `ADE_OWNER_EMAIL` y
  `ADE_OWNER_PASSWORD`. No hay registro público.
- La sesión es una cookie httpOnly de 7 días.

![Pantalla de login](assets/guia/01-login.png)

## La pantalla

- **Barra lateral**: proyectos, conversaciones (1:1 y grupales), agentes (con badge de cola si tienen corridas pendientes o pausadas) y botón de **Búsqueda global (`Ctrl+K`)** para buscar mensajes, decisiones y resúmenes en todo el workspace. Desde ahí creás, renombrás y borrás.
- **Centro y panel derecho**: pestañas de trabajo (`Tareas`, `Board`, `Memoria`, `Activity`, `Archivos`, `Browser`, `Voice`, `Rutinas`, `Flujos` y `Settings`).
- **Botón de información**: el icono junto al nombre de cada pestaña abre un resumen de qué hace esa sección y qué acciones tenés disponibles.
- **Caja de mensaje**: escribís con `@slug` para dirigir el turno en una sala grupal, podés usar comandos rápidos con `/`, **adjuntar archivos o imágenes** (clip, arrastrar y soltar o pegar), y ves el monitor en vivo **`XX% ctx`** con botón **Compactar**.
- **Chip de estado de cada agente**: `idle`, `thinking`, `working`, `awaiting_approval`, `waiting_for_input`, `failed`, `disabled`, `in_call`. Sale de las corridas reales, no de un booleano que alguien actualiza a mano.

![Ayuda de la sección](assets/guia/03b-tab-info.png)

## Secciones del workspace

### 1. Chat

Es el lugar donde hablás con uno o varios agentes. A la izquierda elegís el proyecto y la
conversación; el centro muestra el historial y abajo escribís.

- **1:1**: una conversación por agente. El agente responde con su contexto privado.
- **Grupal**: una sala con dos o más agentes y un coordinador opcional. Si mencionás a uno
  con `@slug`, responde ese; si no mencionás a nadie, responde el coordinador.
- Los mensajes se renderizan en Markdown y cada agente conserva su color en burbujas,
  menciones y trazas.
- Las menciones `@slug` se resaltan con el color del agente, también dentro del Markdown.
  Junto a cada respuesta hay un botón **Responder** que pre-llena su mención.
- En la barra de agentes podés crear uno nuevo con slug, nombre, proveedor y modelo.
- **Adjuntos**: podés subir archivos o capturas (`POST /files/upload`, hasta 15 MB) desde el botón de clip, arrastrando al compositor o pegando una imagen.
- **Monitor de contexto**: la píldora `XX% ctx` estima la ocupación de la ventana del modelo activo y permite disparar **Compactar** manualmente (resume historial y rota la sesión CLI si aplica).

![Chat 1:1](assets/guia/02-chat-directo.png)

![Sala grupal](assets/guia/03-chat-grupal.png)

### 2. Pending & Tasks

Es la bandeja de lo que necesita una decisión humana o quedó pendiente.

- **Requieren intervención humana**: aprobaciones de acciones de riesgo alto. Ves la
  herramienta, el riesgo y los argumentos redactados; aprobás o rechazás. También aparecen
  los pedidos de información que hizo un agente (`task.request_human_input`).
- **Tareas del proyecto**: lista con prioridad y estado. Podés agregar una tarea operativa
  desde el campo de arriba.
- Los agentes pueden leer, crear y cerrar tareas con `task.list`, `task.create` y
  `task.complete`. Sus tareas abiertas asignadas se inyectan en el contexto, así que no
  necesitan preguntar por ellas en cada turno.
- Una aprobación vence: si la dejás pasar, el agente no puede consumirla y la acción no se
  ejecuta.

![Pendientes y tareas](assets/guia/04-pending.png)

### 3. Board

El tablero compartido del proyecto. Las notas no ejecutan nada: son estado legible por todos.

- Cuatro tipos: `finding`, `decision`, `blocker` y `progress`.
- Cualquier agente puede publicar una nota si tiene el permiso `board.post_note`; también
  puede leerlas con `board.list_notes`.
- Vos podés publicar y borrar notas desde la UI.

![Tablero](assets/guia/05-board.png)

### 4. Memory

La memoria privada de cada agente, separada por agente.

- Cuando un agente propone un hecho durable (`memory.propose_fact`), queda **pendiente** y
  no se activa hasta que lo apruebes.
- Podés editar o borrar los hechos aprobados a mano.
- La memoria aprobada se inyecta en el contexto del agente en cada corrida. No se comparte entre agentes salvo que lo mandes explícitamente en una delegación.
- **Diario Episódico**: además de los hechos aprobados, cada agente consolida notas episódicas diarias (automáticamente en segundo plano o bajo demanda con el botón de consolidar), inyectando las más recientes en nuevas conversaciones.

![Memoria](assets/guia/06-memory.png)

### 5. Activity & Metrics

La traza auditable del proyecto.

- **Métricas**: corridas totales, completadas, fallidas, delegadas, tools exitosas,
  bloqueadas por permisos, tokens de entrada y salida, y duración promedio.
- **Traza**: cada corrida con su agente, origen (mención, mensaje, delegación, rutina) y sus
  tool calls con estado (`succeeded`, `permission_denied`, `pending_approval`, `failed`).
- Podés cancelar una corrida en curso desde acá.
- **Cola FIFO por agente**: ves las corridas pendientes en cola para cada bot, podés **pausar o reanudar** su cola, reordenar prioridad (subir/bajar) o cancelar ítems antes de que arranquen.
- Es la vista que responde "qué pasó y por qué", sin leer logs.

![Actividad y métricas](assets/guia/07-activity.png)

### 6. Voice

Sesiones de voz sobre una conversación.

- Si configuraste LiveKit, la sesión usa la sala real; si no, arranca en modo `local_sim`
  para probar el flujo sin infraestructura de audio.
- Escribís o dictás el turno, y el agente lo recibe como un mensaje más.
- El barge-in interrumpe las corridas activas de esa conversación antes de procesar el turno
  nuevo.
- "Colgar" cierra la sesión.

![Voz](assets/guia/08-voice.png)

### 7. Routines

Trabajo programado por intervalo, Cron o disparo único.

- Creás una rutina eligiendo agente, instrucción y tipo de programación: **Intervalo** (minutos), **Cron** (con presets, zona horaria IANA y vista previa de las próximas 3 ejecuciones) o **Una vez** (`once`, que se auto-desactiva al ejecutarse).
- Se puede pausar, reactivar, ejecutar ahora y ver el historial de ejecuciones.
- Los propios agentes pueden consultar sus rutinas y agendar disparos únicos mediante `routines.list` y `routines.schedule_once`.
- Si falla varias veces seguidas, se auto-pausa para no seguir gastando tokens.
- Cada ejecución queda como una corrida más en Activity.

![Rutinas](assets/guia/09-routines.png)

### 8. Settings

La configuración del proyecto.

- **Secretos cifrados**: tokens que usan las herramientas. Se guardan cifrados y nunca se
  muestran de nuevo; el agente jamás los ve.
- **Proveedores LLM**: URL base, tipo y credencial. Incluye soporte para **`Gemini CLI (ACP)`** (`gemini_acp` usando tu sesión OAuth de Google AI Pro persistida en Docker o API key), **`Antigravity CLI (ACP)`** y detección en 1 clic de servidores locales **Ollama** (`:11434`) y **LM Studio** (`:1234`). Si un agente no tiene proveedor, se usa el mock local.
- **Skills dinámicas**: podés importar paquetes `SKILL.md` manualmente, desde URL (incluyendo GitHub) o desde un archivo del sandbox, y vincularlos a cada bot en modo **Siempre activa** (`always`) o **Bajo demanda** (`on_demand` vía `skills.list` / `skills.load`).
- **Servidores MCP**: nombre, URL y credencial opcional. Sus herramientas aparecen como `mcp:<servidor>.<acción>` y pasan por el mismo gateway.
- **Permisos granulares**: por agente, `tool.action`, política (`allow_auto`, `require_approval`, `deny`) y restricciones como `allowed_repos`, `allowed_zones` o `allowed_domains`. Para bots `gemini_acp` podés elegir el modo de permisos ACP (`balanced`, `strict` o `auto`). Un agente nuevo no tiene ningún permiso.
- **Checklist por agente**: al elegir un agente en "Modelo y proveedor por agente", debajo
  aparece el catálogo completo y las tools MCP con su nivel de riesgo; marcás cada una y
  guardás todo junto.
- **Modelo y proveedor por agente**: `model_id`, `talker_model_id` opcional, instrucciones
  de sistema, máximo de pasos y presupuesto diario de tokens.

![Settings: secretos, proveedores, MCP, permisos y modelo](assets/guia/10-settings-secretos.png)

![Checklist de herramientas por agente](assets/guia/11-settings-checklist.png)

### 9. Archivos y Browser en Vivo

- **Archivos y Reportes**: visor de archivos y reportes generados por los agentes dentro del sandbox (`sandbox_workspace/` y `reports/` mediante `sandbox.write_report` o `sandbox.write_file`), con vista ampliada, previsualización Markdown/HTML segura en `iframe`, cierre de lightbox al hacer clic fuera de la imagen y preservación de scroll.
- **Browser en Vivo**: inspecciona la sesión activa de Playwright MCP usada por los agentes mediante capturas periódicas en memoria (sin guardar imágenes en disco), muestra la URL abierta y el snapshot actual, y permite reiniciar la sesión con **Resetear sesión**.

### 10. Flujos de Trabajo (Workflows Studio)

Editor visual basado en nodos para orquestar flujos repetibles entre múltiples agentes:

- **Galería de plantillas**: podés arrancar desde un flujo prearmado por caso de uso o desde un lienzo en blanco.
- **Tipos de nodos**: Disparadores (`manual`, `input`, `schedule` con intervalo o Cron), Agentes (con selección de bot, override de modelo y `fastMode`), Condiciones (`contains`, `not_contains`, `equals`, `not_empty`, `regex`, `number_lt`, `number_gt`), Aprobación humana, Salidas (`notification`, `chat`, `file`, `board_note`) y Notas adhesivas.
- **Ejecución y trazabilidad**: cada nodo muestra su estado de ejecución en vivo sobre el lienzo.

## Cliente Desktop (Tauri v2)

El módulo `desktop/` envuelve la interfaz web como aplicación de escritorio local-first:

- **Auto-arranque Docker**: al iniciar verifica si la API y la web responden localmente; si están caídas y encuentra `docker-compose.yml`, levanta el stack con `docker compose up -d`.
- **Bandeja del sistema (System Tray)**: menú para mostrar/ocultar la ventana, iniciar o detener los contenedores Docker y salir. Al cerrar la ventana, la app queda minimizada en segundo plano sin detener tus bots.
- **Notificaciones nativas**: avisa en el sistema operativo cuando el stack queda listo y cuando un agente solicita una aprobación humana.

## Recetas

### Crear un proyecto con dos agentes

1. En la barra lateral, escribí el nombre del proyecto y tocá `+`.
2. En "Agentes", creá `investigador` y `operador` con nombre visible.
3. Creá un chat 1:1 para cada uno o una sala grupal con ambos y un coordinador.

### Elegir el modelo

1. Settings → Proveedores: agregá el proveedor y su credencial.
2. Settings → Modelo y proveedor por agente: elegí agente, proveedor y `model_id`.
3. Sin proveedor, el agente responde con el mock. Sirve para probar el flujo completo.

### Dar un permiso

1. Settings → Modelo y proveedor por agente: elegí el agente.
2. En el checklist de herramientas, marcá cada una con `allow_auto`, `require_approval` o
   `deny`. El riesgo y el origen (catálogo o MCP) se muestran al lado.
3. Guardá. Sin permiso, la tool no se ejecuta y queda auditada como `permission_denied`.
   También podés cargar un permiso puntual desde "Permisos granulares".

### Conversar

1. Elegí una conversación.
2. Escribí el mensaje. En grupo, usá `@slug` para elegir quién responde.
3. El agente corre en background; el mensaje aparece cuando termina.

### Aprobar una acción sensible

1. Pedile al agente algo que use una tool de riesgo alto, por ejemplo escribir un reporte.
2. La corrida se pausa y aparece en Pending.
3. Revisá los argumentos redactados y aprobá o rechazá.
4. Si aprobás, la corrida se reanuda y la acción se ejecuta una sola vez.

### Delegar entre agentes

1. En una sala grupal, pedile a un agente que delegue algo a otro: "delegá a @operador
   revisar el checkout".
2. El padre crea una corrida hija con un paquete de contexto explícito.
3. El hijo ejecuta y devuelve el resultado; el padre continúa.
4. En Activity ves la corrida hija con `Delegada · depth 1`.

### Programar una rutina

1. Routines → nueva rutina: agente, instrucción e intervalo.
2. Guardala. La próxima ejecución aparece sola en Activity.
3. Si querés probarla ya, usá "Ejecutar ahora".

### Probar voz

1. Voice → elegí la conversación y arrancá la sesión.
2. Escribí o dictá el turno y tocá "Hablar".
3. El agente responde como en el chat. "Colgar" cierra la sesión.

## Qué no hace todavía

- La cancelación se aplica entre pasos: una llamada al modelo en curso puede tardar hasta 60 segundos en detenerse.
- No hay puente con mensajería externa (como Telegram o email); las notificaciones nativas funcionan desde el cliente Desktop Tauri, el navegador abierto o push en el cliente móvil Expo.
- El servidor `playwright-mcp` es compartido entre corridas: si ejecutás varias rutinas con navegador en conversaciones distintas a la misma hora, conviene escalonarlas o ubicarlas en la misma conversación para que el worker las serialice.
- Las integraciones externas fuera de CLI (`opencode_cli` / `gemini_acp` / `antigravity_acp`) pasan por GitHub, MCP (como Playwright MCP) o HTTP acotado; las acciones de riesgo alto siempre requieren aprobación humana.

## Glosario

- **Proyecto**: el contenedor de agentes, conversaciones, tareas, tablero y credenciales.
- **Agente**: una identidad persistente con instrucciones, modelo, memoria y permisos.
- **Corrida (run)**: una ejecución concreta de un agente, con estado, eventos y resultado.
- **Tool call**: una acción que el agente pide ejecutar. Pasa siempre por el gateway.
- **Aprobación**: permiso de uso único para una acción de riesgo alto, atado a los argumentos.
- **Delegación**: una corrida hija que recibe solo el paquete de contexto que el padre manda.
- **Memoria**: hechos durables aprobados por vos, privados de cada agente.
- **Mock**: proveedor local que responde sin llamar a un modelo real. Sirve para demo y tests.
