"""批量补 preview_url（iTunes 有，Deezer 也有 preview）。"""
import json, urllib.request, urllib.parse, time, threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO = Path(__file__).resolve().parent.parent
SONGS_PATH = REPO / "data" / "songs.json"

def fetch_preview(title, artist, timeout=8):
    clean_t = title.split("(")[0].split("feat")[0].split("ft.")[0].split("[")[0].strip()
    clean_a = artist.split("/")[0].split("、")[0].split("feat")[0].split("(feat")[0].split("&")[0].strip()
    query = f"{clean_t} {clean_a}"
    # 先 iTunes
    url = "https://itunes.apple.com/search?term=" + urllib.parse.quote(query) + "&limit=1&media=music"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("results"):
                pv = data["results"][0].get("previewUrl", "")
                if pv:
                    return pv
    except Exception:
        pass
    # 再 Deezer
    url2 = "https://api.deezer.com/search?q=" + urllib.parse.quote(query)
    try:
        req = urllib.request.Request(url2, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("data"):
                pv = data["data"][0].get("preview", "")
                if pv:
                    return pv
    except Exception:
        pass
    return None

def main():
    with open(SONGS_PATH, "r", encoding="utf-8") as f:
        songs = json.load(f)

    needs = [i for i, s in enumerate(songs) if not s.get("preview_url")]
    print(f"需要补 preview_url: {len(needs)} 首")

    done = found = 0
    lock = threading.Lock()

    def process(idx):
        nonlocal done, found
        s = songs[idx]
        url = fetch_preview(s["title"], s["artist"])
        with lock:
            done += 1
            if url:
                songs[idx]["preview_url"] = url
                found += 1
            if done % 30 == 0 or done == len(needs):
                pct = done / len(needs) * 100
                print(f"  [{done}/{len(needs)} {pct:.0f}%] 已补 {found} ...")
        return idx

    with ThreadPoolExecutor(max_workers=15) as pool:
        futures = {pool.submit(process, i): i for i in needs}
        for fut in as_completed(futures):
            try: fut.result()
            except: pass
            time.sleep(0.04)

    print(f"\n=== 结果: {found}/{len(needs)} 成功 ===")

    # 写回
    with open(SONGS_PATH, "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)

    # 同步 JS
    js = "// Auto-generated from data/songs.json — do not edit by hand\n"
    js += f"window.SONGS_DATA = {json.dumps(songs, ensure_ascii=False, indent=2)};\n"
    for fname in ["web/songs_data.js", "web/songs_data_v1000.js"]:
        with open(REPO / fname, "w", encoding="utf-8") as f: f.write(js)

    final = sum(1 for s in songs if s.get("preview_url"))
    print(f"\n✅ 最终: {final}/{len(songs)} 首有 preview_url")

if __name__ == "__main__":
    main()
