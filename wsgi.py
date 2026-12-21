"""KTV Agent Flask server — Render-ready, single-port.

Static frontend (web/) + AI chat API (/chat, /health) on one port.
Zero config for Render: render.yaml tells it to run gunicorn wsgi:app.

Local dev:
    python wsgi.py            # Flask dev server on :8510

Render deploy:
    - Clone repo, Render detects render.yaml
    - Env var DEEPSEEK_API_KEY (and optional DEEPSEEK_API_BASE)
    - Auto-builds with requirements.txt + runs gunicorn
"""

from __future__ import annotations

import json, os, re, threading, urllib.request, urllib.error
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory, Response, stream_with_context

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT, "web")
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8510"))

app = Flask(__name__, static_folder=WEB_DIR, static_url_path="")

# 请求级 Agent：每次 /chat 新建 KTVAgentService
# cloud_mode 下 ktv_agent.chat() 内部每次都 build_agent()，
# KTVAgentService 本身极轻量（只有 room_id/current_user/cloud_mode 几个字段），
# 无跨请求状态，无需全局缓存。这样彻底避免多用户/多请求间的实例切换风险。
_DEFAULT_ROOM = ""
_DEFAULT_USER = "声场用户"


# ---------- API ----------

@app.route("/health")
def health():
    try:
        from agent.api_config import load_from_env
        cfg = load_from_env()
        has_key = bool(cfg.api_key)
        base = (cfg.api_base or "")
    except Exception:
        has_key, base = False, ""
    return jsonify({
        "ok": True,
        "service": "ktv-chat-api",
        "version": "4.1-timeout180",
        "llm_configured": has_key,
        "api_base": base,
        "server_mode": "flask_render_single_port",
        "data_source": "cloud",
    })


# 对话历史缓存：key = f"{room}:{user}"，value = list[{"q": ..., "a": ...}]
# 不靠 smolagents 的 agent.memory（太脆弱，版本一变属性就炸），
# 改用 prompt 注入历史文本，稳定跨版本。
_CHAT_HISTORY: dict[str, list[dict]] = {}
_MAX_HISTORY_TURNS = 6  # 最多保留 6 轮对话（12 条）


def _make_history_prompt(cache_key: str) -> str:
    """把历史对话拼成文本注入 prompt，让 LLM 有短期记忆。"""
    hist = _CHAT_HISTORY.get(cache_key, [])
    if not hist:
        return ""
    lines = ["以下是用户之前的对话历史，请参考："]
    for i, turn in enumerate(hist):
        lines.append(f"  [{i+1}] 用户: {turn.get('q', '')[:120]}")
        lines.append(f"      AI:   {turn.get('a', '')[:200]}")
    lines.append("（请基于上述历史，结合当前用户最新的问题来回答）")
    return "\n".join(lines)


def _trim_history(cache_key: str):
    hist = _CHAT_HISTORY.get(cache_key, [])
    if len(hist) > _MAX_HISTORY_TURNS:
        _CHAT_HISTORY[cache_key] = hist[-_MAX_HISTORY_TURNS:]


