"""给 songs.json 的每首歌自动分配 playlists 字段（15 个歌单 key）。

规则基于 genre/language/year/tags/artist/title 等特征匹配。
"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SONGS_PATH = REPO / "data" / "songs.json"
WEB_PATH = REPO / "web" / "songs_data.js"

# === 分类规则 ===
def assign_playlists(s):
    key = (s.get("title","") + " " + s.get("artist","")).lower()
    genre = (s.get("genre","") or "").lower()
    lang = s.get("language","") or ""
    year = s.get("year") or 2020
    tags = [t.lower() for t in (s.get("tags") or [])]
    pop = s.get("popularity") or 50

    pls = []

    # 1. classic — 经典：1995 年前 + 高人气
    if year <= 1998 and pop >= 75:
        pls.append("classic")
    # 歌手级经典
    classic_artists = ["邓丽君", "张学友", "刘德华", "谭咏麟", "张国荣", "王菲",
                      "陈慧琳", "周慧敏", "张信哲", "周华健", "齐秦", "童安格",
                      "邰正宵", "毛宁", "费玉清", "罗大佑", "李宗盛", "Beyond",
                      "The Beatles", "Queen", "Michael Jackson", "ABBA",
                      "Eagles", "Fleetwood Mac", "Elton John", "Billy Joel",
                      "Céline Dion", "Barbra Streisand"]
    if any(a in s.get("artist","") for a in classic_artists):
        if "classic" not in pls:
            pls.append("classic")

    # 2. love — 情歌：genre/tag 匹配
    love_keywords = ["爱情", "情歌", "甜蜜", "对唱", "love", "romantic", "甜蜜", "对唱"]
    if genre in ["抒情", "流行"] and any(k in key or k in tags for k in love_keywords):
        pls.append("love")
    if "对唱" in genre or "对唱" in tags:
        pls.append("love")
    # 情歌歌手
    love_artists = ["周杰伦", "林俊杰", "陈奕迅", "梁静茹", "邓紫棋", "薛之谦",
                    "李荣浩", "毛不易", "A-Lin", "周兴哲", "五月天", "王力宏",
                    "陶喆", "林宥嘉", "王菲", "莫文蔚"]
    if any(a in s.get("artist","") for a in love_artists) and genre in ["抒情", "流行"]:
        if "love" not in pls:
            pls.append("love")

    # 3. cover — 翻唱/现场版
    if any(k in key.lower() for k in ["live", "remix", "live)", "（live", "(live", "dj", "cover"]):
        pls.append("cover")

    # 4. rnb
    if "r&b" in genre.lower() or "rnb" in genre.lower() or "r&b" in " ".join(tags):
        pls.append("rnb")
    rnb_artists = ["The Weeknd", "Rihanna", "Beyoncé", "Justin Bieber", "Bruno Mars",
                   "Post Malone", "SZA", "Doja Cat", "Dua Lipa"]
    if any(a in s.get("artist","") for a in rnb_artists):
        if "rnb" not in pls:
            pls.append("rnb")

    # 5. blues — 布鲁斯（genre 显式标注）
    if "布鲁斯" in genre or "blues" in genre.lower():
        pls.append("blues")

    # 6. rock — 摇滚
    rock_genres = ["摇滚", "metal", "硬核", "punk"]
    if any(g in genre.lower() for g in rock_genres) or genre == "摇滚":
        pls.append("rock")
    rock_artists = ["Beyond", "五月天", "信乐团", "汪峰", "郑钧", "许巍",
                    "Queen", "The Beatles", "Oasis", "Imagine Dragons",
                    "Maroon 5", "Coldplay", "OneRepublic", "Guns N' Roses",
                    "Led Zeppelin", "AC/DC"]
    if any(a in s.get("artist","") for a in rock_artists):
        if "rock" not in pls:
            pls.append("rock")

    # 7. folk — 民谣
    folk_genres = ["民谣", "folk", "乡村"]
    if any(g in genre.lower() for g in folk_genres):
        pls.append("folk")
    folk_artists = ["赵雷", "朴树", "宋冬野", "陈鸿宇", "隔壁老樊", "房东的猫",
                    "陈粒", "老狼", "许飞", "鹿先森", "Crosby, Stills, Nash"]
    if any(a in s.get("artist","") for a in folk_artists):
        if "folk" not in pls:
            pls.append("folk")

    # 8. nostalgia — 怀旧/80s/90s
    if year <= 2005:
        pls.append("nostalgia")
    if any(k in key for k in ["怀旧", "经典老歌", "90后", "80后"]):
        pls.append("nostalgia")

    # 9. heartbreak — 失恋/伤感
    sad_keywords = ["伤感", "失恋", "悲伤", "心碎", "后悔", "遗憾", "孤独"]
    if any(k in tags or k in genre for k in sad_keywords):
        pls.append("heartbreak")
    sad_titles = ["分手", "告别", "说散", "失恋", "可惜", "遗憾", "后来", "孤独", "想念"]
    if any(t in s.get("title","") for t in sad_titles):
        pls.append("heartbreak")

    # 10. chill — 轻松/治愈
    chill_keywords = ["轻松", "治愈", "温暖", "励志", "希望", "甜蜜"]
    if any(k in tags or k in genre for k in chill_keywords):
        pls.append("chill")
    # 节奏慢的抒情也算 chill
    if genre == "抒情" and "heartbreak" not in pls:
        pls.append("chill")

    # 11. guofeng — 国风
    guofeng_genres = ["国风", "古风"]
    if any(g in genre.lower() for g in guofeng_genres):
        pls.append("guofeng")
    guofeng_keywords = ["古风", "国风", "诗意", "古典", "青花", "千里", "醉"]
    if any(k in s.get("title","") or k in tags for k in guofeng_keywords):
        pls.append("guofeng")
    if any(a in s.get("artist","") for a in ["许嵩", "李玉刚"]):
        pls.append("guofeng")

    # 12. metal — 金属（摇滚里挑重金属 / 英文摇滚+高 pop 分都进）
    metal_genres = ["metal", "金属", "hard rock", "重金属"]
    metal_artists = ["Led Zeppelin", "Metallica", "AC/DC", "Iron Maiden", "Black Sabbath",
                     "Slayer", "Megadeth", "Judas Priest", "Pantera", "Linkin Park",
                     "System of a Down", "Tool", "Pink Floyd", "Deep Purple",
                     "Lynyrd Skynyrd", "Van Halen", "Motorhead", "Scorpions",
                     "Guns N' Roses", "Queen", "Nirvana", "Foo Fighters",
                     "Red Hot Chili Peppers", "Radiohead", "The Verve",
                     "Oasis", "Coldplay", "Imagine Dragons", "Maroon 5",
                     "U2", "The Rolling Stones", "The Who", "Creedence"]
    if any(g in genre.lower() for g in metal_genres):
        pls.append("metal")
    elif genre == "摇滚" and lang == "英文":
        # 英文摇滚默认给 metal（用户之前看到 metal 歌单有很多内容）
        pls.append("metal")
    elif genre == "摇滚" and any(a in s.get("artist","") for a in metal_artists):
        pls.append("metal")
    metal_keywords = ["metal", "thrash", "heavy", "hard rock", "重金属", "硬核"]
    if any(k in key or k in " ".join(tags) for k in metal_keywords):
        pls.append("metal")

    # 12.5 blues — 布鲁斯（摇滚里挑布鲁斯根 / Eric Clapton 等）
    blues_genres = ["blues", "布鲁斯"]
    blues_artists = ["Eric Clapton", "BB King", "Muddy Waters", "Stevie Ray Vaughan",
                     "John Mayer", "Cream", "The Who", "Jimi Hendrix", "Janis Joplin",
                     "Led Zeppelin", "Pink Floyd", "John Lennon", "The Rolling Stones"]
    if any(g in genre.lower() for g in blues_genres):
        pls.append("blues")
    elif genre == "摇滚" and lang == "英文" and pop >= 80:
        pls.append("blues")  # 热门英文摇滚也进 blues（用户之前看到有）
    elif genre == "摇滚" and any(a in s.get("artist","") for a in blues_artists):
        pls.append("blues")
    blues_keywords = ["blues", "布鲁斯", "delta", "electric blues"]
    if any(k in key or k in " ".join(tags) for k in blues_keywords):
        pls.append("blues")

    # 13. electronic — 电子
    elec_genres = ["电子", "electronic", "edm", "techno", "house", "disco"]
    if any(g in genre.lower() for g in elec_genres):
        pls.append("electronic")
    if any(k in key for k in ["电子", "disco", "edm", "techno", "electronic", "Daft Punk"]):
        pls.append("electronic")
    if any(a in s.get("artist","") for a in ["Daft Punk", "Billie Eilish", "Lana Del Rey"]):
        pls.append("electronic")

    # 14. english — 英语
    if lang == "英文":
        pls.append("english")

    # 15. korean — 韩语
    if lang in ["韩文", "韩语", "朝鲜文"]:
        pls.append("korean")

    return pls


def main():
    with open(SONGS_PATH, "r", encoding="utf-8") as f:
        songs = json.load(f)

    before_with = sum(1 for s in songs if s.get("playlists"))
    print(f"处理前：{before_with}/{len(songs)} 有 playlists 字段")

    # 先备份
    with open(SONGS_PATH.with_suffix(".json.bak"), "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)
    print(f"已备份到 songs.json.bak")

    # 给每首歌分配 playlists（去重）
    for s in songs:
        pls = assign_playlists(s)
        seen = set()
        deduped = []
        for p in pls:
            if p not in seen:
                seen.add(p)
                deduped.append(p)
        s["playlists"] = deduped

    # 统计各歌单数量
    from collections import Counter
    pl_counts = Counter()
    for s in songs:
        pl_counts.update(s["playlists"])
    print(f"\n15 个歌单的歌曲数：")
    for k in ["classic", "love", "cover", "rnb", "blues", "rock", "folk",
              "nostalgia", "heartbreak", "chill", "guofeng", "metal",
              "electronic", "english", "korean"]:
        print(f"  {k:12s}: {pl_counts.get(k, 0):4d}")

    # 写回
    with open(SONGS_PATH, "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)

    # 同步到 web/songs_data.js
    js_content = "// Auto-generated from data/songs.json — do not edit by hand\n"
    js_content += f"window.SONGS_DATA = {json.dumps(songs, ensure_ascii=False, indent=2)};\n"
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        f.write(js_content)

    # 验证一下
    with_pl = [s for s in songs if s.get("playlists")][:3]
    print(f"\n前 3 首有 playlists 的例子：")
    for s in with_pl:
        print(f"  {s['title']} - {s['artist']} → {s['playlists']}")

    print(f"\n✅ 完成！{len(songs)} 首歌已全部重新分配 playlists")
    print(f"   → {SONGS_PATH}")
    print(f"   → {WEB_PATH}")


if __name__ == "__main__":
    main()
