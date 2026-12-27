"""Black-box test harness: mock upstream + real aiohttp TestServer gateway.

The gateway is constructed through its public ``create_app`` factory with a
temp state dir; the upstream is a separate aiohttp app on an ephemeral port.
No production state, no network access beyond loopback.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from typing import Any, Optional

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

GATEWAY_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "gateway"))
if GATEWAY_DIR not in sys.path:
    sys.path.insert(0, GATEWAY_DIR)

from owu_remote.config import Config  # noqa: E402
from owu_remote.store import Store  # noqa: E402
from owu_remote.app import create_app  # noqa: E402

PUBLIC_ORIGIN = "https://owu-test.ts.net"
PUBLIC_HOST = "owu-test.ts.net"
EVIL_ORIGIN = "https://evil.example"

SELF = "/__owu_remote"

# Mock chatgpt-connect models returned by the fake upstream model-list routes.
MOCK_MODEL_IDS = (
    "gpt-6.3-astra",
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6.1-terra",
    "gpt-6.1-sol",
    "gpt-6-astra",
    "gpt-6-sol",
    "gpt-6-luna",
    "gpt-5.6-luna",
)


def make_upstream_app() -> web.Application:
    """Mock Open WebUI upstream: echo headers/body, SSE, redirect, cookies, WS."""
    app = web.Application()

    async def health(_req: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "mock-upstream"})

    async def models_list(_req: web.Request) -> web.Response:
        return web.json_response(
            {
                "data": [
                    {
                        "id": model_id,
                        "name": f"ChatGPT/{model_id}",
                        "source": "chatgpt-connect",
                        "object": "model",
                    }
                    for model_id in MOCK_MODEL_IDS
                ]
            }
        )

    async def echo(req: web.Request) -> web.Response:
        body = await req.read()
        return web.json_response(
            {
                "method": req.method,
                "path": req.path_qs,
                "host": req.headers.get("Host"),
                "proto": req.headers.get("X-Forwarded-Proto"),
                "xff": req.headers.get("X-Forwarded-For"),
                "xfh": req.headers.get("X-Forwarded-Host"),
                "cookie": req.headers.get("Cookie"),
                "body": body.decode("utf-8", "replace"),
            }
        )

    async def sse(req: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
        )
        await resp.prepare(req)
        for i in range(3):
            await resp.write(f"data: chunk-{i}\n\n".encode("utf-8"))
            await asyncio.sleep(0.05)
        await resp.write_eof()
        return resp

    async def redirect(req: web.Request) -> web.Response:
        location = f"http://127.0.0.1:{req.app['port']}/redirected"
        return web.Response(status=302, headers={"Location": location})

    async def set_cookies(_req: web.Request) -> web.Response:
        resp = web.Response(text="ok")
        resp.headers.add("Set-Cookie", "session=abc123; Path=/")
        resp.headers.add("Set-Cookie", "theme=dark; HttpOnly")
        return resp

    async def ws_echo(req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(req)
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                await ws.send_str(msg.data)
            elif msg.type == web.WSMsgType.BINARY:
                await ws.send_bytes(msg.data)
            elif msg.type == web.WSMsgType.PING:
                await ws.pong(msg.data)
            elif msg.type == web.WSMsgType.CLOSE:
                break
        return ws

    app.add_routes(
        [
            web.get("/health", health),
            web.get("/api/models", models_list),
            web.get("/api/models/base", models_list),
            web.get("/echo", echo),
            web.post("/echo", echo),
            web.get("/events", sse),
            web.get("/redirect", redirect),
            web.get("/cookies", set_cookies),
            web.get("/ws", ws_echo),
        ]
    )
    return app


def _default_env(upstream_port: int) -> dict[str, str]:
    return {
        "OWU_REMOTE_UPSTREAM": f"http://127.0.0.1:{upstream_port}",
        "OWU_REMOTE_LISTEN": "127.0.0.1:18443",
        "OWU_REMOTE_PUBLIC_ORIGIN": PUBLIC_ORIGIN,
        "OWU_REMOTE_STATE_DIR": "",  # replaced below
        "OWU_REMOTE_SESSION_TTL": "43200",
        "OWU_REMOTE_SESSION_IDLE": "14400",
        "OWU_REMOTE_CHALLENGE_TTL": "300",
        "OWU_REMOTE_ENROLL_TTL": "600",
        "OWU_REMOTE_MAX_BODY": "23068672",
        "OWU_REMOTE_COOKIE_SECURE": "1",
        "OWU_REMOTE_REQUIRE_UV": "1",
        "OWU_REMOTE_FORCE_COOKIE_SECURE": "1",
        "OWU_REMOTE_LOG_LEVEL": "WARNING",
    }


class BaseGatewayTest(unittest.IsolatedAsyncioTestCase):
    """Starts a mock upstream TestServer and a configured gateway Harness."""

    upstream_app: web.Application
    harness: Harness

    async def asyncSetUp(self):
        self.upstream_app = make_upstream_app()
        self.upstream_server = TestServer(self.upstream_app)
        await self.upstream_server.start_server()
        self.upstream_app["port"] = self.upstream_server.port
        self.harness = Harness(upstream_port=self.upstream_server.port)
        await self.harness.start()

    async def asyncTearDown(self):
        await self.harness.stop()
        await self.upstream_server.close()

    async def enroll_and_login(self, va: VirtualAuthenticator | None = None):
        from va import VirtualAuthenticator

        va = va or VirtualAuthenticator(
            rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN
        )
        token = self.harness.new_enroll_token()
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": token, "label": "x"}
        )
        self.assertEqual(r.status, 200)
        data = await r.json()
        cred = va.register(data["options"])
        ev = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": data["flow"], "credential": cred, "token": token, "label": "x"},
        )
        self.assertEqual(ev.status, 200)
        r, _ = await self.harness.login(va)
        self.assertEqual(r.status, 200)
        return va, Harness.session_token(r)


class Harness:
    """Owns gateway app + TestServer/TestClient for one scenario."""

    def __init__(self, env_extra: Optional[dict[str, str]] = None, upstream_port: int = 0):
        self.tmp = tempfile.mkdtemp(prefix="owu-bb-")
        self._env_extra = dict(env_extra or {})
        self._internal_port = upstream_port
        self.cfg: Optional[Config] = None
        self.store: Optional[Store] = None
        self.app: Optional[web.Application] = None
        self.client: Optional[TestClient] = None
        self.server: Optional[TestServer] = None
        self._cookies: dict[str, str] = {}
        self.internal_upstream: Optional[TestServer] = None

    async def start(self) -> None:
        port = self._internal_port
        if port == 0:
            self.internal_upstream = TestServer(make_upstream_app())
            await self.internal_upstream.start_server()
            port = self.internal_upstream.port
        env = _default_env(port)
        env["OWU_REMOTE_STATE_DIR"] = self.tmp
        env.update(self._env_extra)
        self.cfg = Config.from_env(env)
        self.store = Store(self.cfg.state_dir)
        self.app = create_app(self.cfg, self.store)
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.client = TestClient(self.server)
        await self.client.start_server()

    async def stop(self) -> None:
        if self.client is not None:
            await self.client.close()
        if self.server is not None:
            await self.server.close()
        if self.internal_upstream is not None:
            await self.internal_upstream.close()
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- cookie helpers ----------------------------------------------------

    @staticmethod
    def parse_set_cookies(resp: web.Response) -> dict[str, str]:
        out: dict[str, str] = {}
        for raw in resp.headers.getall("Set-Cookie", []):
            first = raw.split(";")[0]
            if "=" in first:
                k, v = first.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    @staticmethod
    def cookie_attributes(raw: str) -> set[str]:
        flags = {p.strip().lower() for p in raw.split(";")[1:]}
        return flags

    def _sync_cookies(self, resp: web.Response) -> None:
        for raw in resp.headers.getall("Set-Cookie", []):
            first = raw.split(";")[0]
            if "=" not in first:
                continue
            k, v = first.split("=", 1)
            k = k.strip()
            attrs = {p.strip().lower() for p in raw.split(";")[1:]}
            expired = any(a == "max-age=0" or a.startswith("expires=") for a in attrs)
            if expired:
                self._cookies.pop(k, None)
            else:
                self._cookies[k] = v.strip()

    def _cookie_header(self, explicit: Optional[str]) -> Optional[str]:
        jar = dict(self._cookies)
        if explicit:
            for pair in explicit.split(";"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    jar[k.strip()] = v.strip()
        if not jar:
            return None
        return "; ".join(f"{k}={v}" for k, v in jar.items())

    def clear_cookies(self) -> None:
        self._cookies.clear()
        self.client.session.cookie_jar.clear()

    # -- request helpers ---------------------------------------------------

    async def get(
        self,
        path: str,
        *,
        cookie: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
        origin: Optional[str] = PUBLIC_ORIGIN,
    ) -> web.Response:
        h: dict[str, str] = {}
        if origin is not None:
            h["Origin"] = origin
        cookie_header = self._cookie_header(cookie)
        if cookie_header:
            h["Cookie"] = cookie_header
        if headers:
            h.update(headers)
        resp = await self.client.get(path, headers=h, allow_redirects=False)
        self._sync_cookies(resp)
        return resp

    async def post(
        self,
        path: str,
        body: Any = None,
        *,
        origin: Optional[str] = PUBLIC_ORIGIN,
        cookie: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> web.Response:
        h: dict[str, str] = {}
        if origin is not None:
            h["Origin"] = origin
        cookie_header = self._cookie_header(cookie)
        if cookie_header:
            h["Cookie"] = cookie_header
        if headers:
            h.update(headers)
        resp = await self.client.post(
            path, json=body if body is not None else {}, headers=h
        )
        self._sync_cookies(resp)
        return resp

    async def ws_connect(self, path: str, *, origin: Optional[str] = PUBLIC_ORIGIN,
                         cookie: Optional[str] = None, headers: Optional[dict[str, str]] = None):
        h: dict[str, str] = {}
        if origin is not None:
            h["Origin"] = origin
        cookie_header = self._cookie_header(cookie)
        if cookie_header:
            h["Cookie"] = cookie_header
        if headers:
            h.update(headers)
        return await self.client.ws_connect(path, headers=h)

    # -- ceremony helpers --------------------------------------------------

    def new_enroll_token(self, ttl: Optional[int] = None) -> str:
        return self.store.create_enroll_token(ttl or self.cfg.enroll_ttl)

    async def enroll(
        self,
        va,
        *,
        token: Optional[str] = None,
        label: str = "phone",
        origin: str = PUBLIC_ORIGIN,
    ) -> tuple[web.Response, Optional[dict]]:
        token = token if token is not None else self.new_enroll_token()
        r = await self.post(
            f"{SELF}/enroll/options", {"token": token, "label": label}, origin=origin
        )
        if r.status != 200:
            return r, None
        data = await r.json()
        credential = va.register(data["options"])
        v = await self.post(
            f"{SELF}/enroll/verify",
            {
                "flow": data["flow"],
                "credential": credential,
                "token": token,
                "label": label,
            },
            origin=origin,
        )
        return v, data

    async def login(
        self,
        va,
        *,
        count: Optional[int] = None,
        next_path: str = "/",
        origin: str = PUBLIC_ORIGIN,
        credential_id: Optional[str] = None,
        tamper: bool = False,
        bad_origin: Optional[str] = None,
    ) -> tuple[web.Response, Optional[dict]]:
        r = await self.post(
            f"{SELF}/auth/options", {"next": next_path}, origin=origin
        )
        if r.status != 200:
            return r, None
        data = await r.json()
        assertion = va.authenticate(
            data["options"],
            count=count,
            credential_id=credential_id,
            tamper_signature=tamper,
            bad_origin=bad_origin,
        )
        v = await self.post(
            f"{SELF}/auth/verify",
            {"flow": data["flow"], "credential": assertion, "next": next_path},
            origin=origin,
        )
        return v, data

    async def proxy_get(self, path: str, *, cookie: Optional[str] = None,
                        headers: Optional[dict[str, str]] = None) -> web.Response:
        return await self.get(path, cookie=cookie, headers=headers)

    @staticmethod
    def session_token(resp: web.Response) -> Optional[str]:
        return Harness.parse_set_cookies(resp).get("owu_remote_session")
