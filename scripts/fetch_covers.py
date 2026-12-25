"""批量从 iTunes Search API 获取专辑封面 URL，补齐 songs.json 里缺的 artwork_url。

iTunes 搜索: https://itunes.apple.com/search?term=TITLE+ARTIST&limit=1
返回的 artworkUrl100 就是对应专辑封面（可直接用到 600x600 thumb 格式）。

策略：
1. 读 songs.json
2. 找出所有 artwork_url 为空的
3. 并发调 iTunes API（限速避免被封）
4. 拿到封面写回 songs.json + songs_data.js
"""
import json
import time
import urllib.request
import urllib.parse
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO = Path(__file__).resolve().parent.parent
SONGS_PATH = REPO / "data" / "songs.json"
WEB_PATH = REPO / "web" / "songs_data_v1000.js"
WEB_PATH2 = REPO / "web" / "songs_data.js"

def fetch_cover(title, artist, timeout=8):
    """从 iTunes 搜封面，返回 artworkUrl 或 None。"""
    # iTunes 对中文搜索需要编码，去掉 feat./ft. 等
    clean_title = title.split("(")[0].split("feat")[0].split("ft.")[0].strip()
    clean_artist = artist.split("/")[0].split("、")[0].split("feat")[0].split("(feat")[0].strip()
    query = f"{clean_title} {clean_artist}"
    url = "https://itunes.apple.com/search?term=" + urllib.parse.quote(query) + "&limit=1&media=music"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("results"):
                art = data["results"][0].get("artworkUrl100", "")
                if art:
                    # iTunes artworkUrl100 可替换后缀拿到更大图
                    return art.replace("100x100bb", "600x600bb")
    except Exception:
        pass
    return None

def main():
    with open(SONGS_PATH, "r", encoding="utf-8") as f:
        songs = json.load(f)

    # 备份
    with open(SONGS_PATH.with_suffix(".json.bak2"), "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)
    print("已备份")

    needs_cover = [i for i, s in enumerate(songs) if not s.get("artwork_url")]
    print(f"需要补封面: {len(needs_cover)} 首")

    done = 0
    found = 0
    lock = __import__("threading").Lock()

    def process(idx):
        nonlocal done, found
        s = songs[idx]
        url = fetch_cover(s["title"], s["artist"])
        with lock:
            done += 1
            if url:
                songs[idx]["artwork_url"] = url
                found += 1
            if done % 20 == 0 or done == len(needs_cover):
                pct = done / len(needs_cover) * 100
                print(f"  [{done}/{len(needs_cover)} {pct:.0f}%] 已补 {found} 封面...")
        return idx, url is not None

    # 并发但限速（iTunes API 每批次约 10 req/s）
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(process, i): i for i in needs_cover}
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception as e:
                pass
            time.sleep(0.05)  # 轻微限速

    print(f"\n=== 结果: {found}/{len(needs_cover)} 成功补封面 ===")

    # 写回 songs.json
    with open(SONGS_PATH, "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)

    # 同步到两个 songs_data.js
    js = "// Auto-generated from data/songs.json — do not edit by hand\n"
    js += f"window.SONGS_DATA = {json.dumps(songs, ensure_ascii=False, indent=2)};\n"
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        f.write(js)
    with open(WEB_PATH2, "w", encoding="utf-8") as f:
        f.write(js)

    print(f"已写入 songs.json + songs_data.js + songs_data_v1000.js")


if __name__ == "__main__":
    main()
