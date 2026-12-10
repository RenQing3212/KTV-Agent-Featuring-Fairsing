"""Bidirectional relay: serveo.net:22 via HTTP CONNECT proxy.

Usage as SSH ProxyCommand: python.exe proxy_tunnel.py %h %p
Thread A: proxy socket → stdout (non-blocking, select)
Thread B: stdin → proxy socket (blocking os.read, separate thread)
"""
import socket, sys, os, select, threading

PROXY_HOST, PROXY_PORT = "127.0.0.1", 7897
target_host = sys.argv[1]
target_port = int(sys.argv[2])

s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.connect((PROXY_HOST, PROXY_PORT))

req = f"CONNECT {target_host}:{target_port} HTTP/1.1\r\nHost: {target_host}:{target_port}\r\nProxy-Connection: Keep-Alive\r\n\r\n"
s.sendall(req.encode())

buf = b""
while b"\r\n\r\n" not in buf:
    chunk = s.recv(4096)
    if not chunk: break
    buf += chunk

first = buf.split(b"\r\n")[0].decode(errors="replace")
if "200" not in first:
    sys.exit(1)

stop = threading.Event()

# Thread A: proxy socket → stdout (select works on Windows sockets)
def proxy_to_stdout():
    try:
        while not stop.is_set():
            r, _, _ = select.select([s], [], [], 1)
            if s in r:
                data = s.recv(8192)
                if not data: break
                os.write(1, data)
    except Exception:
        pass
    finally:
        stop.set()

# Thread B: stdin → proxy socket (blocking os.read in its own thread)
def stdin_to_proxy():
    try:
        while not stop.is_set():
            try:
                data = os.read(0, 8192)
            except OSError:
                break
            if not data: break
            s.sendall(data)
    except Exception:
        pass
    finally:
        stop.set()

ta = threading.Thread(target=proxy_to_stdout, daemon=True)
tb = threading.Thread(target=stdin_to_proxy, daemon=True)
ta.start()
tb.start()

try:
    ta.join()
    tb.join()
except KeyboardInterrupt:
    pass
finally:
    stop.set()
    s.close()
