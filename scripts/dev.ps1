param(
    [int]$BackendPort = 8765
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = $OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[TableZero Dev] Initializing .venv..." -ForegroundColor Cyan
    python -m venv .venv
    & (Join-Path $RootDir ".venv\Scripts\pip.exe") install -e ".[dev]"
}

$WebDir = Join-Path $RootDir "web"
$UseNpm = (Test-Path (Join-Path $WebDir "package-lock.json")) -or (-not (Get-Command pnpm -ErrorAction SilentlyContinue))
if ((Test-Path (Join-Path $WebDir "package.json")) -and (-not (Test-Path (Join-Path $WebDir "node_modules")))) {
    Write-Host "[TableZero Dev] Installing frontend packages..." -ForegroundColor Cyan
    Push-Location $WebDir
    try {
        if ($UseNpm) { npm install } else { pnpm install }
    } finally { Pop-Location }
}

Write-Host "[TableZero Dev] Starting FastAPI backend (--reload) on http://127.0.0.1:$BackendPort" -ForegroundColor Green
$BackendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList "-X", "utf8", "-m", "server.app", "--host", "127.0.0.1", "--port", "$BackendPort", "--reload" `
    -WorkingDirectory $RootDir `
    -PassThru -NoNewWindow

try {
    if (Test-Path (Join-Path $WebDir "package.json")) {
        Write-Host "[TableZero Dev] Starting Vite dev server on http://127.0.0.1:5173 (proxies /api & /ws -> :$BackendPort)" -ForegroundColor Cyan
        Push-Location $WebDir
        try {
            if ($UseNpm) { npm run dev } else { pnpm dev }
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[TableZero Dev] Frontend directory not found; press Ctrl+C to stop backend." -ForegroundColor Yellow
        $BackendProc.WaitForExit()
    }
} finally {
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Write-Host "[TableZero Dev] Stopping backend (PID $($BackendProc.Id))..." -ForegroundColor Yellow
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
