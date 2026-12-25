"""KTV Agent 真实 DB 工具 —— 每个工具直接执行 ktv_local_store 的后端业务。

与旧版 cloud_tools.py 的本质区别：
  旧版：写工具只 emit intent（"我想加歌"），前端接收后才真正写 DB。
        Agent 无法知道操作是否成功，也看不到真实返回值。
  新版：每个工具直接调用 ktv_local_store 的高层业务函数，
        同步执行真实 DB 操作，返回 {ok, ...} 真实执行结果。
        Agent 能看到 ok=true/false，能根据失败原因重试或换方案。

数据源：ktv_local_store.py → ktv_local.db (或 Turso libSQL)
曲库：tools.song_search / song_recommend (data/songs.json, 只读)
FairSing：agent.fairsing.run_fairsing (独立模块, 读 DB 快照计算)

Room code vs room_id
  新架构统一用 room_code (6 位字符串, ktv_room_queue.room_code)。
  Agent 的 room_id 参数就是 room_code。
"""

from __future__ import annotations

import json
import re
from typing import Any

from smolagents import tool

from agent import fairsing as fairsing_mod
import ktv_local_store as store
from tools import song_recommend, song_search


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _split_titles(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    parts = re.split(r"[、,，;；/\n]+", str(raw))
    return [p.strip().strip("《》\"' ") for p in parts if p.strip()]


def _resolve_user_id(room_code: str, user_name: str) -> str:
    """把用户说的昵称解析成 user_id (ktv_room_members.user_id)。

    优先匹配 display_name, 匹配不到就把 user_name 直接当 user_id 用
    (前端登录时 user_id 和 display_name 可能相同)。
    """
    if not user_name:
        return ""
    members = store.get_room_members(room_code)
    for m in members:
        if (m.get("display_name") or "") == user_name:
            return str(m.get("user_id") or "")
    for m in members:
        if str(m.get("user_id") or "") == user_name:
            return user_name
    return user_name


# ====================================================================
# 1. 歌曲搜索与推荐
# ====================================================================

@tool
def search_songs(
    keyword: str = "", artist: str = "", language: str = "",
    genre: str = "", tag: str = "", difficulty_max: int = 5, limit: int = 10,
) -> str:
    """按条件搜索曲库歌曲, 只读不会点歌。

    Args:
        keyword: 歌名关键词, 可为空
        artist: 歌手名, 可为空
        language: 语种: 中文/粤语/英文, 可为空
        genre: 风格: 流行/摇滚/民谣/抒情/国风/对唱/舞曲, 可为空
        tag: 标签: 经典/伤感/大合唱/热场, 可为空
        difficulty_max: 难度上限, 1 最易 5 最难
        limit: 最多返回几首
    """
    return _dumps(song_search.search_songs(
        keyword=keyword, artist=artist, language=language,
        genre=genre, tag=tag, difficulty_max=difficulty_max, limit=limit,
    ))


@tool
def recommend_songs(
    scene: str = "", language: str = "", genre: str = "", limit: int = 5,
) -> str:
    """按场景推荐歌曲 (只读)。场景示例: 聚会/生日/热场/安静/怀旧/对唱/国风/励志/伤感。

    Args:
        scene: 场景名称, 可为空
        language: 语种, 可为空
        genre: 风格, 可为空
        limit: 推荐几首
    """
    return _dumps(song_recommend.recommend_songs(
        scene=scene, language=language, genre=genre, limit=limit,
    ))


@tool
def get_song_details(keyword: str = "", artist: str = "") -> str:
    """获取歌曲详细信息 (只读)。

    Args:
        keyword: 歌名关键词
        artist: 歌手名, 可选
    """
    result = song_search.search_songs(
        keyword=keyword, artist=artist, limit=5,
    )
    if result.get("ok") and result.get("songs"):
        return _dumps(result["songs"][0])
    return _dumps({"ok": False, "message": "没找到这首歌"})


# ====================================================================
# 2. 歌曲队列管理 (写操作直接执行真实 DB)
# ====================================================================

@tool
def get_queue(room_code: str) -> str:
    """获取当前房间歌曲队列, 按演唱顺序排列 (队首=正在唱)。

    Args:
        room_code: 房间号 (6 位字符串)
    """
    items = store.get_queue(room_code)
    return _dumps({
        "ok": True,
        "count": len(items),
        "singing": items[0] if items else None,
        "waiting": items[1:] if len(items) > 1 else [],
        "items": items,
    })


@tool
def add_songs_to_queue(
    room_code: str, song_titles: str, user_name: str = "",
) -> str:
    """把一到多首歌加入当前房间的真实 DB 队列。直接执行, 返回真实结果。

    Args:
        room_code: 房间号 (6 位字符串)
        song_titles: 歌名, 多首用顿号或逗号分隔, 例如 "晴天、稻香"
        user_name: 点歌人昵称或 user_id
    """
    titles = _split_titles(song_titles)
    if not titles:
        return _dumps({"ok": False, "message": "没有识别到歌名"})

    user_id = _resolve_user_id(room_code, user_name)
    if not user_id:
        return _dumps({"ok": False, "message": f"找不到用户: {user_name}"})

    # 检查房间是否存在
    if not store.get_room_members(room_code):
        return _dumps({"ok": False, "message": f"房间 {room_code} 不存在"})

    result = store.add_songs_to_queue_batch(room_code, titles, user_id)
    return _dumps(result)


@tool
def remove_song_from_queue(
    room_code: str, song_title: str = "", queue_id: int = 0, user_name: str = "",
) -> str:
    """从队列删除歌曲。直接执行真实 DB 操作。

    Args:
        room_code: 房间号
        song_title: 要删除的歌名, 可为空 (与 queue_id 二选一)
        queue_id: 队列项数据库 ID, 传了优先用
        user_name: 只删除这个人点的歌, 可为空 (权限校验)
    """
    user_id = _resolve_user_id(room_code, user_name) if user_name else ""
    qid = int(queue_id) if queue_id else None
    result = store.remove_song_from_queue(
        room_code, song_title=song_title, queue_id=qid, user_id=user_id,
    )
    return _dumps(result)


@tool
def clear_queue(room_code: str, confirm: bool = False) -> str:
    """清空当前房间歌曲队列。破坏性操作, 需要 confirm=true 才执行。

    Args:
        room_code: 房间号
        confirm: 必须明确为 True 才真正删除, 默认 False
    """
    if not confirm:
        return _dumps({
            "ok": False,
            "message": "清空队列是破坏性操作, 请用户确认后传 confirm=true",
        })

    queue = store.get_queue(room_code)
    deleted = 0
    errors = []
    for q in queue:
        r = store.remove_song_from_queue(
            room_code, queue_id=int(q["id"]),
        )
        if r.get("ok"):
            deleted += 1
        else:
            errors.append(r.get("message", ""))
    return _dumps({
        "ok": len(errors) == 0,
        "deleted": deleted,
        "errors": errors,
        "message": f"清空队列: 删除 {deleted} 首" + (f", 错误 {len(errors)}" if errors else ""),
    })


# ====================================================================
# 3. 房间信息
# ====================================================================

@tool
def get_room_members(room_code: str) -> str:
    """获取当前房间所有成员及其状态 (active=当前活跃, 0=已离开)。

    Args:
        room_code: 房间号
    """
    all_members = store.get_room_members(room_code)
    active = [m for m in all_members if int(m.get("active", 1)) == 1]
    return _dumps({
        "ok": True,
        "total": len(all_members),
        "active": len(active),
        "members": all_members,
        "active_members": active,
    })


@tool
def get_singing_records(room_code: str) -> str:
    """获取当前房间的演唱历史记录 (谁唱了什么歌、什么时候唱的)。

    Args:
        room_code: 房间号
    """
    records = store.get_singing_records(room_code)
    # 按 user_id 聚合统计
    from collections import defaultdict
    stats_by_user = defaultdict(lambda: {"user_id": "", "count": 0, "last_sung_at": None})
    for r in records:
        uid = str(r.get("user_id") or "")
        stats_by_user[uid]["user_id"] = uid
        stats_by_user[uid]["count"] += 1
        if not stats_by_user[uid]["last_sung_at"]:
            stats_by_user[uid]["last_sung_at"] = r.get("created_at")

    members = store.get_room_members(room_code)
    for uid in stats_by_user:
        for m in members:
            if str(m.get("user_id") or "") == uid:
                stats_by_user[uid]["display_name"] = m.get("display_name") or uid
                break

    return _dumps({
        "ok": True,
        "total_records": len(records),
        "records": records[:20],  # 只返回最近 20 条
        "stats_by_user": list(stats_by_user.values()),
    })


@tool
def get_playback_state(room_code: str) -> str:
    """获取当前房间播放状态: 正在唱什么歌、还有多少待唱。

    Args:
        room_code: 房间号
    """
    return _dumps(store.get_playback_state(room_code))


# ====================================================================
# 4. FairSing 公平轮麦 (直接执行算法, 不编造结果)
# ====================================================================

@tool
def run_fairsing_schedule(room_code: str) -> str:
    """执行 FairSing 公平轮麦算法, 计算下一位应该唱的人。

    完全基于真实 DB 数据 (成员、队列、演唱记录), 不编造。
    返回 {next_singer, order, skipped, message, reason} 等信息。

    Args:
        room_code: 房间号
    """
    members = store.get_room_members(room_code)
    queue = store.get_queue(room_code)
    events = store.get_singing_records(room_code)

    # 把 events 转成 FairSing 需要的 records 格式
    records = []
    for e in events:
        records.append({
            "user_id": str(e.get("user_id") or ""),
            "sung_at": e.get("created_at"),
            "created_at": e.get("created_at"),
        })

    # 当前唱的人 = 队首的 user_id
    current_singer_id = str(queue[0].get("user_id") or "") if queue else ""

    # members 需要 FairSing 格式
    fs_members = []
    for m in members:
        fs_members.append({
            "id": m.get("user_id"),
            "user_id": m.get("user_id"),
            "name": m.get("display_name") or m.get("user_id"),
            "status": "active" if int(m.get("active", 1)) == 1 else "left",
            "joined_at": m.get("joined_at"),
        })

    result = fairsing_mod.run_fairsing(
        members=fs_members,
        queue=queue,
        records=records,
        current_singer_id=current_singer_id or None,
    )
    return _dumps(result)


@tool
def mark_song_sung(room_code: str, song_title: str = "", queue_id: int = 0) -> str:
    """把一首歌标记为已唱完: 从队列移除 + 写入演唱历史。

    Args:
        room_code: 房间号
        song_title: 歌名 (优先用 queue_id)
        queue_id: 队列项数据库 ID, 传了优先用
    """
    qid = int(queue_id) if queue_id else None
    result = store.mark_song_sung(room_code, song_title=song_title, queue_id=qid)
    return _dumps(result)


# ====================================================================
# 5. 播放控制
# ====================================================================

@tool
def play_next_song(room_code: str, confirm: bool = False) -> str:
    """切到下一首 (把当前唱的标记为完成, 让下一首上场)。

    Args:
        room_code: 房间号
        confirm: 破坏性操作, 必须 confirm=true 才执行
    """
    if not confirm:
        return _dumps({
            "ok": False,
            "message": "切歌会把当前歌曲标记为已完成, 请用户确认后传 confirm=true",
        })

    state = store.get_playback_state(room_code)
    if not state.get("singing"):
        return _dumps({"ok": False, "message": "当前没有正在唱的歌"})

    song_id = int(state["singing"].get("id") or 0)
    return _dumps(store.mark_song_sung(room_code, queue_id=song_id))


@tool
def pin_song_to_front(
    room_code: str, song_title: str, user_name: str = "", confirm: bool = False,
) -> str:
    """把一首歌顶到队列最前面 (唱完当前这首就轮到它)。

    需要先 add_songs_to_queue 把歌加进队列, 这里只做 position 重排。

    Args:
        room_code: 房间号
        song_title: 要顶的歌名 (必须已经在队列里)
        user_name: 点歌人昵称, 可选 (权限校验)
        confirm: 顶歌会插队, 影响其他人顺序, 必须 true
    """
    if not confirm:
        return _dumps({
            "ok": False,
            "message": "顶歌会影响其他人的公平顺序, 请用户确认后传 confirm=true",
        })

    queue = store.get_queue(room_code)
    target = None
    for q in queue:
        if q.get("song_title") == song_title:
            if not user_name or str(q.get("user_id") or "") == _resolve_user_id(room_code, user_name):
                target = q
                break

    if not target:
        return _dumps({"ok": False, "message": f"队列里没找到《{song_title}》"})

    # 简单实现: 删除后重新加到队首
    qid = int(target["id"])
    del_result = store.remove_song_from_queue(room_code, queue_id=qid)
    if not del_result.get("ok"):
        return _dumps(del_result)

    # 重新加到队首
    add_result = store.add_song_to_queue(
        room_code, song_title, str(target.get("user_id") or ""),
        artist=target.get("artist") or "", singer=target.get("singer") or "",
    )

    # 顶到队首
    if add_result.get("ok"):
        conn = store._conn()
        try:
            # 先让所有其他队列项 position + 1
            conn.execute(
                "UPDATE ktv_room_queue SET position = position + 1 WHERE room_code=? AND id != ?",
                [room_code, add_result["id"]],
            )
            # 新项设 position = 0
            conn.execute(
                "UPDATE ktv_room_queue SET position = 0 WHERE id=?",
                [add_result["id"]],
            )
            conn.commit()
        finally:
            conn.close()

    return _dumps({
        "ok": True,
        "message": f"《{song_title}》已顶到队列最前面",
    })


# ====================================================================
# 工具注册表 —— 单 Agent 默认用这 14 个工具
# ====================================================================

# ====================================================================
# 6. 任务管理 (Phase 3: Task Manager)
# ====================================================================
# 关键安全设计: room_code / user_id 由后端上下文闭包绑定, 不让 LLM 传入。
# LLM 只能提供 title / description / task_type / payload 等任务内容参数。
# 查询和取消时, 后端再次校验 room_code 和 user_id, 跨房间/跨用户不泄漏。


def build_task_tools(room_code: str, user_id: str, user_name: str):
    """为当前请求的 (room, user) 动态生成 4 个任务管理工具。

    每次 Agent 请求都调用一次, 生成闭包绑定到当前上下文的工具。
    """
    from smolagents import tool as _tool
    from agent import tasks as task_mgr

    @_tool
    def task_create(
        title: str, task_type: str, description: str = "",
        payload_json: str = "", request_id: str = "",
    ) -> str:
        """创建一个待执行的任务计划。

        Phase 3 只创建 pending 任务, 不会自动执行。
        真正的定时执行要等后续 Autonomous Executor 上线。

        Args:
            title: 任务标题, 简短描述要做什么
            task_type: 任务类型, 必须是:
                song_recommend (推荐歌曲) / queue_management (队列管理) /
                fairsing_schedule (公平调度) / playback_control (播放控制) /
                room_management (房间管理) / custom (其他)
            description: 任务目标的详细自然语言描述
            payload_json: 任务参数 JSON 字符串, 可选
            request_id: 请求级幂等键。同 request_id 重复调用返回已存在任务。
                        通常不需要传, 由系统自动生成。
        """
        payload = None
        if payload_json:
            try:
                payload = json.loads(payload_json)
            except Exception:
                return _dumps({"ok": False, "message": "payload_json 不是合法 JSON"})

        result = task_mgr.create_task(
            room_code=room_code,
            user_id=user_id,
            user_name=user_name,
            title=title,
            description=description,
            task_type=task_type,
            payload=payload,
            request_id=request_id or None,
        )
        return _dumps(result)

    @_tool
    def task_list(status: str = "") -> str:
        """查询当前房间的任务列表 (只看本房间, 自动隔离其他房间)。

        Args:
            status: 可选过滤, 必须是 pending/running/completed/failed/cancelled 之一。
                    空字符串表示查所有状态。
        """
        result = task_mgr.list_tasks(
            room_code=room_code,
            user_id=None,   # 房间内所有人的任务都能看 (不按 user 过滤)
            status=status or None,
        )
        return _dumps(result)

    @_tool
    def task_get(task_id: str) -> str:
        """查询单个任务的详细信息。

        Args:
            task_id: 任务 ID (形如 task_20261225_abc123)
        """
        result = task_mgr.get_task(task_id=task_id, room_code=room_code)
        return _dumps(result)

    @_tool
    def task_cancel(task_id: str) -> str:
        """取消一个 pending 任务。只能取消自己创建的任务。

        Args:
            task_id: 要取消的任务 ID
        """
        result = task_mgr.cancel_task(
            task_id=task_id, room_code=room_code, user_id=user_id,
        )
        return _dumps(result)

    return [task_create, task_list, task_get, task_cancel]


# ====================================================================
# 工具注册表
# ====================================================================

# 基础 14 个业务工具 (无状态, 每次 Agent 请求共享)
BASE_AGENT_TOOLS = [
    # 1. 搜索与推荐 (只读)
    search_songs, recommend_songs, get_song_details,
    # 2. 队列管理 (真实写操作)
    get_queue, add_songs_to_queue, remove_song_from_queue, clear_queue,
    # 3. 房间信息 (只读)
    get_room_members, get_singing_records, get_playback_state,
    # 4. FairSing (基于真实 DB 计算)
    run_fairsing_schedule, mark_song_sung,
    # 5. 播放控制
    play_next_song, pin_song_to_front,
]


def build_agent_tools(room_code: str = "", user_id: str = "", user_name: str = "") -> list:
    """构造 Agent 工具列表。

    Args:
        room_code: 当前请求的房间号 (为空则不绑定任务工具, 兼容旧调用)
        user_id:   当前请求的用户 ID
        user_name: 当前请求的用户昵称
    """
    tools = list(BASE_AGENT_TOOLS)
    if room_code and user_id:
        tools.extend(build_task_tools(room_code, user_id, user_name))
    return tools
