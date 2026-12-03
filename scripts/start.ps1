param(
    [int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$SkipBuild,
    [switch]$Restart
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = $OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

function Get-LocalJsonNoProxy {
    param(
        [string]$Url,
        [int]$TimeoutMs = 1500
    )
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Proxy = $null
        $req.Timeout = $TimeoutMs
        $req.ReadWriteTimeout = $TimeoutMs
        $resp = $req.GetResponse()
        try {
            $reader = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)
            try {
                return ($reader.ReadToEnd() | ConvertFrom-Json)
            } finally {
                $reader.Dispose()
            }
        } finally {
            $resp.Close()
        }
    } catch {
        return $null
    }
}

function Get-ListeningPid {
    param([int]$TargetPort)
    try {
        $conn = Get-NetTCPConnection -LocalPort $TargetPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($conn) { return [int]$conn.OwningProcess }
    } catch {}
    return $null
}

function Find-ExistingTableZero {
    param([string]$RepoRoot, [int]$BasePort)
    $normalizedRoot = ([System.IO.Path]::GetFullPath($RepoRoot)).TrimEnd('\', '/').ToLowerInvariant()
    $candidatePorts = New-Object System.Collections.Generic.List[int]

    $metaPath = Join-Path $RepoRoot "data\server.instance.json"
    if (Test-Path $metaPath) {
        try {
            $meta = Get-Content $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($meta.port) { [void]$candidatePorts.Add([int]$meta.port) }
        } catch {}
    }
    for ($p = $BasePort; $p -le 8775; $p++) {
        if (-not $candidatePorts.Contains($p)) { [void]$candidatePorts.Add($p) }
    }

    # Single fast snapshot of all listening sockets in candidatePorts
    $listeningMap = @{}
    try {
        $conns = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue
        foreach ($c in $conns) {
            if ($candidatePorts.Contains([int]$c.LocalPort) -and -not $listeningMap.ContainsKey([int]$c.LocalPort)) {
                $listeningMap[[int]$c.LocalPort] = [int]$c.OwningProcess
            }
        }
    } catch {}

    foreach ($p in $candidatePorts) {
        if (-not $listeningMap.ContainsKey($p)) { continue }
        $ownerPid = $listeningMap[$p]
        $health = Get-LocalJsonNoProxy -Url "http://127.0.0.1:$p/health" -TimeoutMs 1500
        if ($health -and $health.ok -and $health.cli_path) {
            $cliFull = ([System.IO.Path]::GetFullPath([string]$health.cli_path)).ToLowerInvariant()
            if ($cliFull.StartsWith($normalizedRoot)) {
                return @{
                    Port = $p
                    Url = "http://127.0.0.1:$p"
                    Pid = $ownerPid
                    Health = $health
                }
            }
        }
    }
    return $null
}

function Stop-TableZeroInstance {
    param([int]$TargetPid, [int]$TargetPort)
    $pidsToStop = New-Object System.Collections.Generic.List[int]
    if ($TargetPid) {
        [void]$pidsToStop.Add($TargetPid)
        try {
            $procInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $TargetPid" -ErrorAction SilentlyContinue
            if ($procInfo -and $procInfo.ParentProcessId) {
                $parentInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $($procInfo.ParentProcessId)" -ErrorAction SilentlyContinue
                if ($parentInfo -and $parentInfo.CommandLine -match 'server\.app') {
                    [void]$pidsToStop.Add([int]$parentInfo.ProcessId)
                }
            }
        } catch {}
    }

    foreach ($procId in $pidsToStop) {
        try {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        } catch {}
    }

    # Wait up to 5 seconds for the port to be released cleanly
    for ($i = 0; $i -lt 25; $i++) {
        if (-not (Get-ListeningPid -TargetPort $TargetPort)) {
            Start-Sleep -Milliseconds 150
            return
        }
        Start-Sleep -Milliseconds 200
    }
}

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

# Check if TableZero is already running for this repository before probing ports
$Existing = Find-ExistingTableZero -RepoRoot $RootDir -BasePort $Port
if ($Existing) {
    $HasFrontendDist = (Test-Path $WebDistIndex) -or ($env:TABLEZERO_WEB_DIST -and (Test-Path (Join-Path $env:TABLEZERO_WEB_DIST "index.html")))
    $ExistingLaunchUrl = if ($HasFrontendDist) { $Existing.Url } else { "$($Existing.Url)/docs" }

    if ($Restart) {
        Write-Host "[TableZero] Stopping existing server at $($Existing.Url) (PID $($Existing.Pid))..." -ForegroundColor Yellow
        Stop-TableZeroInstance -TargetPid $Existing.Pid -TargetPort $Existing.Port
    } elseif ($NoBrowser) {
        Write-Host "[TableZero] TableZero is already running at $($Existing.Url) (PID $($Existing.Pid))." -ForegroundColor Yellow
        Write-Host "[TableZero] Run with -Restart to restart it cleanly." -ForegroundColor Yellow
        exit 0
    } else {
        Write-Host "[TableZero] TableZero is already running at $($Existing.Url) (PID $($Existing.Pid))." -ForegroundColor Yellow
        $choice = Read-Host "[TableZero] Enter R to restart with latest code, or press Enter to open the running page"
        if ($choice -match '^[rRyY]') {
            Write-Host "[TableZero] Stopping existing server (PID $($Existing.Pid))..." -ForegroundColor Yellow
            Stop-TableZeroInstance -TargetPid $Existing.Pid -TargetPort $Existing.Port
        } else {
            Start-Process $ExistingLaunchUrl
            exit 0
        }
    }
}

# Probe first available port in $Port..8775 (only bumps if an unrelated app holds $Port)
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
