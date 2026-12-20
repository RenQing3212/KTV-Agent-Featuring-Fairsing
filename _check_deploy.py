import urllib.request, urllib.error, json, time

# 先测 health 确认服务活着
try:
    with urllib.request.urlopen("https://ktv-agent-featuring-fairsing.onrender.com/health", timeout=15) as resp:
        h = json.loads(resp.read().decode("utf-8"))
        print(f"Health: {h}")
except Exception as e:
    print(f"Health FAIL: {e}")

# 测一次长耗时请求看 500 还是 timeout
url = "https://ktv-agent-featuring-fairsing.onrender.com/chat"
data = json.dumps({
    "text": "帮我随便点3首歌曲，我需要女生能唱的",
    "user": "qian", "room": "TEST", "queue": [],
}, ensure_ascii=False).encode("utf-8")
req = urllib.request.Request(url, data=data,
    headers={"Content-Type": "application/json"}, method="POST")

t0 = time.time()
try:
    with urllib.request.urlopen(req, timeout=180) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        print(f"\nOK after {time.time()-t0:.1f}s")
        print(body[:500])
except urllib.error.HTTPError as e:
    body = e.read().decode("utf-8", errors="replace")
    print(f"\nHTTP {e.code} after {time.time()-t0:.1f}s")
    print(f"Body start: {body[:300]}")
except Exception as e:
    print(f"\nFAIL after {time.time()-t0:.1f}s: {e}")
