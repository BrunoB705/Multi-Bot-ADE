# ADR-2026-11-29: Chrome del host por CDP para el MCP de Playwright en sitios con Cloudflare

- **Estado:** Aceptada
- **Fecha:** 2026-11-29
- **Decisores:** Owner
- **Reemplaza a:** N/A
- **Reemplazado por:** N/A

## Contexto

El servicio `playwright-mcp` corría con el Chromium incluido en la imagen
(`mcr.microsoft.com/playwright/mcp`). En sitios protegidos por Cloudflare (challenge gestionado),
el servidor responde `403`, `Cf-Mitigated: challenge`, `cType: 'managed'` y la página
"Just a moment…", mientras que el mismo sitio carga normalmente en el Google Chrome del host.

La diferencia se midió, no se supuso:

- Chromium incluido, headless: challenge permanente.
- Chromium incluido, headed bajo Xvfb: challenge permanente.
- Google Chrome estable instalado dentro del contenedor, lanzado por Playwright (headless y
  headed): challenge permanente.
- Google Chrome estable dentro del contenedor, lanzado fuera de Playwright y controlado por
  CDP: challenge permanente.
- Google Chrome del host, lanzado fuera de Playwright y controlado por CDP: challenge
  superado solo a los ~15 s con perfil frío, e inmediato con el perfil ya caliente.

La huella del contenedor se delata por Linux, `WebGL` con SwiftShader y una zona horaria
UTC distinta a la de la IP local. El Chrome del host conserva GPU real, zona horaria local y el
perfil que el sitio ya conoce.

## Decisión

Cuando hay un Google Chrome del host escuchando CDP en `127.0.0.1:9222`, el MCP de Playwright
se conecta a ese navegador con `--cdp-endpoint`. Si no lo hay, usa el Chromium incluido en la
imagen, como antes.

El Chrome del host se inicia con `scripts/start-agent-browser.ps1`, con un perfil exclusivo
para agentes en `%LOCALAPPDATA%\MultiBotADE\chrome-agent-profile`. Por defecto corre headless,
sin ventana; `-Visible` existe solo para resolver un challenge interactivo a mano. CDP queda en
loopback; el contenedor lo alcanza por `host.docker.internal` resuelto a IPv4, que Docker
Desktop reenvía al loopback del host.

`scripts/start-native.ps1` inicia ese Chrome **antes** de levantar `playwright-mcp`, porque el
MCP solo detecta el host al arrancar. Así, en el arranque nativo el navegador real es el
comportamiento por defecto; `-NoAgentBrowser` lo desactiva.

## Alternativas consideradas

1. **Parches de stealth (ocultar `navigator.webdriver`, falsear WebGL o el user agent).**
   Descartada: es una carrera de huellas, vuelve frágil el navegador y no corrige la causa
   (un navegador de datacenter sin GPU). Cloudflare puede detectar la inconsistencia.
2. **Instalar Chrome estable en la imagen y lanzarlo con Playwright.** Descartada tras
   medirla: sigue fallando por el entorno Linux + SwiftShader, aunque el binario sea Chrome.
3. **Servicio de navegador en la nube con IP residencial y GPU.** Descartada: agrega un
   proveedor pago y saca la navegación de la máquina del usuario sin necesidad.
4. **Solicitar exención manual por sitio.** Depende del operador de cada sitio y no resuelve el caso general de cualquier página protegida con challenge.
5. **Chrome del host por CDP (elegida).** Usa el mismo navegador que el humano, conserva
   cookies en un perfil dedicado y permite resolver un challenge a mano en una ventana
   visible.

## Consecuencias

- **Positivas:** los agentes navegan sitios con Cloudflare igual que el usuario; el perfil
  persistente evita repetir el challenge; no hay servicio pago nuevo; el fallback mantiene el
  comportamiento anterior en máquinas sin Chrome; el arranque nativo ya no depende de que el
  humano recuerde un paso extra.
- **Negativas:** el stack ahora depende de un Chrome instalado y abierto en el host para el
  caso Cloudflare; el helper es específico de Windows. Un arranque con `docker compose` directo
  (sin `start-native.ps1`) sigue necesitando `start-agent-browser.ps1` a mano, porque el
  contenedor no puede lanzar el navegador del host.
- **Riesgos:** el agente controla un navegador del host, así que el perfil dedicado no debe
  tener sesiones personales. Un cambio en CDP, en `host.docker.internal` o en el scoring de
  Cloudflare puede obligar a revisar esta decisión.

## Agent Guidance

Para sitios con challenge, no cambies el MCP al Chromium incluido ni agregues parches de
stealth: arrancá el stack con `scripts/start-native.ps1`, que levanta el Chrome del host antes
que el MCP. Si el challenge necesita interacción, pedile al humano que lo resuelva con
`-Visible`; la cookie queda en el perfil y el agente continúa.

## Do Not Change

- **CDP escucha solo en `127.0.0.1`.** No lo expongas en `0.0.0.0` ni en la LAN: da control
  total del navegador y de sus cookies.
- **El puerto HTTP del MCP se publica solo en `127.0.0.1` y valida el header `Host`.**
  Mantené el bind loopback y la lista `allowed-hosts` con host:puerto; sin eso, cualquier
  página con DNS rebinding o cualquier equipo de la LAN podría manejar el navegador.
- **El perfil de agentes es separado del perfil personal de Chrome.** Mezclarlos expone
  sesiones y credenciales del humano al agente.
- **El fallback al Chromium incluido se mantiene.** Sin Chrome en el host, el resto del stack
  tiene que seguir funcionando.
- **No se resuelve el challenge con stealth como mecanismo principal.** La decisión se apoya
  en usar un navegador real, no en ocultar que es automatizado.

## Aprobación

Aprobada por Bruno (humano) el 2026-12-06. Rige el arranque automático del Chrome de agentes
desde `scripts/start-native.ps1`; un arranque manual con `docker compose` conserva el
comportamiento opt-in y requiere ejecutar `scripts/start-agent-browser.ps1`.
