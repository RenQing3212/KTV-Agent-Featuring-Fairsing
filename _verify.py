import json, urllib.request, urllib.error, time

url = "https://ktv-agent-featuring-fairsing.onrender.com/chat"

# 先等部署
print("等待 Render 部署...", flush=True)
time.sleep(120)
print("开始测试", flush=True)

fail = 0
ok = 0
for i in range(10):
    data = json.dumps({
        "text": "帮我随便点3首歌曲，我需要女生能唱的",
        "user": "qian", "room": "TEST", "queue": [],
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            dt = time.time() - t0
            if body.get("ok"):
                print(f"[{i+1}] {dt:.1f}s OK ✅")
                ok += 1
            else:
                print(f"[{i+1}] {dt:.1f}s ok=False ⚠️ {str(body.get('error',''))[:50]}")
                ok += 1
    except urllib.error.HTTPError as e:
        dt = time.time() - t0
        print(f"[{i+1}] {dt:.1f}s HTTP {e.code} ❌")
        fail += 1
    except Exception as e:
        dt = time.time() - t0
        print(f"[{i+1}] {dt:.1f}s FAIL ❌ {e}")
        fail += 1

print(f"\n=== {ok} OK, {fail} FAIL ===")
