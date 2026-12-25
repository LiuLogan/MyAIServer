"""Shared helpers for the C3 offline extra-test suite.

Only used by ``test_*_extra.py``; this module is intentionally *not* named to
match the unittest discovery pattern, so it is never collected as a test case.

Nothing here mutates production state: upstreams are ephemeral aiohttp
TestServer apps and the gateway state dir is a per-test temp directory owned by
the Harness.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from aiohttp import web
from aiohttp.test_utils import TestServer

from harness import Harness, PUBLIC_ORIGIN, SELF  # noqa: E402
from va import VirtualAuthenticator  # noqa: E402


async def enroll_and_login(harness: Harness) -> tuple[VirtualAuthenticator, str]:
    """Run the enroll -> login ceremony on an existing Harness.

    Returns the virtual authenticator and the plaintext session token issued
    by the gateway. Mirrors ``BaseGatewayTest.enroll_and_login`` without
    subclassing it, so extra tests can drive their own Harness instances.
    """
    va = VirtualAuthenticator(rp_id=harness.cfg.rp_id, origin=PUBLIC_ORIGIN)
    token = harness.new_enroll_token()
    r = await harness.post(f"{SELF}/enroll/options", {"token": token, "label": "x"})
    assert r.status == 200, f"enroll/options -> {r.status}"
    data = await r.json()
    cred = va.register(data["options"])
    ev = await harness.post(
        f"{SELF}/enroll/verify",
        {"flow": data["flow"], "credential": cred, "token": token, "label": "x"},
    )
    assert ev.status == 200, f"enroll/verify -> {ev.status}"
    r, _ = await harness.login(va)
    assert r.status == 200, f"login -> {r.status}"
    session = Harness.session_token(r)
    assert session, "no session cookie issued"
    return va, session


def make_extra_upstream(recorder: Optional[dict[str, Any]] = None) -> web.Application:
    """Mock upstream with body recording, status passthrough, HEAD and slow routes.

    ``recorder`` (shared dict) is filled by the ``/record`` handler with the
    last method/path/body it saw; tests read it to prove the gateway did or
    did not forward a request/body.
    """
    recorder = recorder if recorder is not None else {}
    app = web.Application()

    async def record(req: web.Request) -> web.Response:
        body = await req.read()
        recorder["method"] = req.method
        recorder["path"] = req.path_qs
        recorder["body"] = body
        recorder["body_len"] = len(body)
        return web.json_response({"ok": True, "body_len": len(body)})

    async def status500(_req: web.Request) -> web.Response:
        return web.Response(status=500, text="boom-500", content_type="text/plain")

    async def status204(_req: web.Request) -> web.Response:
        return web.Response(status=204)

    async def head(req: web.Request) -> web.Response:
        return web.Response(
            status=200, headers={"X-Up-Head": "present", "Content-Type": "text/plain"}
        )

    async def slow(_req: web.Request) -> web.Response:
        # Delay the first response byte; the gateway must turn this into 504.
        await asyncio.sleep(1.3)
        return web.json_response({"ok": True})

    async def ws_upstream_close(req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(req)
        await ws.send_str("bye-from-upstream")
        await asyncio.sleep(0.1)
        await ws.close(code=1001, message=b"upstream-close")
        return ws

    app.add_routes(
        [
            web.post("/record", record),
            web.put("/record", record),
            web.get("/status500", status500),
            web.get("/status204", status204),
            # aiohttp's GET route answers HEAD automatically; do not register a
            # second explicit HEAD route (that raises "method HEAD already registered").
            web.get("/head", head),
            web.get("/slow", slow),
            web.get("/ws-close", ws_upstream_close),
        ]
    )
    return app


async def start_extra_upstream(recorder: Optional[dict[str, Any]] = None) -> TestServer:
    """Start an ephemeral TestServer running :func:`make_extra_upstream`."""
    server = TestServer(make_extra_upstream(recorder))
    await server.start_server()
    return server
