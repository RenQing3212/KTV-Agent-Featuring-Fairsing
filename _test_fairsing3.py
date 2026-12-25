import json, urllib.request

# 测试 A: records 有 1 条 + 没人正在唱（不传 current_singer_id）
test_data = {
    "members": [{"id": "test_user", "name": "测试", "active": True, "status": "active"}],
    "queue": [{"user_id": "test_user", "status": "pending"}],
    "records": [{"user_id": "test_user", "sung_at": "2026-12-21T10:00:00+08:00"}],
}

body = json.dumps(test_data).encode("utf-8")
req = urllib.request.Request(
    "https://ktv-agent-featuring-fairsing.onrender.com/schedule",
    data=body, headers={"Content-Type": "application/json"}
)
r = urllib.request.urlopen(req, timeout=15)
resp = json.loads(r.read())
print("=== 测试 A: 不传 current_singer_id, records 1 条 ===")
for o in resp.get("order", []):
    print(f"  total_sings={o['total_sings']}")

# 测试 B: 不传 records
test_data2 = {
    "members": [{"id": "test_user", "name": "测试", "active": True, "status": "active"}],
    "queue": [{"user_id": "test_user", "status": "pending"}],
}
body2 = json.dumps(test_data2).encode("utf-8")
req2 = urllib.request.Request(
    "https://ktv-agent-featuring-fairsing.onrender.com/schedule",
    data=body2, headers={"Content-Type": "application/json"}
)
r2 = urllib.request.urlopen(req2, timeout=15)
resp2 = json.loads(r2.read())
print("\n=== 测试 B: 不传 records ===")
for o in resp2.get("order", []):
    print(f"  total_sings={o['total_sings']}")

# 测试 C: 2 个人，都没正在唱
test_data3 = {
    "members": [
        {"id": "u1", "name": "张三", "active": True, "status": "active"},
        {"id": "u2", "name": "李四", "active": True, "status": "active"},
    ],
    "queue": [
        {"user_id": "u1", "status": "pending"},
        {"user_id": "u2", "status": "pending"},
    ],
    "records": [
        {"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"},  # u1 唱过 1 首
        {"user_id": "u1", "sung_at": "2026-12-21T09:00:00+08:00"},  # u1 唱过 2 首
    ],
}
body3 = json.dumps(test_data3).encode("utf-8")
req3 = urllib.request.Request(
    "https://ktv-agent-featuring-fairsing.onrender.com/schedule",
    data=body3, headers={"Content-Type": "application/json"}
)
r3 = urllib.request.urlopen(req3, timeout=15)
resp3 = json.loads(r3.read())
print("\n=== 测试 C: u1 唱过 2 首, u2 0 首 ===")
for o in resp3.get("order", []):
    print(f"  {o['name']}: total_sings={o['total_sings']}, rank={o.get('rank')}, reason={o.get('reason','')[:60]}")
