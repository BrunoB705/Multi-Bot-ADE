$ErrorActionPreference = "SilentlyContinue"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PidsFile = Join-Path $RepoRoot ".data\native\pids.json"

if (Test-Path $PidsFile) {
    $State = Get-Content $PidsFile -Raw | ConvertFrom-Json
    foreach ($key in @("web_pid", "worker_pid", "api_pid")) {
        $targetPid = $State.$key
        if ($targetPid) {
            $proc = Get-Process -Id ([int]$targetPid) -ErrorAction SilentlyContinue
            if ($proc) {
                & taskkill /F /T /PID $targetPid | Out-Null
            }
        }
    }
    Remove-Item $PidsFile -Force -ErrorAction SilentlyContinue
    Write-Host "Procesos nativos de Multi-Bot ADE detenidos."
} else {
    Write-Host "No hay procesos nativos registrados en $PidsFile."
}
