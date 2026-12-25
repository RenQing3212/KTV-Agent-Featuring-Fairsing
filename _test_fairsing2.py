import json, urllib.request

test_data = {
    "members": [{"id": "test_user", "name": "测试", "active": True, "status": "active"}],
    "queue": [{"user_id": "test_user", "status": "pending", "created_at": "2026-12-21T10:01:00+08:00"}],
    "records": [{"user_id": "test_user", "sung_at": "2026-12-21T10:00:00+08:00"}],
    "scheduled_user_id": None,
    "current_singer_id": None,
}

body = json.dumps(test_data).encode("utf-8")
req = urllib.request.Request(
    "https://ktv-agent-featuring-fairsing.onrender.com/schedule",
    data=body, headers={"Content-Type": "application/json"}
)
r = urllib.request.urlopen(req, timeout=15)
resp = json.loads(r.read())
print(json.dumps(resp, indent=2, ensure_ascii=False))
