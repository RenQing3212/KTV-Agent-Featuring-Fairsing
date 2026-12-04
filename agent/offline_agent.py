"""离线规则 Agent（不调用大模型）。

存在的意义有三个：
1. 没有 API Key 或网络不通时，项目依然可以完整演示"工作循环"；
2. 它是 smolagents 的对照实现，答辩时可以讲"框架帮我做了什么、我自己写了什么"；
3. 它调用的是同一套 tools/ 业务函数，不产生第二份业务逻辑。

它不是"假 Agent"：同样是 观察 → 决策 → 调工具 → 看结果 → 再决策 的循环，
只是"决策"用关键词规则代替了 LLM。
"""

from __future__ import annotations

import json
import re
from typing import Any

from database.models import all_songs, list_users
from tools import fair_scheduler, player, queue_manager, song_recommend, song_search

# 意图关键词（按判断顺序，越靠前优先级越高）
SCHEDULE_KEYS = ["轮麦", "轮唱", "下一位", "下一个", "下一首", "公平", "安排", "该谁", "轮到", "谁先唱", "顺序"]
MARK_KEYS = ["唱完", "唱完了", "已唱完", "标记"]
STATS_KEYS = ["统计", "唱了几", "唱了多少", "次数", "唱得最少"]
REMOVE_KEYS = ["删除", "删掉", "取消", "去掉", "切掉"]
ADD_KEYS = ["加入", "点歌", "点一首", "点首", "来一首", "加到", "加进", "点播", "帮我点"]
PLAY_KEYS = ["播放", "放一首", "放首", "放一下", "放歌", "放给我", "放个",
             "唱一首", "唱首", "切到", "切一首"]
RECOMMEND_KEYS = ["推荐", "适合", "来几首"]
QUEUE_KEYS = ["队列", "点歌列表", "列表"]
SEARCH_KEYS = ["找", "搜", "有没有", "查"]

CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


