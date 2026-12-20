"""立刻重新生成正确的 songs_data_v1000.js"""
import json
from pathlib import Path

repo = Path(__file__).resolve().parent
with open(repo / "data" / "songs.json", "r", encoding="utf-8") as f:
    songs = json.load(f)

with_pl = sum(1 for s in songs if s.get("playlists"))
print(f"从 data/songs.json 读了 {len(songs)} 首, {with_pl} 首有 playlists")

js = "// Auto-generated from data/songs.json — do not edit by hand\n"
js += f"window.SONGS_DATA = {json.dumps(songs, ensure_ascii=False, indent=2)};\n"
with open(repo / "web" / "songs_data_v1000.js", "w", encoding="utf-8") as f:
    f.write(js)
print(f"写入 web/songs_data_v1000.js 完成")

# 同时也重写 songs_data.js 保持同步
with open(repo / "web" / "songs_data.js", "w", encoding="utf-8") as f:
    f.write(js)
print(f"同步 web/songs_data.js")