@app.route("/chat", methods=["POST"])
def chat():
    try:
        data = request.get_json(force=True, silent=True) or {}
    except Exception:
        return jsonify({"ok": False, "error": "bad json"}), 400

    text = str((data.get("text") or "")).strip()
    if not text:
        return jsonify({"ok": False, "error": "text empty"}), 400

    room = str(data.get("room") or _DEFAULT_ROOM).strip()
    user = str(data.get("user") or _DEFAULT_USER).strip()
    queue = data.get("queue") if isinstance(data.get("queue"), list) else []

    cache_key = f"{room}:{user}"
    print(f"[chat] room={room} user={user} queue={len(queue)} text={text[:60]} hist={len(_CHAT_HISTORY.get(cache_key, []))}", flush=True)

    from agent.cloud_tools import build_cloud_tools, drain_intents
    from agent.ktv_agent import KTVAgentService
    tools = build_cloud_tools(queue)

    # 把历史拼进 prompt，让本次 chat 有上下文记忆
    history_prompt = _make_history_prompt(cache_key)
    actual_text = (f"{history_prompt}\n\n当前用户说：{text}") if history_prompt else text

    try:
        svc = KTVAgentService(
            room_id=room,
            current_user=user,
            prefer_llm=True,
            max_steps=4,  # 从 8 降到 4：够 2-3 步完成，避免超时
            use_sub_agents=True,
            cloud_mode=True,
        )
        result = svc.chat(actual_text, cloud_toolset=tools)
        intents = drain_intents(tools)

        # 记录本轮对话到历史缓存
        if result.mode != "error":
            _CHAT_HISTORY.setdefault(cache_key, []).append({"q": text, "a": str(result.answer or "")})
            _trim_history(cache_key)

        # steps 里可能有不可序列化对象，全部 str() 化
        safe_steps = []
        try:
            for s in (result.steps or []):
                # extract_steps() 返回 {tool_calls, observations, step, final, error}
                # 前端期待 {title, content, observation, final, error, tool_calls, step}
                tool_calls = s.get("tool_calls") or []
                title = tool_calls[0].get("name", "") if tool_calls else ""
                title = title or ("final_answer" if s.get("final") else "")
                # content: 把所有 tool_call arguments 拼成可读文本
                content_parts = []
                for tc in tool_calls:
                    args = tc.get("arguments") or {}
                    if isinstance(args, dict):
                        parts = [f"{k}={v}" for k, v in args.items()]
                        content_parts.append(" ".join(parts))
                    elif args:
                        content_parts.append(str(args))
                content = " | ".join(content_parts)
                obs = s.get("observations") or s.get("observation") or ""
                # tool_calls 里 arguments 可能不可序列化，单独清洗
                safe_calls = []
                for tc in tool_calls:
                    safe_calls.append({
                        "name": str(tc.get("name", "") or "")[:80],
                        "arguments": str(tc.get("arguments", "") or "")[:300],
                    })
                safe_steps.append({
                    "step": s.get("step", len(safe_steps) + 1),
                    "title": str(title)[:120],
                    "content": str(content)[:300],
                    "observation": str(obs)[:400],
                    "final": bool(s.get("final", False)),
                    "error": str(s.get("error", "") or "")[:200],
                    "tool_calls": safe_calls,  # 前端读 s.tool_calls[].name
                })
        except Exception:
            safe_steps = []
        return jsonify({
            "ok": result.mode != "error",
            "answer": str(result.answer or "")[:500],
            "steps": safe_steps,
            "mode": result.mode,
            "error": str(result.error or "")[:300],
            "sub_agents": svc.use_sub_agents,
            "data_source": "cloud",
            "intents": intents,
        })
    except Exception as exc:
        import traceback
        traceback.print_exc()
        return jsonify({"ok": False, "error": str(exc), "intents": []}), 500
    finally:
        drain_intents(tools)


@app.route("/queue")
def queue_notice():
    return jsonify({"ok": False, "error": "queue lives in cloud ktv_room_queue"}), 410


# ---------- FairSing Scheduler (runs on cloud snapshot from frontend) ----------
# Frontend POSTs the current room snapshot (members, queue, records, state)
# and gets back the true fair-sort result, not just QUEUE[1].

def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00").split("+")[0])
    except Exception:
        return None


