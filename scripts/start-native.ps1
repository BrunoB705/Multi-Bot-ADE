param(
    [switch]$SkipDockerInfra,
    [switch]$ProdWeb,
    [switch]$Wait,
    [switch]$NoAgentBrowser
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$NextBin = Join-Path $FrontendDir "node_modules\next\dist\bin\next"
$StateDir = Join-Path $RepoRoot ".data\native"
$PidsFile = Join-Path $StateDir "pids.json"

if (-not (Test-Path $PythonExe)) {
    throw "No se encontró el venv de backend en '$PythonExe'. Crealo primero con uv sync."
}
if (-not (Test-Path $NextBin)) {
    throw "No se encontró Next.js en '$NextBin'. Instalá dependencias en frontend/ primero."
}

New-Item -ItemType Directory -Force -Path $StateDir | Out-Null

# Leer puertos desde .env (con defaults seguros)
$EnvMap = @{}
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    foreach ($line in Get-Content $EnvFile) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#") -or -not $trimmed.Contains("=")) { continue }
        $parts = $trimmed -split "=", 2
        $k = $parts[0].Trim()
        $v = $parts[1].Trim().Trim('"').Trim("'")
        $EnvMap[$k] = $v
    }
}
$ApiPort = if ($EnvMap.ContainsKey("ADE_API_PORT")) { $EnvMap["ADE_API_PORT"] } else { "8001" }
$WebPort = if ($EnvMap.ContainsKey("ADE_WEB_PORT")) { $EnvMap["ADE_WEB_PORT"] } else { "3000" }

# Detener procesos nativos previos si hubiera
& (Join-Path $PSScriptRoot "stop-native.ps1")

if (-not $SkipDockerInfra) {
    Write-Host "Deteniendo contenedores Docker de app (api, worker, web) para liberar puertos locales..."
    docker compose -f (Join-Path $RepoRoot "docker-compose.yml") stop api worker web | Out-Null

    # El MCP detecta el Chrome del host solo al arrancar. Si lo levantamos despues,
    # queda en el Chromium del contenedor y los sitios con Cloudflare devuelven 403
    # hasta recrear el servicio. Por eso el navegador de agentes va primero.
    if (-not $NoAgentBrowser) {
        Write-Host "Iniciando el Chrome de agentes para el MCP de Playwright..."
        try {
            & (Join-Path $PSScriptRoot "start-agent-browser.ps1")
        } catch {
            Write-Warning "No se pudo iniciar el Chrome de agentes: $($_.Exception.Message)"
            Write-Warning "playwright-mcp usara el Chromium incluido; los sitios con Cloudflare devolveran 403."
        }
    }

    Write-Host "Asegurando infraestructura Docker (db + playwright-mcp)..."
    docker compose -f (Join-Path $RepoRoot "docker-compose.yml") up -d db playwright-mcp | Out-Null
}

$ApiOut = Join-Path $StateDir "api.out.log"
$ApiErr = Join-Path $StateDir "api.err.log"
$WorkerOut = Join-Path $StateDir "worker.out.log"
$WorkerErr = Join-Path $StateDir "worker.err.log"
$WebOut = Join-Path $StateDir "web.out.log"
$WebErr = Join-Path $StateDir "web.err.log"

$env:PYTHONPATH = $BackendDir
$env:PYTHONIOENCODING = "utf-8"
if (-not $env:NEXT_PUBLIC_API_URL) {
    $env:NEXT_PUBLIC_API_URL = if ($EnvMap.ContainsKey("NEXT_PUBLIC_API_URL")) { $EnvMap["NEXT_PUBLIC_API_URL"] } else { "http://localhost:$ApiPort" }
}
if (-not $env:NEXT_PUBLIC_APP_DISPLAY_NAME -and $EnvMap.ContainsKey("NEXT_PUBLIC_APP_DISPLAY_NAME")) {
    $env:NEXT_PUBLIC_APP_DISPLAY_NAME = $EnvMap["NEXT_PUBLIC_APP_DISPLAY_NAME"]
}

Write-Host "Iniciando API nativa en http://localhost:$ApiPort ..."
$env:ADE_API_PORT = "$ApiPort"
$ApiProc = Start-Process -FilePath $PythonExe `
    -ArgumentList @("-m", "app.main") `
    -WorkingDirectory $RepoRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $ApiOut `
    -RedirectStandardError $ApiErr `
    -PassThru

Write-Host "Iniciando Worker nativo (con acceso directo a agy y opencode del host)..."
$WorkerProc = Start-Process -FilePath $PythonExe `
    -ArgumentList @("-u", "-m", "app.worker") `
    -WorkingDirectory $RepoRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $WorkerOut `
    -RedirectStandardError $WorkerErr `
    -PassThru

$NextRelBin = "node_modules/next/dist/bin/next"
if ($ProdWeb) {
    Write-Host "Compilando frontend para modo producción..."
    Push-Location $FrontendDir
    try {
        & node $NextRelBin build
    } finally {
        Pop-Location
    }
    $WebMode = "start"
} else {
    $WebMode = "dev"
}

Write-Host "Iniciando Web ($WebMode) en http://localhost:$WebPort ..."
$WebProc = Start-Process -FilePath "node" `
    -ArgumentList @($NextRelBin, $WebMode, "-p", "$WebPort") `
    -WorkingDirectory $FrontendDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $WebOut `
    -RedirectStandardError $WebErr `
    -PassThru

$State = @{
    api_pid = $ApiProc.Id
    worker_pid = $WorkerProc.Id
    web_pid = $WebProc.Id
    api_port = [int]$ApiPort
    web_port = [int]$WebPort
    started_at = (Get-Date).ToString("o")
}
$State | ConvertTo-Json | Set-Content -Path $PidsFile -Encoding UTF8

# Esperar healthcheck de API
$Healthy = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$ApiPort/healthz" -UseBasicParsing -TimeoutSec 2
        if ($resp.StatusCode -eq 200) {
            $Healthy = $true
            break
        }
    } catch {}
}

if (-not $Healthy) {
    Write-Warning "La API tardó en responder /healthz. Revisá $ApiErr"
} else {
    Write-Host "Multi-Bot ADE nativo listo:"
    Write-Host "  - Web:    http://localhost:$WebPort"
    Write-Host "  - API:    http://localhost:$ApiPort"
    Write-Host "  - Worker: PID $($WorkerProc.Id) (logs en $WorkerOut)"
    Write-Host "Para detenerlo: .\scripts\stop-native.ps1"
}

if ($Wait) {
    Write-Host "Modo -Wait activo (Ctrl+C o .\scripts\stop-native.ps1 para detener)."
    Wait-Process -Id @($ApiProc.Id, $WorkerProc.Id, $WebProc.Id) -ErrorAction SilentlyContinue
}
