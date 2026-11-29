<#
.SYNOPSIS
    Inicia un Chrome dedicado para que el MCP de Playwright lo controle por CDP.

.DESCRIPTION
    El Chromium que lanza Playwright dentro de Docker tiene una huella que
    Cloudflare detecta: devuelve 403 y un challenge "Just a moment...". Este
    script abre el Google Chrome instalado en el host con un perfil exclusivo
    para agentes y deja CDP escuchando solo en 127.0.0.1.

    Por defecto corre en modo headless: el agente navega sin abrir ninguna
    ventana. Con -Visible abre una ventana normal, util para resolver un
    challenge interactivo a mano una sola vez.

    Si el stack de Docker esta corriendo, recrea el servicio playwright-mcp
    para que tome el Chrome del host. Si no esta corriendo, no lo inicia.

.PARAMETER Url
    Pagina opcional para abrir en el navegador de agentes. Util para calentar
    el perfil y dejar la cookie de clearance antes de que navegue el agente.

.PARAMETER Port
    Puerto local de CDP. Por defecto 9222.

.PARAMETER Visible
    Abre una ventana de Chrome en lugar de correr headless. Usalo solo si un
    sitio pide un challenge interactivo que el modo invisible no puede pasar.

.PARAMETER NoReconnect
    No recrear el servicio playwright-mcp.

.EXAMPLE
    .\scripts\start-agent-browser.ps1

.EXAMPLE
    .\scripts\start-agent-browser.ps1 -Url "https://holotower.org/hlgg/catalog.html"

.EXAMPLE
    .\scripts\start-agent-browser.ps1 -Visible
#>
[CmdletBinding()]
param(
    [string]$Url,
    [int]$Port = 9222,
    [switch]$Visible,
    [switch]$NoReconnect
)

$ErrorActionPreference = "Stop"

$chromeCandidates = @()
if ($env:ProgramFiles) {
    $chromeCandidates += Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"
}
if (${env:ProgramFiles(x86)}) {
    $chromeCandidates += Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"
}
if ($env:LOCALAPPDATA) {
    $chromeCandidates += Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe"
}

$chrome = $chromeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $chrome) {
    throw "No se encontro Google Chrome instalado. Instalalo o usa el Chromium incluido en el contenedor."
}

$profileDir = Join-Path $env:LOCALAPPDATA "MultiBotADE\chrome-agent-profile"
New-Item -ItemType Directory -Force -Path $profileDir | Out-Null
$modeFile = Join-Path $profileDir "agent-mode.txt"
$wantedMode = if ($Visible) { "visible" } else { "headless" }

# Headless informa "HeadlessChrome" en el user agent, que Cloudflare detecta.
# Le damos el mismo UA que el Chrome visible de la misma version.
$chromeVersion = (Get-Item $chrome).VersionInfo.ProductVersion
$chromeMajor = ($chromeVersion -split "\.")[0]
$desktopUserAgent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/$chromeMajor.0.0.0 Safari/537.36"

function Test-Cdp {
    param([int]$CdpPort)
    try {
        $null = Invoke-RestMethod -Uri "http://127.0.0.1:$CdpPort/json/version" -TimeoutSec 2
        return $true
    } catch {
        return $false
    }
}

function Get-AgentChromeProcess {
    param([int]$CdpPort)
    $connection = Get-NetTCPConnection -LocalPort $CdpPort -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $connection) {
        return $null
    }
    return Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)" -ErrorAction SilentlyContinue
}

function Stop-AgentChrome {
    param([int]$CdpPort, [string]$ProfilePath)
    $process = Get-AgentChromeProcess -CdpPort $CdpPort
    if (-not $process) {
        return
    }
    if ($process.CommandLine -notmatch [regex]::Escape($ProfilePath)) {
        throw "El puerto $CdpPort esta ocupado por otro proceso. No lo cierro."
    }
    Stop-Process -Id $process.ProcessId -Force
    $deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $deadline -and (Test-Cdp -CdpPort $CdpPort)) {
        Start-Sleep -Milliseconds 500
    }
}

