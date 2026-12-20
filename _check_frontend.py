import urllib.request, urllib.error, json

base = "https://ktv-agent-featuring-fairsing.onrender.com"
paths = [
    "/health",
    "/songs_data.js",
    "/data/songs.json",
    "/api/songs",
    "/",
]

for p in paths:
    try:
        with urllib.request.urlopen(f"{base}{p}", timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            print(f"[{resp.status}] {p} → {body[:200]}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:200]
        print(f"[{e.code}] {p} → {body}")
    except Exception as e:
        print(f"[FAIL] {p} → {e}")
