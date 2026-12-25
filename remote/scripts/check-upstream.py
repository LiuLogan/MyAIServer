"""Check the actual local WebUI through an isolated gateway without signing in.

Run in WSL with /opt/owu-remote/venv/bin/python remote/scripts/check-upstream.py
or add --installed to import the deployed gateway package. Neither mode uses
the deployed gateway's database, configuration, browser cookies or credentials.
"""

import argparse
import asyncio
import json
import logging
import secrets
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

HOST = "owu-probe.example.invalid"
ORIGIN = "https://" + HOST
UPSTREAM = "http://127.0.0.1:18080"
SOCKET = "/ws/socket.io/?EIO=4&transport="


def check(name, ok):
    if not ok:
        raise RuntimeError(name)
    print("PASS", name)


def open_packet(payload):
    if not payload.startswith("0"):
        return {}
    return json.loads(payload[1:])


async def probe(server, client, headers):
    def get(path, **extra):
        return client.get(server.make_url(path), headers={**headers, **extra},
                          allow_redirects=False)

    def ws(**params):
        return client.ws_connect(server.make_url(SOCKET + "websocket"),
                                 params=params, headers=headers)

    async with get("/health") as response:
        check("webui-health", response.status == 200 and
              (await response.json()).get("status") is True)
    async with get("/") as response:
        check("webui-html", response.status == 200 and
              b"<!doctype html" in (await response.read()).lower())
    async with get("/static/favicon.png") as response:
        check("webui-static", response.status == 200 and
              (await response.read()).startswith(b"\x89PNG\r\n\x1a\n"))
    async with get("/api/config") as response:
        check("webui-auth-enabled", response.status == 200 and
              (await response.json()).get("features", {}).get("auth") is True)

    async with get(SOCKET + "polling", Origin="https://wrong.example.invalid") as response:
        check("reject-wrong-origin", response.status == 403)
    # Only Engine.IO transport frames, no Socket.IO login or application events.
    async with ws() as stream:
        packet = open_packet(await stream.receive_str(timeout=5))
        check("websocket-open", bool(packet.get("sid")))
    async with get(SOCKET + "polling") as response:
        packet = open_packet(await response.text()) if response.status == 200 else {}
        check("polling-open", bool(packet.get("sid")) and
              "websocket" in packet.get("upgrades", []))
    async with ws(sid=packet["sid"]) as stream:
        await stream.send_str("2probe")
        check("polling-websocket-upgrade", await stream.receive_str(timeout=5) == "3probe")
        await stream.send_str("5")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed", action="store_true")
    args = parser.parse_args()
    package = (Path("/opt/owu-remote/app") if args.installed else
               Path(__file__).resolve().parents[1] / "gateway")
    if not (package / "owu_remote" / "app.py").is_file():
        raise FileNotFoundError
    sys.path.insert(0, str(package))
    from owu_remote.app import SESSION_COOKIE, create_app
    from owu_remote.config import Config
    from owu_remote.store import Store

    with tempfile.TemporaryDirectory(prefix="owu-link-") as directory:
        cfg = Config.from_env({"OWU_REMOTE_STATE_DIR": directory,
                               "OWU_REMOTE_PUBLIC_ORIGIN": ORIGIN,
                               "OWU_REMOTE_UPSTREAM": UPSTREAM})
        with closing(Store(directory)) as store:
            token = secrets.token_urlsafe(32)
            store.create_session(token, 120)
            headers = {"Host": HOST, "Origin": ORIGIN, "Cookie": f"{SESSION_COOKIE}={token}"}
            async with TestServer(create_app(cfg, store), host="127.0.0.1") as server:
                async with aiohttp.ClientSession(
                    cookie_jar=aiohttp.DummyCookieJar(),
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as client:
                    await asyncio.wait_for(probe(server, client, headers), timeout=40)


if __name__ == "__main__":
    # Never include query strings, session IDs, response bodies or cookies in output.
    sys.dont_write_bytecode = True
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except Exception as exc:
        print("FAIL", type(exc).__name__, getattr(exc, "status", ""))
        sys.exit(1)
    print("LOCAL_UPSTREAM_OK")
