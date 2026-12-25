#!/usr/bin/env python3
"""OwuMobile remote 网关：隔离式本机集成自检（仅标准库、不联网、不触碰已部署状态目录）。

启动一个临时 mock 上游，再用“已配置”和“未配置”两种模式各启动一个临时网关子进程，
通过真实 TCP 端口断言：健康检查、未登录行为、路径封禁/绕过、Origin/Host/CSRF 校验、
未配置 fail-closed 行为。WebAuthn 注册/登录完整流程由单元测试覆盖。
"""
import argparse
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"PASS {name}")
    else:
        print(f"FAIL {name} {detail}")
        FAILURES.append(name)


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def req(port, method, path, headers=None, body=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
    h = {"Host": host or f"localhost:{port}"}
    if headers:
        h.update(headers)
    conn.request(method, path, body=body, headers=h)
    resp = conn.getresponse()
    data = resp.read()
    hdrs = {k.lower(): v for k, v in resp.getheaders()}
    status = resp.status
    conn.close()
    return status, hdrs, data


class MockUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # noqa: D401 - silence
        pass

    def _send(self, code, body, extra=None):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in extra or []:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._send(200, f"mock-upstream:{self.path}")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self._send(200, "mock-upstream-post")


def start_gateway(py, app_dir, env_extra, port):
    env = os.environ.copy()
    env.update(env_extra)
    env["PYTHONPATH"] = app_dir
    proc = subprocess.Popen(
        [py, "-m", "owu_remote"],
        cwd=app_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.time() + 15
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"gateway exited early rc={proc.returncode}: {out[-800:]}")
        try:
            st, _, _ = req(port, "GET", "/__owu_remote/healthz")
            if st == 200:
                return proc
        except Exception:
            pass
        time.sleep(0.2)
    proc.terminate()
    raise RuntimeError("gateway did not become healthy within 15s")


def stop_proc(proc):
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-dir", required=True, help="directory containing the owu_remote package")
    ap.add_argument("--python", default=sys.executable)
    args = ap.parse_args()

    up_port = free_port()
    gw_port = free_port()
    gw2_port = free_port()
    mock = ThreadingHTTPServer(("127.0.0.1", up_port), MockUpstream)
    threading.Thread(target=mock.serve_forever, daemon=True).start()

    tmp_state = tempfile.mkdtemp(prefix="owu-remote-selftest-")
    tmp_state2 = tempfile.mkdtemp(prefix="owu-remote-selftest2-")
    origin = f"http://localhost:{gw_port}"
    gw = gw2 = None
    try:
        gw = start_gateway(args.python, args.app_dir, {
            "OWU_REMOTE_LISTEN": f"127.0.0.1:{gw_port}",
            "OWU_REMOTE_UPSTREAM": f"http://127.0.0.1:{up_port}",
            "OWU_REMOTE_PUBLIC_ORIGIN": origin,
            "OWU_REMOTE_STATE_DIR": tmp_state,
            "OWU_REMOTE_COOKIE_SECURE": "0",
            "OWU_REMOTE_FORCE_COOKIE_SECURE": "0",
            "OWU_REMOTE_LOG_LEVEL": "WARNING",
        }, gw_port)
        gw2 = start_gateway(args.python, args.app_dir, {
            "OWU_REMOTE_LISTEN": f"127.0.0.1:{gw2_port}",
            "OWU_REMOTE_UPSTREAM": f"http://127.0.0.1:{up_port}",
            "OWU_REMOTE_PUBLIC_ORIGIN": "",
            "OWU_REMOTE_STATE_DIR": tmp_state2,
            "OWU_REMOTE_LOG_LEVEL": "WARNING",
        }, gw2_port)

        # --- configured gateway ---
        st, hdrs, body = req(gw_port, "GET", "/__owu_remote/healthz")
        try:
            j = json.loads(body)
        except Exception:
            j = {}
        check("healthz-200", st == 200, f"status={st}")
        check("healthz-configured-true", j.get("ok") is True and j.get("configured") is True, f"body={body[:120]!r}")

        st, hdrs, body = req(gw_port, "GET", "/", headers={"Accept": "text/html"})
        check("no-session-html-redirect", st == 302 and hdrs.get("location", "").startswith("/__owu_remote/login?next="),
              f"status={st} location={hdrs.get('location')}")

        st, _, body = req(gw_port, "GET", "/api/v1/models", headers={"Accept": "application/json"})
        check("no-session-api-401", st == 401, f"status={st}")

        st, _, _ = req(gw_port, "GET", "/__owu_remote/login")
        check("login-page-200", st == 200, f"status={st}")
        st, _, _ = req(gw_port, "GET", "/__owu_remote/enroll")
        check("enroll-page-200", st == 200, f"status={st}")

        denied = [
            "/admin", "/admin/", "/siwc", "/siwc/admin", "/api/siwc/v1/models",
            "/api/v1/siwc/models", "/auth/callback", "/api/v1/functions/x", "/s/abc",
            "/api/v1/shares", "/terminal", "/ws/terminal", "/openai/config", "/ollama",
            "/api/v1/auths/admin", "/api/v1/terminals/config", "/api/v1/configs/machines",
            "/api/v1/auths/signup", "/api/v1/chats/share", "/api/v1/chats/abc/share",
            "/API/V1/CONFIGS/machines",
        ]
        bad = []
        for p in denied:
            st, _, _ = req(gw_port, "GET", p, headers={"Accept": "application/json"})
            if st not in (400, 404):
                bad.append((p, st))
        check("denied-routes-404-or-400", not bad, f"bad={bad}")

        bypass = [
            "//admin", "/./admin", "/foo/../admin", "/%61dmin", "/admin%2f..",
            "/api/v1/configs%2fmachines", "/x/%2e%2e/admin", "/admin%5c..",
        ]
        bad = []
        for p in bypass:
            st, _, _ = req(gw_port, "GET", p, headers={"Accept": "application/json"})
            if st not in (400, 404):
                bad.append((p, st))
        check("bypass-attempts-blocked", not bad, f"bad={bad}")

        st, _, _ = req(gw_port, "GET", "/api/v1/chats/abc", headers={"Accept": "application/json"})
        check("allowed-path-needs-auth-401", st == 401, f"status={st}")

        # CSRF / Origin / Host
        st, _, _ = req(gw_port, "POST", "/__owu_remote/auth/options", body="{}",
                       headers={"Content-Type": "application/json"})
        check("auth-options-missing-origin-403", st == 403, f"status={st}")
        st, _, _ = req(gw_port, "POST", "/__owu_remote/auth/options", body="{}",
                       headers={"Content-Type": "application/json", "Origin": origin})
        check("auth-options-no-passkey-409", st == 409, f"status={st}")
        st, _, _ = req(gw_port, "GET", "/", headers={"Accept": "text/html", "Origin": "https://evil.example"})
        check("origin-mismatch-403", st == 403, f"status={st}")
        st, _, _ = req(gw_port, "GET", "/", headers={"Accept": "text/html"}, host="evil.example")
        check("host-mismatch-403", st == 403, f"status={st}")

        # --- unconfigured gateway (fail closed) ---
        st, _, body = req(gw2_port, "GET", "/__owu_remote/healthz")
        try:
            j = json.loads(body)
        except Exception:
            j = {}
        check("unconfigured-healthz-200", st == 200 and j.get("configured") is False, f"status={st} body={body[:120]!r}")
        st, _, _ = req(gw2_port, "GET", "/", headers={"Accept": "text/html"})
        check("unconfigured-proxy-503", st == 503, f"status={st}")
        st, _, _ = req(gw2_port, "POST", "/__owu_remote/auth/options", body="{}",
                       headers={"Content-Type": "application/json", "Origin": f"http://localhost:{gw2_port}"})
        check("unconfigured-auth-503", st == 503, f"status={st}")
    finally:
        stop_proc(gw)
        stop_proc(gw2)
        mock.shutdown()
        mock.server_close()
        shutil.rmtree(tmp_state, ignore_errors=True)
        shutil.rmtree(tmp_state2, ignore_errors=True)

    if FAILURES:
        print(f"SELFTEST_FAILED ({len(FAILURES)}): {', '.join(FAILURES)}")
        return 1
    print("SELFTEST_PY_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())