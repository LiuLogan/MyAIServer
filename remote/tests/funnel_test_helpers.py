"""Offline helpers for the Funnel/trust-proxy black-box tests.

Builds a recording mock upstream (HTTP echo + cookie setter + WS echo) on an
ephemeral TestServer port. Nothing here touches production state or real network.
"""

from __future__ import annotations

from typing import Any, Optional

from aiohttp import web

EVIL_HOST = "evil.example"


def make_recording_upstream() -> tuple[web.Application, dict[str, Any]]:
    """Return (app, recorder).

    recorder["requests"]: list of dicts with method/path/headers/body for every
    proxied HTTP request that reached the upstream.
    recorder["ws_handshake"]: headers dict captured on the upstream WS
    handshake (None if no WS reached the upstream).
    """
    recorder: dict[str, Any] = {"requests": [], "ws_handshake": None}

    def _record(req: web.Request) -> None:
        recorder["requests"].append(
            {
                "method": req.method,
                "path": req.path_qs,
                "headers": dict(req.headers),
            }
        )

    async def echo(req: web.Request) -> web.Response:
        body = await req.read()
        _record(req)
        return web.json_response(
            {
                "method": req.method,
                "path": req.path_qs,
                "headers": dict(req.headers),
                "body": body.decode("utf-8", "replace"),
            }
        )

    async def set_cookies(req: web.Request) -> web.Response:
        _record(req)
        resp = web.Response(text="ok")
        # Ordinary upstream cookies that must pass through (hardened).
        resp.headers.add("Set-Cookie", "session=abc123; Path=/")
        resp.headers.add("Set-Cookie", "theme=dark; HttpOnly")
        # Attacker/upstream attempts to clobber the gateway reserved cookies;
        # the gateway must drop these names on the way back.
        resp.headers.add("Set-Cookie", "owu_remote_session=attacker; Path=/")
        resp.headers.add("Set-Cookie", "owu_remote_flow=attacker; Path=/")
        return resp

    async def ws_echo(req: web.Request) -> web.WebSocketResponse:
        recorder["ws_handshake"] = dict(req.headers)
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

    app = web.Application()
    app.add_routes(
        [
            web.get("/echo", echo),
            web.post("/echo", echo),
            web.get("/cookies", set_cookies),
            web.get("/ws", ws_echo),
        ]
    )
    return app, recorder


def header(headers: dict[str, str], name: str) -> Optional[str]:
    """Case-insensitive header lookup on a plain dict."""
    lower = name.lower()
    for key, value in headers.items():
        if key.lower() == lower:
            return value
    return None


def cookie_pairs(cookie_header: Optional[str]) -> dict[str, str]:
    """Parse a Cookie header into a {name: value} dict."""
    out: dict[str, str] = {}
    if not cookie_header:
        return out
    for pair in cookie_header.split(";"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def set_cookie_names(resp: web.Response) -> list[str]:
    """Names of every Set-Cookie header on the response, in order."""
    names = []
    for raw in resp.headers.getall("Set-Cookie", []):
        names.append(raw.split("=", 1)[0].strip())
    return names
