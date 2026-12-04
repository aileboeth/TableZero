param(
    [int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$SkipBuild,
    [switch]$Restart,
    [switch]$Foreground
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

function Find-ExistingTableZero {
    param([string]$RepoRoot, [int]$BasePort)
    $normalizedRoot = ([System.IO.Path]::GetFullPath($RepoRoot)).TrimEnd('\', '/').ToLowerInvariant()
    $candidatePorts = New-Object System.Collections.Generic.List[int]

    $metaPath = Join-Path $RepoRoot "data\server.instance.json"
    if (Test-Path -LiteralPath $metaPath) {
        try {
            $meta = Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($meta.port) { [void]$candidatePorts.Add([int]$meta.port) }
        } catch {}
    }
    for ($p = $BasePort; $p -le 8775; $p++) {
        if (-not $candidatePorts.Contains($p)) { [void]$candidatePorts.Add($p) }
    }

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
            $cliFull = ([System.IO.Path]::GetFullPath([string]$health.cli_path)).TrimEnd('\', '/').ToLowerInvariant()
            if ($cliFull -eq $normalizedRoot -or $cliFull.StartsWith("$normalizedRoot\")) {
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

function Test-FrontendBuildNeeded {
    param(
        [Parameter(Mandatory = $true)][string]$WebDir,
        [Parameter(Mandatory = $true)][string]$WebDistIndex
    )
    if (-not (Test-Path -LiteralPath $WebDistIndex)) {
        return $true
    }

    $distItem = Get-Item -LiteralPath $WebDistIndex -ErrorAction SilentlyContinue
    if (-not $distItem) {
        return $true
    }
    $distTime = $distItem.LastWriteTimeUtc

    $watchFiles = @(
        "index.html",
        "package.json",
        "package-lock.json",
        "tsconfig.json",
        "vite.config.ts"
    )
    foreach ($rel in $watchFiles) {
        $candidate = Join-Path $WebDir $rel
        if (Test-Path -LiteralPath $candidate) {
            if ((Get-Item -LiteralPath $candidate).LastWriteTimeUtc -gt $distTime) {
                return $true
            }
        }
    }

    foreach ($sub in @("src", "public")) {
        $subDir = Join-Path $WebDir $sub
        if (Test-Path -LiteralPath $subDir) {
            $files = Get-ChildItem -LiteralPath $subDir -Recurse -File -ErrorAction SilentlyContinue
            foreach ($f in $files) {
                if ($f.LastWriteTimeUtc -gt $distTime) {
                    return $true
                }
            }
        }
    }

    return $false
}

function Invoke-FrontendBuild {
    param(
        [Parameter(Mandatory = $true)][string]$WebDir
    )
    if (Get-Command npm -ErrorAction SilentlyContinue) {
        Write-Host "[TableZero] Building frontend production bundle via npm (web/dist)..." -ForegroundColor Cyan
        $prevEap = $ErrorActionPreference
        Push-Location $WebDir
        try {
            $ErrorActionPreference = "Continue"
            if (-not (Test-Path -LiteralPath (Join-Path $WebDir "node_modules"))) {
                $global:LASTEXITCODE = 0
                npm install
                if ($LASTEXITCODE -ne 0) {
                    $code = if ($LASTEXITCODE) { [int]$LASTEXITCODE } else { 1 }
                    Write-Host "[TableZero] npm install failed with exit code $code." -ForegroundColor Red
                    exit $code
                }
            }
            $global:LASTEXITCODE = 0
            npm run build
            if ($LASTEXITCODE -ne 0) {
                $code = if ($LASTEXITCODE) { [int]$LASTEXITCODE } else { 1 }
                Write-Host "[TableZero] Frontend build (npm run build) failed with exit code $code." -ForegroundColor Red
                exit $code
            }
        } finally {
            $ErrorActionPreference = $prevEap
            Pop-Location
        }
    } elseif (Get-Command pnpm -ErrorAction SilentlyContinue) {
        Write-Host "[TableZero] Building frontend production bundle via pnpm (web/dist)..." -ForegroundColor Cyan
        $prevEap = $ErrorActionPreference
        Push-Location $WebDir
        try {
            $ErrorActionPreference = "Continue"
            if (-not (Test-Path -LiteralPath (Join-Path $WebDir "node_modules"))) {
                $global:LASTEXITCODE = 0
                pnpm install
                if ($LASTEXITCODE -ne 0) {
                    $code = if ($LASTEXITCODE) { [int]$LASTEXITCODE } else { 1 }
                    Write-Host "[TableZero] pnpm install failed with exit code $code." -ForegroundColor Red
                    exit $code
                }
            }
            $global:LASTEXITCODE = 0
            pnpm build
            if ($LASTEXITCODE -ne 0) {
                $code = if ($LASTEXITCODE) { [int]$LASTEXITCODE } else { 1 }
                Write-Host "[TableZero] Frontend build (pnpm build) failed with exit code $code." -ForegroundColor Red
                exit $code
            }
        } finally {
            $ErrorActionPreference = $prevEap
            Pop-Location
        }
    } else {
        Write-Warning "[TableZero] Neither npm nor pnpm found; starting backend without building web/dist."
    }
}

$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$VenvPythonw = Join-Path $RootDir ".venv\Scripts\pythonw.exe"
$VenvPip = Join-Path $RootDir ".venv\Scripts\pip.exe"

function Exit-ScriptSession {
    param([int]$Code = 0)
    if ($Code -eq 0 -and (-not $NoBrowser) -and (-not $Foreground) -and (-not $env:TERM_PROGRAM)) {
        [Environment]::Exit(0)
    }
    exit $Code
}

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host "[TableZero] Creating Python virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
    & $VenvPython -m pip install --upgrade pip
    & $VenvPip install -e ".[dev]"
}

$WebDir = Join-Path $RootDir "web"
$WebDistIndex = Join-Path $WebDir "dist\index.html"
$StopScript = Join-Path $PSScriptRoot "stop.ps1"

# Check if TableZero is already running for this repository before probing ports
$Existing = Find-ExistingTableZero -RepoRoot $RootDir -BasePort $Port
if ($Existing) {
    $HasFrontendDist = (Test-Path -LiteralPath $WebDistIndex) -or ($env:TABLEZERO_WEB_DIST -and (Test-Path -LiteralPath (Join-Path $env:TABLEZERO_WEB_DIST "index.html")))
    $ExistingLaunchUrl = if ($HasFrontendDist) { $Existing.Url } else { "$($Existing.Url)/docs" }

    if ($Restart) {
        Write-Host "[TableZero] 正在重启已有后台服务 ($($Existing.Url), PID $($Existing.Pid))..." -ForegroundColor Yellow
        & $StopScript -Quiet
    } elseif ($NoBrowser) {
        Write-Host "[TableZero] 后台服务已在运行: $($Existing.Url) (PID $($Existing.Pid))。" -ForegroundColor Yellow
        Write-Host "[TableZero] 如需重启请加 -Restart，如需停止请运行 scripts\stop.bat。" -ForegroundColor Yellow
        exit 0
    } else {
        Write-Host "[TableZero] 检测到后台服务已在运行: $($Existing.Url) (PID $($Existing.Pid))。" -ForegroundColor Yellow
        if ((-not $SkipBuild) -and (Test-Path -LiteralPath (Join-Path $WebDir "package.json")) -and (Test-FrontendBuildNeeded -WebDir $WebDir -WebDistIndex $WebDistIndex)) {
            Write-Host "[TableZero] 检测到前端源码有更新，输入 R 将重新构建前端并重启服务。" -ForegroundColor Cyan
        }
        $choice = Read-Host "[TableZero] 输入 R 回车重启为最新代码，直接回车打开网页"
        if ($choice -match '^[rRyY]') {
            Write-Host "[TableZero] 正在停止旧服务..." -ForegroundColor Yellow
            & $StopScript -Quiet
        } else {
            Start-Process $ExistingLaunchUrl
            Exit-ScriptSession 0
        }
    }
}

# Ensure web/dist is built or rebuilt whenever missing or older than frontend sources/configs
if ((-not $SkipBuild) -and (Test-Path -LiteralPath (Join-Path $WebDir "package.json")) -and (Test-FrontendBuildNeeded -WebDir $WebDir -WebDistIndex $WebDistIndex)) {
    Invoke-FrontendBuild -WebDir $WebDir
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
$HasFrontendDist = (Test-Path -LiteralPath $WebDistIndex) -or ($env:TABLEZERO_WEB_DIST -and (Test-Path -LiteralPath (Join-Path $env:TABLEZERO_WEB_DIST "index.html")))
$LaunchUrl = if ($HasFrontendDist) { $Url } else { "$Url/docs" }

if ($Foreground) {
    Write-Host "[TableZero] Launching in foreground at $Url" -ForegroundColor Green
    if (-not $NoBrowser) {
        Start-Job -ScriptBlock {
            param($TargetUrl)
            Start-Sleep -Milliseconds 1500
            Start-Process $TargetUrl
        } -ArgumentList $LaunchUrl | Out-Null
    }
    & $VenvPython -X utf8 -m server.app --host 127.0.0.1 --port $ChosenPort --strict-port
    exit $LASTEXITCODE
}

# Silent detached background launch: exits PowerShell cleanly once /health is ready
$LogDir = Join-Path $RootDir "data\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$OutLog = Join-Path $LogDir "console.out.log"
$ErrLog = Join-Path $LogDir "console.err.log"

$BgExecutable = if (Test-Path -LiteralPath $VenvPythonw) { $VenvPythonw } else { $VenvPython }
Write-Host "[TableZero] 正在后台启动服务 ($Url)..." -ForegroundColor Cyan
$BgProc = Start-Process -FilePath $BgExecutable `
    -ArgumentList @("-X", "utf8", "-m", "server.app", "--host", "127.0.0.1", "--port", "$ChosenPort", "--strict-port") `
    -WorkingDirectory $RootDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $OutLog `
    -RedirectStandardError $ErrLog `
    -PassThru

$Ready = $false
for ($i = 0; $i -lt 50; $i++) {
    if ($BgProc.HasExited) {
        break
    }
    $h = Get-LocalJsonNoProxy -Url "$Url/health" -TimeoutMs 1000
    if ($h -and $h.ok) {
        $Ready = $true
        break
    }
    Start-Sleep -Milliseconds 250
}

if (-not $Ready) {
    Write-Host "[TableZero] 后台服务启动失败！" -ForegroundColor Red
    if (Test-Path -LiteralPath $ErrLog) {
        Get-Content -LiteralPath $ErrLog -Tail 30 | ForEach-Object { Write-Host $_ -ForegroundColor Red }
    }
    exit 1
}

if (-not $NoBrowser) {
    Start-Process $LaunchUrl
}

Write-Host "[TableZero] 启动成功，已在后台静默运行: $Url (关闭请双击 scripts\stop.bat)" -ForegroundColor Green
Start-Sleep -Milliseconds 600
Exit-ScriptSession 0
