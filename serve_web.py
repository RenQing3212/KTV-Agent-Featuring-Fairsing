"""启动新版网页（静态页，零依赖）。运行：python serve_web.py

问题背景：默认 SimpleHTTPRequestHandler 只发 Last-Modified，浏览器可能缓存旧的
songs_data.js，导致新增歌曲刷新后看不到。这里覆盖 end_headers 加上"禁止缓存"，
保证每次刷新都拿到最新的页面与曲库数据。

另外，音频播放条需要拖动进度：浏览器拖动时会发 Range: bytes=... 请求。
默认 SimpleHTTPRequestHandler 不支持 206 Partial Content，本地 m4a 会拖不动，
所以这里补上单段 Range 支持（Accept-Ranges + 206 + Content-Range）。
"""
import functools
import http.server
import os
import pathlib
import re

ROOT = pathlib.Path(__file__).parent / "web"
HOST = "0.0.0.0"  # 允许同 WiFi 其他设备访问；外网访问走 cloudflared tunnel
PORT = int(os.environ.get("PORT", "8510"))  # 本地默认 8510；发布到云端时由平台注入 PORT


class _RangeFile:
    """让 copyfile 只读出请求的那一段，而不是一直读到文件末尾。"""

    def __init__(self, handle, remaining):
        self._handle = handle
        self._remaining = remaining

    def read(self, size=-1):
        if self._remaining <= 0:
            return b""
        if size is None or size < 0 or size > self._remaining:
            size = self._remaining
        data = self._handle.read(size)
        self._remaining -= len(data)
        return data

    def close(self):
        self._handle.close()


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Accept-Ranges", "bytes")
        super().end_headers()

    def _range_bounds(self, header, size):
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
        if not match:
            return None
        start_text, end_text = match.groups()
        if not start_text and not end_text:
            return None
        if not start_text:
            suffix = int(end_text)
            if suffix <= 0:
                return None
            return max(0, size - suffix), size - 1
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
        if start >= size or end < start:
            return None
        return start, min(end, size - 1)

    def send_head(self):
        range_header = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not range_header or os.path.isdir(path):
            return super().send_head()

        bounds = self._range_bounds(range_header, os.path.getsize(path) if os.path.isfile(path) else 0)
        if bounds is None:
            # 范围不合法时由标准实现返回完整文件；浏览器会再决定如何处理
            return super().send_head()

        start, end = bounds
        try:
            handle = open(path, "rb")
        except OSError:
            self.send_error(404, "File not found")
            return None

        stat = os.fstat(handle.fileno())
        handle.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{stat.st_size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Last-Modified", self.date_time_string(stat.st_mtime))
        self.end_headers()
        return _RangeFile(handle, end - start + 1)


handler = functools.partial(NoCacheHandler, directory=str(ROOT))
print(f"页面地址: http://127.0.0.1:{PORT}/index.html  (局域网: http://{HOST}:{PORT}/)")
http.server.ThreadingHTTPServer((HOST, PORT), handler).serve_forever()
