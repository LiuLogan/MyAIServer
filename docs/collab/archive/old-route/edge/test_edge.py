#!/usr/bin/env python3
"""Isolated tests for edge/serve.py.

Uses only ephemeral loopback ports and an in-process fake upstream.
Never contacts real services or fixed ports 18080/18083/18087/18088/18089/18443.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import socket
import sys
import tempfile
import time
from pathlib import Path

import aiohttp
from aiohttp import FormData, WSMsgType, WSServerHandshakeError, web
from multidict import CIMultiDict
from yarl import URL

sys.path.insert(0, str(Path(__file__).resolve().parent))
import serve  # noqa: E402

PUBLIC_ORIGIN = "https://public.example.test"
PUBLIC_HOST = "public.example.test"
FORBIDDEN_PORTS = {18080, 18083, 18087, 18088, 18089, 18443}
RESULTS: list[tuple[str, bool]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail else ""))


def free_port() -> int:
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port not in FORBIDDEN_PORTS:
            return port


def build_fake_upstream(fake_port: int) -> web.Application:
    app = web.Application()

    def untrusted_headers(request: web.Request) -> dict[str, str]:
        found: dict[str, str] = {}
        for key, value in request.headers.items():
            lk = key.lower()
            if lk.startswith(("x-forwarded-", "x-auth-", "x-remote-", "tailscale-")) or lk in {
                "forwarded", "x-real-ip", "remote-user", "x-original-url", "x-rewrite-url",
                "x-user-email", "x-user-name",
            }:
                found[key] = value
        return found

    async def echo_payload(request: web.Request) -> dict:
        body = await request.read()
        return {
            "method": request.method,
            "path": request.path,
            "query": request.query_string,
            "host": request.headers.get("Host"),
            "origin": request.headers.get("Origin"),
            "referer": request.headers.get("Referer"),
            "cookie": request.headers.get("Cookie"),
            "forwarded": untrusted_headers(request),
            "content_type": request.headers.get("Content-Type"),
            "body_len": len(body),
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "contains_marker": b"edge-upload-test" in body,
        }

    async def health(request: web.Request) -> web.Response:
        return web.json_response({"status": True, "fake": True})

    async def ready(request: web.Request) -> web.Response:
        return web.json_response({"status": True})

    async def config(request: web.Request) -> web.Response:
        return web.json_response({
            "status": True,
            "name": "LocalGPT (Open WebUI)",
            "version": "0.14.3",
            "features": {"auth": True},
        })

    async def manifest(request: web.Request) -> web.Response:
        return web.json_response({"name": "LocalGPT"})

    async def opensearch(request: web.Request) -> web.Response:
        return web.Response(text="<OpenSearchDescription/>", content_type="application/xml")

    async def echo(request: web.Request) -> web.Response:
        return web.json_response(await echo_payload(request))

    async def cookies(request: web.Request) -> web.Response:
        resp = web.Response(status=302, headers={"Location": f"http://127.0.0.1:{fake_port}/after-login"})
        resp.headers.add("Set-Cookie", "edge_a=1; Path=/")
        resp.headers.add("Set-Cookie", "edge_b=2; HttpOnly; Path=/")
        return resp

    async def stream(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
        await resp.prepare(request)
        for i in range(3):
            await resp.write(f"data: {i}\n\n".encode())
            await asyncio.sleep(0.2)
        await resp.write_eof()
        return resp

    async def ws_handler(request: web.Request) -> web.StreamResponse:
        if request.headers.get("Upgrade", "").strip().lower() != "websocket":
            return web.Response(text='0{"sid":"fake-poll"}', content_type="text/plain")
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        meta = {
            "sid": "fake",
            "host": request.headers.get("Host"),
            "origin": request.headers.get("Origin"),
            "referer": request.headers.get("Referer"),
            "cookie": request.headers.get("Cookie"),
            "forwarded": untrusted_headers(request),
        }
        await ws.send_str("0" + json.dumps(meta))
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                if msg.data == "bye":
                    await ws.close(code=1000)
                    break
                await ws.send_str("echo:" + msg.data)
            elif msg.type == WSMsgType.BINARY:
                await ws.send_bytes(b"echo:" + msg.data)
        return ws

    async def marker(request: web.Request) -> web.Response:
        return web.json_response({"route": "backend", "method": request.method, "path": request.path, "query": request.query_string})

    app.router.add_get("/health", health)
    app.router.add_get("/health/db", health)
    app.router.add_get("/ready", ready)
    app.router.add_get("/manifest.json", manifest)
    app.router.add_get("/opensearch.xml", opensearch)
    app.router.add_get("/api/config", config)
    app.router.add_get("/api/cookies", cookies)
    app.router.add_get("/api/stream", stream)
    app.router.add_route("*", "/api/echo", echo)
    app.router.add_get("/ws/socket.io/", ws_handler)
    app.router.add_get("/ws/socket.io", ws_handler)
    for prefix in ("/api", "/oauth", "/openai", "/ollama", "/cache", "/ws"):
        app.router.add_route("*", prefix, marker)
        app.router.add_route("*", prefix + "/", marker)
        app.router.add_route("*", prefix + "/{tail:.*}", marker)
    return app


async def main() -> int:
    check(
        "fixed constants",
        serve.BIND_HOST == "127.0.0.1"
        and serve.UPSTREAM_HOST == "127.0.0.1"
        and serve.LISTEN_PORT == 18089
        and serve.UPSTREAM_PORT == 18080,
    )

    ns = serve.parse_args(["--dist", "/opt/localgpt-ui/current/build", "--public-origin", PUBLIC_ORIGIN])
    check(
        "CLI valid form --dist/--public-origin",
        ns.dist == "/opt/localgpt-ui/current/build" and ns.public_origin == PUBLIC_ORIGIN,
    )
    rejected = 0
    for bad_args in (
        ["--dist", "x", "--public-origin", PUBLIC_ORIGIN, "--live"],
        ["--dist", "x", "--public-origin", PUBLIC_ORIGIN, "--port", "1234"],
        ["--dist", "x", "--public-origin", PUBLIC_ORIGIN, "--upstream", "http://127.0.0.1:1"],
        ["--dist", "x"],
        ["--public-origin", PUBLIC_ORIGIN],
    ):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                serve.parse_args(bad_args)
        except SystemExit as exc:
            if exc.code != 0:
                rejected += 1
    check("CLI rejects extra/missing args", rejected == 5)

    bad_origins = (
        "http://public.example.test",
        "https://public.example.test/path",
        "https://user@public.example.test",
        "https://public.example.test?x=1",
        "https://public.example.test#x",
        "https://",
        "https://public.example.test:443/path",
    )
    for bad_origin in bad_origins:
        try:
            serve.normalize_public_origin(bad_origin)
            ok = False
        except ValueError:
            ok = True
        check(f"reject public origin {bad_origin!r}", ok)

    with tempfile.TemporaryDirectory() as tmp:
        dist = Path(tmp)
        (dist / "static").mkdir()
        (dist / "_app" / "immutable").mkdir(parents=True)
        index_bytes = b"<!doctype html><html><body>LocalGPT fake build</body></html>"
        favicon_bytes = b"\x89PNG\r\n\x1a\nfake-favicon-bytes"
        app_js = b"console.log('ok');"
        (dist / "index.html").write_bytes(index_bytes)
        (dist / "static" / "favicon.png").write_bytes(favicon_bytes)
        (dist / "_app" / "immutable" / "app.js").write_bytes(app_js)

        with contextlib.redirect_stderr(io.StringIO()):
            bad_rc = serve.main(["--dist", str(dist), "--public-origin", "http://public.example.test"])
        check("main rejects non-https origin before binding", bad_rc == 2)

        fake_port = free_port()
        edge_port = free_port()
        while edge_port == fake_port:
            edge_port = free_port()
        base = f"http://127.0.0.1:{edge_port}"
        fake_origin = f"http://127.0.0.1:{fake_port}"
        local_origin = f"http://127.0.0.1:{edge_port}"

        fake_app = build_fake_upstream(fake_port)
        edge_app = serve.build_app(dist, PUBLIC_ORIGIN, listen_port=edge_port, upstream_port=fake_port)

        fake_runner = web.AppRunner(fake_app, access_log=None)
        edge_runner = web.AppRunner(edge_app, access_log=None)
        await fake_runner.setup()
        await edge_runner.setup()
        fake_site = web.TCPSite(fake_runner, "127.0.0.1", fake_port)
        edge_site = web.TCPSite(edge_runner, "127.0.0.1", edge_port)
        try:
            await fake_site.start()
            await edge_site.start()

            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=False, cookie_jar=aiohttp.CookieJar(unsafe=False)) as client:
                def req(method: str, path: str, *, host: str | None = PUBLIC_HOST, origin: str | None = None,
                        extra=None, data=None, allow_redirects: bool = False):
                    headers = CIMultiDict()
                    if host is not None:
                        headers.add("Host", host)
                    if origin is not None:
                        headers.add("Origin", origin)
                    if extra:
                        pairs = extra.items() if isinstance(extra, dict) else extra
                        for key, value in pairs:
                            headers.add(key, value)
                    return client.request(
                        method,
                        base + path,
                        headers=headers,
                        data=data,
                        allow_redirects=allow_redirects,
                        skip_auto_headers={"Host"},
                    )

                # Static + SPA fallback
                async with req("GET", "/") as r:
                    body = await r.read()
                    check("GET / homepage", r.status == 200 and body == index_bytes and r.headers.get("Cache-Control") == "no-cache")
                for path in ("/auth", "/c/session-abc-123", "/c/session-abc-123?tab=1", "/some/deep/link"):
                    async with req("GET", path) as r:
                        body = await r.read()
                        check(f"SPA route {path}", r.status == 200 and body == index_bytes, f"status={r.status}")
                async with req("GET", "/static/favicon.png") as r:
                    body = await r.read()
                    check("brand icon /static/favicon.png", r.status == 200 and body == favicon_bytes and r.headers.get("Content-Type") == "image/png")
                async with req("GET", "/_app/immutable/app.js") as r:
                    body = await r.read()
                    check("immutable js mime", r.status == 200 and body == app_js and "javascript" in (r.headers.get("Content-Type") or "").lower(), r.headers.get("Content-Type", ""))
                for path in ("/static/nope.js", "/_app/immutable/nope.js", "/assets/nope.png", "/missing.js", "/static", "/static/"):
                    async with req("GET", path) as r:
                        body = await r.read()
                        check(f"missing asset 404 {path}", r.status == 404 and body != index_bytes, f"status={r.status}")
                for path in (
                    "/static/%2e%2e/%2e%2e/index.html",
                    "/static/..%2findex.html",
                    "/%2e%2e/static/favicon.png",
                    "/static/%5c..%5cindex.html",
                    "//evil.example/",
                    "/static/favicon.png%00.txt",
                ):
                    async with client.get(
                        URL(base + path, encoded=True),
                        headers={"Host": PUBLIC_HOST},
                        skip_auto_headers={"Host"},
                        allow_redirects=False,
                    ) as r:
                        body = await r.read()
                        check(f"path guard {path}", r.status in (400, 404) and body != index_bytes, f"status={r.status}")
                for method, path in (("POST", "/auth"), ("POST", "/not-api"), ("DELETE", "/c/session-abc-123")):
                    async with req(method, path, origin=PUBLIC_ORIGIN, data=b"x" if method == "POST" else None) as r:
                        check(f"non-GET static rejected {method} {path}", r.status == 405, f"status={r.status}")

                # Known backend paths
                async with req("GET", "/health") as r:
                    data = await r.json()
                    check("backend /health", r.status == 200 and data.get("fake") is True)
                for path in ("/health/db", "/ready", "/manifest.json", "/opensearch.xml", "/oauth/login", "/openai/models", "/ollama/api/tags", "/cache/demo.txt", "/api/v1/auths/"):
                    async with req("GET", path) as r:
                        await r.read()
                        check(f"backend path {path}", r.status == 200, f"status={r.status}")
                for path in ("/api", "/api/"):
                    async with req("GET", path) as r:
                        data = await r.json()
                        check(f"backend exact path {path}", r.status == 200 and data.get("route") == "backend" and data.get("path") == path)
                async with req("GET", "/api/config", origin=PUBLIC_ORIGIN) as r:
                    data = await r.json()
                    check("backend /api/config with Origin", r.status == 200 and data.get("version") == "0.14.3" and data.get("name") == "LocalGPT (Open WebUI)")
                async with req("GET", "/ws/socket.io/?EIO=4&transport=polling&t=edge-test", origin=PUBLIC_ORIGIN) as r:
                    body = await r.read()
                    check("socket.io polling handshake", r.status == 200 and b"fake-poll" in body, f"status={r.status}")

                # Host / Origin enforcement
                async with req("GET", "/health", host="evil.example") as r:
                    check("bad Host rejected", r.status == 403, f"status={r.status}")
                async with req("GET", "/health", host=f"127.0.0.1:{edge_port}") as r:
                    check("loopback Host rejected (exact public Host only)", r.status == 403, f"status={r.status}")
                async with req("GET", "/health", host=f"{PUBLIC_HOST}:443") as r:
                    check("Host with extra default port rejected", r.status == 403, f"status={r.status}")
                async with req("GET", "/health", host="evil.example", extra={"X-Forwarded-Host": PUBLIC_HOST}) as r:
                    check("spoofed X-Forwarded-Host cannot bypass Host", r.status == 403, f"status={r.status}")
                for origin in (
                    "https://evil.example",
                    "http://public.example.test",
                    "https://public.example.test.evil.example",
                    "null",
                    f"http://127.0.0.1:{fake_port}",
                    f"http://127.0.0.1:{edge_port}/",
                ):
                    async with req("GET", "/api/config", origin=origin) as r:
                        check(f"bad Origin rejected {origin!r}", r.status == 403, f"status={r.status}")
                async with req("GET", "/api/config", extra=[("Origin", PUBLIC_ORIGIN), ("Origin", "https://evil.example")]) as r:
                    check("multiple Origins rejected", r.status == 403, f"status={r.status}")
                async with req("GET", "/api/config") as r:
                    check("Origin-less normal GET allowed", r.status == 200, f"status={r.status}")
                async with req("GET", "/api/config", origin=PUBLIC_ORIGIN) as r:
                    check("public Origin allowed", r.status == 200, f"status={r.status}")
                async with req("GET", "/api/config", origin=local_origin) as r:
                    check("local listener Origin allowed", r.status == 200, f"status={r.status}")
                async with req("GET", "/api/config", origin=f"http://localhost:{edge_port}") as r:
                    check("localhost listener Origin allowed", r.status == 200, f"status={r.status}")
                async with req("POST", "/api/echo", data=b"no-origin") as r:
                    check("no-Origin POST rejected", r.status == 403, f"status={r.status}")
                async with req("POST", "/api/echo", origin="https://evil.example", data=b"x") as r:
                    check("cross-origin POST rejected", r.status == 403, f"status={r.status}")
                async with req("GET", "/auth", extra={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}) as r:
                    check("top-level navigation allowed", r.status == 200, f"status={r.status}")
                async with req("GET", "/api/config", extra={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"}) as r:
                    check("cross-site non-navigation rejected", r.status == 403, f"status={r.status}")

                # Forwarded headers are stripped; Host/Origin/referer rewritten to fixed upstream
                spoof = [
                    ("Referer", PUBLIC_ORIGIN + "/c/session-abc-123"),
                    ("Cookie", "probe=ok"),
                    ("Forwarded", "for=1.2.3.4;proto=http;host=evil.example"),
                    ("X-Forwarded-For", "1.2.3.4"),
                    ("X-Forwarded-Host", "evil.example"),
                    ("X-Forwarded-Proto", "http"),
                    ("X-Forwarded-Port", "443"),
                    ("X-Real-IP", "1.2.3.4"),
                    ("X-Auth-User", "root"),
                    ("X-Remote-User", "root"),
                    ("Tailscale-User-Login", "evil@example.test"),
                    ("X-Original-URL", "/admin"),
                    ("X-Rewrite-URL", "/admin"),
                    ("X-User-Email", "evil@example.test"),
                ]
                async with req("GET", "/api/echo", origin=PUBLIC_ORIGIN, extra=spoof) as r:
                    data = await r.json()
                    check("upstream Host rewritten to fixed backend", data.get("host") == f"127.0.0.1:{fake_port}", str(data.get("host")))
                    check("upstream Origin rewritten to fixed backend", data.get("origin") == fake_origin, str(data.get("origin")))
                    check("upstream Referer rewritten", data.get("referer") == fake_origin + "/c/session-abc-123", str(data.get("referer")))
                    check("Cookie passed through unchanged", data.get("cookie") == "probe=ok", str(data.get("cookie")))
                    check("untrusted forwarding headers stripped", data.get("forwarded") == {}, str(data.get("forwarded")))

                # POST body + multipart upload
                async with req("POST", "/api/echo", origin=PUBLIC_ORIGIN, data=b"edge-body") as r:
                    data = await r.json()
                    check(
                        "POST body proxied",
                        r.status == 200 and data.get("method") == "POST" and data.get("path") == "/api/echo"
                        and data.get("body_sha256") == hashlib.sha256(b"edge-body").hexdigest(),
                    )
                upload_payload = b"edge-upload-test\n" * 4096
                form = FormData()
                form.add_field("file", upload_payload, filename="probe.txt", content_type="text/plain")
                async with req("POST", "/api/echo", origin=PUBLIC_ORIGIN, data=form) as r:
                    data = await r.json()
                    check(
                        "multipart upload proxied intact",
                        r.status == 200 and str(data.get("content_type", "")).startswith("multipart/form-data")
                        and data.get("contains_marker") is True and data.get("body_len", 0) > len(upload_payload),
                        f"body_len={data.get('body_len')}",
                    )

                # Streaming (SSE-like chunks) remains unbuffered
                t0 = time.monotonic()
                first_at = None
                chunks = []
                async with req("GET", "/api/stream") as r:
                    stream_ok = r.status == 200 and (r.headers.get("Content-Type") or "").startswith("text/event-stream")
                    async for chunk in r.content.iter_any():
                        if first_at is None:
                            first_at = time.monotonic() - t0
                        chunks.append(chunk)
                total_at = time.monotonic() - t0
                expected_stream = b"data: 0\n\ndata: 1\n\ndata: 2\n\n"
                check(
                    "streaming response chunked/unbuffered",
                    stream_ok and b"".join(chunks) == expected_stream and first_at is not None and (total_at - first_at) >= 0.2,
                    f"first={first_at:.2f}s total={total_at:.2f}s" if first_at is not None else "no first chunk",
                )

                # Multiple Set-Cookie preserved and absolute upstream Location rewritten
                async with aiohttp.ClientSession(timeout=timeout, trust_env=False, cookie_jar=aiohttp.DummyCookieJar()) as cookie_client:
                    headers = CIMultiDict([("Host", PUBLIC_HOST)])
                    async with cookie_client.get(base + "/api/cookies", headers=headers, skip_auto_headers={"Host"}, allow_redirects=False) as r:
                        sc = r.headers.getall("Set-Cookie", [])
                        names = sorted(c.split("=", 1)[0].strip() for c in sc)
                        check(
                            "Set-Cookie headers preserved + Location rewritten",
                            r.status == 302 and names == ["edge_a", "edge_b"] and r.headers.get("Location") == "/after-login",
                            f"status={r.status} cookies={len(sc)} location={r.headers.get('Location')}",
                        )

                # WS: gateway-style local Origin (gateway rewrites WS Origin to upstream base), Host public
                ws_url = f"ws://127.0.0.1:{edge_port}/ws/socket.io/?EIO=4&transport=websocket&t=edge-test"
                ws_headers = {
                    "Host": PUBLIC_HOST,
                    "Origin": local_origin,
                    "Cookie": "probe=ok",
                    "Referer": PUBLIC_ORIGIN + "/c/session-abc-123",
                    "X-Forwarded-Host": "evil.example",
                    "X-Forwarded-Proto": "http",
                }
                async with client.ws_connect(ws_url, headers=ws_headers, autoping=True, max_msg_size=0) as ws:
                    first = await asyncio.wait_for(ws.receive(), timeout=5)
                    meta = {}
                    if first.type == WSMsgType.TEXT and first.data.startswith("0"):
                        meta = json.loads(first.data[1:])
                    check("WS gateway-style local Origin handshake", first.type == WSMsgType.TEXT and meta.get("sid") == "fake")
                    check("WS upstream Host/Origin rewritten", meta.get("host") == f"127.0.0.1:{fake_port}" and meta.get("origin") == fake_origin, f"{meta.get('host')} / {meta.get('origin')}")
                    check("WS forwarding headers stripped + cookie passed", meta.get("forwarded") == {} and meta.get("cookie") == "probe=ok", f"fwd={meta.get('forwarded')}")
                    await ws.send_str("hello")
                    reply = await asyncio.wait_for(ws.receive(), timeout=5)
                    check("WS text bidirectional", reply.type == WSMsgType.TEXT and reply.data == "echo:hello")
                    await ws.send_bytes(b"bin")
                    reply = await asyncio.wait_for(ws.receive(), timeout=5)
                    check("WS binary bidirectional", reply.type == WSMsgType.BINARY and reply.data == b"echo:bin")

                async with client.ws_connect(ws_url, headers={"Host": PUBLIC_HOST, "Origin": PUBLIC_ORIGIN}, autoping=True) as ws:
                    first = await asyncio.wait_for(ws.receive(), timeout=5)
                    check("WS public Origin handshake", first.type == WSMsgType.TEXT and first.data.startswith("0"))
                for label, headers in (
                    ("bad Origin", {"Host": PUBLIC_HOST, "Origin": "https://evil.example"}),
                    ("missing Origin", {"Host": PUBLIC_HOST}),
                    ("bad Host", {"Host": "evil.example", "Origin": PUBLIC_ORIGIN}),
                ):
                    try:
                        async with client.ws_connect(ws_url, headers=headers, autoping=True):
                            check(f"WS {label} rejected", False, "connected")
                    except WSServerHandshakeError as exc:
                        check(f"WS {label} rejected", exc.status == 403, f"status={exc.status}")

                async with aiohttp.ClientSession(timeout=timeout, trust_env=False, cookie_jar=aiohttp.CookieJar(unsafe=False)) as other:
                    async with other.get(base + "/api/config", headers={"Host": PUBLIC_HOST}, skip_auto_headers={"Host"}) as r:
                        check("independent cookie context", r.status == 200 and len(other.cookie_jar) == 0)
        finally:
            with contextlib.suppress(Exception):
                await edge_runner.cleanup()
            with contextlib.suppress(Exception):
                await fake_runner.cleanup()

    failed = [name for name, ok in RESULTS if not ok]
    print(f"SUMMARY pass={len(RESULTS) - len(failed)} fail={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))