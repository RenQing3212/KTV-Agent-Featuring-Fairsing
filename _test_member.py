import json, urllib.request

# 测试 1: members 用 "id"
d1 = {"members": [{"id": "u1", "name": "张三", "active": True, "status": "active"}],
      "queue": [{"user_id": "u1", "status": "pending"}],
      "records": [{"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"}]}

# 测试 2: members 用 "user_id"
d2 = {"members": [{"user_id": "u1", "name": "张三", "active": True, "status": "active"}],
      "queue": [{"user_id": "u1", "status": "pending"}],
      "records": [{"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"}]}

# 测试 3: members 同时有 id 和 user_id
d3 = {"members": [{"id": "u1", "user_id": "u1", "name": "张三", "active": True, "status": "active"}],
      "queue": [{"user_id": "u1", "status": "pending"}],
      "records": [{"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"}]}

for i, data in enumerate([d1, d2, d3], 1):
    body = json.dumps(data).encode("utf-8")
    req = urllib.request.Request("https://ktv-agent-featuring-fairsing.onrender.com/schedule",
                                  data=body, headers={"Content-Type": "application/json"})
    r = urllib.request.urlopen(req, timeout=10)
    resp = json.loads(r.read())
    mtype = ["id only", "user_id only", "both"][i-1]
    for o in resp.get("order", []):
        print(f"测试 {i} ({mtype}): total_sings={o['total_sings']}")
