import json, urllib.request

for host_name, url_base in [
    ("本地", "http://localhost:8510"),
    ("线上", "https://ktv-agent-featuring-fairsing.onrender.com"),
]:
    print(f"\n=== {host_name} ===")
    test_data = {
        "members": [{"id": "u1", "name": "张三", "active": True, "status": "active"}],
        "queue": [{"user_id": "u1", "status": "pending"}],
        "records": [{"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"}],
    }
    body = json.dumps(test_data).encode("utf-8")
    req = urllib.request.Request(url_base + "/schedule", data=body, headers={"Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req, timeout=10)
        resp = json.loads(r.read())
        for o in resp.get("order", []):
            print(f"  total_sings={o['total_sings']}  (预期 1)")
    except Exception as e:
        print(f"  FAIL: {e}")
