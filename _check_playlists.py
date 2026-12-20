import json, urllib.request

# 线上
r = urllib.request.urlopen("https://ktv-agent-featuring-fairsing.onrender.com/songs_data.js", timeout=30)
text = r.read().decode("utf-8")
# 提取 JSON 部分
start = text.index("[")
end = text.rindex("]") + 1
online = json.loads(text[start:end])

# 本地
with open("data/songs.json", "r", encoding="utf-8") as f:
    local = json.load(f)

print(f"线上 songs_data.js: {len(online)} 首")
print(f"本地 songs.json:     {len(local)} 首")

# 检查 playlists 字段
online_playlist_count = sum(1 for s in online if s.get("playlists"))
local_playlist_count = sum(1 for s in local if s.get("playlists"))

print(f"\n有 playlists 字段的：")
print(f"  线上: {online_playlist_count} / {len(online)}")
print(f"  本地: {local_playlist_count} / {len(local)}")

# 看一个有 playlists 的例子
with_pl = [s for s in online if s.get("playlists")][:1]
if with_pl:
    print(f"\n线上歌曲有 playlists 例子:")
    print(json.dumps(with_pl[0], ensure_ascii=False, indent=2))

without_pl = [s for s in online if not s.get("playlists")][:1]
if without_pl:
    print(f"\n线上歌曲没 playlists 例子:")
    print(json.dumps(without_pl[0], ensure_ascii=False, indent=2))

# 也检查其他缺失字段
local_has_artist_en = sum(1 for s in local if s.get("artist_en"))
online_has_artist_en = sum(1 for s in online if s.get("artist_en"))
print(f"\n有 artist_en 的：本地 {local_has_artist_en}, 线上 {online_has_artist_en}")
