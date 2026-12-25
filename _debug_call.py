import json, urllib.request, time
time.sleep(60)  # 等 Render 部署

test_data = {
    "members": [{"id": "u1", "name": "张三", "active": True, "status": "active"}],
    "queue": [{"user_id": "u1", "status": "pending"}],
    "records": [{"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"}],
}
body = json.dumps(test_data).encode("utf-8")
req = urllib.request.Request(
    "https://ktv-agent-featuring-fairsing.onrender.com/schedule_debug",
    data=body, headers={"Content-Type": "application/json"}
)
r = urllib.request.urlopen(req, timeout=15)
resp = json.loads(r.read())
print(json.dumps(resp, indent=2, ensure_ascii=False))
