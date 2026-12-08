# 一键启动 KTV Agent（答辩当天用）
# 1. 起 AI 后端（0.0.0.0:8511）
# 2. 起前端静态页（0.0.0.0:8510）
# 3. 起 localtunnel（暴露 8511 到公网）
# 4. 自动把 tunnel URL 写进 index.html 的 AI_PUBLIC

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

Write-Output "====== KTV Agent 一键启动 ======"
Write-Output ""

# 查本机 LAN IP
$lanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -notmatch '^127\.' -and
    $_.IPAddress -notmatch '^169\.254\.' -and
    $_.PrefixOrigin -ne 'WellKnown' -and
    $_.IPAddress -notmatch '^(172\.17\.|192\.168\.160\.|192\.168\.44\.|172\.29\.)'  # 排除 VMware 虚拟网卡
} | Sort-Object IPAddress | Select-Object -First 1).IPAddress

if (-not $lanIp) { $lanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^127\.' } | Select-Object -First 1).IPAddress }
Write-Output "本机 LAN IP: $lanIp"
Write-Output ""

# 起 AI 后端
Write-Output "[1/3] 启动 AI 后端 (0.0.0.0:8511) ..."
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "agent_chat_api.py" -NoNewWindow
Start-Sleep -Seconds 3

# 起前端
Write-Output "[2/3] 启动前端静态页 (0.0.0.0:8510) ..."
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "serve_web.py" -NoNewWindow
Start-Sleep -Seconds 2

# 验证
try {
    $h = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8511/health -TimeoutSec 5).Content | ConvertFrom-Json
    if ($h.ok) { Write-Output "  ✅ AI 后端 OK (llm=$($h.llm_configured))" }
    else { Write-Output "  ❌ AI 后端未就绪" }
} catch { Write-Output "  ❌ AI 后端连不上: $_" }

try {
    $s = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8510/ -TimeoutSec 5).StatusCode
    if ($s -eq 200) { Write-Output "  ✅ 前端 OK (status=$s)" }
} catch { Write-Output "  ❌ 前端连不上: $_" }

Write-Output ""

# 起 localtunnel
Write-Output "[3/3] 启动 localtunnel (暴露 8511 到公网) ..."
$ltProc = Start-Process -FilePath "npx.cmd" -ArgumentList "--no-install","localtunnel","--port","8511" -NoNewWindow -PassThru -RedirectStandardOutput "$env:TEMP\lt_stdout.txt"
Start-Sleep -Seconds 10

$ltUrl = (Get-Content "$env:TEMP\lt_stdout.txt" -ErrorAction SilentlyContinue | Select-String "your url is:" | ForEach-Object { ($_ -split "your url is:")[1].Trim() })

if ($ltUrl) {
    Write-Output "  ✅ localtunnel: $ltUrl"

    # 自动替换 index.html 里的 AI_PUBLIC
    $indexPath = Join-Path $PSScriptRoot "web\index.html"
    $content = Get-Content $indexPath -Raw
    $content = $content -replace "const AI_PUBLIC='[^']*'", "const AI_PUBLIC='$ltUrl'"
    Set-Content $indexPath -Value $content -NoNewline -Encoding UTF8
    Write-Output "  ✅ AI_PUBLIC 已更新: $ltUrl"
} else {
    Write-Output "  ⚠️  localtunnel URL 没拿到（可能被墙/超时），跳过自动替换"
    Write-Output "     手动跑: npx --no-install localtunnel --port 8511"
}

Write-Output ""
Write-Output "====== 启动完成 ======"
Write-Output ""
Write-Output "本机访问:   http://127.0.0.1:8510"
Write-Output "同 WiFi:    http://$lanIp`:8510"
Write-Output ""
Write-Output "⚠️  注意：本窗口不要关！关了 AI 后端和 localtunnel 都会停。"
Write-Output "⚠️  同学不同网络时：让他们用手机热点连你的 WiFi，或者用 localtunnel URL。"
Write-Output ""
Write-Output "按 Ctrl+C 退出（会同时停掉所有服务）..."
Read-Host
