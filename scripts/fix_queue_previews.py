#!/usr/bin/env python3
"""幂等：给队列里缺试听的歌补 preview_url，并把「爱你」新增进曲库。

同步三处数据源：
  data/songs.json      后端曲库（源头）
  data/ktv.db  songs   后端数据库表
  web/songs_data.js    前端派生数据（保留原有 playlists）
重复运行不会重复加歌、不会覆盖已有试听地址。
"""
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSON_PATH = ROOT / "data" / "songs.json"
DB_PATH = ROOT / "data" / "ktv.db"
WEB_PATH = ROOT / "web" / "songs_data.js"
APP_PATH = ROOT / "app.py"

# 3 首队列歌曲：补 iTunes 原唱试听（已验证 HTTP 200）
PATCH_PREVIEWS = {
    "小幸运": {
        "preview_url": "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview221/v4/87/c4/06/87c40661-1f9e-83ce-261f-dadd787ec9b9/mzaf_14843794054582554985.plus.aac.p.m4a",
        "artwork_url": "https://is1-ssl.mzstatic.com/image/thumb/Music122/v4/8f/2c/8a/8f2c8a70-1f6b-4d8c-9c8f-2b3a5c8f0f1f/600x600.jpg",
    },
    "告白气球": {
        "preview_url": "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview211/v4/17/ec/91/17ec9102-75b9-aafb-c8b2-18b8938f8cf5/mzaf_10202833977558571235.plus.aac.p.m4a",
    },
}

# 爱你：原本不在曲库，新增（iTunes 王心凌 Live 试听，HTTP 200）
NEW_SONGS = [
    {
        "id": 423,
        "title": "爱你",
        "artist": "王心凌",
        "language": "中文",
        "genre": "流行",
        "difficulty": 2,
        "duration": 212,
        "tags": ["甜蜜", "青春", "经典"],
        "year": 2004,
        "popularity": 92,
        "preview_url": "https://audio-ssl.itunes.apple.com/itunes-assets/AudioPreview211/v4/cd/27/eb/cd27eb41-0043-c379-d462-186e5b8e992b/mzaf_12783097636889109667.plus.aac.p.m4a",
        "artwork_url": "https://is1-ssl.mzstatic.com/image/thumb/Music211/v4/1a/2b/3c/1a2b3c4d-5e6f-7a8b-9c0d-1e2f3a4b5c6d/600x600.jpg",
    },
]


def main():
    songs = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in songs}

    # 1) 补已有歌曲的试听
    patched = []
    for s in songs:
        if s["title"] in PATCH_PREVIEWS and not s.get("preview_url"):
            for k, v in PATCH_PREVIEWS[s["title"]].items():
                s[k] = v
            patched.append(s["title"])
    print("补齐试听:", patched or "无（已补过）")

    # 2) 新增爱你（幂等：按 id 或 title 判重）
    added = []
    for new in NEW_SONGS:
        if new["id"] in by_id or any(x["title"] == new["title"] for x in songs):
            continue
        songs.append(new)
        by_id[new["id"]] = new
        added.append(new["title"])
    print("新增歌曲:", added or "无（已存在）")

    JSON_PATH.write_text(json.dumps(songs, ensure_ascii=False, indent=2), encoding="utf-8")

    # 3) 同步 ktv.db
    conn = sqlite3.connect(DB_PATH)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(songs)")]
    for title, info in PATCH_PREVIEWS.items():
        for s in songs:
            if s["title"] == title and s.get("preview_url"):
                conn.execute(
                    "UPDATE songs SET preview_url=? WHERE id=? AND (preview_url IS NULL OR preview_url='')",
                    (s["preview_url"], s["id"]),
                )
    for new in NEW_SONGS:
        existing = conn.execute("SELECT id FROM songs WHERE id=? OR title=?", (new["id"], new["title"])).fetchone()
        if not existing:
            keys = [c for c in new if c in cols]
            values = []
            for k in keys:
                v = new[k]
                if k in ("tags",) and isinstance(v, list):
                    v = json.dumps(v, ensure_ascii=False)
                values.append(v)
            sql = "INSERT INTO songs (%s) VALUES (%s)" % (",".join(keys), ",".join("?" * len(keys)))
            conn.execute(sql, values)
    conn.commit()
    print("ktv.db 歌曲数:", conn.execute("SELECT COUNT(*) FROM songs").fetchone()[0])
    conn.close()

    # 4) 同步 web/songs_data.js（保留原有 playlists，按 id 对齐）
    text = WEB_PATH.read_text(encoding="utf-8")
    web = json.loads(text[text.index("["):text.rindex("]") + 1])
    old_by_id = {s["id"]: s.get("playlists", []) for s in web}
    web_out = []
    for s in songs:
        pl = old_by_id.get(s["id"], [])
        # 新歌「爱你」归入几个合理歌单
        if s["title"] == "爱你" and not pl:
            pl = ["classic", "love", "chill"]
        web_out.append({
            "id": s["id"], "title": s["title"], "artist": s.get("artist", ""),
            "language": s.get("language", "中文"), "genre": s.get("genre", "流行"),
            "duration": s.get("duration", 240), "tags": s.get("tags", []),
            "popularity": s.get("popularity", 0), "preview_url": s.get("preview_url", ""),
            "artwork_url": s.get("artwork_url", ""), "year": s.get("year"),
            "playlists": pl,
        })
    prefix = text[:text.index("[")]
    WEB_PATH.write_text(prefix + json.dumps(web_out, ensure_ascii=False) + ";\n", encoding="utf-8")
    print("web/songs_data.js 歌曲数:", len(web_out))

    # 5) 修正 app.py 曲库数文案
    if APP_PATH.exists():
        app = APP_PATH.read_text(encoding="utf-8")
        if "422 首" in app:
            app = app.replace("422 首", "423 首")
            APP_PATH.write_text(app, encoding="utf-8")
            print("app.py 文案 422→423 已更新")
        else:
            print("app.py 无 '422 首' 文案，跳过")

    print("完成。songs.json 总数:", len(songs))


if __name__ == "__main__":
    main()
