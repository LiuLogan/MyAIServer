#!/usr/bin/env python3
"""Same-origin edge launcher for the compiled LocalGPT build.

Fixed listener : 127.0.0.1:18089
Fixed backend  : http://127.0.0.1:18080
Behind the existing authenticated remote gateway (public Host + Origin checks).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import gzip
import logging
import mimetypes
import re
import signal
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

import aiohttp
from aiohttp import WSMsgType, web
from multidict import CIMultiDict

BIND_HOST = "127.0.0.1"
UPSTREAM_HOST = "127.0.0.1"
LISTEN_PORT = 18089
UPSTREAM_PORT = 18080

PROXY_EXACT = frozenset({
    "/health",
    "/health/db",
    "/ready",
    "/manifest.json",
    "/opensearch.xml",
})
PROXY_PREFIXES = ("/api", "/ws", "/oauth", "/openai", "/ollama", "/cache", "/health")
ASSET_ROOTS = ("/static", "/_app", "/assets", "/wasm", "/pyodide", "/sql.js", "/visualizations", "/licenses")

ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
NO_ORIGIN_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

REQUEST_DROP_HEADERS = frozenset({
    "host", "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "expect",
    "forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto",
    "x-forwarded-port", "x-forwarded-server", "x-real-ip",
    "remote-user", "proxy-connection", "x-original-url", "x-rewrite-url",
    "x-user-email", "x-user-name",
    "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions",
    "sec-websocket-protocol", "sec-websocket-accept",
})
UNTRUSTED_HEADER_PREFIXES = ("x-forwarded-", "x-auth-", "x-remote-", "tailscale-")
RESPONSE_DROP_HEADERS = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
})
WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)
WIN_BAD_CHARS = set(':*?"<>|')

log = logging.getLogger("edge")


def _add_mime_types() -> None:
    for ext, ctype in (
        (".js", "text/javascript"),
        (".mjs", "text/javascript"),
        (".wasm", "application/wasm"),
        (".webp", "image/webp"),
        (".svg", "image/svg+xml"),
        (".ico", "image/x-icon"),
        (".woff", "font/woff"),
        (".woff2", "font/woff2"),
        (".ttf", "font/ttf"),
        (".otf", "font/otf"),
        (".webmanifest", "application/manifest+json"),
    ):
        mimetypes.add_type(ctype, ext)


def _connection_tokens(headers) -> set[str]:
    tokens: set[str] = set()
    for value in headers.getall("Connection", []):
        for part in value.split(","):
            part = part.strip().lower()
            if part:
                tokens.add(part)
    return tokens


def _is_ws_upgrade(request: web.Request) -> bool:
    upgrade = request.headers.get("Upgrade", "").strip().lower()
    if upgrade != "websocket":
        return False
    tokens = set()
    for value in request.headers.getall("Connection", []):
        for part in value.split(","):
            tokens.add(part.strip().lower())
    return "upgrade" in tokens


def _validate_raw_path(raw_path: str) -> tuple[str, list[str]]:
    if not raw_path.startswith("/") or raw_path.startswith("//"):
        raise ValueError("bad path")
    if "\\" in raw_path or "#" in raw_path:
        raise ValueError("bad path")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
        raise ValueError("bad path")
    raw_only = raw_path.split("?", 1)[0]
    if not raw_only:
        raw_only = "/"
    low = raw_only.lower()
    # Encoded separators/NUL are never needed by the SPA or the JSON/upload APIs.
    if "%2f" in low or "%5c" in low or "%00" in low:
        raise ValueError("bad path")
    try:
        decoded = unquote(raw_only, errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("bad path") from exc
    if not decoded.startswith("/") or decoded.startswith("//") or "\\" in decoded or "\x00" in decoded:
        raise ValueError("bad path")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in decoded):
        raise ValueError("bad path")
    segments: list[str] = []
    for segment in decoded.split("/"):
        if segment == "":
            continue
        if segment in (".", ".."):
            raise ValueError("bad path")
        segments.append(segment)
    return decoded, segments


def _is_proxy_path(decoded: str) -> bool:
    if decoded in PROXY_EXACT:
        return True
    for prefix in PROXY_PREFIXES:
        if decoded == prefix or decoded.startswith(prefix + "/"):
            return True
    return False


def _is_asset_path(decoded: str) -> bool:
    for root in ASSET_ROOTS:
        if decoded == root or decoded.startswith(root + "/"):
            return True
    return "." in decoded.rsplit("/", 1)[-1]


def normalize_public_origin(value: str) -> tuple[str, str]:
    raw = (value or "").strip()
    if not raw or any(ord(ch) < 33 or ord(ch) == 127 for ch in raw):
        raise ValueError("must be an https origin")
    try:
        parsed = urlsplit(raw)
        hostname = parsed.hostname
    except ValueError as exc:
        raise ValueError("must be an https origin") from exc
    if (
        parsed.scheme.lower() != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("must be an https origin")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("must be an https origin without path, query or fragment")
    netloc = parsed.netloc.lower()
    if (
        not netloc
        or not netloc.isascii()
        or any(ch in netloc for ch in ' /\\@?#%')
        or any(ord(ch) < 33 or ord(ch) == 127 for ch in netloc)
    ):
        raise ValueError("must be an https origin")
    return f"https://{netloc}", netloc


def _safe_static_file(dist_root: Path, segments: list[str]) -> Path | None:
    if not segments:
        return None
    for segment in segments:
        if any(ch in WIN_BAD_CHARS for ch in segment):
            return None
        if segment.endswith((" ", ".")):
            return None
        if WIN_RESERVED.fullmatch(segment):
            return None
    try:
        resolved = dist_root.joinpath(*segments).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    try:
        resolved.relative_to(dist_root)
    except ValueError:
        return None
    if not resolved.is_file():
        return None
    return resolved


def _upstream_headers(request: web.Request, upstream_origin: str, allowed_origins: frozenset[str]) -> CIMultiDict:
    drop = REQUEST_DROP_HEADERS | _connection_tokens(request.headers)
    headers = CIMultiDict()
    for key, value in request.headers.items():
        lk = key.lower()
        if lk in drop or lk.startswith(UNTRUSTED_HEADER_PREFIXES) or lk in ("origin", "referer"):
            continue
        if lk == "content-length" and request.method not in BODY_METHODS:
            continue
        headers.add(key, value)

    if request.headers.getall("Origin", []):
        headers.add("Origin", upstream_origin)

    referer = request.headers.get("Referer")
    if referer:
        for origin in allowed_origins:
            if referer == origin or referer.startswith(origin + "/") or referer.startswith(origin + "?"):
                headers.add("Referer", upstream_origin + referer[len(origin):])
                break
    return headers


def _rewrite_location(value: str, upstream_origin: str) -> str:
    if value == upstream_origin:
        return "/"
    if value.startswith(upstream_origin):
        rest = value[len(upstream_origin):]
        if rest.startswith(("/", "?", "#")):
            return rest
    return value


def _downstream_headers(upstream_response: aiohttp.ClientResponse, upstream_origin: str) -> CIMultiDict:
    drop = RESPONSE_DROP_HEADERS | _connection_tokens(upstream_response.headers)
    headers = CIMultiDict()
    for key, value in upstream_response.headers.items():
        lk = key.lower()
        if lk in drop or lk.startswith("access-control-"):
            continue
        if lk == "location":
            value = _rewrite_location(value, upstream_origin)
        headers.add(key, value)
    return headers


def _static_headers(rel_path: str) -> dict[str, str]:
    headers = {"X-Content-Type-Options": "nosniff"}
    if rel_path.endswith(".html"):
        headers["Cache-Control"] = "no-cache"
    elif "/_app/immutable/" in rel_path:
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif "/assets/fonts/" in rel_path:
        headers["Cache-Control"] = "public, max-age=604800"
    return headers


# Text assets that benefit from on-the-fly gzip over the high-latency public link.
_GZIP_TEXT_EXT = frozenset({
    ".js", ".mjs", ".css", ".html", ".svg", ".json", ".xml", ".txt", ".webmanifest",
})


def _client_accepts_gzip(request: web.Request) -> bool:
    accept = request.headers.get("Accept-Encoding", "")
    return "gzip" in accept.lower()


def _static_file_response(request: web.Request, found: Path, rel_path: str) -> web.StreamResponse:
    headers = _static_headers(rel_path)
    ext = found.suffix.lower()
    content_type = mimetypes.guess_type(str(found))[0] or "application/octet-stream"
    if ext in _GZIP_TEXT_EXT and _client_accepts_gzip(request):
        raw = found.read_bytes()
        payload = gzip.compress(raw, compresslevel=6)
        headers["Content-Type"] = content_type
        headers["Content-Encoding"] = "gzip"
        headers["Vary"] = "Accept-Encoding"
        if request.method == "HEAD":
            return web.Response(status=200, headers=headers, body=b"")
        return web.Response(status=200, headers=headers, body=payload)
    return web.FileResponse(found, headers=headers)


def _forbidden() -> web.Response:
    return web.Response(status=403, text="Forbidden")


def make_guard_middleware():
    @web.middleware
    async def guard(request: web.Request, handler):
        app = request.app
        try:
            host_values = request.headers.getall("Host", [])
            if len(host_values) != 1 or host_values[0].strip().lower() != app["public_host"]:
                return _forbidden()

            origins = request.headers.getall("Origin", [])
            if len(origins) > 1:
                return _forbidden()
            origin_ok = False
            if origins:
                if origins[0].strip().lower() not in app["allowed_origins"]:
                    return _forbidden()
                origin_ok = True

            ws_upgrade = _is_ws_upgrade(request)
            if ws_upgrade and not origin_ok:
                return _forbidden()
            if request.method not in NO_ORIGIN_METHODS and not origin_ok:
                return _forbidden()

            if request.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
                is_navigation = (
                    request.method in ("GET", "HEAD")
                    and request.headers.get("Sec-Fetch-Mode", "").strip().lower() == "navigate"
                )
                if not is_navigation:
                    return _forbidden()

            if request.method not in ALLOWED_METHODS:
                return web.Response(status=405, text="Method Not Allowed", headers={"Allow": ", ".join(sorted(ALLOWED_METHODS))})
            if ws_upgrade and request.method != "GET":
                return web.Response(status=405, text="Method Not Allowed", headers={"Allow": "GET"})

            raw_path = request.raw_path
            try:
                decoded, segments = _validate_raw_path(raw_path)
            except ValueError:
                return web.Response(status=400, text="Bad Request")

            if ws_upgrade and not (decoded == "/ws" or decoded.startswith("/ws/")):
                return web.Response(status=400, text="Bad Request")

            request["decoded_path"] = decoded
            request["segments"] = segments
            request["validated_raw_path"] = raw_path
            return await handler(request)
        except web.HTTPException:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never log request paths, queries, headers, or bodies
            log.error("request failed: %s", type(exc).__name__)
            return web.json_response({"detail": "edge error"}, status=500)

    return guard


async def _client_session(app: web.Application):
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
    # No shared upstream cookie jar and no environment proxy: every request carries
    # only the browser's own Cookie header.
    async with aiohttp.ClientSession(
        timeout=timeout,
        cookie_jar=aiohttp.DummyCookieJar(),
        auto_decompress=False,
        trust_env=False,
    ) as session:
        app["client"] = session
        yield


async def _proxy_http(request: web.Request) -> web.StreamResponse:
    app = request.app
    upstream_origin: str = app["upstream_origin"]
    upstream_url = upstream_origin + request["validated_raw_path"]
    headers = _upstream_headers(request, upstream_origin, app["allowed_origins"])
    data = request.content if request.method in BODY_METHODS else None

    response: web.StreamResponse | None = None
    try:
        async with app["client"].request(
            request.method,
            upstream_url,
            headers=headers,
            data=data,
            allow_redirects=False,
        ) as upstream:
            response = web.StreamResponse(
                status=upstream.status,
                reason=upstream.reason,
                headers=_downstream_headers(upstream, upstream_origin),
            )
            await response.prepare(request)
            if request.method != "HEAD":
                async for chunk in upstream.content.iter_chunked(64 * 1024):
                    await response.write(chunk)
            await response.write_eof()
            return response
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        if response is None or not response.prepared:
            log.warning("upstream request failed: %s", type(exc).__name__)
            return web.json_response({"detail": "upstream unavailable"}, status=502)
        return response


async def _proxy_ws(request: web.Request) -> web.StreamResponse:
    app = request.app
    upstream_origin: str = app["upstream_origin"]
    upstream_ws_url = f"ws://{UPSTREAM_HOST}:{app['upstream_port']}" + request["validated_raw_path"]
    headers = _upstream_headers(request, upstream_origin, app["allowed_origins"])

    protocols: list[str] = []
    proto_header = request.headers.get("Sec-WebSocket-Protocol")
    if proto_header:
        protocols = [p.strip() for p in proto_header.split(",") if p.strip()]

    try:
        upstream_ws = await asyncio.wait_for(
            app["client"].ws_connect(
                upstream_ws_url,
                headers=headers,
                protocols=protocols,
                autoping=True,
                autoclose=True,
                max_msg_size=0,
            ),
            timeout=10,
        )
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        log.warning("upstream ws connect failed: %s", type(exc).__name__)
        return web.json_response({"detail": "upstream unavailable"}, status=502)

    downstream_ws = web.WebSocketResponse(
        autoping=True,
        autoclose=True,
        max_msg_size=0,
        protocols=protocols,
    )
    try:
        await downstream_ws.prepare(request)
    except Exception:
        with contextlib.suppress(Exception):
            await upstream_ws.close()
        raise

    async def client_to_upstream() -> None:
        try:
            async for msg in downstream_ws:
                if msg.type == WSMsgType.TEXT:
                    await upstream_ws.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await upstream_ws.send_bytes(msg.data)
                elif msg.type == WSMsgType.ERROR:
                    break
        except (aiohttp.ClientError, ConnectionError, RuntimeError):
            pass
        finally:
            if not upstream_ws.closed:
                with contextlib.suppress(Exception):
                    await upstream_ws.close()

    async def upstream_to_client() -> None:
        try:
            async for msg in upstream_ws:
                if msg.type == WSMsgType.TEXT:
                    await downstream_ws.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await downstream_ws.send_bytes(msg.data)
                elif msg.type == WSMsgType.ERROR:
                    break
        except (aiohttp.ClientError, ConnectionError, RuntimeError):
            pass
        finally:
            if not downstream_ws.closed:
                with contextlib.suppress(Exception):
                    await downstream_ws.close()

    task_a = asyncio.create_task(client_to_upstream())
    task_b = asyncio.create_task(upstream_to_client())
    try:
        done, pending = await asyncio.wait({task_a, task_b}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in pending:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for task in done:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                task.result()
    finally:
        for ws in (downstream_ws, upstream_ws):
            if not ws.closed:
                with contextlib.suppress(Exception):
                    await ws.close()
    return downstream_ws


async def _serve_static(request: web.Request) -> web.StreamResponse:
    if request.method not in ("GET", "HEAD"):
        return web.Response(status=405, text="Method Not Allowed", headers={"Allow": "GET, HEAD"})

    app = request.app
    dist_root: Path = app["dist_root"]
    index_path: Path = app["index_path"]
    decoded: str = request["decoded_path"]
    segments: list[str] = request["segments"]

    if decoded != "/":
        found = _safe_static_file(dist_root, segments)
        if found is not None:
            rel_path = "/" + found.relative_to(dist_root).as_posix()
            return _static_file_response(request, found, rel_path)
        if _is_asset_path(decoded):
            return web.Response(status=404, text="Not Found")

    return _static_file_response(request, index_path, "/index.html")


async def _dispatch(request: web.Request) -> web.StreamResponse:
    if _is_proxy_path(request["decoded_path"]):
        if _is_ws_upgrade(request):
            return await _proxy_ws(request)
        return await _proxy_http(request)
    return await _serve_static(request)


def build_app(
    dist_root: Path,
    public_origin: str,
    *,
    listen_port: int = LISTEN_PORT,
    upstream_port: int = UPSTREAM_PORT,
) -> web.Application:
    public_origin, public_host = normalize_public_origin(public_origin)
    local_origins = frozenset({
        f"http://127.0.0.1:{listen_port}",
        f"http://localhost:{listen_port}",
    })
    allowed_origins = frozenset({public_origin}) | local_origins
    _add_mime_types()
    app = web.Application(middlewares=[make_guard_middleware()])
    app["dist_root"] = dist_root
    app["index_path"] = dist_root / "index.html"
    app["listen_port"] = listen_port
    app["public_origin"] = public_origin
    app["public_host"] = public_host
    app["upstream_port"] = upstream_port
    app["upstream_origin"] = f"http://{UPSTREAM_HOST}:{upstream_port}"
    app["allowed_hosts"] = frozenset({public_host})
    app["allowed_origins"] = allowed_origins
    app.cleanup_ctx.append(_client_session)
    app.router.add_route("*", "/{tail:.*}", _dispatch)
    return app


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LocalGPT WSL edge launcher (fixed 127.0.0.1:18089 -> 127.0.0.1:18080)")
    parser.add_argument(
        "--dist",
        required=True,
        metavar="DIR",
        help="compiled frontend build directory containing index.html",
    )
    parser.add_argument(
        "--public-origin",
        required=True,
        metavar="ORIGIN",
        help="exact https public origin used for Host and Origin validation",
    )
    return parser.parse_args(argv)


async def _run(app: web.Application, port: int = LISTEN_PORT) -> None:
    runner = web.AppRunner(app, access_log=None, handle_signals=False)
    await runner.setup()
    site = web.TCPSite(runner, BIND_HOST, port)
    stop = asyncio.Event()
    try:
        await site.start()
        print(f"edge {BIND_HOST}:{port} -> {app['upstream_origin']}", flush=True)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError):
                pass
        await stop.wait()
    finally:
        await runner.cleanup()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.CRITICAL)
    logging.getLogger("aiohttp.server").setLevel(logging.CRITICAL)

    dist = Path(args.dist).expanduser()
    try:
        dist_root = dist.resolve(strict=True)
    except OSError:
        print("dist directory not found", file=sys.stderr)
        return 2
    if not dist_root.is_dir() or not (dist_root / "index.html").is_file():
        print("dist directory has no index.html", file=sys.stderr)
        return 2

    try:
        app = build_app(dist_root, args.public_origin)
    except ValueError as exc:
        print(f"invalid --public-origin: {exc}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_run(app, LISTEN_PORT))
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        print(f"edge failed to bind {BIND_HOST}:{LISTEN_PORT}: {exc.strerror or type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())