class OfflineAgent:
    """关键词驱动的多步 Agent，接口和 LLM Agent 保持一致。"""

    mode = "offline"

    def __init__(self, room_id: int = 1, default_user: str = "张三"):
        self.room_id = room_id
        self.default_user = default_user

    # ------------------------------------------------------------ 主入口

    def run(self, task: str) -> dict[str, Any]:
        text = (task or "").strip()
        self._steps: list[dict[str, Any]] = []

        if not text:
            return self._finish("你想听什么歌？直接告诉我就行。")

        intent = self._detect_intent(text)
        handler = getattr(self, f"_handle_{intent}", self._handle_help)
        return handler(text)

    # ------------------------------------------------------------ 解析工具

    @staticmethod
    def _detect_intent(text: str) -> str:
        # 顺序很重要：
        # "推荐三首歌并加入队列" 应当先走推荐，再由推荐流程继续调点歌工具，
        # 否则会被"加入"抢先识别成单纯点歌。
        if any(k in text for k in SCHEDULE_KEYS):
            return "schedule"
        if any(k in text for k in MARK_KEYS):
            return "mark"
        if any(k in text for k in STATS_KEYS):
            return "stats"
        if any(k in text for k in REMOVE_KEYS):
            return "remove"
        if any(k in text for k in RECOMMEND_KEYS):
            return "recommend"
        if any(k in text for k in SEARCH_KEYS):
            return "search"
        if any(k in text for k in PLAY_KEYS):
            return "play"
        if any(k in text for k in ADD_KEYS):
            return "add"
        if any(k in text for k in QUEUE_KEYS):
            return "queue"
        return "help"

    def _call(self, tool_name: str, arguments: dict[str, Any], func) -> Any:
        """记录一次"工具调用 + 观察结果"，这是工作循环的可视化数据。"""
        result = func()
        self._steps.append(
            {
                "step": len(self._steps) + 1,
                "tool_calls": [{"name": tool_name, "arguments": arguments}],
                "observations": json.dumps(result, ensure_ascii=False)[:600],
                "final": False,
                "error": None,
            }
        )
        return result

    def _finish(self, answer: str) -> dict[str, Any]:
        self._steps.append(
            {
                "step": len(self._steps) + 1,
                "tool_calls": [],
                "observations": "",
                "final": True,
                "error": None,
            }
        )
        return {"answer": answer, "steps": self._steps, "mode": self.mode}

    def _user_names(self) -> list[str]:
        return [u["name"] for u in list_users(self.room_id, only_active=True)]

    def _pick_user(self, text: str) -> str:
        for name in self._user_names():
            if name in text:
                return name
        return self.default_user

    def _pick_titles(self, text: str) -> list[str]:
        """先从书名号里取，再用曲库歌名做最长匹配。"""
        titles = [t.strip() for t in re.findall(r"[《「]([^》」]+)[》」]", text)]
        if titles:
            return titles
        found: list[str] = []
        for song in all_songs(limit=500):
            if song["title"] in text and song["title"] not in found:
                found.append(song["title"])
        found.sort(key=len, reverse=True)
        return found

    @staticmethod
    def _pick_limit(text: str, default: int = 3) -> int:
        match = re.search(r"([0-9]+)\s*(首|个|支)", text)
        if match:
            return max(1, min(int(match.group(1)), 10))
        for word, value in CN_NUM.items():
            if f"{word}首" in text:
                return value
        return default

    @staticmethod
    def _pick_language(text: str) -> str:
        if "粤语" in text or "广东话" in text:
            return "粤语"
        if "英文" in text:
            return "英文"
        if "中文" in text or "国语" in text:
            return "中文"
        return ""

    @staticmethod
    def _format_songs(songs: list[dict[str, Any]]) -> str:
        return "、".join(f"《{s['title']}》" for s in songs)

    # ------------------------------------------------------------ 各意图处理

    def _handle_schedule(self, text: str) -> dict[str, Any]:
        result = self._call(
            "schedule_next_singer",
            {"room_id": self.room_id},
            lambda: fair_scheduler.schedule_next_singer(self.room_id, apply=True),
        )
        if not result.get("ok"):
            return self._finish(f"现在安排不了下一位：{result.get('message', '没有可唱的歌曲。')}")

        top = result["next_singer"]
        order = " ＞ ".join(
            f"{c['rank']}.{c['name']}（{c['total_sings']}首/{c['wait_minutes']}分钟）"
            for c in result["order"]
        )
        answer = (
            f"下一位：{top['name']}。\n"
            f"依据：{top['reason']}。\n"
            f"完整顺序：{order}"
        )
        if result.get("skipped"):
            skipped = "、".join(f"{s['name']}（{s['reason']}）" for s in result["skipped"])
            answer += f"\n已跳过：{skipped}"
        return self._finish(answer)

    def _handle_stats(self, text: str) -> dict[str, Any]:
        result = self._call(
            "get_singing_stats",
            {"room_id": self.room_id},
            lambda: fair_scheduler.get_singing_stats(self.room_id),
        )
        if not result.get("ok"):
            return self._finish("房间里还没有歌手记录。")
        lines = [
            f"- {s['name']}：已唱 {s['total_sings']} 首，等待 {s['wait_minutes']} 分钟，"
            f"待唱 {s['pending_songs']} 首"
            for s in result["singers"]
        ]
        return self._finish("当前演唱统计：\n" + "\n".join(lines))

    def _handle_mark(self, text: str) -> dict[str, Any]:
        titles = self._pick_titles(text)
        target_title = titles[0] if titles else ""
        result = self._call(
            "mark_song_sung",
            {"room_id": self.room_id, "song_title": target_title},
            lambda: fair_scheduler.mark_song_sung(self.room_id, song_title=target_title),
        )
        if not result.get("ok"):
            return self._finish(result.get("message", "标记失败。"))
        return self._finish(result["message"] + " 需要我安排下一位吗？")

    def _handle_remove(self, text: str) -> dict[str, Any]:
        titles = self._pick_titles(text)
        if not titles:
            return self._finish("要删哪首歌？告诉我歌名就行。")
        user = self._pick_user(text)
        result = self._call(
            "remove_song_from_queue",
            {"room_id": self.room_id, "song_title": titles[0], "user_name": user},
            lambda: queue_manager.remove_song_from_queue(
                self.room_id, song_title=titles[0], user_name=user
            ),
        )
        return self._finish(result.get("message", "删除完成。"))

    def _handle_queue(self, text: str) -> dict[str, Any]:
        result = self._call(
            "get_queue", {"room_id": self.room_id}, lambda: queue_manager.get_queue(self.room_id)
        )
        if result["count"] == 0:
            return self._finish("现在队列是空的，点几首歌热闹一下吧。")
        lines = [
            f"{i + 1}. 《{it['title']}》- {it['artist']}（{it['user_name']}）"
            for i, it in enumerate(result["items"])
        ]
        return self._finish(f"当前队列共 {result['count']} 首：\n" + "\n".join(lines))

    def _handle_add(self, text: str) -> dict[str, Any]:
        user = self._pick_user(text)
        titles = self._pick_titles(text)

        # 多步兜底：用户只说"我想听周杰伦"时，先搜再点
        if not titles:
            artist = ""
            for name in {s["artist"] for s in all_songs(limit=500)}:
                if name and name in text:
                    artist = name
                    break
            language = self._pick_language(text)
            limit = self._pick_limit(text, default=3)
            found = self._call(
                "search_songs",
                {"artist": artist, "language": language, "limit": limit},
                lambda: song_search.search_songs(artist=artist, language=language, limit=limit),
            )
            if not found.get("ok"):
                return self._finish("没找到你要点的歌，说个具体歌名或歌手吧。")
            titles = [s["title"] for s in found["songs"]]

        result = self._call(
            "add_songs_to_queue",
            {"room_id": self.room_id, "song_titles": titles, "user_name": user},
            lambda: queue_manager.add_songs_to_queue(self.room_id, titles, user),
        )
        answer = result.get("message", "已处理。")
        if result.get("failed"):
            answer += "\n没点上的：" + "；".join(result["failed"])
        return self._finish(answer)

    def _handle_play(self, text: str) -> dict[str, Any]:
        titles = self._pick_titles(text)
        artist = ""
        for name in {s["artist"] for s in all_songs(limit=500)}:
            if name and name in text:
                artist = name
                break
        title = titles[0] if titles else ""
        if not title and not artist:
            return self._finish(
                "你想播放哪首歌？告诉我歌名或歌手就行，比如「放一首周杰伦的晴天」。"
            )
        # 只给了歌手没给歌名：先搜一首再播
        if not title:
            found = song_search.search_songs(artist=artist, limit=1)
            songs = found.get("songs") or []
            if not songs:
                return self._finish(f"曲库里暂时没有{artist}的歌。")
            title = songs[0]["title"]
        user = self._pick_user(text)
        result = self._call(
            "play_song",
            {"room_id": self.room_id, "song_title": title, "artist": artist, "user_name": user},
            lambda: player.play_song(
                self.room_id, song_title=title, artist=artist, user_name=user
            ),
        )
        return self._finish(result.get("message", "播放处理完成。"))

    def _handle_recommend(self, text: str) -> dict[str, Any]:
        limit = self._pick_limit(text, default=3)
        language = self._pick_language(text)
        scene = song_recommend.normalize_scene(text)
        result = self._call(
            "recommend_songs",
            {"scene": scene, "language": language, "limit": limit, "room_id": self.room_id},
            lambda: song_recommend.recommend_songs(
                scene=scene, language=language, limit=limit, room_id=self.room_id
            ),
        )
        if not result.get("ok"):
            return self._finish(result.get("message", "没有找到合适的歌。"))
        songs = result["songs"]
        answer = f"给你推荐 {len(songs)} 首（{result['message']}）：" + self._format_songs(songs)

        # 多步：用户要求"推荐并加入"时，继续调用点歌工具
        if any(k in text for k in ADD_KEYS):
            user = self._pick_user(text)
            titles = [s["title"] for s in songs]
            added = self._call(
                "add_songs_to_queue",
                {"room_id": self.room_id, "song_titles": titles, "user_name": user},
                lambda: queue_manager.add_songs_to_queue(self.room_id, titles, user),
            )
            answer += f"\n{added.get('message', '')}"
        return self._finish(answer)

    def _handle_search(self, text: str) -> dict[str, Any]:
        limit = self._pick_limit(text, default=5)
        language = self._pick_language(text)
        artist = ""
        for name in {s["artist"] for s in all_songs(limit=500)}:
            if name and name in text:
                artist = name
                break
        result = self._call(
            "search_songs",
            {"artist": artist, "language": language, "limit": limit},
            lambda: song_search.search_songs(
                artist=artist, language=language, limit=limit
            ),
        )
        if not result.get("ok"):
            return self._finish("曲库里没找到符合条件的歌，换个说法试试？")
        songs = result["songs"]
        who = f"{artist}的" if artist else ""
        answer = f"找到 {len(songs)} 首{who}歌：" + self._format_songs(songs)
        if any(k in text for k in ADD_KEYS):
            user = self._pick_user(text)
            titles = [s["title"] for s in songs]
            added = self._call(
                "add_songs_to_queue",
                {"room_id": self.room_id, "song_titles": titles, "user_name": user},
                lambda: queue_manager.add_songs_to_queue(self.room_id, titles, user),
            )
            answer += f"\n{added.get('message', '')}"
        return self._finish(answer)

    def _handle_help(self, text: str) -> dict[str, Any]:
        return self._finish(
            "我可以帮你：\n"
            "· 找歌 / 推荐歌（例：帮我找三首周杰伦的经典歌）\n"
            "· 点歌 / 删歌（例：把《晴天》加入队列）\n"
            "· 播放歌曲（例：放一首周杰伦的晴天，会真的出声音）\n"
            "· 查看队列和演唱次数\n"
            "· 公平安排下一位（例：帮我们四个人安排公平的演唱顺序）"
        )
