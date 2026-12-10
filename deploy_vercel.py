"""Deploy web/ to Vercel via API. No npm CLI needed.

Steps:
1. Get Vercel token from env VERCEL_TOKEN or ask user
2. Upload all files in web/ directory using /v1/files
3. Create a deployment with those file IDs

Usage: python deploy_vercel.py
"""
import os, sys, json, hashlib, time, requests

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
VERCEL_TOKEN = os.environ.get("VERCEL_TOKEN", "").strip()

if not VERCEL_TOKEN:
    print("ERROR: Set env var VERCEL_TOKEN=your_token_here")
    print("Get token: https://vercel.com/account/tokens")
    sys.exit(1)

headers = {
    "Authorization": f"Bearer {VERCEL_TOKEN}",
    "Content-Type": "application/json",
}

# --- Step 1: Upload all files ---
files = {}  # sha1 -> content (base64)
file_list = []  # (path, sha1)

for root, dirs, filenames in os.walk(WEB_DIR):
    for fname in filenames:
        fpath = os.path.join(root, fname)
        relpath = os.path.relpath(fpath, WEB_DIR).replace("\\", "/")
        with open(fpath, "rb") as f:
            data = f.read()
        sha1 = hashlib.sha1(data).hexdigest()
        if sha1 not in files:
            import base64
            files[sha1] = base64.b64encode(data).decode()
        file_list.append((relpath, sha1))

print(f"Found {len(file_list)} files ({len(files)} unique blobs)")

# Upload each unique blob
uploaded = {}
for sha1, content in files.items():
    r = requests.post(
        "https://api.vercel.com/v1/files",
        headers=headers,
        json={"hash": sha1, "content": content},
        timeout=30,
    )
    if r.status_code in (200, 201):
        resp = r.json()
        uploaded[sha1] = resp.get("url", sha1)
        print(f"  Uploaded {sha1[:12]}... ({len(content)//4} bytes)")
    elif r.status_code == 409:
        uploaded[sha1] = sha1
    else:
        print(f"  WARN {sha1[:12]}... status={r.status_code} {r.text[:100]}")

# --- Step 2: Create deployment ---
build_files = []
for relpath, sha1 in file_list:
    build_files.append({
        "path": relpath,
        "digest": sha1,
    })

# Find or create project
proj_resp = requests.get("https://api.vercel.com/v9/projects", headers=headers, timeout=15)
proj_name = "ktv-agent"
project_id = None
if proj_resp.status_code == 200:
    for p in proj_resp.json().get("projects", []):
        if p["name"] == proj_name:
            project_id = p["id"]
            break

if not project_id:
    r = requests.post(
        "https://api.vercel.com/v9/projects",
        headers=headers,
        json={"name": proj_name, "framework": None},
        timeout=15,
    )
    if r.status_code in (200, 201):
        project_id = r.json()["id"]
        print(f"Created project {proj_name}: {project_id}")
    else:
        print(f"WARN create project: {r.status_code} {r.text[:200]}")
        # try deploy without project_id

# Create deployment payload
payload = {
    "files": build_files,
    "framework": None,
    "target": "production",
}
if project_id:
    payload["projectId"] = project_id

print(f"\nCreating deployment with {len(build_files)} files...")
r = requests.post(
    "https://api.vercel.com/v13/deployments",
    headers=headers,
    json=payload,
    timeout=30,
)

if r.status_code in (200, 201):
    deploy = r.json()
    url = deploy.get("url", "")
    print(f"\n=== DEPLOYED! ===")
    print(f"URL: https://{url}")
    print(f"\nShare this URL with classmates!")
else:
    print(f"DEPLOY FAILED: {r.status_code}")
    print(r.text[:500])
