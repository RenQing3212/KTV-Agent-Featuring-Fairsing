"""本地复现 total_sings bug — 直接粘贴函数"""
from datetime import datetime

def _assign_real_rounds(records):
    if not records:
        return {}, 0
    rounds_by_user = {}
    round_no = 1
    seen = set()
    for r in records:
        uid = str(r.get("user_id") or "")
        if not uid:
            continue
        if uid in seen:
            round_no += 1
            seen.clear()
        seen.add(uid)
        rounds_by_user[uid] = round_no
        r["round_no"] = round_no
    return rounds_by_user, round_no

def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except:
        return None

def _build_stats_from_cloud(members, queue, records, rounds_by_user, scheduled_id, now=None):
    now = now or datetime.now()
    # queue 处理
    earliest_pending = {}
    pending_counts = {}
    for q in queue:
        uid = str(q.get("user_id") or q.get("owner_id") or "")
        if not uid:
            continue
        if str(q.get("status", "pending")) not in ("pending", "waiting"):
            continue
        pending_counts[uid] = pending_counts.get(uid, 0) + 1
        created = q.get("created_at")
        if created:
            prev = earliest_pending.get(uid)
            if not prev or str(created) < str(prev):
                earliest_pending[uid] = str(created)

    stats = []
    for m in members:
        uid = str(m.get("id") or m.get("user_id") or "")
        if not uid:
            continue
        name = m.get("name") or m.get("display_name") or uid
        status = m.get("status", "active")
        joined_at = m.get("joined_at") or m.get("created_at")

        user_records = [r for r in records if str(r.get("user_id") or "") == uid]
        total = len(user_records)

        print(f"  DEBUG: uid={uid}, records={records}")
        print(f"  DEBUG: user_records={user_records}")
        print(f"  DEBUG: total = len(user_records) = {total}")

        stats.append({
            "user_id": uid,
            "name": name,
            "total_sings": total,
        })
    return stats

# 测试 1: records 是 list of dict，带 user_id
print("=== 测试 1: records 格式正确 ===")
records = [{"user_id": "test_user", "sung_at": "2026-12-21T10:00:00+08:00"}]
rounds_by_user, round_no = _assign_real_rounds(records)
print(f"rounds_by_user: {rounds_by_user}")
stats = _build_stats_from_cloud(
    members=[{"id": "test_user", "name": "测试"}],
    queue=[{"user_id": "test_user", "status": "pending"}],
    records=records,
    rounds_by_user=rounds_by_user,
    scheduled_id=None,
)
for s in stats:
    print(f"  total_sings={s['total_sings']}  ← 预期 1")

# 测试 2: records 为空 list
print("\n=== 测试 2: records=[] ===")
stats = _build_stats_from_cloud(
    members=[{"id": "test_user", "name": "测试"}],
    queue=[],
    records=[],
    rounds_by_user={},
    scheduled_id=None,
)
for s in stats:
    print(f"  total_sings={s['total_sings']}  ← 预期 0")

# 测试 3: 前端传 records 时 user_id 字段名可能不对？
print("\n=== 测试 3: 前端 records 映射 ===")
dRes = [{"user_id": "test_user", "singer": "周杰伦", "status": "done", "created_at": "xxx", "finished_at": "2026-12-21T10:00:00"}]
records = dRes.map(lambda d: {"user_id": d["user_id"], "sung_at": d.get("finished_at") or d.get("created_at")})
# 等等 Python 没有 .map，手动
records = [{"user_id": d["user_id"], "sung_at": d.get("finished_at") or d.get("created_at")} for d in dRes]
print(f"records after frontend map: {records}")

rounds_by_user, round_no = _assign_real_rounds(records)
stats = _build_stats_from_cloud(
    members=[{"id": "test_user", "name": "测试"}],
    queue=[],
    records=records,
    rounds_by_user=rounds_by_user,
    scheduled_id=None,
)
for s in stats:
    print(f"  total_sings={s['total_sings']}  ← 预期 1")