def _build_stats_from_cloud(members, queue, records, rounds_by_user, scheduled_id, now=None):
    """Build singer stats from cloud JSON (no SQLite dependency).

    等待锚点优先级：用户最早待唱歌曲的入队时间 → 上次唱歌完成时间 → 入房时间
    这样避免"早进房但迟迟不点歌的人被不公平插队"。

    rounds_by_user: {user_id → 该用户最新演唱所在的 round_no}
        round_no=1 表示最新那轮，round_no=2 表示更早一轮，依此类推。
        sung_in_current_round = rounds_by_user.get(uid) == 1
    """
    now = now or datetime.now()

    # 预计算：每个用户最早待唱歌曲的 created_at（入队时间）
    # queue 已经是 waiting/pending 状态的快照，直接用
    earliest_pending: dict[str, str] = {}
    pending_counts: dict[str, int] = {}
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

        # Records for this user
        user_records = [r for r in records if str(r.get("user_id") or "") == uid]
        total = len(user_records)
        last_sung_at = None
        if user_records:
            last_sung_at = user_records[0].get("sung_at") or user_records[0].get("created_at")

        # 等待锚点：**唱完后清零，从唱完时刻重新开始计时**
        # 语义：max(该用户最早待唱歌入队时刻, 该用户最后一次唱完时刻)
        #   - 唱完后即使 queue 里还有歌，等待时间也从唱完时刻重新算（清零效果）
        #   - 有待唱歌但从没唱过 → 锚点 = 待唱歌 created_at
        #   - 没有待唱歌 → wait_minutes = 0
        earliest_pending_created = earliest_pending.get(uid)
        anchor = earliest_pending_created  # 没有待唱歌就为 None
        if anchor and last_sung_at:
            # ★ 关键：唱完时刻 >= 待唱歌入队时刻 → 锚点 = last_sung_at（清零！）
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

        # Pending songs count
        pending = pending_counts.get(uid, 0)

        # Sung in current round?
        # round=1 是最新那轮（_assign_real_rounds 从最新往前遍历）
        # 该用户最新一次演唱在 round=1 → 本轮唱过
        sung_this_round = rounds_by_user.get(uid) == 1 if rounds_by_user else False

        stats.append({
            "user_id": uid,
            "name": name,
            "status": status,
            "total_sings": total,
            "wait_minutes": wait_minutes,
            "wait_seconds": wait_seconds,
            "last_sung_at": last_sung_at,
            "earliest_pending_at": earliest_pending_created,  # 最早待唱入队时间（可能为空）
            "pending_songs": pending,
            "sung_in_current_round": sung_this_round,
            "is_scheduled": str(scheduled_id or "") == uid,
            "_anchor": anchor or "",
        })
    return stats


