#!/usr/bin/env bash
set -u
echo "=== service ==="
systemctl is-active owu-remote-gateway.service || true
systemctl show owu-remote-gateway.service -p MainPID -p ActiveState -p ExecMainStatus --no-pager
echo "=== dirs ==="
ls -ld /opt/owu-remote/app* /etc/owu-remote/gateway.env* 2>/dev/null | sed -E 's#/etc/owu-remote/gateway.env.*#& (env)#'
echo "=== env key names ==="
cut -d= -f1 /etc/owu-remote/gateway.env | sed '/^[[:space:]]*#/d;/^[[:space:]]*$/d'
echo "=== deployed files ==="
ls -l /opt/owu-remote/app/owu_remote | head -20
echo "=== local healthz ==="
/opt/owu-remote/venv/bin/python - <<'PY'
import json, urllib.request, urllib.error
origin = "https://<your-host>.<your-tailnet>.ts.net"
host = origin.split("://",1)[1]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def get(path, accept="text/html"):
    req = urllib.request.Request(f"http://127.0.0.1:18443{path}", headers={"Host": host, "Accept": accept})
    try:
        with opener.open(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read(4000).decode("utf-8","replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read(4000).decode("utf-8","replace")
for path, accept in [("/__owu_remote/healthz","application/json"),("/","text/html"),("/__owu_remote/login","text/html"),("/__owu_remote/manage","text/html"),("/api/v1/auths/","application/json")]:
    st, h, body = get(path, accept)
    print("PATH", path, "STATUS", st, "LOC", h.get("Location"), "LEN", len(body))
    if path == "/__owu_remote/healthz":
        print("  BODY", body.strip()[:200])
    elif st == 200 and path != "/":
        body_low = body.lower()
        print("  markers", {"account":("登录账号" in body), "password":("密码" in body), "invite":("邀请码" in body), "passkey":("passkey" in body_low), "device_invite":("设备邀请码" in body)})
    elif st == 200 and path == "/":
        body_low = body.lower()
        print("  root200_markers", {"html": "<html" in body_low, "passkey": "passkey" in body_low, "login": "login" in body_low, "title": body_low[body_low.find("<title>"):body_low.find("</title>")+8][:120]})
PY