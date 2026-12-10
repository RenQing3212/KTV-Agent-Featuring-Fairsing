# ============================================================
# KTV Agent ONE-CLICK STARTUP — ZERO VERIFICATION PAGE
# Architecture:
#   ONE python process (serve_combined.py) → static frontend + AI API on :8510
#   ONE serveo.net tunnel via SakuraCat HTTP CONNECT proxy (127.0.0.1:7897)
# Result: classmates open serveo URL → DIRECT login page → no verification!
# ============================================================

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

Write-Output "============================================================"
Write-Output "  KTV Agent — ONE-CLICK STARTUP"
Write-Output "  SakuraCat proxy: 127.0.0.1:7897"
Write-Output "  Tunnel: serveo.net (ZERO verification page)"
Write-Output "============================================================"
Write-Output ""

# --- 0. Proxy check ---
Write-Output "[0/4] Check SakuraCat proxy..."
try {
    $tcp = New-Object System.Net.Sockets.TcpClient
    $iar = $tcp.BeginConnect("127.0.0.1", 7897, $null, $null)
    $ok = $iar.AsyncWaitHandle.WaitOne(3000, $false)
    if ($ok -and $tcp.Connected) {
        $tcp.EndConnect($iar); $tcp.Close()
        Write-Output "     OK — proxy 127.0.0.1:7897 reachable"
    } else {
        Write-Output "     WARN — proxy not reachable. Is SakuraCat running?"
    }
} catch { Write-Output "     WARN — proxy check failed" }

# --- 1. Firewall ---
Write-Output "[1/4] Firewall rule for port 8510..."
New-NetFirewallRule -DisplayName "KTV Combined 8510" -Direction Inbound -Protocol TCP -LocalPort 8510 -Action Allow -ErrorAction SilentlyContinue | Out-Null
Write-Output "     OK"

# --- 2. Combined server ---
Write-Output "[2/4] Combined server (0.0.0.0:8510)..."
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "serve_combined.py" -NoNewWindow
$backendOk = $false
for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 1
    try {
        $body = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8510/health -TimeoutSec 3 -Headers @{"User-Agent"="t"}).Content
        $llm = ($body | ConvertFrom-Json).llm_configured
        Write-Output "     OK (llm=$llm)"
        $backendOk = $true
        break
    } catch {}
}
if (-not $backendOk) { Write-Output "     FAIL — backend did not start" }

# --- LAN IP ---
$lanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^127\.' -and $_.IPAddress -notmatch '^169\.254\.' } | Sort-Object IPAddress | Select-Object -First 1).IPAddress

# --- 3. serveo.net tunnel via proxy ---
Write-Output "[3/4] serveo.net tunnel (via SakuraCat proxy)..."

$urlFile = Join-Path $env:TEMP "ktv_serveo.url"
$logFile = Join-Path $env:TEMP "ktv_serveo.log"
Remove-Item $urlFile,$logFile -Force -ErrorAction SilentlyContinue

$pyExe = (Resolve-Path ".\.venv\Scripts\python.exe").Path -replace '\\','/'
$pyFile = (Resolve-Path ".\serveo_via_proxy.py").Path -replace '\\','/'

$tunnelProc = $null
$tunnelUrl = $null

for ($attempt = 1; $attempt -le 3; $attempt++) {
    Write-Output "     serveo attempt $attempt of 3..."
    $tunnelProc = Start-Process -FilePath $pyExe -ArgumentList @($pyFile, "8510", $urlFile) -PassThru -NoNewWindow -RedirectStandardOutput $logFile -RedirectStandardError "$logFile.err"

    for ($i = 0; $i -lt 45; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Path $urlFile) {
            $content = Get-Content $urlFile -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($content) {
                $tunnelUrl = $content.Trim()
                break
            }
        }
        if ($tunnelProc.HasExited) { break }
    }

    if ($tunnelUrl) { break }

    Write-Output "     attempt $attempt failed, cleaning up..."
    Get-Process -Id $tunnelProc.Id -ErrorAction SilentlyContinue | Stop-Process -Force
    Remove-Item $urlFile,$logFile -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
}

if ($tunnelUrl) {
    Write-Output "     URL: $tunnelUrl"
    # --- Write AI_API into index.html ---
    Write-Output "     Writing AI_API to index.html..."
    $idxPath = Join-Path $PSScriptRoot "web\index.html"
    $idx = Get-Content $idxPath -Raw
    $idx = $idx -replace "const AI_API='[^']*'", "const AI_API='$tunnelUrl'"
    Set-Content $idxPath -Value $idx -Encoding UTF8 -NoNewline
    Write-Output "     AI_API=$tunnelUrl"
} else {
    Write-Output "     FAILED — all 3 attempts. Check log: $logFile"
}

# --- 4. Done ---
Write-Output ""
Write-Output "============================================================"
Write-Output "  Ready!"
Write-Output "============================================================"
Write-Output ""
Write-Output "  Local:     http://127.0.0.1:8510"
Write-Output "  LAN:       http://$lanIp`:8510"
if ($tunnelUrl) {
    Write-Output "  PUBLIC:    $tunnelUrl"
    Write-Output ""
    Write-Output "  >>> CLASSMATES OPEN THIS URL DIRECTLY <<<"
    Write-Output "  >>> ZERO verification page               <<<"
}
Write-Output ""
Write-Output "  Keep PC awake: Control Panel → Power → Never Sleep"
Write-Output "  Keep SakuraCat running and connected"
Write-Output "  Do NOT close this window"
Write-Output ""
Write-Output "Watchdog active. Press Ctrl+C to stop."

# ====== Watchdog ======
while ($true) {
    Start-Sleep -Seconds 60

    # Check backend
    $backendDead = $false
    try {
        Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8510/health -TimeoutSec 3 -Headers @{"User-Agent"="t"} | Out-Null
    } catch { $backendDead = $true }

    if ($backendDead) {
        Write-Output "[$(Get-Date -Format HH:mm:ss)] Backend dead, restarting..."
        Get-Process -Name "python" -ErrorAction SilentlyContinue | Where-Object { $_.StartTime -gt (Get-Date).AddMinutes(-10) } | Stop-Process -Force
        Start-Sleep -Seconds 3
        Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "serve_combined.py" -NoNewWindow
    }

    # Check serveo tunnel
    if ($tunnelProc -and $tunnelProc.HasExited) {
        Write-Output "[$(Get-Date -Format HH:mm:ss)] Tunnel dead, restarting..."
        Start-Sleep -Seconds 2
        Remove-Item $urlFile,$logFile -Force -ErrorAction SilentlyContinue
        $tunnelProc = Start-Process -FilePath $pyExe -ArgumentList @($pyFile, "8510", $urlFile) -PassThru -NoNewWindow -RedirectStandardOutput $logFile -RedirectStandardError "$logFile.err"
        Start-Sleep -Seconds 30
        if (Test-Path $urlFile) {
            $content = Get-Content $urlFile -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($content) {
                $tunnelUrl = $content.Trim()
                Write-Output "[$(Get-Date -Format HH:mm:ss)] Tunnel back: $tunnelUrl (send new URL to classmates)"
            }
        }
    }
}