def _fair_sort_key(item):
    """FairSing 排序键（tuple 比较，从左到右依次优先）。

    用户明确的三级优先级：已唱数量 → 等待时间 → 点歌顺序。

    优先级（升序，小 = 先排）：
    1. is_candidate:       非候选人（正在唱/没歌/已离开）= 排到最后（全局排名展示用）
    2. total_sings:        ★ 核心：累计唱得少的人先
    3. wait_seconds:       同唱次量级里，等待久的人先（唱完清零重算锚点）
    4. earliest_pending_at: 同等待时间里，**谁先点歌谁先**（点歌顺序，ISO 时间升序；None=没歌排最后）
    5. user_id:            稳定序兜底，避免同前面全相同时抖动
    """
    # earliest_pending_at 是 ISO 时间字符串，可直接比较大小（早入队 < 晚入队）
    # None（没有待唱歌）→ 用 "~" 兜底（ASCII 码最大，排到最后）
    pending = item.get("earliest_pending_at") or "~"
    return (
        0 if item.get("is_candidate") else 1,
        item["total_sings"],
        -item.get("wait_seconds", item.get("wait_minutes", 0) * 60),
        pending,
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
    # 第三层 tiebreaker：点歌顺序
    if len(parts) <= 1 and candidate.get("earliest_pending_at") and len(same_level) > 1:
        same_wait = [c for c in same_level if c["wait_seconds"] == candidate["wait_seconds"]]
        if len(same_wait) > 1:
            pending_times = [c.get("earliest_pending_at") or "~" for c in same_wait]
            if candidate.get("earliest_pending_at") == min(pending_times):
                parts.append("同等待时间里点歌最早")
    if candidate.get("is_scheduled"):
        parts.append("正在唱或已被标记为下一位")
    return "，".join(parts) if parts else "按稳定顺序排到队首"


def _build_demo_steps(all_stats, candidates, skipped, top):
    """构建 FairSing 算法逐步演示数据（前端可据此展示推导过程）。"""
    steps = []

    # Step 1: 统计数据汇总
    stat_rows = []
    for s in all_stats:
        stat_rows.append({
            "name": s["name"],
            "status": s["status"],
            "total_sings": s["total_sings"],
            "wait_minutes": s["wait_minutes"],
            "wait_seconds": s["wait_seconds"],
            "pending_songs": s["pending_songs"],
            "sung_in_current_round": s["sung_in_current_round"],
        })
    steps.append({
        "step": 1,
        "title": "收集数据",
        "desc": f"房间共 {len(all_stats)} 位成员，每位的演唱次数、等待时间、待唱歌曲数如下",
        "type": "stats",
        "rows": stat_rows,
    })

    # Step 2: 筛选候选人
    if skipped or len(candidates) != len(all_stats):
        steps.append({
            "step": 2,
            "title": "筛选候选人",
            "desc": f"排除 {len(skipped)} 位不参与调度的成员 → 剩余 {len(candidates)} 位候选人",
            "type": "filter",
            "skipped": skipped,
            "candidate_names": [c["name"] for c in candidates],
        })

    # Step 3: 规则 1 — 演唱次数最少优先
    if len(candidates) > 1:
        min_sings = min(c["total_sings"] for c in candidates)
        group1_pass = [c for c in candidates if c["total_sings"] == min_sings]
        group1_elim = [c for c in candidates if c["total_sings"] > min_sings]
        steps.append({
            "step": 3,
            "title": "规则 1 · 演唱次数少优先",
            "desc": f"已唱 {min_sings} 首 → 通过；{len(group1_elim)} 人因次数更多淘汰",
            "type": "rule",
            "rule_text": "total_sings 升序",
            "pass": [c["name"] for c in group1_pass],
            "elim": [c["name"] for c in group1_elim],
        })
        current = group1_pass
    else:
        current = list(candidates)

    # Step 4: 规则 2 — 等待最久优先
    if len(current) > 1:
        max_wait = max(c["wait_seconds"] for c in current)
        group2_pass = [c for c in current if c["wait_seconds"] == max_wait]
        group2_elim = [c for c in current if c["wait_seconds"] < max_wait]
        steps.append({
            "step": 4,
            "title": "规则 2 · 等待时间久优先",
            "desc": f"等待 {max_wait} 秒 → 通过；{len(group2_elim)} 人等待较短淘汰",
            "type": "rule",
            "rule_text": "wait_seconds 降序",
            "pass": [c["name"] for c in group2_pass],
            "elim": [c["name"] for c in group2_elim],
        })
        current = group2_pass

    # Step 5: 规则 3 — 点歌顺序优先（同等待时间里谁先点歌谁先）
    if len(current) > 1:
        # 有人没有待唱歌 →排到最后（用 "~" 兜底）
        def _pending_key(c):
            return c.get("earliest_pending_at") or "~"
        min_pending = min(_pending_key(c) for c in current)
        # "~" 表示没有待唱歌，不能作为"最早点歌"胜出
        if min_pending != "~":
            group3_pass = [c for c in current if _pending_key(c) == min_pending]
            group3_elim = [c for c in current if _pending_key(c) != min_pending]
            if group3_pass and group3_elim:
                steps.append({
                    "step": 5,
                    "title": "规则 3 · 点歌顺序优先",
                    "desc": f"最早点歌的时间 {min_pending[:19].replace('T',' ')} → 通过；{len(group3_elim)} 人点歌较晚淘汰",
                    "type": "rule",
                    "rule_text": "earliest_pending_at 升序（早入队先）",
                    "pass": [c["name"] for c in group3_pass],
                    "elim": [c["name"] for c in group3_elim],
                })
                current = group3_pass

    # Step 6: 结论
    top_final = current[0] if current else top
    steps.append({
        "step": 6,
        "title": "✓ 下一位",
        "desc": f"经过三级优先级比较（已唱次数 → 等待时间 → 点歌顺序），{top_final['name']} 胜出，获得下一次演唱机会",
        "type": "result",
        "winner": top_final["name"],
        "reason": top_final.get("reason", ""),
    })

    return steps


def _assign_real_rounds(records):
    """从已按时间倒序排列的 records 推断真实轮次。

    核心思路：records 是从最新到最旧的。维护 seen 集合，每遇到一个
    已经出现在本轮的歌手，说明新轮次开始了——此时 round += 1 并清空 seen。

    示例（从新到旧遍历）：
        D 张三 → round=1, seen={张三}
        C 王五 → round=1, seen={张三,王五}
        B 李四 → round=1, seen={张三,王五,李四}
        A 张三 → round=2（张三已在 seen 里了！新轮次）

    返回 dict: {user_id → round_no}，以及 max_round。
    """
    if not records:
        return {}, 0

    rounds_by_user = {}
    round_no = 1
    seen = set()
    for r in records:  # 已按时间倒序（最新在前）
        uid = str(r.get("user_id") or "")
        if not uid:
            continue
        if uid in seen:
            round_no += 1
            seen.clear()
        # ★ 只在首次遇到时赋值 —— 保留该用户**最新那次演唱**所在的轮次，
        #   不被后面遇到的更旧那次覆盖。
        #   同一 user 连唱多首（一轮内多条 record）时，首次遇到的那条就是最新的。
        if uid not in rounds_by_user:
            rounds_by_user[uid] = round_no
        seen.add(uid)

    # 也把每条 record 的 round_no 填回去（原地修改 records list 里的 dict）
    seen.clear()
    round_no = 1
    for r in records:
        uid = str(r.get("user_id") or "")
        if uid in seen:
            round_no += 1
            seen.clear()
        r["round_no"] = round_no
        seen.add(uid)

    return rounds_by_user, round_no


@app.route("/schedule", methods=["POST"])
def schedule():
    """Run FairSing on a cloud snapshot and return the true next singer.

    Request body:
        members: list of room members [{id, name, status, joined_at}]
        queue:   list of queue items [{user_id, status, created_at}]
        records: list of singing records [{user_id, sung_at, created_at}]
                 records 应已按时间倒序（最新先），round_no 由服务端推断
        scheduled_user_id: who is already scheduled but hasn't sung yet (str|None)

    Response:
        {ok, next_singer, order, skipped, round_no, message}
    """
    data = request.get_json(force=True, silent=True) or {}
    members = data.get("members") or []
    queue = data.get("queue") or []
    records = list(data.get("records") or [])
    scheduled_id = data.get("scheduled_user_id") or None
    # ★ current_singer_id：前端直接传正在唱的人的 user_id（QUEUE[0].owner_id）
    # 不依赖 queue[0].user_id——queue 可能因为 poll 竞态导致 position 还没同步完
    current_singer_id = data.get("current_singer_id") or None

    # ★ 排除集合：只排除"正在唱的"人（绝对不能连续演唱）
    # "上一位刚唱完的"不再硬排除——让 FairSing 的 sung_in_current_round 软排序处理
    # （本轮已唱过的 → 排在"本轮没唱过的"后面，而不是直接不让他接）
    exclude_ids = set()
    if current_singer_id:
        exclude_ids.add(str(current_singer_id))
    elif scheduled_id:
        # 兜底：如果前端没传 current_singer_id，把 scheduled_user_id 当正在唱的
        exclude_ids.add(str(scheduled_id))
    elif queue:
        # 最后兜底：从 queue 推断
        q0 = str(queue[0].get("user_id") or "")
        if q0:
            exclude_ids.add(q0)

    rounds_by_user, round_no = _assign_real_rounds(records)
    stats = _build_stats_from_cloud(members, queue, records, rounds_by_user, scheduled_id)

    candidates, skipped = [], []
    for s in stats:
        if s["status"] != "active":
            s["is_candidate"] = False
            skipped.append({"name": s["name"], "reason": "已离开房间", "user_id": s["user_id"]})
        elif s["user_id"] in exclude_ids:
            # ★ 正在唱的 + 已标记为下一位的 → 排除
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

    # ★ 全局排名：所有成员按 FairSing 排序（含正在唱 / 没歌 / 已离开的人），
    #   前端榜单展示完整名单，而不是只显示候选人。next_singer 仍从 candidates 选。
    candidate_uids = {str(c["user_id"]) for c in candidates}
    skipped_map = {str(s["user_id"]): s["reason"] for s in skipped}
    full_ranking = sorted(stats, key=_fair_sort_key)
    for i, c in enumerate(full_ranking, 1):
        c["global_rank"] = i
        c["is_candidate"] = str(c["user_id"]) in candidate_uids
        c["skip_reason"] = skipped_map.get(str(c["user_id"]))

    def _public(c):
        return {k: v for k, v in c.items() if not k.startswith("_")}

    # ★ 永不返回 ok=false！即使 candidates 为空（所有人被排除 / 都没歌），
    # 也 fallback 到 queue[0] 对应的成员（FIFO 下一位）。
    # 这样前端 FairSing 面板永远有内容显示，不会 fallback 消失。
    if not candidates:
        # Fallback：从 queue 找第一个有歌的成员（即使被排除）
        fallback_uid = None
        fallback_name = None
        for q in queue:
            uid = str(q.get("user_id") or q.get("owner_id") or "")
            if uid:
                fallback_uid = uid
                for m in members:
                    if str(m.get("id") or m.get("user_id") or "") == uid:
                        fallback_name = m.get("name") or uid
                        break
                break
        if not fallback_uid and queue:
            fallback_uid = str(queue[0].get("user_id") or queue[0].get("owner_id") or "")
            fallback_name = fallback_uid
        if fallback_uid:
            # ★ 从 stats 取真实的 total_sings（不要硬编码 0！）
            real_stats = next((s for s in stats if str(s["user_id"]) == str(fallback_uid)), {})
            real_total = real_stats.get("total_sings", 0)
            # 构建一个最小 candidate，让前端 panel 有东西渲染
            fallback_singer = {
                "user_id": fallback_uid,
                "name": fallback_name or fallback_uid,
                "total_sings": real_total,
                "pending_songs": real_stats.get("pending_songs", 1),
                "wait_minutes": real_stats.get("wait_minutes", 0),
                "wait_seconds": real_stats.get("wait_seconds", 0),
                "score": 0,
                "rank": 1,
                "global_rank": 1,
                "is_candidate": True,
                "skip_reason": None,
                "reason": "队列里只剩这位成员有歌（公平轮麦暂无人可选，按 FIFO）",
                "status": "active",
            }
            # 全局排名：fallback 歌手置顶，其余按 full_ranking 跟在后面
            fallback_order = [fallback_singer] + [
                _public(c) for c in full_ranking if str(c["user_id"]) != str(fallback_uid)
            ]
            return jsonify({
                "ok": True,
                "next_singer": fallback_singer,
                "order": fallback_order,
                "skipped": skipped,
                "round_no": round_no,
                "message": f"暂时安排不了下一位，按 FIFO 显示队列第一位：{fallback_name}",
                "demo_steps": [{
                    "step": 1, "title": "候选人筛选",
                    "desc": "公平轮麦规则下暂时无人可选 → 按 FIFO 取队列第一位",
                    "type": "filter", "skipped": skipped,
                    "candidate_names": [fallback_name],
                }, {
                    "step": 2, "title": "✓ 下一位",
                    "desc": f"{fallback_name}（FIFO 兜底）",
                    "type": "result", "winner": fallback_name,
                    "reason": fallback_singer.get("reason", "公平轮麦暂无人可选"),
                }],
            })
        # 真·完全没歌没成员
        return jsonify({
            "ok": False,
            "next_singer": None,
            "order": [],
            "skipped": skipped,
            "round_no": round_no,
            "message": "暂时安排不了下一位：房间里没有人有待唱歌曲。",
        })

    top = candidates[0]
    demo_steps = _build_demo_steps(stats, candidates, skipped, top)
    return jsonify({
        "ok": True,
        "next_singer": top,
        "order": [_public(c) for c in full_ranking],  # 全局排名：所有成员
        "skipped": skipped,
        "round_no": round_no,
        "message": (
            f"下一位是 {top['name']}：已唱 {top['total_sings']} 首。"
            f"{top.get('reason', '')}"
        ),
        "demo_steps": demo_steps,
    })


@app.route("/cleanup-room/<room_code>", methods=["POST"])
def cleanup_room(room_code):
    """Auto-destroy room when all members have left (no active members).

    Called by frontend on leaveRoom(). Checks ktv_room_members for active=true.
    If zero active members remain, cascading-deletes from all room tables.
    Returns {cleaned: true/false, reason: str}.
    """
    code = str(room_code or "").strip().upper()
    if not code:
        return jsonify({"cleaned": False, "reason": "no room_code"}), 400

    from ktv_local_store import _conn

    conn = _conn()
    try:
        active = conn.execute(
            "SELECT COUNT(*) FROM ktv_room_members WHERE room_code=? AND active=1",
            [code],
        ).fetchone()[0]
        if active > 0:
            return jsonify({"cleaned": False, "reason": f"{active} active members remain", "active": active})

        # No active members — destroy everything for this room
        conn.execute("DELETE FROM ktv_room_queue WHERE room_code=?", [code])
        conn.execute("DELETE FROM ktv_room_events WHERE room_code=?", [code])
        conn.execute("DELETE FROM ktv_room_members WHERE room_code=?", [code])
        conn.execute("DELETE FROM ktv_rooms WHERE room_code=?", [code])
        conn.commit()
        return jsonify({"cleaned": True, "reason": "all members left, room destroyed"})
    except Exception as e:
        return jsonify({"cleaned": False, "reason": str(e)}), 500
    finally:
        conn.close()


# ---------- Static (SPA fallback + Range support) ----------

_HTML_CACHE_KEY = threading.Event()  # never set, used as marker


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_static(path):
    """Static file serving with HTML cache-busting + Range fallback."""
    if path == "":
        return _serve_file("index.html")
    # Only serve known static files
    allowed = {".html", ".js", ".css", ".json", ".png", ".jpg", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".map"}
    ext = os.path.splitext(path)[1].lower()
    if ext not in allowed:
        # SPA fallback
        return _serve_file("index.html")
    full = os.path.join(WEB_DIR, path)
    if os.path.isfile(full):
        resp = send_from_directory(WEB_DIR, path, conditional=True)
        # Bust cache for HTML + songs_data JS（曲库变更频繁）
        if ext == ".html" or "songs_data" in path:
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return resp
    return _serve_file("index.html")  # SPA fallback


def _serve_file(name):
    resp = send_from_directory(WEB_DIR, name, conditional=True)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Accept-Ranges"] = "bytes"
    return resp


# ---------- Local KTV Storage (replaces WorkBuddy Cloud) ----------
# 原 proxy 转发到 workbuddy.host 已被其"链接已失效"取消，
# 现在 Flask 内置 SQLite 存储 + WorkBuddy SDK 兼容层，
# 前端 SDK endpoint 和调用方式完全不变。

@app.route("/api/wb/<path:wb_path>", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def proxy_workbuddy(wb_path):
    """Intercept WorkBuddy Cloud SDK calls — dispatch to local SQLite handlers.

    SDK uses Supabase REST format:
      POST   /.cloud/database/rest/{table}?select=*  body={pure data fields}   — insert
      PATCH  /.cloud/database/rest/{table}?id=eq.5   body={fields to update}   — update
      DELETE /.cloud/database/rest/{table}?id=eq.5                            — delete
      GET    /.cloud/database/rest/{table}?select=*&col=eq.value               — select

    We parse table name from URL path + filters from query string, then normalize
    to ktv_local_store's expected format {table, data/updates, eq, select}.
    """
    if request.method == "OPTIONS":
        return _make_wb_response({"data": None, "error": None})

    try:
        body = request.get_json(force=True, silent=True) or {}
    except Exception:
        body = {}
    headers = {k: v for k, v in request.headers}

    try:
        # Database REST — needs URL→table + query→filters parsing
        if ".cloud/database/rest" in wb_path or wb_path.endswith("/database/rest") or "/rest/" in wb_path:
            from ktv_local_store import handle_database_rest
            from urllib.parse import parse_qsl, unquote

            # Extract table name from URL path (segment after "/rest/")
            table = ""
            rest_idx = wb_path.find("/rest/")
            if rest_idx >= 0:
                after_rest = wb_path[rest_idx + len("/rest/"):]
                table = after_rest.split("/")[0]

            # Parse query string: Supabase uses "col=op.value" format (e.g. room_code=eq.123456)
            filters = {}       # eq-style column filters
            select_fields = None
            limit_val = None
            order_val = None
            query_string = request.query_string.decode("utf-8") if request.query_string else ""
            for key, val in parse_qsl(query_string, keep_blank_values=True):
                key = unquote(key); val = unquote(val)
                if key == "select":
                    select_fields = val
                    continue
                if key == "limit":
                    limit_val = int(val) if val.isdigit() else val
                    continue
                if key == "order":
                    # Supabase format: order=col.desc or order=col.asc
                    if "." in val:
                        col, _, dir_ = val.partition(".")
                        order_val = {col: {"ascending": dir_.lower() != "desc"}}
                    else:
                        order_val = val
                    continue
                # Everything else = column filter (col=eq.value, col=gte.value, etc.)
                if "." in val:
                    _, _, real_val = val.partition(".")
                    filters[key] = _coerce_val(real_val)
                else:
                    filters[key] = _coerce_val(val)

            # Build normalized request body for ktv_local_store
            norm = {"table": table}
            method = request.method

            if method == "GET":
                norm["select"] = select_fields or "*"
                if filters:
                    norm["eq"] = filters
                if limit_val is not None:
                    norm["limit"] = limit_val
                if order_val is not None:
                    norm["order"] = order_val
            elif method == "DELETE":
                norm["delete"] = True
                if filters:
                    norm["eq"] = filters
            elif method in ("POST", "PUT", "PATCH"):
                if method == "POST" and not filters:
                    # INSERT: body carries pure data, SDK chains .insert().select()
                    norm["data"] = body
                    norm["select"] = True
                else:
                    # UPDATE (PATCH/PUT with filters)
                    norm["updates"] = body
                    if filters:
                        norm["eq"] = filters
                    norm["select"] = True

            resp_data = handle_database_rest(norm)
            return _make_wb_response(resp_data)

        if ".cloud/auth" in wb_path or "/auth/" in wb_path:
            from ktv_local_auth import handle_auth, _extract_session_from_response
            auth_path = wb_path.split(".cloud/auth/", 1)[-1] if ".cloud/auth/" in wb_path else wb_path.split("/auth/", 1)[-1]
            resp_data = handle_auth(auth_path, body, headers)
            session_token = _extract_session_from_response(resp_data)
            return _make_wb_response(resp_data, session_token=session_token)

        # storage, llm — stub
        return _make_wb_response({"data": None, "error": None})

    except Exception as e:
        import traceback
        traceback.print_exc()
        return _make_wb_response({"data": None, "error": {"code": "internal_error", "message": str(e)}}, status=500)


def _coerce_val(val):
    """Convert Supabase query string values to proper Python types.

    SDK sends all query values as strings: 'true', 'false', 'null', '123', 'abc'
    but ktv_local_store compares against real DB types (INTEGER, BOOLEAN, TEXT).
    """
    if not isinstance(val, str):
        return val
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none", ""):
        return None
    if val.isdigit() or (val.startswith("-") and val[1:].isdigit()):
        return int(val)
    try:
        return float(val)
    except ValueError:
        return val


def _make_wb_response(data: dict, status=200, session_token: str | None = None):
    """Build WorkBuddy-compatible JSON response."""
    resp = jsonify(data)
    resp.status_code = status
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, x-wb-webapp-access-key"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, PATCH, OPTIONS"
    # Set-Cookie for session if present — SDK reads it from response cookie
    if session_token:
        resp.set_cookie("wb_session", session_token, httponly=False, samesite="Lax")
    return resp


# ---------- CORS (for local dev only — on Render same origin) ----------

@app.after_request
def add_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
    return resp


if __name__ == "__main__":
    # Local dev server
    print(f"KTV Agent Flask — static + AI API on ONE port")
    print(f"  Local:    http://127.0.0.1:{PORT}/")
    print(f"  Health:    http://127.0.0.1:{PORT}/health")
    print(f"  Chat(POST): http://127.0.0.1:{PORT}/chat")
    print(f"  Render:    gunicorn wsgi:app  (see render.yaml)")
    try:
        from agent.api_config import load_from_env
        cfg = load_from_env()
        print(f"  llm={'OK' if cfg.api_key else 'NOT CONFIGURED'}")
    except Exception as e:
        print(f"  llm config: {e}")
    app.run(host=HOST, port=PORT, debug=False)
