#!/bin/sh
# Conecta el MCP de Playwright al Chrome real del host cuando esta disponible.
#
# Playwright lanza su propio Chromium con flags de automatizacion y una huella
# que Cloudflare detecta (responde 403 + challenge). El Chrome del host,
# iniciado fuera de Playwright, conserva la huella de un navegador normal.
# Si no hay Chrome escuchando CDP en el host, se usa el Chromium de la imagen.
set -eu

host_chrome_port="${ADE_HOST_CHROME_PORT:-9222}"
published_port="${ADE_PLAYWRIGHT_MCP_PUBLISHED_PORT:-8931}"
allowed_hosts="localhost:${published_port},127.0.0.1:${published_port},playwright-mcp:8931"

resolve_host_ipv4() {
    node -e '
      const dns = require("node:dns");
      dns.lookup("host.docker.internal", { family: 4 }, (err, address) => {
        if (!err && address) process.stdout.write(address);
      });
    ' 2>/dev/null || true
}

is_devtools() {
    node -e '
      const http = require("node:http");
      const request = http.get({
        host: process.argv[2],
        port: Number(process.argv[1]),
        path: "/json/version",
        timeout: 1500,
      }, (response) => {
        let body = "";
        response.on("data", (chunk) => { body += chunk; });
        response.on("end", () => {
          try {
            const info = JSON.parse(body);
            process.exit(info && info.Browser ? 0 : 1);
          } catch {
            process.exit(1);
          }
        });
      });
      request.on("error", () => process.exit(1));
      request.on("timeout", () => { request.destroy(); process.exit(1); });
    ' "$1" "$2"
}

cdp_ip="$(resolve_host_ipv4)"
cdp_args=""

if [ -n "$cdp_ip" ] && is_devtools "$host_chrome_port" "$cdp_ip"; then
    echo "[playwright-mcp] Chrome del host detectado en ${cdp_ip}:${host_chrome_port}"
    cdp_args="--cdp-endpoint http://${cdp_ip}:${host_chrome_port}"
else
    echo "[playwright-mcp] Chrome del host no disponible; se usa el Chromium incluido"
    echo "[playwright-mcp] Para sitios con Cloudflare ejecuta scripts/start-agent-browser.ps1"
fi

# cdp_args se expande sin comillas a proposito: son flags separados.
# shellcheck disable=SC2086
exec node /app/cli.js "$@" --allowed-hosts "$allowed_hosts" $cdp_args
