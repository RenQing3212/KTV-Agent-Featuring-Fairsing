#!/usr/bin/env python3
"""把 candidates.json 里的试听地址补录到三处数据源（幂等）。
  data/songs.json / data/ktv.db / web/songs_data.js
只填 preview_url 为空的歌；artwork_url 仅在缺失时补。
"""
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSON_PATH = ROOT / "data" / "songs.json"
DB_PATH = ROOT / "data" / "ktv.db"
WEB_PATH = ROOT / "web" / "songs_data.js"
CAND = ROOT / "scripts" / "candidates.json"


def load_web():
    text = WEB_PATH.read_text(encoding="utf-8")
    return text, json.loads(text[text.index("["):text.rindex("]") + 1])


def main():
    cand = json.loads(CAND.read_text(encoding="utf-8"))
    songs = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    web_text, web = load_web()

    by_id_json = {s["id"]: s for s in songs}
    by_id_web = {s["id"]: s for s in web}
    patched = []

    for sid_str, info in cand.items():
        sid = int(sid_str)
        for store in (by_id_json.get(sid), by_id_web.get(sid)):
            if not store:
                continue
            if not store.get("preview_url"):
                store["preview_url"] = info["preview_url"]
                patched.append((store["title"], info["matched_artist"], info["matched_title"]))
            if not store.get("artwork_url") and info.get("artwork_url"):
                store["artwork_url"] = info["artwork_url"]

    JSON_PATH.write_text(json.dumps(songs, ensure_ascii=False, indent=2), encoding="utf-8")
    prefix = web_text[:web_text.index("[")]
    WEB_PATH.write_text(prefix + json.dumps(web, ensure_ascii=False) + ";\n", encoding="utf-8")

    conn = sqlite3.connect(DB_PATH)
    for sid_str, info in cand.items():
        conn.execute(
            "UPDATE songs SET preview_url=? WHERE id=? AND (preview_url IS NULL OR preview_url='')",
            (info["preview_url"], int(sid_str)),
        )
        if info.get("artwork_url"):
            conn.execute(
                "UPDATE songs SET artwork_url=? WHERE id=? AND (artwork_url IS NULL OR artwork_url='')",
                (info["artwork_url"], int(sid_str)),
            )
    conn.commit()
    conn.close()

    print(f"补录 {len(patched)} 首试听：")
    for title, artist, matched in patched:
        tag = "" if artist and (artist in matched or matched in artist) else "  [翻唱/Live 替代]"
        print(f"  {title} <- {matched} - {artist}{tag}")
    remain = [s for s in web if not s.get("preview_url")]
    print(f"\n补录后仍无试听: {len(remain)} 首 -> {[s['title'] for s in remain]}")


if __name__ == "__main__":
    main()
