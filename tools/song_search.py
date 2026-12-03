"""歌曲搜索工具。

职责单一：只负责"从本地歌曲库里按条件查歌"，不做任何推荐排序，
排序逻辑放在 song_recommend.py 里，避免两个关注点混在一起。
"""

from __future__ import annotations

from typing import Any

from database.models import query_songs

# 返回给大模型时只保留必要字段，避免 token 浪费
SONG_FIELDS = ("id", "title", "artist", "language", "genre", "difficulty", "duration", "tags")


def _slim(song: dict[str, Any]) -> dict[str, Any]:
    return {k: song.get(k) for k in SONG_FIELDS}


def search_songs(
    keyword: str = "",
    artist: str = "",
    language: str = "",
    genre: str = "",
    tag: str = "",
    difficulty_max: int = 5,
    limit: int = 10,
) -> dict[str, Any]:
    """按歌名/歌手/语种/风格/标签搜索歌曲。

    Args:
        keyword: 歌名关键词，可以是片段，例如 "晴"
        artist: 歌手名，例如 "周杰伦"
        language: 语种，枚举 "中文" / "粤语" / "英文"
        genre: 风格，枚举 "流行" / "摇滚" / "民谣" / "抒情" / "国风" / "对唱" / "舞曲"
        tag: 标签，例如 "经典" / "伤感" / "大合唱" / "嗨"
        difficulty_max: 难度上限（1 最易，5 最难）
        limit: 最多返回条数
    """
    limit = max(1, min(int(limit), 30))
    songs = query_songs(
        keyword=keyword.strip(),
        artist=artist.strip(),
        language=language.strip(),
        genre=genre.strip(),
        tag=tag.strip(),
        difficulty_max=difficulty_max,
        limit=limit,
    )
    if not songs:
        return {
            "ok": False,
            "count": 0,
            "songs": [],
            "message": "没有找到符合条件的歌曲，可以放宽条件或换个关键词试试。",
        }
    return {
        "ok": True,
        "count": len(songs),
        "songs": [_slim(s) for s in songs],
        "message": f"找到 {len(songs)} 首歌曲。",
    }
