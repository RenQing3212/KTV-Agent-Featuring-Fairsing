"""幂等同步：把指定的两首歌加入前后端曲库。

运行：python scripts/add_two_songs.py
重复运行不会重复插入（按 title 判重），并会重建前端 songs_data.js 的 playlists 字段。

改动三处：
  1. data/songs.json            —— 后端曲库源头（App/Agent 共同读取）
  2. data/ktv.db 的 songs 表     —— 后端检索/点歌/推荐实际查询的表
  3. web/songs_data.js          —— 静态站点曲库（含 playlists 归类字段）
另：app.py 中写死的 "420 首曲库" 文案同步为实际数量。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from database.models import Song, bulk_insert_songs  # noqa: E402

SONGS_JSON = ROOT / "data" / "songs.json"
SONGS_DB = ROOT / "data" / "ktv.db"
WEB_DATA = ROOT / "web" / "songs_data.js"
APP_PY = ROOT / "app.py"

# 歌名作为唯一键；字段按 Song 模型 + 前端 playlists 归类
NEW_SONGS = [
    {
        "title": "누난 너무 예뻐",
        "artist": "SHINee",
        "language": "韩语",
        "genre": "流行",
        "difficulty": 3,
        "duration": 216,
        "tags": ["韩语", "K-Pop", "经典"],
        "year": 2008,
        "popularity": 88,
        "preview_url": "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview211/v4/46/36/73/463673c8-c125-5a01-06c7-62113b471e9c/mzaf_1888147478808936319.plus.aac.p.m4a",
        "artwork_url": "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/80/62/98/806298ca-b4c7-8061-f21e-998f1641ce0d/asset.jpg/600x600.jpg",
        "playlists": ["korean"],
    },
    {
        "title": "Every Summertime",
        "artist": "NIKI",
        "language": "英文",
        "genre": "R&B",
        "difficulty": 3,
        "duration": 215,
        "tags": ["布鲁斯", "R&B", "治愈"],
        "year": 2021,
        "popularity": 82,
        "preview_url": "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview221/v4/7d/03/d0/7d03d033-6695-f88e-c1ac-07570b266838/mzaf_17862565613249948966.plus.aac.p.m4a",
        "artwork_url": "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/29/27/e8/2927e862-c4cd-98d2-df33-49e44b2598ab/21UMGIM79976.rgb.jpg/600x600.jpg",
        "playlists": ["blues", "english", "chill"],
    },
]


def main() -> None:
    songs = json.loads(SONGS_JSON.read_text(encoding="utf-8"))
    existing = {s["title"] for s in songs}
    next_id = max((s["id"] for s in songs), default=0) + 1
    added = []

    for item in NEW_SONGS:
        if item["title"] in existing:
            print("skip (exists):", item["title"])
            continue
        row = {"id": next_id, **{k: v for k, v in item.items() if k != "playlists"}}
        songs.append(row)
        added.append(row)
        print("added to songs.json:", row["id"], row["title"])
        next_id += 1

    if added:
        SONGS_JSON.write_text(
            json.dumps(songs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        # 同步 SQLite songs 表（按 id 去重覆盖）
        bulk_insert_songs([Song.from_dict(r) for r in added])
        print("synced to ktv.db songs table:", len(added))

    # 派生前端 songs_data.js：先读回原有 playlists，避免重建时清空已归类数据
    old_web = {}
    if WEB_DATA.exists():
        text = WEB_DATA.read_text(encoding="utf-8")
        try:
            # 用 id 作 key：曲库存在同名歌（如「起风了」两条），title 会互相覆盖
            old_web = {s["id"]: s.get("playlists", []) for s in json.loads(text[text.index("["):text.rindex("]") + 1])}
        except (ValueError, KeyError):
            old_web = {}
    new_playlists = {s["title"]: s["playlists"] for s in NEW_SONGS}
    web = []
    for s in songs:
        item = {
            "id": s["id"],
            "title": s["title"],
            "artist": s.get("artist", ""),
            "language": s.get("language", "中文"),
            "genre": s.get("genre", "流行"),
            "duration": s.get("duration", 240),
            "tags": s.get("tags", []),
            "popularity": s.get("popularity", 0),
            "preview_url": s.get("preview_url", ""),
            "artwork_url": s.get("artwork_url", ""),
            "year": s.get("year"),
            "playlists": new_playlists.get(s["title"]) or old_web.get(s["id"], []),
        }
        web.append(item)
    WEB_DATA.write_text(
        "window.SONGS = " + json.dumps(web, ensure_ascii=False) + ";\n", encoding="utf-8"
    )
    print("rebuilt web/songs_data.js:", len(web), "songs")

    # 修正 app.py 写死的曲库数量文案
    app = APP_PY.read_text(encoding="utf-8")
    fixed = app.replace("420 首曲库", f"{len(songs)} 首曲库")
    if fixed != app:
        APP_PY.write_text(fixed, encoding="utf-8")
        print(f"app.py copy: 420 -> {len(songs)}")

    # 校验数据库与 JSON 条数一致
    with sqlite3.connect(SONGS_DB) as conn:
        db_count = conn.execute("SELECT COUNT(*) FROM songs").fetchone()[0]
    print("final: songs.json =", len(songs), "| ktv.db =", db_count)


if __name__ == "__main__":
    main()
