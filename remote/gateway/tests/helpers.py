"""Shared test fixtures: config builder, recording upstream, ceremony helpers."""

from __future__ import annotations

import asyncio
import tempfile
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from owu_remote.app import create_app
from owu_remote.config import Config
from owu_remote.store import Store

from virtual_authenticator import VirtualAuthenticator

ORIGIN = "https://owu.test"
PUBLIC_HOST = "owu.test"
ORIGIN_HEADERS = {"Origin": ORIGIN}


def make_config(upstream: str, state_dir: str, overrides: dict | None = None) -> Config:
    env = {
        "OWU_REMOTE_PUBLIC_ORIGIN": ORIGIN,
        "OWU_REMOTE_UPSTREAM": upstream,
        "OWU_REMOTE_STATE_DIR": state_dir,
        "OWU_REMOTE_COOKIE_SECURE": "0",
        "OWU_REMOTE_LOG_LEVEL": "WARNING",
    }
    env.update(overrides or {})
    return Config.from_env(env)


class Recorder:
    def __init__(self) -> None:
        self.requests: list[dict] = []


def build_upstream(recorder: Recorder) -> web.Application:
    app = web.Application()

    async def record(req: web.Request) -> None:
        recorder.requests.append(
            {
                "path": req.path_qs,
                "method": req.method,
                "headers": dict(req.headers),
            }
        )

    async def home(req: web.Request) -> web.Response:
        await record(req)
        return web.Response(text="upstream-home", content_type="text/html")

    async def models(req: web.Request) -> web.Response:
        await record(req)
        return web.json_response({"ok": True, "models": []})

    async def echo_body(req: web.Request) -> web.Response:
        await record(req)
        body = await req.read()
        return web.Response(body=body, content_type=req.content_type or "text/plain")

    async def sse(req: web.Request) -> web.StreamResponse:
        await record(req)
        resp = web.StreamResponse()
        await resp.prepare(req)
        for i in range(3):
            await resp.write(f"data: chunk-{i}\n\n".encode())
            await asyncio.sleep(0.01)
        await resp.write_eof()
        return resp

    async def redirect(req: web.Request) -> web.Response:
        sock = req.transport.get_extra_info("sockname")
        host, port = sock[0], sock[1]
        return web.Response(
            status=302, headers={"Location": f"http://{host}:{port}/somewhere"}
        )

    async def set_cookie(req: web.Request) -> web.Response:
        resp = web.Response(text="ok")
        resp.headers.add("Set-Cookie", "token=abc123; Path=/")
        resp.headers.add("Set-Cookie", "theme=dark; Path=/")
        resp.headers.add("Set-Cookie", "owu_remote_session=discard; Path=/")
        resp.headers.add("Set-Cookie", "owu_remote_flow=discard; Path=/")
        return resp

    async def ws_echo(req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(req)
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                await ws.send_str(msg.data)
            elif msg.type == web.WSMsgType.BINARY:
                await ws.send_bytes(msg.data)
            elif msg.type == web.WSMsgType.CLOSE:
                break
        return ws

    app.add_routes(
        [
            web.get("/", home),
            web.get("/api/v1/models", models),
            web.post("/api/chat/completions", echo_body),
            web.get("/sse", sse),
            web.get("/redirect", redirect),
            web.get("/set-cookie", set_cookie),
            web.get("/ws/echo", ws_echo),
            web.route("*", "/{tail:.*}", home),
        ]
    )
    return app


async def start_gateway(cfg: Config, store: Store):
    app = create_app(cfg, store)
    server = TestServer(app)
    await server.start_server()
    client = TestClient(server)
    await client.start_server()
    return client


async def enroll_passkey(client: TestClient, va, token: str, label: str = "phone"):
    r = await client.post(
        "/__owu_remote/enroll/options",
        json={"token": token, "label": label},
        headers=ORIGIN_HEADERS,
    )
    body = await r.json()
    cred = va.create(body["options"])
    r = await client.post(
        "/__owu_remote/enroll/verify",
        json={"flow": body["flow"], "credential": cred, "token": token, "label": label},
        headers=ORIGIN_HEADERS,
    )
    return r, cred


async def login(client: TestClient, va, credential_b64: str | None = None):
    r = await client.post(
        "/__owu_remote/auth/options", json={}, headers=ORIGIN_HEADERS
    )
    body = await r.json()
    record = va.get_by_id(credential_b64) if credential_b64 else None
    assertion = va.get(body["options"], record)
    r = await client.post(
        "/__owu_remote/auth/verify",
        json={"flow": body["flow"], "credential": assertion},
        headers=ORIGIN_HEADERS,
    )
    return r


def inject_session(client: TestClient, store: Store, cfg: Config) -> None:
    import secrets

    token = secrets.token_urlsafe(32)
    store.create_session(token, cfg.session_ttl)
    client.session.cookie_jar.update_cookies({"owu_remote_session": token})


def fresh_state_dir() -> str:
    return tempfile.mkdtemp(prefix="owu-test-")


class GatewayIsolatedTest(unittest.IsolatedAsyncioTestCase):
    """Base: recording upstream + configured gateway with a fresh store."""

    async def asyncSetUp(self):
        self.recorder = Recorder()
        self.upstream = TestServer(build_upstream(self.recorder))
        await self.upstream.start_server()
        upstream_url = str(self.upstream.make_url("/")).rstrip("/")
        self.state_dir = fresh_state_dir()
        self.cfg = make_config(upstream_url, self.state_dir)
        self.store = Store(self.cfg.state_dir)
        self.client = await start_gateway(self.cfg, self.store)
        self.va = VirtualAuthenticator(
            rp_id=PUBLIC_HOST, origin=ORIGIN, require_uv=True
        )

    async def asyncTearDown(self):
        await self.client.close()
        await self.upstream.close()
        self.store.close()

    async def enroll(self, token: str, label: str = "phone"):
        return await enroll_passkey(self.client, self.va, token, label)

    async def enroll_new(self, label: str = "phone"):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        return await self.enroll(token, label)

    async def login(self, credential_b64: str | None = None):
        return await login(self.client, self.va, credential_b64)