function Wait-PageReady {
    param(
        [int]$CdpPort,
        [string]$PageId,
        [int]$TimeoutSeconds = 30
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $pages = Invoke-RestMethod -Uri "http://127.0.0.1:$CdpPort/json/list" -TimeoutSec 2
            $page = $pages | Where-Object { $_.id -eq $PageId } | Select-Object -First 1
            if ($page -and $page.title -and $page.title -notmatch "Just a moment|Un momento|Cloudflare") {
                return $true
            }
        } catch {
            # La lista de pestanas puede fallar mientras Chrome arranca.
        }
        Start-Sleep -Milliseconds 750
    }
    return $false
}

$currentMode = if (Test-Path $modeFile) { (Get-Content $modeFile -Raw).Trim() } else { "" }
$alreadyRunning = Test-Cdp -CdpPort $Port

if ($alreadyRunning -and $currentMode -ne $wantedMode) {
    Write-Host "Cambiando el navegador de agentes a modo $wantedMode..."
    Stop-AgentChrome -CdpPort $Port -ProfilePath $profileDir
    $alreadyRunning = $false
}

if (-not $alreadyRunning) {
    $argumentList = @(
        "--remote-debugging-port=$Port",
        "--user-data-dir=`"$profileDir`"",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1920,1080"
    )
    if (-not $Visible) {
        $argumentList += "--headless=new"
        $argumentList += "--user-agent=`"$desktopUserAgent`""
    }
    $argumentList += "about:blank"

    Start-Process -FilePath $chrome -ArgumentList ($argumentList -join " ") | Out-Null

    $deadline = (Get-Date).AddSeconds(20)
    while (-not (Test-Cdp -CdpPort $Port)) {
        if ((Get-Date) -gt $deadline) {
            throw "Chrome no expuso CDP en el puerto $Port. Cerra cualquier ventana abierta con el perfil '$profileDir' y volve a intentar."
        }
        Start-Sleep -Milliseconds 500
    }
    Set-Content -Path $modeFile -Value $wantedMode -NoNewline

    if ($Visible) {
        Write-Host "Chrome para agentes listo en modo visible (http://127.0.0.1:$Port)"
    } else {
        Write-Host "Chrome para agentes listo en modo headless, sin ventana (http://127.0.0.1:$Port)"
    }
    Write-Host "Perfil exclusivo: $profileDir"
} else {
    Write-Host "Chrome para agentes ya esta escuchando CDP en el puerto $Port (modo $wantedMode)."
}

if ($Url) {
    $pages = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/json/list" -TimeoutSec 2
    $existing = $pages | Where-Object { $_.type -eq "page" -and $_.url -eq $Url } | Select-Object -First 1

    if ($existing) {
        $pageId = $existing.id
    } else {
        $encoded = [uri]::EscapeDataString($Url)
        $opened = Invoke-RestMethod -Method Put -Uri "http://127.0.0.1:$Port/json/new?$encoded" -TimeoutSec 5
        $pageId = $opened.id
    }

    if (Wait-PageReady -CdpPort $Port -PageId $pageId) {
        Write-Host "La pagina cargo: $Url"
    } else {
        Write-Warning "La pagina sigue en un challenge. Si hace falta, ejecuta el script con -Visible y resolvelo en la ventana; el perfil conserva la sesion."
    }
}

if (-not $NoReconnect) {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Write-Warning "No encontre docker en PATH; no se reconecto el MCP."
        return
    }

    $repoRoot = Split-Path -Parent $PSScriptRoot
    Push-Location $repoRoot
    try {
        $containerId = docker compose ps -a -q playwright-mcp 2>$null
        if ($containerId) {
            Write-Host "Reconectando el MCP de Playwright al Chrome del host..."
            docker compose up -d --force-recreate playwright-mcp | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "No se pudo recrear playwright-mcp. Revisa 'docker compose ps'."
            } else {
                Write-Host "MCP de Playwright reconectado."
            }
        } else {
            Write-Host "El stack no esta corriendo; playwright-mcp usara este Chrome cuando lo levantes."
        }
    } finally {
        Pop-Location
    }
}
