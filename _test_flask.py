"""最小化复现 — 直接调 schedule 路由"""
import sys, json
sys.path.insert(0, ".")

# Monkey patch 避免 Flask app 初始化
import wsgi as wsgi_module

# 手动构造 request context
from flask import Flask

app = wsgi_module.app
with app.test_request_context("/schedule", method="POST",
                              data=json.dumps({
                                  "members": [{"id": "u1", "name": "张三", "active": True, "status": "active"}],
                                  "queue": [{"user_id": "u1", "status": "pending"}],
                                  "records": [{"user_id": "u1", "sung_at": "2026-12-21T10:00:00+08:00"}],
                              }).encode("utf-8"),
                              content_type="application/json"):
    resp = app.view_functions["schedule"]()
    # resp 可能是 tuple 或 Response
    if isinstance(resp, tuple):
        body = json.loads(resp[0].get_data())
    else:
        body = json.loads(resp.get_data())
    
    for o in body.get("order", []):
        print(f"本地 Flask test client: total_sings={o['total_sings']}  (预期 1)")
