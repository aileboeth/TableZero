param(
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = $OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$RootDir = Split-Path -Parent $PSScriptRoot
$NormalizedRoot = ([System.IO.Path]::GetFullPath($RootDir)).TrimEnd('\', '/').ToLowerInvariant()

function Exit-ScriptSession {
    param([int]$Code = 0)
    if ($Code -eq 0 -and (-not $Quiet) -and (-not $env:TERM_PROGRAM)) {
        [Environment]::Exit(0)
    }
    exit $Code
}

function Get-LocalJsonNoProxy {
    param([string]$Url, [int]$TimeoutMs = 1200)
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

function Test-PathMatchesRepo {
    param(
        [AllowEmptyString()][string]$Text,
        [Parameter(Mandatory = $true)][string]$NormalizedRoot
    )
    if ([string]::IsNullOrWhiteSpace($Text)) {
        return $false
    }
    $pattern = [regex]::Escape($NormalizedRoot) + '(?:[\\/"''\s]|$)'
    return ($Text.ToLowerInvariant() -match $pattern)
}

function Test-TableZeroProcess {
    param(
        [Parameter(Mandatory = $true)][int]$ProcessId,
        [Parameter(Mandatory = $true)][string]$NormalizedRoot,
        [int]$CandidatePort = 0
    )
    if ($ProcessId -le 0) {
        return $false
    }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if (-not $proc) {
        return $false
    }
    $name = [string]$proc.Name
    $cmd = [string]$proc.CommandLine
    $exe = [string]$proc.ExecutablePath
    if ($name -notmatch '^python') {
        return $false
    }
    if ($cmd -notmatch 'server\.app') {
        return $false
    }

    if ((Test-PathMatchesRepo -Text $cmd -NormalizedRoot $NormalizedRoot) -or
        (Test-PathMatchesRepo -Text $exe -NormalizedRoot $NormalizedRoot)) {
        return $true
    }

    if ($proc.ParentProcessId) {
        $parentProc = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$proc.ParentProcessId)" -ErrorAction SilentlyContinue
        if ($parentProc) {
            if ((Test-PathMatchesRepo -Text ([string]$parentProc.CommandLine) -NormalizedRoot $NormalizedRoot) -or
                (Test-PathMatchesRepo -Text ([string]$parentProc.ExecutablePath) -NormalizedRoot $NormalizedRoot)) {
                return $true
            }
        }
    }

    if ($CandidatePort -gt 0) {
        $conn = Get-NetTCPConnection -LocalPort $CandidatePort -State Listen -ErrorAction SilentlyContinue |
            Where-Object { [int]$_.OwningProcess -eq $ProcessId } |
            Select-Object -First 1
        if ($conn) {
            $h = Get-LocalJsonNoProxy -Url "http://127.0.0.1:$CandidatePort/health" -TimeoutMs 1200
            if ($h -and $h.ok -and $h.cli_path) {
                $cliFull = ([System.IO.Path]::GetFullPath([string]$h.cli_path)).TrimEnd('\', '/').ToLowerInvariant()
                if ($cliFull -eq $NormalizedRoot -or $cliFull.StartsWith("$NormalizedRoot\")) {
                    return $true
                }
            }
        }
    }

    return $false
}

$TargetPids = New-Object System.Collections.Generic.HashSet[int]
$StoppedPorts = New-Object System.Collections.Generic.List[int]

# 1. Check data/server.instance.json (verify Win32_Process Name + CommandLine + repo ownership to prevent PID-reuse false kills)
$MetaPath = Join-Path $RootDir "data\server.instance.json"
if (Test-Path -LiteralPath $MetaPath) {
    try {
        $meta = Get-Content -LiteralPath $MetaPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $metaPort = if ($meta.port) { [int]$meta.port } else { 0 }
        if ($meta.pid) {
            $metaPid = [int]$meta.pid
            if (Test-TableZeroProcess -ProcessId $metaPid -NormalizedRoot $NormalizedRoot -CandidatePort $metaPort) {
                [void]$TargetPids.Add($metaPid)
                if ($metaPort -gt 0 -and -not $StoppedPorts.Contains($metaPort)) {
                    [void]$StoppedPorts.Add($metaPort)
                }
            }
        }
    } catch {}
}

# 2. Scan listening sockets in 8765..8775 matching this repo's cli_path
try {
    $conns = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {
        $_.LocalPort -ge 8765 -and $_.LocalPort -le 8775
    }
    foreach ($c in $conns) {
        $p = [int]$c.LocalPort
        $h = Get-LocalJsonNoProxy -Url "http://127.0.0.1:$p/health" -TimeoutMs 1200
        if ($h -and $h.ok -and $h.cli_path) {
            $cliFull = ([System.IO.Path]::GetFullPath([string]$h.cli_path)).TrimEnd('\', '/').ToLowerInvariant()
            if ($cliFull -eq $NormalizedRoot -or $cliFull.StartsWith("$NormalizedRoot\")) {
                [void]$TargetPids.Add([int]$c.OwningProcess)
                if (-not $StoppedPorts.Contains($p)) { [void]$StoppedPorts.Add($p) }
            }
        }
    }
} catch {}

# 3. Include .venv wrapper parent / child python processes for this repo
try {
    $allPy = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue
    foreach ($proc in $allPy) {
        $cmd = [string]$proc.CommandLine
        $exe = [string]$proc.ExecutablePath
        if ($cmd -match 'server\.app' -and (
            (Test-PathMatchesRepo -Text $cmd -NormalizedRoot $NormalizedRoot) -or
            (Test-PathMatchesRepo -Text $exe -NormalizedRoot $NormalizedRoot)
        )) {
            [void]$TargetPids.Add([int]$proc.ProcessId)
        }
    }
    # Also include direct parent/children of matched PIDs if running server.app
    $snapshot = @($TargetPids)
    foreach ($proc in $allPy) {
        $cmd = [string]$proc.CommandLine
        if ($cmd -match 'server\.app') {
            if ($snapshot -contains [int]$proc.ParentProcessId) {
                [void]$TargetPids.Add([int]$proc.ProcessId)
            }
        }
    }
    foreach ($id in $snapshot) {
        $selfInfo = $allPy | Where-Object { [int]$_.ProcessId -eq $id } | Select-Object -First 1
        if ($selfInfo -and $selfInfo.ParentProcessId) {
            $parentInfo = $allPy | Where-Object { [int]$_.ProcessId -eq [int]$selfInfo.ParentProcessId } | Select-Object -First 1
            if ($parentInfo -and ([string]$parentInfo.CommandLine -match 'server\.app')) {
                [void]$TargetPids.Add([int]$parentInfo.ProcessId)
            }
        }
    }
} catch {}

if ($TargetPids.Count -eq 0) {
    Remove-Item -LiteralPath $MetaPath -Force -ErrorAction SilentlyContinue
    if (-not $Quiet) {
        Write-Host "[TableZero] 当前没有运行中的后台服务。" -ForegroundColor Yellow
        Start-Sleep -Milliseconds 900
    }
    Exit-ScriptSession 0
}

$PidList = @($TargetPids) -join ", "
if (-not $Quiet) {
    Write-Host "[TableZero] 正在停止后台服务 (PID: $PidList)..." -ForegroundColor Cyan
}

foreach ($procId in @($TargetPids)) {
    try {
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    } catch {}
}

# Wait up to 5s for ports to close
for ($i = 0; $i -lt 25; $i++) {
    $stillBusy = $false
    foreach ($p in $StoppedPorts) {
        $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) { $stillBusy = $true; break }
    }
    if (-not $stillBusy) { break }
    Start-Sleep -Milliseconds 200
}

Remove-Item -LiteralPath $MetaPath -Force -ErrorAction SilentlyContinue

if (-not $Quiet) {
    Write-Host "[TableZero] 后台服务已关闭。" -ForegroundColor Green
    Start-Sleep -Milliseconds 900
}
Exit-ScriptSession 0
