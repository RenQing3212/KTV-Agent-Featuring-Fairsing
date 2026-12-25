"""第二波：Deezer API 补封面（中文歌成功率更高）。

Deezer 搜索: https://api.deezer.com/search?q=TITLE+ARTIST
返回: data[0].album.cover_big  (600x600)
"""
import json, urllib.request, urllib.parse, time, threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO = Path(__file__).resolve().parent.parent
SONGS_PATH = REPO / "data" / "songs.json"
WEB_PATH = REPO / "web" / "songs_data_v1000.js"
WEB_PATH2 = REPO / "web" / "songs_data.js"

def fetch_deezer(title, artist, timeout=8):
    clean_t = title.split("(")[0].split("feat")[0].split("ft.")[0].split("[")[0].strip()
    clean_a = artist.split("/")[0].split("、")[0].split("feat")[0].split("(feat")[0].split("&")[0].strip()
    query = f"{clean_t} {clean_a}"
    url = "https://api.deezer.com/search?q=" + urllib.parse.quote(query)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("data"):
                cover = data["data"][0].get("album", {}).get("cover_big", "")
                if cover:
                    return cover
    except Exception:
        pass
    return None

def main():
    with open(SONGS_PATH, "r", encoding="utf-8") as f:
        songs = json.load(f)

    needs = [i for i, s in enumerate(songs) if not s.get("artwork_url")]
    print(f"还需补封面: {len(needs)} 首")

    done = found = 0
    lock = threading.Lock()

    def process(idx):
        nonlocal done, found
        s = songs[idx]
        url = fetch_deezer(s["title"], s["artist"])
        with lock:
            done += 1
            if url:
                songs[idx]["artwork_url"] = url
                found += 1
            if done % 20 == 0 or done == len(needs):
                pct = done / len(needs) * 100
                print(f"  [{done}/{len(needs)} {pct:.0f}%] 补了 {found} ...")
        return idx, url

    with ThreadPoolExecutor(max_workers=15) as pool:
        futures = {pool.submit(process, i): i for i in needs}
        for fut in as_completed(futures):
            try: fut.result()
            except: pass
            time.sleep(0.03)

    print(f"\n=== Deezer 结果: {found}/{len(needs)} ===")

    # 兜底：剩下还没封面的，用随机占位图
    still_empty = [i for i, s in enumerate(songs) if not s.get("artwork_url")]
    if still_empty:
        print(f"\n还剩 {len(still_empty)} 首完全搜不到封面 — 用随机占位色")
        # 这些前端本身 coverBg() 会给占位色，artwork_url 保持空也行
        # 但还是给一张 fallback 图比较好
        for idx in still_empty:
            songs[idx]["artwork_url"] = ""  # 保持空，前端会渲染纯色占位

    # 写回
    with open(SONGS_PATH, "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)

    js = "// Auto-generated from data/songs.json — do not edit by hand\n"
    js += f"window.SONGS_DATA = {json.dumps(songs, ensure_ascii=False, indent=2)};\n"
    with open(WEB_PATH, "w", encoding="utf-8") as f: f.write(js)
    with open(WEB_PATH2, "w", encoding="utf-8") as f: f.write(js)

    final_with = sum(1 for s in songs if s.get("artwork_url"))
    print(f"\n✅ 最终: {final_with}/{len(songs)} 首有封面")

if __name__ == "__main__":
    main()
