"""FairSing 公平轮麦调度 —— 独立模块，Agent 和 Flask /schedule 路由共用。

输入：members + queue + records + scheduled_user_id + current_singer_id
输出：{ok, next_singer, order, skipped, round_no, message, demo_steps}

与 wsgi.py /schedule 路由的实现逻辑完全一致，但解耦了 Flask 依赖。
"""

from __future__ import annotations

from datetime import datetime, timezone


def _parse_ts(value):
    if not value:
        return None
    try:
        # 统一返回 naive datetime（去掉时区），与 datetime.now() 相减不报 TypeError
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00").split("+")[0])
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt
    except Exception:
        return None


def _assign_real_rounds(records):
    """从 records (按时间倒序) 推断真实轮次。"""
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
        rounds_by_user[uid] = round_no
        seen.add(uid)
        r["round_no"] = round_no
    return rounds_by_user, round_no


def build_stats(members, queue, records, scheduled_id, now=None):
    """Build singer stats from cloud JSON (no SQLite dependency)."""
    # 用 naive datetime，与 wsgi.py 内嵌旧行为一致（datetime.now() 也是 naive）
    # 避免 "can't subtract offset-naive and offset-aware datetimes"
    now = now or datetime.now()

    earliest_pending, pending_counts = {}, {}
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

        user_records = [r for r in records if str(r.get("user_id") or "") == uid]
        total = len(user_records)
        last_sung_at = (user_records[0].get("sung_at") or user_records[0].get("created_at")) if user_records else None

        earliest_pending_created = earliest_pending.get(uid)
        anchor = earliest_pending_created
        if anchor and last_sung_at:
            pending_dt = _parse_ts(anchor)
            last_dt = _parse_ts(last_sung_at)
            if pending_dt and last_dt and last_dt >= pending_dt:
                anchor = last_sung_at
        anchor_dt = _parse_ts(anchor)
        wait_minutes = 0
        wait_seconds = 0
        if anchor_dt:
            wait_seconds = max(0, int((now - anchor_dt).total_seconds()))
            wait_minutes = wait_seconds // 60

        pending = pending_counts.get(uid, 0)
        sung_this_round = bool(records and str(records[0].get("user_id") or "") == uid)

        stats.append({
            "user_id": uid, "name": name, "status": status,
            "total_sings": total, "wait_minutes": wait_minutes, "wait_seconds": wait_seconds,
            "last_sung_at": last_sung_at, "earliest_pending_at": earliest_pending_created,
            "pending_songs": pending, "sung_in_current_round": sung_this_round,
            "is_scheduled": str(scheduled_id or "") == uid, "_anchor": anchor or "",
        })
    return stats


def _fair_sort_key(item):
    return (
        0 if item.get("is_candidate") else 1,
        item["total_sings"],
        -item.get("wait_seconds", item.get("wait_minutes", 0) * 60),
        1 if item.get("sung_in_current_round") else 0,
        item["user_id"],
    )


def _explain(candidate, candidates):
    parts = []
    min_total = min(c["total_sings"] for c in candidates) if candidates else 0
    if candidate["total_sings"] == min_total:
        parts.append(f"演唱次数最少（{candidate['total_sings']} 首）")
    same_level = [c for c in candidates if c["total_sings"] == candidate["total_sings"]]
    max_wait = max(c["wait_seconds"] for c in same_level) if same_level else 0
    if candidate["wait_seconds"] == max_wait and len(same_level) > 1:
        if candidate.get("earliest_pending_at"):
            parts.append(f"同次数里最早入队的歌等了 {candidate['wait_seconds']} 秒")
        else:
            parts.append(f"同次数里等待最久（{candidate['wait_seconds']} 秒）")
    if not candidate["sung_in_current_round"]:
        parts.append("本轮还没有演唱")
    return "，".join(parts) if parts else "按稳定顺序排到队首"


