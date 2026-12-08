# ============================================================
# KTV Agent ONE-CLICK STARTUP  (答辩前测试用)
# Auto-start: AI backend + Frontend + localtunnel (公网 tunnel)
# Auto-add firewall rules, auto-restart tunnel every 60s if dead
# ============================================================

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

Write-Output "====== KTV Agent Startup ======"
Write-Output ""

# --- 0. Firewall rules ---
Write-Output "[0/4] Firewall rules..."
New-NetFirewallRule -DisplayName "KTV AI 8511" -Direction Inbound -Protocol TCP -LocalPort 8511 -Action Allow -ErrorAction SilentlyContinue | Out-Null
New-NetFirewallRule -DisplayName "KTV Frontend 8510" -Direction Inbound -Protocol TCP -LocalPort 8510 -Action Allow -ErrorAction SilentlyContinue | Out-Null
Write-Output "     OK: ports 8510/8511 allowed"

# --- LAN IP ---
$lanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -notmatch '^127\.' -and
    $_.IPAddress -notmatch '^169\.254\.' -and
    $_.PrefixOrigin -ne 'WellKnown' -and
    $_.IPAddress -notmatch '^(172\.17\.|192\.168\.160\.|192\.168\.44\.|172\.29\.)'
} | Sort-Object IPAddress | Select-Object -First 1).IPAddress
if (-not $lanIp) { $lanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^127\.' } | Select-Object -First 1).IPAddress }

# --- 1. AI backend ---
Write-Output "[1/4] AI backend (0.0.0.0:8511)..."
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "agent_chat_api.py" -NoNewWindow
Start-Sleep -Seconds 4
try {
    $h = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8511/health -TimeoutSec 5).Content | ConvertFrom-Json
    Write-Output "     OK (llm=$($h.llm_configured))"
} catch { Write-Output "     FAIL: $_" }

# --- 2. Frontend ---
Write-Output "[2/4] Frontend (0.0.0.0:8510)..."
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "serve_web.py" -NoNewWindow
Start-Sleep -Seconds 2
try {
    $s = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8510/ -TimeoutSec 5).StatusCode
    Write-Output "     OK (status=$s)"
} catch { Write-Output "     FAIL: $_" }

# --- 3. localtunnel ---
Write-Output "[3/4] localtunnel (expose 8511 to public)..."

$ltBin = Join-Path $PSScriptRoot "node_modules\.bin\lt.cmd"
if (-not (Test-Path $ltBin)) {
    Write-Output "     node_modules missing, installing localtunnel..."
    npm.cmd install localtunnel --prefix . --cache "$env:TEMP\npm-cache-ktv" --registry https://registry.npmmirror.com 2>&1 | Out-Null
    $ltBin = Join-Path $PSScriptRoot "node_modules\.bin\lt.cmd"
}

$ltOutFile = Join-Path $env:TEMP "ktv_lt_stdout.txt"
Remove-Item $ltOutFile -Force -ErrorAction SilentlyContinue
$ltProc = Start-Process -FilePath $ltBin -ArgumentList "--port","8511" -PassThru -NoNewWindow -RedirectStandardOutput $ltOutFile
Start-Sleep -Seconds 12

$ltUrl = (Get-Content $ltOutFile -ErrorAction SilentlyContinue | Select-String "your url is:" | ForEach-Object { ($_ -split "your url is:")[1].Trim() })

if ($ltUrl) {
    Write-Output "     tunnel: $ltUrl"
    try {
        $th = (Invoke-WebRequest -UseBasicParsing "$ltUrl/health" -TimeoutSec 15).Content | ConvertFrom-Json
        Write-Output "     tunnel verified ok=$($th.ok)"
    } catch { Write-Output "     WARN: tunnel health check failed" }

    # Write URL into index.html (auto-update AI_PUBLIC)
    $indexPath = Join-Path $PSScriptRoot "web\index.html"
    $content = Get-Content $indexPath -Raw
    $content = $content -replace "const AI_PUBLIC='[^']*'", "const AI_PUBLIC='$ltUrl'"
    Set-Content $indexPath -Value $content -NoNewline -Encoding UTF8
    Write-Output "     AI_PUBLIC written to index.html"
} else {
    Write-Output "     FAIL: localtunnel URL not captured (check network / node_modules)"
}

# --- 4. Done ---
Write-Output ""
Write-Output "====== Ready ======"
Write-Output ""
Write-Output "Local:    http://127.0.0.1:8510"
Write-Output "LAN:      http://$lanIp`:8510"
if ($ltUrl) { Write-Output "Tunnel:   $ltUrl (for devices on different networks)" }
Write-Output ""
Write-Output "!!! Do NOT close this window !!!"
Write-Output "!!! Keep PC awake (Control Panel -> Power -> Never Sleep) !!!"
Write-Output "!!! Watchdog auto-restarts tunnel every 60s if it dies !!!"
Write-Output ""
Write-Output "Watchdog running. Press Ctrl+C to stop all services..."

# ====== Watchdog: check tunnel every 60s ======
while ($true) {
    Start-Sleep -Seconds 60
    $currentUrl = (Get-Content $ltOutFile -ErrorAction SilentlyContinue | Select-String "your url is:" | ForEach-Object { ($_ -split "your url is:")[1].Trim() })
    if ($currentUrl) {
        $alive = $false
        try {
            $resp = Invoke-WebRequest -UseBasicParsing "$currentUrl/health" -TimeoutSec 5 -ErrorAction Stop
            $alive = ($resp.StatusCode -eq 200)
        } catch {}

        if (-not $alive) {
            Write-Output "[$(Get-Date -Format HH:mm:ss)] tunnel dead, restarting..."
            Get-Process -Id $ltProc.Id -ErrorAction SilentlyContinue | Stop-Process -Force
            Start-Sleep -Seconds 2
            Remove-Item $ltOutFile -Force -ErrorAction SilentlyContinue
            $ltProc = Start-Process -FilePath $ltBin -ArgumentList "--port","8511" -PassThru -NoNewWindow -RedirectStandardOutput $ltOutFile
            Start-Sleep -Seconds 12
            $newUrl = (Get-Content $ltOutFile -ErrorAction SilentlyContinue | Select-String "your url is:" | ForEach-Object { ($_ -split "your url is:")[1].Trim() })
            if ($newUrl) {
                Write-Output "[$(Get-Date -Format HH:mm:ss)] new tunnel: $newUrl"
                $indexPath = Join-Path $PSScriptRoot "web\index.html"
                $idx = Get-Content $indexPath -Raw
                $idx = $idx -replace "const AI_PUBLIC='[^']*'", "const AI_PUBLIC='$newUrl'"
                Set-Content $indexPath -Value $idx -NoNewline -Encoding UTF8
            } else {
                Write-Output "[$(Get-Date -Format HH:mm:ss)] restart failed, will retry next cycle"
            }
        }
    }
}
