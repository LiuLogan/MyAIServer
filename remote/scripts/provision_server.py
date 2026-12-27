#!/usr/bin/env python3
"""Restricted local native-account provisioner for OwuMobile invite mode.

Runs as root (systemd) and listens on a Unix socket owned root:owu-remote
(mode 0660).  Only the gateway group can connect.  It reads the native admin
password from a root-only file at startup, signs in to the local Open WebUI
API, and exposes one operation: create an ordinary role=user account with a
gateway-derived ``*@owu.local`` alias email.

Secrets, passwords, tokens and request bodies are never logged or returned.
"""

from __future__ import annotations

import argparse
import grp
import http.server
import json
import logging
import os
import re
import socketserver
import threading
import time
import urllib.error
import urllib.request

MAX_BODY = 8192
EMAIL_RE = re.compile(r"owu-(?:[a-z0-9._-]{2,40}|u-[0-9a-f]{16})@owu\.local")

logger = logging.getLogger("owu_provision")


class NativeAdmin:
    def __init__(self, upstream: str, admin_email: str, password_file: str):
        self.upstream = upstream.rstrip("/")
        self.admin_email = admin_email
        with open(password_file, "r", encoding="utf-8") as fh:
            self._password = fh.read().strip()
        if not self._password:
            raise RuntimeError("admin password file empty")
        self._token = None
        self._lock = threading.Lock()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _call(self, method: str, path: str, body: dict, token: str | None = None):
        data = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(
            self.upstream + path, data=data, headers=headers, method=method
        )
        try:
            with self._opener.open(req, timeout=10) as resp:
                raw = resp.read()
                try:
                    payload = json.loads(raw.decode("utf-8") or "{}")
                except Exception:
                    payload = {}
                return resp.status, payload
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read(16384)
                payload = json.loads(raw.decode("utf-8") or "{}") if raw else {}
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                payload = {}
            return exc.code, payload
        except Exception:
            return 0, {}

    def _signin(self) -> str | None:
        status, payload = self._call(
            "POST",
            "/api/v1/auths/signin",
            {"email": self.admin_email, "password": self._password},
        )
        token = payload.get("token") if isinstance(payload, dict) else None
        if status != 200 or not isinstance(token, str) or not token:
            return None
        return token

    def _get_token(self, force_refresh: bool = False) -> str | None:
        with self._lock:
            if force_refresh or not self._token:
                self._token = self._signin()
            return self._token

    @staticmethod
    def _error_detail(payload: object) -> str:
        if not isinstance(payload, dict):
            return ""
        detail = payload.get("detail")
        return detail.strip().lower() if isinstance(detail, str) else ""

    @classmethod
    def _is_email_taken(cls, detail: str) -> bool:
        return (
            "already registered" in detail
            or "email is already" in detail
            or "email already" in detail
            or "email taken" in detail
        )

    @staticmethod
    def _is_password_rejected(detail: str) -> bool:
        return "password" in detail

    def create_user(self, email: str, name: str, password: str):
        for attempt in range(2):
            token = self._get_token(force_refresh=(attempt == 1))
            if not token:
                return 503, {"ok": False, "error": "admin_unavailable"}
            status, payload = self._call(
                "POST",
                "/api/v1/auths/add",
                {
                    "name": name,
                    "email": email,
                    "password": password,
                    "role": "user",
                    "profile_image_url": "/user.png",
                },
                token=token,
            )
            if status == 401 and attempt == 0:
                continue
            if status in (200, 201):
                user = payload if isinstance(payload, dict) else {}
                if (
                    str(user.get("email", "")).lower() == email.lower()
                    and user.get("role") == "user"
                ):
                    return 200, {
                        "ok": True,
                        "user": {
                            "id": user.get("id"),
                            "email": email,
                            "name": name,
                            "role": "user",
                        },
                    }
                return 502, {"ok": False, "error": "unexpected_response"}
            if status in (400, 409):
                detail = self._error_detail(payload)
                if status == 409 or self._is_email_taken(detail):
                    return 409, {"ok": False, "error": "email_exists"}
                if self._is_password_rejected(detail):
                    return 422, {"ok": False, "error": "password_invalid"}
                logger.warning("native add_user rejected status=%s", status)
                return 422, {"ok": False, "error": "native_rejected"}
            if status == 422:
                return 422, {"ok": False, "error": "native_rejected"}
            logger.warning("native add_user failed status=%s", status)
            return 503, {"ok": False, "error": "upstream_unavailable"}
        return 503, {"ok": False, "error": "upstream_unavailable"}


class Provisioner:
    def __init__(self, admin: NativeAdmin):
        self.admin = admin

    def handle_create(self, body: object):
        if not isinstance(body, dict) or set(body.keys()) != {"email", "name", "password"}:
            return 400, {"ok": False, "error": "invalid_request"}
        email = body.get("email")
        name = body.get("name")
        password = body.get("password")
        if not all(isinstance(v, str) for v in (email, name, password)):
            return 400, {"ok": False, "error": "invalid_request"}
        if not EMAIL_RE.fullmatch(email) or len(email) > 120:
            return 400, {"ok": False, "error": "invalid_email_alias"}
        if not (2 <= len(name) <= 32) or any(
            ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in name
        ):
            return 400, {"ok": False, "error": "invalid_name"}
        if not (8 <= len(password) <= 1024):
            return 422, {"ok": False, "error": "invalid_password"}
        return self.admin.create_user(email, name, password)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    provisioner: Provisioner

    def log_message(self, fmt, *args):  # noqa: A003 - silence request logging
        return

    def _send(self, status: int, payload: dict):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass

    def do_POST(self):  # noqa: N802
        if self.path != "/internal/create-user":
            self._send(404, {"ok": False, "error": "not_found"})
            return
        length_raw = self.headers.get("Content-Length", "")
        if not length_raw.strip().isdigit():
            self._send(400, {"ok": False, "error": "invalid_request"})
            return
        length = int(length_raw)
        if length <= 0 or length > MAX_BODY:
            self._send(413, {"ok": False, "error": "payload_too_large"})
            return
        try:
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send(400, {"ok": False, "error": "invalid_request"})
            return
        try:
            status, payload = self.provisioner.handle_create(body)
        except Exception:
            logger.warning("provision handler error")
            status, payload = 500, {"ok": False, "error": "internal_error"}
        self._send(status, payload)


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", required=True)
    parser.add_argument("--upstream", required=True)
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-password-file", required=True)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    admin = NativeAdmin(args.upstream, args.admin_email, args.admin_password_file)
    Handler.provisioner = Provisioner(admin)

    listen_dir = os.path.dirname(args.listen) or "/"
    os.makedirs(listen_dir, exist_ok=True)
    try:
        gid = grp.getgrnam("owu-remote").gr_gid
        os.chown(listen_dir, 0, gid)
        os.chmod(listen_dir, 0o750)
    except (KeyError, OSError):
        gid = None
    try:
        os.unlink(args.listen)
    except FileNotFoundError:
        pass
    old_umask = os.umask(0o117)
    try:
        server = UnixHTTPServer(args.listen, Handler)
    finally:
        os.umask(old_umask)
    try:
        if gid is not None:
            os.chown(args.listen, 0, gid)
        os.chmod(args.listen, 0o660)
    except OSError:
        pass
    logger.info("provisioner listening on unix socket")
    server.serve_forever()


if __name__ == "__main__":
    main()