# 一键启动 KTV Agent（答辩前测试用，每天开电脑 run 一次）
# 1. 自动加防火墙规则（放行 8510/8511）
# 2. 起 AI 后端（0.0.0.0:8511）
# 3. 起前端静态页（0.0.0.0:8510）
# 4. 起 localtunnel（暴露 8511 到公网）
# 5. 自动把 tunnel URL 写进 index.html 的 AI_PUBLIC
# 6. 守护模式：每隔 60 秒检查 tunnel 死了没，死了重起

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

Write-Output "====== KTV Agent 一键启动 ======"
Write-Output ""

# 0. 加防火墙规则
Write-Output "[0/4] 防火墙规则 ..."
New-NetFirewallRule -DisplayName "KTV AI 8511" -Direction Inbound -Protocol TCP -LocalPort 8511 -Action Allow -ErrorAction SilentlyContinue | Out-Null
New-NetFirewallRule -DisplayName "KTV Frontend 8510" -Direction Inbound -Protocol TCP -LocalPort 8510 -Action Allow -ErrorAction SilentlyContinue | Out-Null
Write-Output "  ✅ 8510/8511 已放行"

# 查本机 LAN IP
$lanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -notmatch '^127\.' -and
    $_.IPAddress -notmatch '^169\.254\.' -and
    $_.PrefixOrigin -ne 'WellKnown' -and
    $_.IPAddress -notmatch '^(172\.17\.|192\.168\.160\.|192\.168\.44\.|172\.29\.)'
} | Sort-Object IPAddress | Select-Object -First 1).IPAddress
if (-not $lanIp) { $lanIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^127\.' } | Select-Object -First 1).IPAddress }

Write-Output ""
Write-Output "[1/4] 启动 AI 后端 (0.0.0.0:8511) ..."
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "agent_chat_api.py" -NoNewWindow
Start-Sleep -Seconds 4
try {
    $h = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8511/health -TimeoutSec 5).Content | ConvertFrom-Json
    Write-Output "  ✅ OK (llm=$($h.llm_configured))"
} catch { Write-Output "  ❌ 没起来: $_" }

Write-Output "[2/4] 启动前端静态页 (0.0.0.0:8510) ..."
Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "serve_web.py" -NoNewWindow
Start-Sleep -Seconds 2
try {
    $s = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8510/ -TimeoutSec 5).StatusCode
    Write-Output "  ✅ OK (status=$s)"
} catch { Write-Output "  ❌ 没起来: $_" }

Write-Output "[3/4] 启动 localtunnel (暴露 8511 到公网) ..."

# localtunnel bin 路径（本地 install 过的版本，避免 npx 每次拉被权限问题卡）
$ltBin = Join-Path $PSScriptRoot "node_modules\.bin\lt.cmd"
if (-not (Test-Path $ltBin)) {
    Write-Output "  ⚠️  node_modules 没了，正在重新 install localtunnel ..."
    npm.cmd install localtunnel --prefix . --cache "$env:TEMP\npm-cache-ktv" --registry https://registry.npmmirror.com 2>&1 | Out-Null
    $ltBin = Join-Path $PSScriptRoot "node_modules\.bin\lt.cmd"
}

$ltOutFile = Join-Path $env:TEMP "ktv_lt_stdout.txt"
Remove-Item $ltOutFile -Force -ErrorAction SilentlyContinue
$ltProc = Start-Process -FilePath $ltBin -ArgumentList "--port","8511" -PassThru -NoNewWindow -RedirectStandardOutput $ltOutFile
Start-Sleep -Seconds 12

$ltUrl = (Get-Content $ltOutFile -ErrorAction SilentlyContinue | Select-String "your url is:" | ForEach-Object { ($_ -split "your url is:")[1].Trim() })

if ($ltUrl) {
    Write-Output "  ✅ localtunnel: $ltUrl"

    # 验证 tunnel 真的通
    try {
        $th = (Invoke-WebRequest -UseBasicParsing "$ltUrl/health" -TimeoutSec 15).Content | ConvertFrom-Json
        Write-Output "  ✅ tunnel 验证通过 ok=$($th.ok)"
    } catch {
        Write-Output "  ⚠️  tunnel URL 拿到了但 health 不通，可能防火墙/还在初始化"
    }

    # 自动替换 index.html 里的 AI_PUBLIC
    $indexPath = Join-Path $PSScriptRoot "web\index.html"
    $content = Get-Content $indexPath -Raw
    $content = $content -replace "const AI_PUBLIC='[^']*'", "const AI_PUBLIC='$ltUrl'"
    Set-Content $indexPath -Value $content -NoNewline -Encoding UTF8
    Write-Output "  ✅ AI_PUBLIC 已写入 index.html"
} else {
    Write-Output "  ❌ localtunnel URL 没拿到。检查：node_modules 里有没有 lt.cmd？网络能访问 localtunnel.me 吗？"
}

Write-Output ""
Write-Output "====== 启动完成 ======"
Write-Output ""
Write-Output "本机访问:   http://127.0.0.1:8510"
Write-Output "同 WiFi:    http://$lanIp`:8510"
if ($ltUrl) { Write-Output "公网 tunnel: $ltUrl (不同网络同学访问 AI 走这个)" }
Write-Output ""
Write-Output "⚠️  本窗口不要关！关了所有服务都停。"
Write-Output "⚠️  电脑别睡眠！控制面板 → 电源 → 选"从不睡眠"。"
Write-Output "⚠️  localtunnel 可能断：守护模式每 60 秒检查，断了自动重起。"
Write-Output ""
Write-Output "守护模式运行中，按 Ctrl+C 退出..."

# ====== 守护模式：每 60 秒检查 tunnel ======
while ($true) {
    Start-Sleep -Seconds 60

    # 检查 tunnel health
    $currentUrl = (Get-Content $ltOutFile -ErrorAction SilentlyContinue | Select-String "your url is:" | ForEach-Object { ($_ -split "your url is:")[1].Trim() })
    if ($currentUrl) {
        $alive = $false
        try {
            $resp = Invoke-WebRequest -UseBasicParsing "$currentUrl/health" -TimeoutSec 5 -ErrorAction Stop
            $alive = ($resp.StatusCode -eq 200)
        } catch {}

        if (-not $alive) {
            Write-Output "[$(Get-Date -Format HH:mm:ss)] tunnel 死了，重起 ..."
            Get-Process -Id $ltProc.Id -ErrorAction SilentlyContinue | Stop-Process -Force
            Start-Sleep -Seconds 2
            Remove-Item $ltOutFile -Force -ErrorAction SilentlyContinue
            $ltProc = Start-Process -FilePath $ltBin -ArgumentList "--port","8511" -PassThru -NoNewWindow -RedirectStandardOutput $ltOutFile
            Start-Sleep -Seconds 12
            $newUrl = (Get-Content $ltOutFile -ErrorAction SilentlyContinue | Select-String "your url is:" | ForEach-Object { ($_ -split "your url is:")[1].Trim() })
            if ($newUrl) {
                Write-Output "[$(Get-Date -Format HH:mm:ss)] ✅ 新 tunnel: $newUrl"
                # 更新 index.html
                $indexPath = Join-Path $PSScriptRoot "web\index.html"
                $idx = Get-Content $indexPath -Raw
                $idx = $idx -replace "const AI_PUBLIC='[^']*'", "const AI_PUBLIC='$newUrl'"
                Set-Content $indexPath -Value $idx -NoNewline -Encoding UTF8
            } else {
                Write-Output "[$(Get-Date -Format HH:mm:ss)] ❌ 重起失败，等下一轮 ..."
            }
        }
    }
}
