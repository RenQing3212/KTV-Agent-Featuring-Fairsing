"""业务工具层测试：搜索、推荐、点歌、删歌、标记唱完。"""

from __future__ import annotations

from tools.fair_scheduler import get_singing_stats, mark_song_sung, schedule_next_singer
from tools.queue_manager import (
    add_song_to_queue,
    add_songs_to_queue,
    get_queue,
    remove_song_from_queue,
)
from tools.song_recommend import normalize_scene, recommend_songs
from tools.song_search import search_songs

ROOM = 1


def test_search_by_artist(db):
    result = search_songs(artist="周杰伦", limit=20)
    assert result["ok"] is True
    assert result["count"] >= 5
    assert all(song["artist"] == "周杰伦" for song in result["songs"])


def test_search_by_language_and_tag(db):
    result = search_songs(language="粤语", tag="经典", limit=20)
    assert result["ok"] is True
    assert all(song["language"] == "粤语" for song in result["songs"])
    assert all("经典" in song["tags"] for song in result["songs"])


def test_search_keyword_fuzzy(db):
    result = search_songs(keyword="晴", limit=10)
    assert result["ok"] is True
    assert any("晴" in song["title"] for song in result["songs"])


def test_search_no_result(db):
    result = search_songs(keyword="不存在的歌曲名", limit=5)
    assert result["ok"] is False
    assert result["count"] == 0
    assert "没有找到" in result["message"]


def test_search_difficulty_filter(db):
    result = search_songs(difficulty_max=1, limit=10)
    assert result["ok"] is True
    assert all(song["difficulty"] <= 1 for song in result["songs"])


def test_normalize_scene_aliases(db):
    assert normalize_scene("朋友聚会") == "聚会"
    assert normalize_scene("high一点") == "热场"
    assert normalize_scene("中国风") == "国风"
    assert normalize_scene("随便") == ""


def test_recommend_by_scene(db):
    result = recommend_songs(scene="聚会", language="中文", limit=3)
    assert result["ok"] is True
    assert result["count"] == 3
    assert all(song["score"] >= 0 for song in result["songs"])


def test_recommend_excludes_queued_songs(db):
    add_song_to_queue(ROOM, "晴天", "张三")
    result = recommend_songs(scene="聚会", language="中文", limit=10, room_id=ROOM)
    assert result["ok"] is True
    assert "晴天" not in [song["title"] for song in result["songs"]]


def test_add_and_get_queue(db):
    result = add_songs_to_queue(ROOM, ["晴天", "稻香"], "张三")
    assert result["ok"] is True
    assert len(result["added"]) == 2

    queue = get_queue(ROOM)
    assert queue["count"] == 2
    assert {item["title"] for item in queue["items"]} == {"晴天", "稻香"}
    assert all(item["user_name"] == "张三" for item in queue["items"])


def test_add_unknown_song_fails(db):
    result = add_song_to_queue(ROOM, "这首歌不存在", "张三")
    assert result["ok"] is False
    assert "没有找到" in result["message"]


def test_remove_by_title_and_id(db):
    added = add_songs_to_queue(ROOM, ["晴天", "稻香"], "李四")
    queue_id = added["added"][0]["queue_id"]

    removed = remove_song_from_queue(ROOM, queue_id=queue_id)
    assert removed["ok"] is True
    assert get_queue(ROOM)["count"] == 1

    removed2 = remove_song_from_queue(ROOM, song_title="稻香")
    assert removed2["ok"] is True
    assert get_queue(ROOM)["count"] == 0


def test_mark_sung_records_history(db):
    add_songs_to_queue(ROOM, ["晴天"], "张三")
    schedule_next_singer(ROOM, apply=True)

    result = mark_song_sung(ROOM, song_title="晴天")
    assert result["ok"] is True

    queue = get_queue(ROOM)
    assert queue["count"] == 0  # 队列里的歌已转为 done

    stats = get_singing_stats(ROOM)
    zhang = next(s for s in stats["singers"] if s["name"] == "张三")
    assert zhang["total_sings"] == 1


def test_mark_sung_on_empty_queue(db):
    result = mark_song_sung(ROOM)
    assert result["ok"] is False