def run_fairsing(members, queue, records, scheduled_user_id=None, current_singer_id=None):
    """执行 FairSing 公平轮麦调度。

    Args:
        members: [{id, name/display_name, status, joined_at}]
        queue:   [{user_id, status, created_at, song_title}]
        records: [{user_id, sung_at/created_at}] (应已按时间倒序)
        scheduled_user_id: 已标记下一位但还没唱的人
        current_singer_id: 正在唱的人的 user_id

    Returns:
        {ok, next_singer, order, skipped, round_no, message, demo_steps}
    """
    exclude_ids = set()
    if current_singer_id:
        exclude_ids.add(str(current_singer_id))
    elif scheduled_user_id:
        exclude_ids.add(str(scheduled_user_id))
    elif queue:
        q0 = str(queue[0].get("user_id") or "")
        if q0:
            exclude_ids.add(q0)

    _, round_no = _assign_real_rounds(records)
    stats = build_stats(members, queue, records, scheduled_user_id)

    candidates, skipped = [], []
    for s in stats:
        if s["status"] != "active":
            s["is_candidate"] = False
            skipped.append({"name": s["name"], "reason": "已离开房间", "user_id": s["user_id"]})
        elif s["user_id"] in exclude_ids:
            s["is_candidate"] = False
            skipped.append({"name": s["name"], "reason": "正在唱或已安排", "user_id": s["user_id"]})
        elif s["pending_songs"] <= 0:
            s["is_candidate"] = False
            skipped.append({"name": s["name"], "reason": "没有待唱歌曲", "user_id": s["user_id"]})
        else:
            s["is_candidate"] = True
            candidates.append(s)

    candidates.sort(key=_fair_sort_key)
    for i, c in enumerate(candidates, 1):
        c["rank"] = i
        c["reason"] = _explain(c, candidates)

    if not candidates:
        # Fallback: FIFO 队列第一位
        fallback_uid = None
        fallback_name = None
        for q in queue:
            uid = str(q.get("user_id") or q.get("owner_id") or "")
            if uid:
                fallback_uid = uid
                for m in members:
                    if str(m.get("id") or m.get("user_id") or "") == uid:
                        fallback_name = m.get("name") or m.get("display_name") or uid
                        break
                break
        if not fallback_uid and queue:
            fallback_uid = str(queue[0].get("user_id") or queue[0].get("owner_id") or "")
            fallback_name = fallback_uid
        if fallback_uid:
            # 2026-12-25 移植远端 5bb0e56 修复:
            # fallback_singer 不能硬编码 total_sings=0, 必须从 stats 读真实统计。
            # 单人房间+正在唱时, 真实 records 里其实有 total_sings。
            real_stat = next(
                (s for s in stats if str(s.get("user_id")) == str(fallback_uid)),
                None,
            )
            fallback_singer = {
                "user_id": fallback_uid,
                "name": fallback_name or fallback_uid,
                "total_sings": real_stat["total_sings"] if real_stat else 0,
                "pending_songs": real_stat["pending_songs"] if real_stat else 1,
                "wait_minutes": real_stat["wait_minutes"] if real_stat else 0,
                "wait_seconds": real_stat["wait_seconds"] if real_stat else 0,
                "rank": 1, "is_candidate": True,
                "reason": "队列里只剩这位成员有歌 (FIFO 兜底)",
                "status": "active",
            }
            return {
                "ok": True, "next_singer": fallback_singer,
                "order": [fallback_singer], "skipped": skipped, "round_no": round_no,
                "message": f"暂时安排不了下一位, 按 FIFO 取队列第一位: {fallback_name}",
                "demo_steps": [
                    {"step": 1, "title": "候选人筛选", "type": "filter",
                     "desc": "公平轮麦规则下暂时无人可选 -> 按 FIFO 取队列第一位",
                     "skipped": skipped, "candidate_names": [fallback_name]},
                    {"step": 2, "title": ">> 下一位", "type": "result",
                     "desc": f"{fallback_name} (FIFO 兜底)",
                     "winner": fallback_name, "reason": fallback_singer["reason"]},
                ],
            }
        return {"ok": False, "next_singer": None, "order": [], "skipped": skipped,
                "round_no": round_no, "message": "暂时安排不了下一位: 房间里没有人有待唱歌曲。"}

    top = candidates[0]
    demo_steps = _build_demo_steps(stats, candidates, skipped, top)

    # 全局排名 (含所有成员)
    candidate_uids = {str(c["user_id"]) for c in candidates}
    skipped_map = {str(s["user_id"]): s["reason"] for s in skipped}
    full_ranking = sorted(stats, key=_fair_sort_key)
    for i, c in enumerate(full_ranking, 1):
        c["global_rank"] = i
        c["is_candidate"] = str(c["user_id"]) in candidate_uids
        c["skip_reason"] = skipped_map.get(str(c["user_id"]))

    def _public(c):
        return {k: v for k, v in c.items() if not k.startswith("_")}

    return {
        "ok": True, "next_singer": top,
        "order": [_public(c) for c in full_ranking],
        "skipped": skipped, "round_no": round_no,
        "message": (f"下一位是 {top['name']}: 已唱 {top['total_sings']} 首。"
                    f"{top.get('reason', '')}"),
        "demo_steps": demo_steps,
    }


