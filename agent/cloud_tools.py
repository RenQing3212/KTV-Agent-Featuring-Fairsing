"""云端队列的「意图工具」：Agent 只理解与决策，写操作不落本地 SQLite。

设计要点
--------
正式前端是 web/index.html，房间队列的唯一权威数据源是云端表 ktv_room_queue。
这里的写工具不再调用 tools/queue_manager 写 data/ktv.db，而是把请求记录成
结构化意图（intent），由前端收到 /chat 结果后调用同一套 cloudQueueAdd /
cloudQueueRemove / cloudQueueSyncPositions 写入云端。

工具分三类：
- 只读曲库：search_songs / recommend_songs。曲库是静态参考数据，唯一权威
  是 data/songs.json（SQLite songs 表与 web/songs_data.js 都由它派生），
  不涉及队列/用户状态。
- 读队列快照：get_cloud_queue，读的是前端 /chat 请求带来的云端队列，
  不是本地 SQLite。
- 写意图：add / remove / pin / play / next / finish，只 emit 意图。

并发要点
--------
smolagents 的 ToolCallingAgent 用 ThreadPoolExecutor 并行执行工具，
threading.local / contextvars 在子线程里读不到请求上下文。因此这里用
「每次请求创建一组绑定了 ctx 的 Tool 实例」，上下文是实例属性，随工具
一起被线程使用，请求之间天然隔离。
"""

from __future__ import annotations

import json
import re
from typing import Any

from smolagents import Tool

from tools import song_recommend, song_search


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def _clean_title(raw: str) -> str:
    """若模型误传"歌名 - 歌手"，先拆出纯歌名；再去书名号。"""
    t = str(raw or "").strip()
    m = re.match(r"^(.*?)\s+[-–—]\s+(.+)$", t)
    if m:
        t = m.group(1).strip()
    return t.strip().strip("《》\"' ")


