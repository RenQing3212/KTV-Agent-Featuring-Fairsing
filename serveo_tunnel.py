"""简单版 serveo.net 反向隧道 —— 把本机 8510 暴露到公网。
serveo.net 可直连（无需代理）。用 paramiko 建 SSH 反向端口转发。
用法： python serveo_tunnel.py [local_port]
"""
import paramiko
import socket
import threading
import sys
import time
import re
import os

REMOTE_HOST = "serveo.net"
REMOTE_PORT = 22
REMOTE_BIND_PORT = 80  # serveo 用 80 暴露 HTTP
LOCAL_HOST = "127.0.0.1"
LOCAL_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8510
URL_FILE = os.path.join(os.environ.get("TEMP", "."), "ktv_serveo.url")


def _pipe(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except Exception:
        pass
    finally:
        try:
            dst.close()
        except Exception:
            pass


def forward(channel, origin_addr, destination_addr):
    """serveo 来了一条连接 → 转发到本地 LOCAL_PORT"""
    try:
        sock = socket.create_connection((LOCAL_HOST, LOCAL_PORT), timeout=10)
    except Exception:
        try:
            channel.close()
        except Exception:
            pass
        return
    t1 = threading.Thread(target=_pipe, args=(channel, sock), daemon=True)
    t2 = threading.Thread(target=_pipe, args=(sock, channel), daemon=True)
    t1.start()
    t2.start()


def main():
    print(f"[serveo] 连接 {REMOTE_HOST}:{REMOTE_PORT}（本地 {LOCAL_HOST}:{LOCAL_PORT} → 远程 :{REMOTE_BIND_PORT}）")
    try:
        sock = socket.create_connection((REMOTE_HOST, REMOTE_PORT), timeout=20)
    except Exception as e:
        print(f"[serveo] TCP 连接失败: {e}")
        sys.exit(1)
    transport = paramiko.Transport(sock)
    try:
        transport.start_client(timeout=20)
        # serveo 接受匿名 none 认证（username 任意）
        transport.auth_none("serveo")
    except paramiko.AuthenticationException as e:
        print(f"[serveo] 认证失败: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"[serveo] 握手失败: {e}")
        sys.exit(1)
    print("[serveo] SSH 已连接，请求反向端口转发...")
    transport.request_port_forward("0.0.0.0", REMOTE_BIND_PORT, handler=forward)
    client = None  # 用底层 transport 即可

    # 开一个 shell 通道读 serveo 打印的 URL
    chan = transport.open_session()
    try:
        chan.get_pty()
    except Exception:
        pass
    chan.invoke_shell()

    # 读取 serveo 输出（前几秒会打印分配的子域名）
    deadline = time.time() + 15
    buf = b""
    url = None
    while time.time() < deadline:
        time.sleep(0.5)
        while chan.recv_ready():
            buf += chan.recv(4096)
        text = buf.decode("utf-8", errors="replace")
        # serveo 输出形如： Forwarding HTTP traffic from https://xxxxx.serveo.net
        m = re.search(r"https?://[\w\-\.]+\.serveo\.net", text)
        if m:
            url = m.group(0)
            break
        # 也可能是别的格式，打印出来方便调试
        if buf and time.time() > deadline - 10:
            print(f"[serveo] 收到输出: {text!r}")

    if url:
        print(f"\n[serveo] ✅ 公网地址: {url}")
        try:
            with open(URL_FILE, "w", encoding="utf-8") as f:
                f.write(url)
        except Exception:
            pass
    else:
        print("[serveo] ⚠️ 未从输出中提取到 URL，原始输出：")
        print(buf.decode("utf-8", errors="replace"))

    # 保持隧道存活
    print("[serveo] 隧道保持中（关闭本进程即断开）...")
    while transport.is_active():
        time.sleep(5)


if __name__ == "__main__":
    main()
