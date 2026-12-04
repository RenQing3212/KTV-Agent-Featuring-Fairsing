"""从 Apple iTunes Search API 构建带真实试听音频的曲库。

用法：
    python scripts/build_catalog.py

做的事：
1. 读取现有 data/songs.json（保留人工精修的 65 首标签/难度/语种）。
2. 对一批主流歌手调用 iTunes 搜索接口，拉取带 previewUrl（30s 官方试听）和
   artworkUrl（专辑封面）的曲目。
3. 按 (title, artist) 去重；与现有曲库合并——已存在的歌保留精修元数据，
   仅补上 preview_url / artwork_url；新歌自动推导语种/流派/标签。
4. 重新编号 id，写回 data/songs.json。

iTunes 搜索接口免费、无需鉴权，试听 URL 可直接在浏览器 <audio> 播放。
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SONGS_FILE = ROOT / "data" / "songs.json"
OUT_FILE = SONGS_FILE  # 原地覆盖（git 可回退）

ITUNES = "https://itunes.apple.com/search"
HEADERS = {"User-Agent": "Mozilla/5.0 (KTVAgent catalog builder)"}
TIMEOUT = 25

# 歌手 -> (国家/地区商店, 语种)；粤语歌手单独标出来
CANTONESE = {"陈奕迅", "Beyond", "张学友", "刘德华", "容祖儿", "杨千嬅", "郑秀文",
             "古巨基", "李克勤", "许冠杰", "谭咏麟", "张国荣", "梅艳芳", "王菲"}

ARTISTS = [
    # 华语（用 tw 商店，试听最齐全）
    ("周杰伦", "tw", "中文"), ("林俊杰", "tw", "中文"), ("邓紫棋", "tw", "中文"),
    ("陈奕迅", "tw", "粤语"), ("五月天", "tw", "中文"), ("薛之谦", "tw", "中文"),
    ("李荣浩", "tw", "中文"), ("王菲", "tw", "粤语"), ("那英", "tw", "中文"),
    ("张学友", "tw", "粤语"), ("刘德华", "tw", "粤语"), ("王力宏", "tw", "中文"),
    ("陶喆", "tw", "中文"), ("张惠妹", "tw", "中文"), ("孙燕姿", "tw", "中文"),
    ("蔡依林", "tw", "中文"), ("萧敬腾", "tw", "中文"), ("杨宗纬", "tw", "中文"),
    ("毛不易", "tw", "中文"), ("华晨宇", "tw", "中文"), ("周深", "tw", "中文"),
    ("张靓颖", "tw", "中文"), ("田馥甄", "tw", "中文"), ("林宥嘉", "tw", "中文"),
    ("A-Lin", "tw", "中文"), ("韦礼安", "tw", "中文"), ("周兴哲", "tw", "中文"),
    ("梁静茹", "tw", "中文"), ("刘若英", "tw", "中文"), ("Beyond", "tw", "粤语"),
    ("逃跑计划", "tw", "中文"), ("朴树", "tw", "中文"), ("赵雷", "tw", "中文"),
    ("陈鸿宇", "tw", "中文"), ("李玉刚", "tw", "中文"), ("凤凰传奇", "tw", "中文"),
    ("光良", "tw", "中文"), ("品冠", "tw", "中文"), ("丁当", "tw", "中文"),
    ("任贤齐", "tw", "中文"), ("伍佰", "tw", "中文"), ("动力火车", "tw", "中文"),
    ("告五人", "tw", "中文"), ("草东没有派对", "tw", "中文"), ("容祖儿", "tw", "粤语"),
    ("杨千嬅", "tw", "粤语"), ("邓紫棋", "hk", "中文"),
    # 欧美（用 us 商店）
    ("Taylor Swift", "us", "英文"), ("Ed Sheeran", "us", "英文"),
    ("Bruno Mars", "us", "英文"), ("Adele", "us", "英文"),
    ("Justin Bieber", "us", "英文"), ("Maroon 5", "us", "英文"),
    ("Billie Eilish", "us", "英文"), ("The Weeknd", "us", "英文"),
    ("Dua Lipa", "us", "英文"), ("Coldplay", "us", "英文"),
    ("Imagine Dragons", "us", "英文"), ("OneRepublic", "us", "英文"),
    ("Charlie Puth", "us", "英文"), ("Shawn Mendes", "us", "英文"),
    ("Ariana Grande", "us", "英文"), ("Katy Perry", "us", "英文"),
    ("Lady Gaga", "us", "英文"), ("Post Malone", "us", "英文"),
    ("Sia", "us", "英文"), ("Sam Smith", "us", "英文"),
    ("Harry Styles", "us", "英文"), ("Olivia Rodrigo", "us", "英文"),
    ("Doja Cat", "us", "英文"), ("Rihanna", "us", "英文"),
    ("Beyoncé", "us", "英文"), ("Eminem", "us", "英文"),
    ("Drake", "us", "英文"), ("Bad Bunny", "us", "英文"),
    ("Selena Gomez", "us", "英文"), ("SZA", "us", "英文"),
]

PER_ARTIST = 12  # 每个歌手取前 12 首
TARGET_TOTAL = 420  # 目标曲库规模

GENRE_MAP = {
    "Pop": "流行", "Mandopop": "流行", "Cantopop": "流行", "J-Pop": "流行",
    "K-Pop": "流行", "Rock": "摇滚", "Alternative": "另类",
    "Hip-Hop/Rap": "说唱", "Rap": "说唱", "R&B/Soul": "R&B", "R&B": "R&B",
    "Dance": "舞曲", "Electronic": "电子", "Country": "乡村",
    "Singer/Songwriter": "民谣", "Folk": "民谣", "Jazz": "爵士",
    "Classical": "古典", "Soundtrack": "原声", "Holiday": "流行",
    "Christian & Gospel": "流行",
}

TAGS_BY_GENRE = {
    "流行": ["经典", "热门"], "摇滚": ["热血", "乐队"], "民谣": ["治愈", "清新"],
    "说唱": ["节奏"], "R&B": ["抒情"], "电子": ["节奏", "动感"],
    "舞曲": ["热场", "欢快"], "国风": ["国风"], "粤语": ["怀旧", "经典"],
    "抒情": ["伤感"], "另类": ["个性"],
}


def has_cjk(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in s)


def detect_language(title: str, artist: str, store: str, hinted: str) -> str:
    if hinted:
        return hinted
    if store == "us":
        return "英文"
    if artist in CANTONESE:
        return "粤语"
    if has_cjk(title):
        return "中文"
    return "英文"


def map_genre(itunes_genre: str) -> str:
    return GENRE_MAP.get(itunes_genre or "", "流行")


def derive_tags(language: str, genre: str, itunes_genre: str) -> list[str]:
    tags = list(TAGS_BY_GENRE.get(genre, []))
    if language == "粤语":
        tags.append("粤语")
    if itunes_genre in ("Mandopop", "Cantopop") and "经典" not in tags:
        tags.append("经典")
    # 去重保序
    seen, out = set(), []
    for t in tags:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out[:3]


def upscale_artwork(url: str) -> str:
    """iTunes 封面支持把 100x100 换成任意尺寸。"""
    if not url:
        return ""
    return re.sub(r"/\d+x\d+(?:bb)?\.", "/600x600.", url)


def fetch_artist(term: str, country: str, limit: int) -> list[dict]:
    q = urllib.parse.urlencode({"term": term, "media": "music", "limit": limit, "country": country})
    req = urllib.request.Request(f"{ITUNES}?{q}", headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"  [warn] {term} ({country}) 拉取失败: {e}", file=sys.stderr)
        return []
    return data.get("results", [])


def to_simplified(s: str) -> str:
    """繁→简：iTunes tw/hk 商店返回繁体（周杰倫/陳奕迅），统一转简体以便去重与搜索。"""
    if not s:
        return s
    try:
        import zhconv
        return zhconv.convert(s, "zh-cn")
    except Exception:
        return s


def normalize(s: str) -> str:
    """归一化歌名用于去重：繁转简、去空格、去书名号、转小写。"""
    s = to_simplified(s or "")
    return re.sub(r"\s+", "", s).replace("《", "").replace("》", "").lower()


def main() -> None:
    existing: list[dict] = []
    if SONGS_FILE.exists():
        with SONGS_FILE.open("r", encoding="utf-8") as f:
            existing = json.load(f)
    print(f"现有曲库 {len(existing)} 首")

    # 现有曲库的精修元数据索引：(title_norm, artist_norm) -> dict
    curated_index: dict[tuple[str, str], dict] = {}
    for s in existing:
        key = (normalize(s.get("title", "")), normalize(s.get("artist", "")))
        curated_index[key] = s
    curated_keys = set(curated_index.keys())

    fetched: dict[tuple[str, str], dict] = {}
    # 先把现有歌放进结果（保留精修数据，preview 稍后补）
    for s in existing:
        key = (normalize(s.get("title", "")), normalize(s.get("artist", "")))
        fetched[key] = dict(s)

    seen_artists = set()
    for term, country, lang_hint in ARTISTS:
        if term in seen_artists:
            continue
        seen_artists.add(term)
        results = fetch_artist(term, country, PER_ARTIST)
        added = 0
        for rank, r in enumerate(results):
            title = to_simplified((r.get("trackName") or "").strip())
            artist = to_simplified((r.get("artistName") or "").strip())
            preview = r.get("previewUrl") or ""
            if not title or not artist:
                continue
            key = (normalize(title), normalize(artist))
            language = detect_language(title, artist, country, lang_hint)
            itunes_genre = r.get("primaryGenreName") or ""
            genre = map_genre(itunes_genre)
            artwork = upscale_artwork(r.get("artworkUrl100") or "")
            year = None
            rd = r.get("releaseDate") or ""
            m = re.match(r"(\d{4})", rd)
            if m:
                year = int(m.group(1))
            duration = int((r.get("trackTimeMillis") or 240000) // 1000)

            entry = {
                "title": title,
                "artist": artist,
                "language": language,
                "genre": genre,
                "difficulty": 2,
                "duration": duration,
                "tags": derive_tags(language, genre, itunes_genre),
                "year": year,
                "popularity": max(60, 99 - rank),
                "preview_url": preview,
                "artwork_url": artwork,
            }
            if key in fetched:
                # 已存在：保留精修元数据，仅补音频/封面
                cur = fetched[key]
                if not cur.get("preview_url"):
                    cur["preview_url"] = preview
                if not cur.get("artwork_url"):
                    cur["artwork_url"] = artwork
                continue
            # 没有试听的新歌不收（保证曲库每首都能播）
            if not preview:
                continue
            fetched[key] = entry
            added += 1
        print(f"  {term} ({country}): 拉到 {len(results)} 首，新增 {added} 首，累计 {len(fetched)}")
        time.sleep(0.4)  # 给 iTunes 留点喘息

    # 保留全部人工精修歌曲（含标签/难度/语种），只对 iTunes 新歌按热度截断到目标规模
    curated = [fetched[k] for k in curated_keys if k in fetched]
    new_songs = [s for k, s in fetched.items() if k not in curated_keys]
    new_songs.sort(key=lambda s: (-int(s.get("popularity", 0)), s.get("title", "")))
    budget = max(0, TARGET_TOTAL - len(curated))
    catalog = curated + new_songs[:budget]

    # 重新编号
    for i, s in enumerate(catalog, 1):
        s["id"] = i
        # 保证字段齐全
        s.setdefault("preview_url", "")
        s.setdefault("artwork_url", "")

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUT_FILE.open("w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)

    with_preview = sum(1 for s in catalog if s.get("preview_url"))
    print(f"\n完成：写入 {OUT_FILE}")
    print(f"  总曲目 {len(catalog)}，带试听音频 {with_preview} 首")
    langs = {}
    for s in catalog:
        langs[s["language"]] = langs.get(s["language"], 0) + 1
    print(f"  语种分布：{langs}")


if __name__ == "__main__":
    main()
