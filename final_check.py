"""Quick serveo check — proxy tunnel may or may not be working."""
import http.client, ssl, sys, socket

url = sys.argv[1]
host = url.split('//')[1].rstrip('/')

# Try direct (no proxy) first — serveo may route correctly
for label, ctx_factory in [
    ("direct", lambda: ssl.create_default_context()),
    ("tls12", lambda: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT, minimum_version=ssl.TLSVersion.TLSv1_2, check_hostname=False, verify_mode=ssl.CERT_NONE)),
]:
    print(f"\n=== {label}: https://{host}/health ===")
    try:
        ctx = ctx_factory()
        conn = http.client.HTTPSConnection(host, context=ctx, timeout=15)
        conn.request("GET", "/health", headers={"User-Agent": "curl/7"})
        resp = conn.getresponse()
        body = resp.read().decode('utf-8', errors='replace')
        vkeys = ['verify', 'verification', 'tunnel website', 'enter the ip', 'paste', 'browser warning']
        is_v = any(k in body.lower() for k in vkeys)
        has_r = 'ktv-chat-api' in body.lower() or 'html' in body.lower()
        print(f"  status={resp.status} verify={is_v} real={has_r} len={len(body)}")
        if body:
            print(f"  body[:300]: {body[:300]}")
        conn.close()
        if resp.status == 200 and has_r and not is_v:
            print(f"\n*** {label}: ZERO VERIFICATION + REAL CONTENT! ***")
            break
    except Exception as e:
        print(f"  FAIL: {e}")
