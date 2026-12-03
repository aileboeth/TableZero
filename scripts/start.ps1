param(
    [int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = $OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$VenvPip = Join-Path $RootDir ".venv\Scripts\pip.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "[TableZero] Creating Python virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
    & $VenvPython -m pip install --upgrade pip
    & $VenvPip install -e ".[dev]"
}

$WebDir = Join-Path $RootDir "web"
$WebDistIndex = Join-Path $WebDir "dist\index.html"
if (-not $SkipBuild -and (Test-Path (Join-Path $WebDir "package.json")) -and (-not (Test-Path $WebDistIndex))) {
    $UseNpm = (Test-Path (Join-Path $WebDir "package-lock.json")) -or (-not (Get-Command pnpm -ErrorAction SilentlyContinue))
    if ($UseNpm -and (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Host "[TableZero] Building frontend production bundle via npm (web/dist)..." -ForegroundColor Cyan
        Push-Location $WebDir
        try {
            if (-not (Test-Path (Join-Path $WebDir "node_modules"))) {
                npm install
            }
            npm run build
        } finally {
            Pop-Location
        }
    } elseif (Get-Command pnpm -ErrorAction SilentlyContinue) {
        Write-Host "[TableZero] Building frontend production bundle via pnpm (web/dist)..." -ForegroundColor Cyan
        Push-Location $WebDir
        try {
            if (-not (Test-Path (Join-Path $WebDir "node_modules"))) {
                pnpm install
            }
            pnpm build
        } finally {
            Pop-Location
        }
    } else {
        Write-Warning "[TableZero] Neither npm nor pnpm found; starting backend without building web/dist."
    }
}

# Probe first available port in 8765..8775
$ChosenPort = $Port
for ($p = $Port; $p -le 8775; $p++) {
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $p)
        $listener.Start()
        $ChosenPort = $p
        $listener.Stop()
        break
    } catch {
        if ($listener) { $listener.Stop() }
        if ($p -eq 8775) {
            throw "No available port in 8765-8775."
        }
    }
}

$Url = "http://127.0.0.1:$ChosenPort"
$HasFrontendDist = (Test-Path $WebDistIndex) -or ($env:TABLEZERO_WEB_DIST -and (Test-Path (Join-Path $env:TABLEZERO_WEB_DIST "index.html")))
if ($HasFrontendDist) {
    Write-Host "[TableZero] Launching single-port server at $Url" -ForegroundColor Green
    $LaunchUrl = $Url
} else {
    Write-Host "[TableZero] Launching headless backend API at $Url (Swagger UI: $Url/docs)" -ForegroundColor Green
    $LaunchUrl = "$Url/docs"
}

if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($TargetUrl)
        Start-Sleep -Milliseconds 1500
        Start-Process $TargetUrl
    } -ArgumentList $LaunchUrl | Out-Null
}

& $VenvPython -X utf8 -m server.app --host 127.0.0.1 --port $ChosenPort --strict-port
