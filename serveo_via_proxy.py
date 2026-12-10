"""Start serveo.net tunnel via SakuraCat HTTP CONNECT proxy (127.0.0.1:7897).

Full Python implementation:
  - Builds SSH command with ProxyCommand pointing to proxy_tunnel.py
  - Subprocess.Popen captures stdout in real time
  - Parses serveo.net URL from stdout
  - Writes URL to file for PowerShell to read

Usage: python serveo_via_proxy.py <local_port> [url_file]
"""
import subprocess, sys, re, os, time

local_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8510
url_file = sys.argv[2] if len(sys.argv) > 2 else None

root = os.path.dirname(os.path.abspath(__file__))
py_exe = sys.executable.replace('\\', '/')
proxy_py = os.path.join(root, "proxy_tunnel.py").replace('\\', '/')
ssh_exe = r"C:\Program Files\Git\usr\bin\ssh.exe"

proxy_cmd = f"{py_exe} {proxy_py} %h %p"

args = [
    ssh_exe,
    "-o", f"ProxyCommand={proxy_cmd}",
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "ServerAliveInterval=25",
    "-o", "ServerAliveCountMax=5",
    "-R", f"80:localhost:{local_port}",
    "serveo.net",
]

print(f"[serveo] Starting via SakuraCat proxy...", flush=True)
print(f"[serveo] ProxyCommand={proxy_cmd}", flush=True)

proc = subprocess.Popen(
    args,
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
    bufsize=1,
)

url = None
start = time.time()
try:
    while time.time() - start < 30:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                print(f"[serveo] SSH exited code={proc.returncode}", flush=True)
                break
            time.sleep(0.3)
            continue
        line = line.strip()
        print(f"[serveo] {line}", flush=True)
        m = re.search(r"https://[a-z0-9\-]+\.serveousercontent\.com", line, re.I)
        if m:
            url = m.group(0)
            print(f"[serveo] URL_CAPTURED={url}", flush=True)
            if url_file:
                try:
                    with open(url_file, "w") as f:
                        f.write(url + "\n")
                    print(f"[serveo] URL written to {url_file}", flush=True)
                except Exception as e:
                    print(f"[serveo] write fail: {e}", flush=True)
            break
except KeyboardInterrupt:
    pass

if not url:
    print("[serveo] FAIL: no URL in 30s", flush=True)
    sys.exit(1)

# Keep alive
print(f"[serveo] Tunnel up. URL={url}", flush=True)
try:
    proc.wait()
except KeyboardInterrupt:
    proc.kill()
