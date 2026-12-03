"""歌曲推荐工具。

推荐不是"随机挑几首"，而是场景画像 + 加权打分的可解释排序：
    score = 标签命中 * 3 + 风格命中 * 2 + 热度 / 50 + 语种匹配
这样老师问"你怎么推荐的"时，可以逐项讲清楚分数是怎么来的。
"""

from __future__ import annotations

from typing import Any

from database.models import all_songs, list_queue

# 场景画像：场景关键词 -> 偏好的标签 / 风格
SCENE_PROFILES: dict[str, dict[str, list[str]]] = {
    "聚会": {"tags": ["欢快", "热场", "大合唱", "经典", "友情"], "genres": ["流行", "舞曲", "摇滚"]},
    "生日": {"tags": ["祝福", "温暖", "甜蜜", "欢快"], "genres": ["流行", "抒情"]},
    "热场": {"tags": ["热场", "洗脑", "欢快", "励志", "高音"], "genres": ["舞曲", "摇滚"]},
    "安静": {"tags": ["抒情", "治愈", "温暖", "思念"], "genres": ["抒情", "民谣"]},
    "怀旧": {"tags": ["怀旧", "经典", "青春"], "genres": ["流行", "民谣"]},
    "对唱": {"tags": ["对唱", "甜蜜"], "genres": ["对唱"]},
    "国风": {"tags": ["国风", "戏腔", "大气"], "genres": ["国风"]},
    "励志": {"tags": ["励志", "热血", "大气"], "genres": ["摇滚", "流行"]},
    "伤感": {"tags": ["伤感", "思念"], "genres": ["抒情"]},
}

# 场景的近义词归一化
SCENE_ALIASES = {
    "ktv": "聚会",
    "朋友": "聚会",
    "聚餐": "聚会",
    "同学": "聚会",
    "派对": "聚会",
    "生日会": "生日",
    "嗨": "热场",
    "high": "热场",
    "热闹": "热场",
    "抒情": "安静",
    "慢歌": "安静",
    "情歌": "安静",
    "老歌": "怀旧",
    "合唱": "对唱",
    "古风": "国风",
    "中国风": "国风",
}


def normalize_scene(scene: str) -> str:
    scene = (scene or "").strip()
    if not scene:
        return ""
    if scene in SCENE_PROFILES:
        return scene
    lowered = scene.lower()
    for alias, target in SCENE_ALIASES.items():
        if alias in lowered:
            return target
    for name in SCENE_PROFILES:
        if name in scene:
            return name
    return ""


def _score(song: dict[str, Any], profile: dict[str, list[str]], language: str, config: dict) -> float:
    score = 0.0
    tags = song.get("tags") or []
    score += 3.0 * len(set(tags) & set(profile.get("tags", [])))
    if song.get("genre") in profile.get("genres", []):
        score += 2.0
    score += (song.get("popularity") or 0) / 50.0
    if language and song.get("language") == language:
        score += 1.5
    if config["genre"] and song.get("genre") == config["genre"]:
        score += 2.0
    if config["tag"] and config["tag"] in tags:
        score += 2.0
    if song.get("difficulty", 1) > config["difficulty_max"]:
        score -= 10.0
    return score


def recommend_songs(
    scene: str = "",
    language: str = "",
    genre: str = "",
    tag: str = "",
    difficulty_max: int = 5,
    limit: int = 5,
    room_id: int | None = None,
) -> dict[str, Any]:
    """根据场景/语种/风格推荐歌曲，并给出推荐理由。

    Args:
        scene: 场景，例如 "聚会" / "生日" / "热场" / "安静" / "怀旧" / "对唱" / "国风"
        language: 语种，例如 "中文" / "粤语"
        genre: 强制风格，例如 "摇滚"
        tag: 强制标签，例如 "经典"
        difficulty_max: 难度上限（1 最易，5 最难）
        limit: 推荐条数
        room_id: 传入时会排除该房间已在队列里的歌，避免重复点歌
    """
    limit = max(1, min(int(limit), 20))
    normalized = normalize_scene(scene)
    profile = SCENE_PROFILES.get(normalized, {"tags": [], "genres": []})
    config = {
        "genre": genre.strip(),
        "tag": tag.strip(),
        "difficulty_max": max(1, min(int(difficulty_max), 5)),
    }

    # 已在队列里的歌不重复推荐
    queued_titles: set[str] = set()
    if room_id is not None:
        queued_titles = {item["title"] for item in list_queue(room_id)}

    candidates = []
    for song in all_songs():
        if song["title"] in queued_titles:
            continue
        if language and song.get("language") != language.strip():
            continue
        if config["genre"] and song.get("genre") != config["genre"]:
            continue
        if song.get("difficulty", 1) > config["difficulty_max"]:
            continue
        candidates.append((_score(song, profile, language.strip(), config), song))

    if not candidates:
        return {
            "ok": False,
            "count": 0,
            "songs": [],
            "message": "没有符合这些条件的歌曲，可以放宽语种或难度限制。",
        }

    candidates.sort(key=lambda pair: (-pair[0], -pair[1].get("popularity", 0)))
    picked = []
    for score, song in candidates[:limit]:
        picked.append(
            {
                "id": song["id"],
                "title": song["title"],
                "artist": song["artist"],
                "language": song["language"],
                "genre": song["genre"],
                "difficulty": song["difficulty"],
                "duration": song["duration"],
                "tags": song.get("tags", []),
                "score": round(score, 2),
            }
        )

    reason = f"按「{normalized or '综合热度'}」场景推荐"
    if language:
        reason += f"，语种限定{language}"
    if genre:
        reason += f"，风格限定{genre}"
    return {
        "ok": True,
        "scene": normalized or "综合",
        "count": len(picked),
        "songs": picked,
        "message": f"{reason}，共 {len(picked)} 首。",
    }
