#!/usr/bin/env python3
"""扫描曲库中无试听的歌曲，从 iTunes 搜索原唱试听地址并验证。
输出 candidates.json 供补录脚本使用；不直接改数据。
"""
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web" / "songs_data.js"
OUT = ROOT / "scripts" / "candidates.json"


def fetch(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def verify(url):
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        r = urllib.request.urlopen(req, timeout=8)
        return r.status == 200
    except Exception:
        return False


def main():
    text = WEB.read_text(encoding="utf-8")
    songs = json.loads(text[text.index("["):text.rindex("]") + 1])
    missing = [s for s in songs if not s.get("preview_url")]
    print("无试听歌曲:", len(missing))

    candidates = {}
    for idx, s in enumerate(missing, 1):
        title, artist = s["title"], s.get("artist", "")
        found = None
        # 多地区 + 宽松歌名匹配，优先原唱
        for country in ["US", "TW", "HK", "CN", "JP", "KR"]:
            url = "https://itunes.apple.com/search?" + urllib.parse.urlencode({
                "term": f"{title} {artist}",
                "entity": "song",
                "limit": 25,
                "country": country,
            })
            try:
                results = fetch(url).get("results", [])
            except Exception:
                continue
            scored = []
            for x in results:
                nm = x.get("trackName", "")
                ar = x.get("artistName", "")
                if title[:3] not in nm and title not in nm:
                    continue
                if not x.get("previewUrl"):
                    continue
                exact = 0 if title == nm else 1
                artist_ok = 0 if artist and artist in ar else 1
                scored.append((exact + artist_ok, x))
            scored.sort(key=lambda t: t[0])
            if scored:
                best = scored[0][1]
                if verify(best["previewUrl"]):
                    found = {
                        "preview_url": best["previewUrl"],
                        "artwork_url": best.get("artworkUrl100", ""),
                        "matched_title": best.get("trackName", ""),
                        "matched_artist": best.get("artistName", ""),
                        "country": country,
                        "year": best.get("releaseDate", "")[:4],
                    }
                    break
        status = "OK" if found else "未找到"
        print(f"[{idx}/{len(missing)}] {title} - {artist}: {status}")
        if found:
            candidates[str(s["id"])] = found
        time.sleep(0.15)

    OUT.write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n找到 {len(candidates)} 首候选，已保存 {OUT}")


if __name__ == "__main__":
    main()
