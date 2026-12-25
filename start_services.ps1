# KTV service guardian: host backend serve_combined.py + localtunnel tunnel
# Run with run_in_background; auto-restart on crash
$ErrorActionPreference = "Continue"
$workDir = "C:\Users\shenqian\Documents\Trae-CN\default\KTV-Agent"
$py = "$workDir\.venv\Scripts\python.exe"
$lt = "$env:APPDATA\npm\lt.cmd"
$urlFile = Join-Path $env:TEMP "ktv_serveo.url"
$log = Join-Path $env:TEMP "ktv_guard.log"

function Log($msg) {
  $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg
  Write-Output $line
  Add-Content -Path $log -Value $line -Encoding UTF8
}

Log "=== KTV guardian start ==="
Log "workDir: $workDir"

$backendProc = $null
$tunnelProc = $null
$publicUrl = $null

function Start-Backend {
  Log "Starting backend serve_combined.py ..."
  $script:backendProc = Start-Process -FilePath $py -ArgumentList "serve_combined.py" -WorkingDirectory $workDir -PassThru -WindowStyle Hidden
  Log "backend PID: $($backendProc.Id)"
  for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 1
    try { Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8510/health" -TimeoutSec 2 | Out-Null; Log "backend health OK"; return $true } catch {}
  }
  Log "backend start FAILED"; return $false
}

function Start-Tunnel {
  Log "Starting localtunnel ..."
  $tunLog = Join-Path $env:TEMP "ktv_lt_run.log"
  Remove-Item $tunLog, "$tunLog.err" -Force -ErrorAction SilentlyContinue
  $script:tunnelProc = Start-Process -FilePath $lt -ArgumentList "--port","8510" -PassThru -WindowStyle Hidden -RedirectStandardOutput $tunLog -RedirectStandardError "$tunLog.err"
  Log "localtunnel PID: $($tunnelProc.Id)"
  for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Path $tunLog) {
      $line = Get-Content $tunLog -ErrorAction SilentlyContinue | Select-String "your url is:" | Select-Object -First 1
      if ($line) {
        $m = [regex]::Match($line.Line, "(https?://[\w\-\.]+\.loca\.lt)")
        if ($m.Success) {
          $script:publicUrl = $m.Groups[1].Value
          Log "public URL: $script:publicUrl"
          try { Set-Content -Path $urlFile -Value $script:publicUrl -Encoding UTF8 -NoNewline } catch {}
          return $true
        }
      }
    }
  }
  Log "localtunnel did not return URL"; return $false
}

if (-not (Start-Backend)) { Log "backend failed, exit"; exit 1 }
if (-not (Start-Tunnel)) { Log "tunnel failed, exit"; exit 1 }

Log "========== SERVICES READY =========="
Log "public: $publicUrl"
Log "local:  http://127.0.0.1:8510"
Log "lan:    http://192.168.1.199:8510"
Log "guarding... (check every 15s, auto-restart on crash)"

while ($true) {
  Start-Sleep -Seconds 15

  $backendDead = $false
  try { Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8510/health" -TimeoutSec 3 | Out-Null } catch { $backendDead = $true }
  if ($backendDead -or ($backendProc -and $backendProc.HasExited)) {
    Log "backend dead, restarting..."
    try { if ($backendProc -and -not $backendProc.HasExited) { Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue } } catch {}
    Start-Sleep -Seconds 2
    Start-Backend | Out-Null
  }

  if ($tunnelProc -and $tunnelProc.HasExited) {
    Log "tunnel dead, restarting..."
    Start-Tunnel | Out-Null
  }
}
