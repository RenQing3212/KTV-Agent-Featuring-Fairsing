#!/usr/bin/env python3
"""把「素颜」(id=29) 的试听替换成本地许嵩原唱音频。幂等。
音频来源：B站「《素颜》-许嵩/何曼婷 [无损音质]」BV1ibmrBhEHN 的音频流，
已下载到 web/audio/suyan_xusong.m4a（本地文件，无跨域/防盗链问题）。
"""
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSON_PATH = ROOT / "data" / "songs.json"
DB_PATH = ROOT / "data" / "ktv.db"
WEB_PATH = ROOT / "web" / "songs_data.js"
AUDIO = ROOT / "web" / "audio" / "suyan_xusong.m4a"
LOCAL_URL = "/audio/suyan_xusong.m4a"


def main():
    assert AUDIO.exists(), f"缺少音频文件 {AUDIO}"
    songs = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    changed = 0
    for s in songs:
        if s["id"] == 29 and s.get("preview_url") != LOCAL_URL:
            s["preview_url"] = LOCAL_URL
            changed += 1
    JSON_PATH.write_text(json.dumps(songs, ensure_ascii=False, indent=2), encoding="utf-8")

    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE songs SET preview_url=? WHERE id=29", (LOCAL_URL,))
    conn.commit()
    print("ktv.db updated rows:", conn.execute("SELECT changes()").fetchone()[0])
    conn.close()

    text = WEB_PATH.read_text(encoding="utf-8")
    web = json.loads(text[text.index("["):text.rindex("]") + 1])
    for s in web:
        if s["id"] == 29:
            s["preview_url"] = LOCAL_URL
    prefix = text[:text.index("[")]
    WEB_PATH.write_text(prefix + json.dumps(web, ensure_ascii=False) + ";\n", encoding="utf-8")

    print("songs.json/web changed:", changed)
    print("素颜 preview =", [s["preview_url"] for s in web if s["id"] == 29])


if __name__ == "__main__":
    main()