def _build_demo_steps(all_stats, candidates, skipped, top):
    steps = []
    stat_rows = []
    for s in all_stats:
        stat_rows.append({
            "name": s["name"], "status": s["status"],
            "total_sings": s["total_sings"], "wait_minutes": s["wait_minutes"],
            "wait_seconds": s.get("wait_seconds", 0),
            "pending_songs": s["pending_songs"],
            "sung_in_current_round": s["sung_in_current_round"],
        })
    steps.append({
        "step": 1, "title": "收集数据", "type": "stats",
        "desc": f"房间共 {len(all_stats)} 位成员, 每位的演唱次数、等待时间、待唱歌曲数如下",
        "rows": stat_rows,
    })
    if skipped or len(candidates) != len(all_stats):
        steps.append({
            "step": 2, "title": "筛选候选人", "type": "filter",
            "desc": f"排除 {len(skipped)} 位不参与调度的成员 -> 剩余 {len(candidates)} 位候选人",
            "skipped": skipped,
            "candidate_names": [c["name"] for c in candidates],
        })
    current = list(candidates)
    step_no = 3
    if len(candidates) > 1:
        min_sings = min(c["total_sings"] for c in candidates)
        g_pass = [c for c in candidates if c["total_sings"] == min_sings]
        g_elim = [c for c in candidates if c["total_sings"] > min_sings]
        steps.append({
            "step": step_no, "title": "规则 1 - 演唱次数少优先", "type": "rule",
            "desc": f"已唱 {min_sings} 首 -> 通过; {len(g_elim)} 人因次数更多淘汰",
            "rule_text": "total_sings 升序",
            "pass": [c["name"] for c in g_pass], "elim": [c["name"] for c in g_elim],
        })
        current = g_pass; step_no += 1
    if len(current) > 1:
        max_wait = max(c["wait_seconds"] for c in current)
        g_pass = [c for c in current if c["wait_seconds"] == max_wait]
        g_elim = [c for c in current if c["wait_seconds"] < max_wait]
        steps.append({
            "step": step_no, "title": "规则 2 - 等待时间久优先", "type": "rule",
            "desc": f"等待 {max_wait} 秒 -> 通过; {len(g_elim)} 人等待较短淘汰",
            "rule_text": "wait_seconds 降序",
            "pass": [c["name"] for c in g_pass], "elim": [c["name"] for c in g_elim],
        })
        current = g_pass; step_no += 1
    if len(current) > 1:
        g_pass = [c for c in current if not c["sung_in_current_round"]]
        g_elim = [c for c in current if c["sung_in_current_round"]]
        if g_pass and g_elim:
            steps.append({
                "step": step_no, "title": "规则 3 - 本轮未唱优先", "type": "rule",
                "desc": f"{len(g_pass)} 人本轮还没唱 -> 通过; {len(g_elim)} 人本轮已唱淘汰",
                "rule_text": "sung_in_current_round = False 优先",
                "pass": [c["name"] for c in g_pass], "elim": [c["name"] for c in g_elim],
            })
            current = g_pass; step_no += 1
    top_final = current[0] if current else top
    steps.append({
        "step": step_no, "title": ">> 下一位", "type": "result",
        "desc": f"经过 FairSing 规则比较, {top_final['name']} 胜出",
        "winner": top_final["name"], "reason": top_final.get("reason", ""),
    })
    return steps
