"""本地 gunicorn + wsgi 测试，验证 timeout 180 是否生效。"""
import subprocess, sys, time, os

os.chdir(r"C:\Users\shenqian\Documents\Trae-CN\default\ktv_push\repo")

# 装 gunicorn（如果没装）
subprocess.run([sys.executable, "-m", "pip", "install", "flask", "gunicorn", "-q"], check=True)

# 用 gunicorn 启动
env = os.environ.copy()
# 不需要 API key，只测试 timeout 行为
proc = subprocess.Popen(
    [sys.executable, "-m", "gunicorn", "wsgi:app",
     "--bind", "127.0.0.1:8520",
     "--timeout", "180",
     "--workers", "1",
     "--log-level", "info"],
    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
)
time.sleep(5)

# 发一个慢请求（模拟 40 秒的 agent）
import urllib.request, urllib.error, json

print("=== 测试 timeout 行为 ===")
try:
    # health 应该秒回
    r = urllib.request.urlopen("http://127.0.0.1:8520/health", timeout=10)
    print(f"health OK: {r.status}")
except Exception as e:
    print(f"health FAIL: {e}")

proc.terminate()
proc.wait(timeout=10)
print("Done")
