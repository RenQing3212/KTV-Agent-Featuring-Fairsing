import json, wsgi
c = wsgi.app.test_client()

print("=== All routes (auth/database) ===")
for rule in wsgi.app.url_map.iter_rules():
    if "wb" in rule.rule or "auth" in rule.rule:
        print(" ", rule.rule)

print()
print("=== Auth endpoint test ===")
eps = [
    ("/api/wb/.cloud/auth/v1/verification", {"phone":"13900001111"}),
    ("/api/wb/.cloud/auth/v1/signin", {"username":"x","password":"y"}),
    ("/api/wb/.cloud/auth/v1/signup", {"username":"x","password":"y"}),
    ("/api/wb/.cloud/auth/v1/user/me", None),
    ("/api/wb/.cloud/auth/v1/user/signout", None),
    ("/api/wb/.cloud/auth/v1/verification/verify", {"phone":"x","token":"123456"}),
]
for ep, body in eps:
    r = c.post(ep, json=body)
    d = r.get_json()
    data = d.get("data") or {}
    err = d.get("error")
    print("  POST", ep, "=>", r.status_code, "verificationId:", bool(data.get("verificationId")), "err:", err)

print()
print("=== sendOtp field check ===")
r = c.post("/api/wb/.cloud/auth/v1/verification", json={"phone":"13900001111"})
d = r.get_json()
print("Full response:")
print(json.dumps(d, indent=2))
