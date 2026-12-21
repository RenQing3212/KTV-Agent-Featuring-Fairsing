"""测试 Turso finish → 读取的延迟"""
import json, urllib.request, time

# 先看线上 health
r = urllib.request.urlopen("https://ktv-agent-featuring-fairsing.onrender.com/health", timeout=15)
print(f"[health] {json.loads(r.read())}")

# 看 /schedule 接口的最小链路
# 模拟: 1 member, 1 queue, 1 record (模拟刚 finish 完)
test_data = {
    "members": [{"id": "test_user", "name": "测试", "active": True, "status": "active"}],
    "queue": [{"user_id": "test_user", "status": "pending", "created_at": None}],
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
print(f"\n/schedule 返回:")
print(f"  next_singer: {resp.get('next_singer')}")
if resp.get('order'):
    for item in resp['order']:
        print(f"  排名 {item.get('rank')}: {item.get('name')} - total_sings={item.get('total_sings')}")

# 关键：records 有 1 条 → total_sings 应该是 1
print(f"\n预期: total_sings=1 (records 有 1 条)")