def _split_titles(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        return [t for x in raw if (t := _clean_title(x))]
    parts = re.split(r"[、,，;；/\n]+", str(raw))
    return [t for p in parts if (t := _clean_title(p))]


class _CtxTool(Tool):
    output_type = "string"

    def __init__(self, ctx: dict[str, Any]):
        super().__init__()
        self.ctx = ctx

    def _emit(self, op: str, **kw: Any) -> str:
        self.ctx["intents"].append({"op": op, **kw})
        # 返回 ok:true 保持"已记录意图"的语义，避免模型因 ok!=True 而重试或
        # 尝试其他路径去"补救"。note 明确告知：这只是意图，前端稍后执行，
        # 执行结果可能失败（如云端权限/网络问题），不要向用户承诺 100% 成功。
        return _dumps({
            "ok": True,
            "recorded": {"op": op, **kw},
            "note": "操作意图已记录，前端会在你回答后写入云端队列。"
                    "不要重复调用同一条意图，也不要立刻查队列验证——"
                    "此刻的队列快照还是调用前的旧数据。"
                    "注意：前端写入可能因权限/网络失败而不会真正生效，"
                    "回答用户时用'好的，已经安排'比'已成功完成'更稳妥。",
        })


class GetQueueTool(_CtxTool):
    name = "cloud_get_queue"
    description = (
        "查看当前房间的云端点歌队列（来自前端实时同步的快照）。"
        "返回正在唱的歌、待唱的歌和点歌人。不需要传房间号。"
    )
    inputs: dict[str, Any] = {}

    def forward(self) -> str:
        queue = list(self.ctx.get("queue") or [])
        return _dumps(
            {
                "ok": True,
                "count": len(queue),
                "singing": queue[0] if queue else None,
                "waiting": queue[1:] if len(queue) > 1 else [],
                "source": "cloud",
                "note": "这是本次提问时前端传来的队列快照，尚未包含你本轮刚下的操作意图。"
                        "看不到刚点的歌属正常，不要用它与你的操作结果比对。",
            }
        )


class SearchSongsTool(_CtxTool):
    name = "cloud_search_songs"
    description = "从曲库搜索歌曲（只读，不会点歌）。按歌名/歌手/语种/风格/标签筛选。"
    inputs = {
        "keyword": {"type": "string", "description": "歌名关键词，可为空", "nullable": True},
        "artist": {"type": "string", "description": "歌手名，可为空", "nullable": True},
        "language": {"type": "string", "description": "语种：中文/粤语/英文，可为空", "nullable": True},
        "genre": {"type": "string", "description": "风格，可为空", "nullable": True},
        "tag": {"type": "string", "description": "标签，可为空", "nullable": True},
        "limit": {"type": "integer", "description": "最多返回几首", "nullable": True},
    }

    def forward(
        self,
        keyword: str = "",
        artist: str = "",
        language: str = "",
        genre: str = "",
        tag: str = "",
        limit: int = 10,
    ) -> str:
        return _dumps(
            song_search.search_songs(
                keyword=keyword,
                artist=artist,
                language=language,
                genre=genre,
                tag=tag,
                limit=limit,
            )
        )


class RecommendSongsTool(_CtxTool):
    name = "cloud_recommend_songs"
    description = "按场景推荐歌曲，自动排除当前云端队列里已有的歌（只读，不会点歌）。"
    inputs = {
        "scene": {"type": "string", "description": "场景：聚会/生日/热场/安静/怀旧/对唱/国风", "nullable": True},
        "language": {"type": "string", "description": "语种，可为空", "nullable": True},
        "genre": {"type": "string", "description": "风格，可为空", "nullable": True},
        "limit": {"type": "integer", "description": "推荐几首", "nullable": True},
    }

    def forward(self, scene: str = "", language: str = "", genre: str = "", limit: int = 5) -> str:
        result = song_recommend.recommend_songs(
            scene=scene, language=language, genre=genre, limit=limit
        )
        queued = {str(q.get("title") or "") for q in self.ctx.get("queue") or []}
        songs = [s for s in (result.get("songs") or []) if str(s.get("title")) not in queued]
        return _dumps({**result, "songs": songs, "count": len(songs)})


class AddSongsTool(_CtxTool):
    name = "cloud_add_songs"
    description = (
        "把一到多首歌加入当前房间的云端点歌队列。"
        "⚠️ 调用前必须先调用 cloud_search_songs 或 cloud_recommend_songs 确认这些歌确实在曲库里！"
        "绝不能凭空编造歌名——本地曲库查不到的歌加不进去。"
        "歌名之间用顿号或逗号分隔。"
    )
    inputs = {
        "song_titles": {"type": "string", "description": "歌名，多首用顿号或逗号分隔"},
        "singer": {"type": "string", "description": "点歌人昵称，可留空用当前用户", "nullable": True},
    }

    def forward(self, song_titles: str, singer: str = "") -> str:
        titles = _split_titles(song_titles)
        if not titles:
            return _dumps({"ok": False, "message": "没有识别到歌名。"})
        # 曲库存在性校验：确保每首都在本地曲库里（防止 LLM 幻觉）
        import json as _json
        from pathlib import Path as _Path
        try:
            _songs_path = _Path(__file__).resolve().parent.parent / "data" / "songs.json"
            with open(_songs_path, "r", encoding="utf-8") as _f:
                all_songs = _json.load(_f)
            title_set = {s.get("title") for s in all_songs}
        except Exception as _exc:
            return _dumps({"ok": False, "message": f"曲库文件读取失败：{_exc}"})
        missing = []
        existing = []
        for t in titles:
            if t in title_set:
                existing.append(t)
            else:
                # 再试模糊匹配（子串包含）
                found = False
                for s in all_songs:
                    st = str(s.get("title", ""))
                    if st and (t in st or st in t):
                        existing.append(st)
                        found = True
                        break
                if not found:
                    missing.append(t)
        if missing:
            return _dumps({
                "ok": False,
                "message": f"以下歌曲在曲库中不存在：{missing}。请先调用 cloud_search_songs 查曲库后再点，不能凭空点歌。",
                "existing_ok": existing,
            })
        return self._emit("add", titles=existing, singer=str(singer or "").strip())


class RemoveSongTool(_CtxTool):
    name = "cloud_remove_song"
    description = "从云端点歌队列删除一首歌。"
    inputs = {
        "song_title": {"type": "string", "description": "要删除的歌名"},
        "singer": {"type": "string", "description": "只删这个人点的歌，可留空", "nullable": True},
    }

    def forward(self, song_title: str, singer: str = "") -> str:
        title = _clean_title(song_title)
        if not title:
            return _dumps({"ok": False, "message": "没有识别到要删除的歌名。"})
        return self._emit("remove", title=title, singer=str(singer or "").strip())


class PinSongTool(_CtxTool):
    name = "cloud_pin_song"
    description = "把队列里的一首歌顶到最前，唱完当前这首就轮到它。"
    inputs = {"song_title": {"type": "string", "description": "要顶歌的歌名"}}

    def forward(self, song_title: str) -> str:
        title = _clean_title(song_title)
        if not title:
            return _dumps({"ok": False, "message": "没有识别到要顶歌的歌名。"})
        return self._emit("pin", title=title)


class PlaySongTool(_CtxTool):
    name = "cloud_play_song"
    description = "播放一首歌（前端真实出声）。用户说播放/唱某首歌时调用。"
    inputs = {"song_title": {"type": "string", "description": "歌名，可为空表示播放队首", "nullable": True}}

    def forward(self, song_title: str = "") -> str:
        return self._emit("play", title=_clean_title(song_title))


class NextSongTool(_CtxTool):
    name = "cloud_next_song"
    description = "切到下一首歌。用户说下一首/切歌时调用。"
    inputs: dict[str, Any] = {}

    def forward(self) -> str:
        return self._emit("next")


class FinishSongTool(_CtxTool):
    name = "cloud_finish_song"
    description = "把当前正在唱的歌标记为唱完并从队列出队。"
    inputs: dict[str, Any] = {}

    def forward(self) -> str:
        return self._emit("finish")


class ScheduleNextTool(_CtxTool):
    """让 FairSing 后端计算真正的下一位歌手。

    这个工具在 /chat 请求期间**不能直接调用**后端 /schedule 路由
    （因为 /schedule 需要前端传完整的 members+queue+records 快照，
    而 Agent 工具执行时只有 queue 快照）。所以返回结构化意图，
    前端在收到 /chat 结果后调用相同的 /schedule API，
    把 FairSing 结果应用到云端队列。
    """
    name = "cloud_schedule_next"
    description = (
        "让 FairSing 公平轮麦算法计算下一位歌手。"
        "用户说'谁来唱下一首'、'安排下一位'、'下一位该轮到谁'时调用。"
        "前端会自动用云端最新快照调用后端公平排序。"
    )
    inputs: dict[str, Any] = {}

    def forward(self) -> str:
        return self._emit("schedule_next")


def build_cloud_tools(queue: list[dict[str, Any]] | None) -> dict[str, list[Tool]]:
    """为一个 /chat 请求创建一组绑定上下文的 Tool 实例。

    返回的 dict 按子 Agent 职责分组，主 Agent 用 all（此处不直接使用，
    主 Agent 通过 managed_agents 调度）。
    """
    ctx: dict[str, Any] = {"queue": list(queue or []), "intents": []}
    get_queue = GetQueueTool(ctx)
    search = SearchSongsTool(ctx)
    recommend = RecommendSongsTool(ctx)
    add = AddSongsTool(ctx)
    remove = RemoveSongTool(ctx)
    pin = PinSongTool(ctx)
    play = PlaySongTool(ctx)
    next_song = NextSongTool(ctx)
    finish = FinishSongTool(ctx)
    schedule_next = ScheduleNextTool(ctx)
    return {
        "ctx": ctx,  # type: ignore[dict-item]
        "all": [get_queue, search, recommend, add, remove, pin, play, next_song, finish, schedule_next],
        "finder": [search, recommend],
        "queue": [get_queue, add, remove, pin],
        "scheduler": [get_queue, finish, schedule_next],  # ← FairSing 工具接入子 Agent
        "playback": [play, next_song],
    }


def drain_intents(tools: dict[str, Any]) -> list[dict[str, Any]]:
    intents = list(tools["ctx"]["intents"])
    tools["ctx"]["intents"] = []
    return intents
