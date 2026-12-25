import json, urllib.request

test_data = {
    "members": [{"id": "u1", "name": "张三", "active": True, "status": "active"}],
    "queue": [{"user_id": "u1", "status": "pending"}],
    "records": [{"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"}],
    "current_singer_id": "u1",  # shen 正在唱！
}
body = json.dumps(test_data).encode("utf-8")

for ep in ["/schedule", "/schedule_debug"]:
    req = urllib.request.Request(
        "https://ktv-agent-featuring-fairsing.onrender.com" + ep,
        data=body, headers={"Content-Type": "application/json"}
    )
    r = urllib.request.urlopen(req, timeout=15)
    resp = json.loads(r.read())
    if ep == "/schedule":
        print(f"=== /schedule (current_singer_id=u1) ===")
        for o in resp.get("order", []):
            print(f"  total_sings={o['total_sings']}, is_candidate={o['is_candidate']}, skip_reason={o.get('skip_reason')}")
    else:
        print(f"\n=== /schedule_debug ===")
        for s in resp.get("stats", []):
            print(f"  total_sings={s['total_sings']}")
