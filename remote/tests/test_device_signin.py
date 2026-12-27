"""Local synthetic tests for owu_remote.device_signin."""

from __future__ import annotations

import asyncio
import json
import time
import unittest
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer

from owu_remote.device_signin import (
    _parse_set_cookie,
    _validate_native_cookie,
    requires_secure_native_cookies,
    sign_in,
)

PUBLIC_ORIGIN = "https://owu-test.ts.net"
PUBLIC_HOST = "owu-test.ts.net"
ACCOUNT = "user@example.com"
PASSWORD = "synthetic-password-123"

TOKEN_COOKIE = "token=header.payload.sig; HttpOnly; Path=/; SameSite=lax; Secure"
REFRESH_COOKIE = "refresh_token=refresh.sig; Path=/api/v1/auths; HttpOnly; Secure; SameSite=Lax"
DEVICE_COOKIE = (
    "device_cookie=device.sig; HttpOnly; Path=/api/v1/auths/signin; "
    "SameSite=lax; Secure; Max-Age=31536000"
)
CLEAR_TOKEN_COOKIE = (
    "token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; "
    "Path=/; SameSite=lax; HttpOnly; Secure"
)
# What the native app emits when WEBUI_AUTH_COOKIE_SECURE=false /
# WEBUI_SESSION_COOKIE_SECURE=false behind the local loopback upstream.
NS_TOKEN_COOKIE = "token=header.payload.sig; HttpOnly; Path=/; SameSite=lax"
NS_REFRESH_COOKIE = (
    "refresh_token=refresh.sig; Path=/api/v1/auths; HttpOnly; SameSite=Lax"
)
NS_DEVICE_COOKIE = (
    "device_cookie=device.sig; HttpOnly; Path=/api/v1/auths/signin; "
    "SameSite=lax; Max-Age=31536000"
)


class FakeUpstream:
    def __init__(self) -> None:
        self.status = 200
        self.body = {
            "id": "u1",
            "email": ACCOUNT,
            "name": "User",
            "role": "user",
            "is_active": True,
        }
        self.raw_body: bytes | None = None
        self.cookies = [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE]
        self.headers: dict[str, str] = {}
        self.delay = 0.0
        self.requests: list[dict] = []

    async def handle(self, request: web.Request) -> web.Response:
        raw = await request.read()
        try:
            parsed = json.loads(raw) if raw else None
        except Exception:
            parsed = None
        self.requests.append(
            {
                "path": request.path,
                "query": request.query_string,
                "headers": dict(request.headers),
                "body": parsed,
            }
        )
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.raw_body is not None:
            response = web.Response(
                status=self.status, body=self.raw_body, content_type="application/json"
            )
        elif isinstance(self.body, (dict, list)):
            response = web.json_response(self.body, status=self.status)
        else:
            response = web.Response(
                status=self.status, text=str(self.body), content_type="application/json"
            )
        for cookie in self.cookies:
            response.headers.add("Set-Cookie", cookie)
        for key, value in self.headers.items():
            response.headers[key] = value
        return response


class DeviceSigninTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.upstream = FakeUpstream()
        app = web.Application()
        app.router.add_post("/api/v1/auths/signin", self.upstream.handle)
        self.server = TestServer(app)
        await self.server.start_server()
        self.cfg = SimpleNamespace(
            upstream=str(self.server.make_url("")).rstrip("/"),
            public_origin=PUBLIC_ORIGIN,
            public_host=PUBLIC_HOST,
            public_scheme="https",
            upstream_timeout=1.0,
        )
        self.request = SimpleNamespace(
            app={"cfg": self.cfg},
            remote="127.0.0.1",
            path="/untrusted/path",
            headers={
                "Cookie": "attacker=1",
                "Authorization": "Bearer attacker",
                "X-Attacker": "1",
            },
        )

    async def asyncTearDown(self) -> None:
        await self.server.close()

    async def call(self, account=ACCOUNT, password=PASSWORD):
        return await sign_in(self.request, account, password)

    async def test_success_returns_native_cookies_and_fixed_browser_request(self):
        result = await self.call()
        self.assertEqual(result, [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE])
        self.assertEqual(len(self.upstream.requests), 1)
        req = self.upstream.requests[0]
        self.assertEqual(req["path"], "/api/v1/auths/signin")
        self.assertEqual(req["query"], "")
        self.assertEqual(req["body"], {"email": ACCOUNT, "password": PASSWORD})
        headers = req["headers"]
        self.assertEqual(headers.get("Host"), PUBLIC_HOST)
        self.assertEqual(headers.get("Origin"), PUBLIC_ORIGIN)
        self.assertEqual(headers.get("Referer"), PUBLIC_ORIGIN + "/")
        self.assertEqual(headers.get("X-Forwarded-Proto"), "https")
        self.assertEqual(headers.get("X-Forwarded-Host"), PUBLIC_HOST)
        self.assertEqual(headers.get("X-WebUI-Client"), "browser")
        self.assertEqual(headers.get("X-Real-IP"), "127.0.0.1")
        self.assertEqual(headers.get("X-Forwarded-For"), "127.0.0.1")
        self.assertIsNone(headers.get("Cookie"))
        self.assertIsNone(headers.get("Authorization"))
        self.assertIsNone(headers.get("X-Attacker"))

    async def test_email_is_stripped_and_compared_case_insensitively(self):
        result = await self.call(account="  User@Example.COM  ")
        self.assertEqual(result, [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE])
        self.assertEqual(
            self.upstream.requests[0]["body"],
            {"email": "User@Example.COM", "password": PASSWORD},
        )

    async def test_password_whitespace_is_not_stripped(self):
        result = await self.call(password="  pass  ")
        self.assertEqual(result, [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE])
        self.assertEqual(self.upstream.requests[0]["body"]["password"], "  pass  ")

    async def test_each_call_uses_fresh_cookie_jar(self):
        first = await self.call()
        second = await self.call()
        self.assertEqual(first, [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE])
        self.assertEqual(second, first)
        self.assertEqual(len(self.upstream.requests), 2)
        self.assertIsNone(self.upstream.requests[0]["headers"].get("Cookie"))
        self.assertIsNone(self.upstream.requests[1]["headers"].get("Cookie"))

    async def test_non_200_and_redirect_rejected_without_following(self):
        for status in (400, 401, 403, 409, 429, 500):
            with self.subTest(status=status):
                self.upstream.status = status
                self.assertEqual(await self.call(), [])
        self.upstream.status = 302
        self.upstream.headers = {"Location": "https://evil.example/steal"}
        before = len(self.upstream.requests)
        self.assertEqual(await self.call(), [])
        self.assertEqual(len(self.upstream.requests), before + 1)
        self.assertEqual(self.upstream.requests[-1]["path"], "/api/v1/auths/signin")

    async def test_mfa_and_pending_challenges_rejected(self):
        for payload in (
            {"next_step": "verify", "challenge_token": "c", "expires_in": 300},
            {"next_step": "enroll", "challenge_token": "c"},
            {"next_step": "recover"},
            {"next_step": "pending"},
            {"challenge_token": "c", "email": ACCOUNT, "role": "user"},
        ):
            with self.subTest(payload=payload):
                self.upstream.body = payload
                self.assertEqual(await self.call(), [])

    async def test_email_role_and_active_markers_validated(self):
        for email_value in ("other@example.com", "user@example.com.evil", "", None, 123):
            with self.subTest(email=email_value):
                self.upstream.body = {"email": email_value, "role": "user"}
                self.assertEqual(await self.call(), [])
        for role in ("pending", "guest", "USER", "Admin", "admin ", "", None):
            with self.subTest(role=role):
                self.upstream.body = {"email": ACCOUNT, "role": role}
                self.assertEqual(await self.call(), [])
        for extra in (
            {"archived_at": "2026-01-01T00:00:00Z"},
            {"disabled": True},
            {"deleted_at": "2026-01-01T00:00:00Z"},
            {"is_active": False},
            {"is_active": None},
        ):
            with self.subTest(extra=extra):
                self.upstream.body = {"email": ACCOUNT, "role": "user", **extra}
                self.assertEqual(await self.call(), [])
        for role in ("admin", "pending", "guest", "USER", "Admin", "admin ", "", None):
            self.upstream.body = {"email": ACCOUNT, "role": role}
            self.assertEqual(await self.call(), [])
        self.upstream.body = {"email": ACCOUNT, "role": "user", "is_active": True}
        self.assertEqual(await self.call(), [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE])

    async def test_missing_or_cleared_token_requires_binding_header(self):
        self.upstream.cookies = [REFRESH_COOKIE, DEVICE_COOKIE]
        self.assertEqual(await self.call(), [])
        self.upstream.cookies = [CLEAR_TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE]
        self.assertEqual(await self.call(), [])
        self.upstream.headers = {"X-WebUI-Session-Binding": "optional"}
        self.assertEqual(await self.call(), [])

    async def test_binding_enrollment_accepts_refresh_and_drops_clearing_token(self):
        self.upstream.headers = {"X-WebUI-Session-Binding": " required "}
        self.upstream.cookies = [CLEAR_TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE]
        self.assertEqual(await self.call(), [REFRESH_COOKIE, DEVICE_COOKIE])

        self.upstream.cookies = [REFRESH_COOKIE, DEVICE_COOKIE]
        self.assertEqual(await self.call(), [REFRESH_COOKIE, DEVICE_COOKIE])

        self.upstream.headers = {"X-WebUI-Session-Binding": "REQUIRED"}
        self.upstream.cookies = [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE]
        self.assertEqual(await self.call(), [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE])

        self.upstream.cookies = [CLEAR_TOKEN_COOKIE]
        self.assertEqual(await self.call(), [])

    async def test_cookie_attributes_paths_and_domains_validated(self):
        invalid_cookie_sets = [
            ["token=abc; Path=/; SameSite=lax; HttpOnly"],  # missing Secure
            ["token=abc; Path=/; SameSite=lax; Secure"],  # missing HttpOnly
            ["token=abc; Path=/; HttpOnly; Secure"],  # missing SameSite
            ["token=abc; Path=/; SameSite=bogus; HttpOnly; Secure"],
            ["token=abc; Path=/api/v1/auths; SameSite=lax; HttpOnly; Secure"],
            [
                REFRESH_COOKIE.replace("Path=/api/v1/auths", "Path=/"),
                TOKEN_COOKIE,
                DEVICE_COOKIE,
            ],
            [
                REFRESH_COOKIE,
                DEVICE_COOKIE.replace("Path=/api/v1/auths/signin", "Path=/"),
                TOKEN_COOKIE,
            ],
            [TOKEN_COOKIE + "; Domain=evil.example", REFRESH_COOKIE, DEVICE_COOKIE],
            [
                TOKEN_COOKIE,
                REFRESH_COOKIE,
                DEVICE_COOKIE,
                "tracking=1; Path=/; HttpOnly; Secure; SameSite=lax; Domain=evil.example",
            ],
            [TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE, "not-a-cookie"],
            [TOKEN_COOKIE, TOKEN_COOKIE, REFRESH_COOKIE, DEVICE_COOKIE],
            [REFRESH_COOKIE, DEVICE_COOKIE],
            [
                TOKEN_COOKIE,
                "refresh_token=; Path=/api/v1/auths; HttpOnly; Secure; SameSite=lax",
                DEVICE_COOKIE,
            ],
            [
                TOKEN_COOKIE,
                REFRESH_COOKIE,
                "device_cookie=; Path=/api/v1/auths/signin; HttpOnly; Secure; SameSite=lax",
            ],
            [
                TOKEN_COOKIE.replace("Path=/", "Path=/; Max-Age=0"),
                REFRESH_COOKIE,
                DEVICE_COOKIE,
            ],
            [
                TOKEN_COOKIE.replace(
                    "Path=/", "Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT"
                ),
                REFRESH_COOKIE,
                DEVICE_COOKIE,
            ],
        ]
        for cookies in invalid_cookie_sets:
            with self.subTest(cookies=cookies):
                self.upstream.headers = {}
                self.upstream.cookies = cookies
                self.assertEqual(await self.call(), [])

    async def test_non_native_cookies_are_dropped_and_order_preserved(self):
        extra = "analytics=abc; Path=/; HttpOnly; Secure; SameSite=lax"
        self.upstream.cookies = [REFRESH_COOKIE, extra, TOKEN_COOKIE, DEVICE_COOKIE]
        self.assertEqual(
            await self.call(), [REFRESH_COOKIE, TOKEN_COOKIE, DEVICE_COOKIE]
        )

    async def test_invalid_json_and_non_dict_rejected(self):
        self.upstream.raw_body = b"not-json"
        self.assertEqual(await self.call(), [])
        for body in ([], "ok", 1, None):
            with self.subTest(body=body):
                self.upstream.raw_body = None
                self.upstream.body = body
                self.assertEqual(await self.call(), [])

    async def test_invalid_inputs_and_config_fail_closed(self):
        for account, password in (
            (None, PASSWORD),
            (ACCOUNT, None),
            ("", PASSWORD),
            ("   ", PASSWORD),
            (ACCOUNT, ""),
            (123, PASSWORD),
            (ACCOUNT, 123),
        ):
            with self.subTest(account=account, password=password):
                self.assertEqual(await self.call(account, password), [])
        self.assertEqual(len(self.upstream.requests), 0)

        for origin in (
            "",
            "   ",
            None,
            "ftp://owu-test.ts.net",
            "https://u:p@owu-test.ts.net",
            "https://owu-test.ts.net/path",
            "https://owu-test.ts.net?x=1",
        ):
            with self.subTest(origin=origin):
                self.cfg.public_origin = origin
                self.assertEqual(await self.call(), [])
        good_cfg = self.cfg
        self.request = SimpleNamespace(app={}, remote="127.0.0.1")
        self.assertEqual(await self.call(), [])
        self.request = SimpleNamespace(app={"cfg": good_cfg}, remote="127.0.0.1")
        good_cfg.upstream = "not a url"
        self.assertEqual(await self.call(), [])

    async def test_https_public_accepts_non_secure_cookies_from_loopback_upstream(self):
        # Mirrors production: HTTPS public origin + loopback HTTP upstream whose
        # native app runs with WEBUI_*_COOKIE_SECURE=false. The gateway adds
        # Secure itself before returning cookies to the browser.
        non_secure = [NS_TOKEN_COOKIE, NS_REFRESH_COOKIE, NS_DEVICE_COOKIE]
        self.upstream.cookies = non_secure
        self.assertEqual(await self.call(), non_secure)

        # Attribute validation still applies even without the Secure check.
        self.upstream.cookies = [
            NS_TOKEN_COOKIE.replace("HttpOnly; ", ""),
            NS_REFRESH_COOKIE,
            NS_DEVICE_COOKIE,
        ]
        self.assertEqual(await self.call(), [])
        self.upstream.cookies = [
            NS_TOKEN_COOKIE,
            NS_REFRESH_COOKIE.replace("Path=/api/v1/auths", "Path=/"),
            NS_DEVICE_COOKIE,
        ]
        self.assertEqual(await self.call(), [])

    def test_secure_requirement_boundary(self):
        self.assertFalse(
            requires_secure_native_cookies(
                upstream="http://127.0.0.1:18089",
                public_scheme="https",
                public_hostname=PUBLIC_HOST,
            )
        )
        self.assertFalse(
            requires_secure_native_cookies(
                upstream="http://127.0.0.1:18083",
                public_scheme="http",
                public_hostname="127.0.0.1",
            )
        )
        for upstream in (
            "http://10.0.0.5:18089",
            "https://127.0.0.1:18089",
            "http://user:pass@127.0.0.1:18089",
            "http://127.0.0.1:18089/path",
            "not a url",
        ):
            with self.subTest(upstream=upstream):
                self.assertTrue(
                    requires_secure_native_cookies(
                        upstream=upstream,
                        public_scheme="https",
                        public_hostname=PUBLIC_HOST,
                    )
                )
        # require_secure=True still rejects a missing Secure attribute.
        parsed = _parse_set_cookie(NS_TOKEN_COOKIE)
        self.assertIsNotNone(parsed)
        self.assertIsNone(_validate_native_cookie(parsed, require_secure=True))
        self.assertFalse(_validate_native_cookie(parsed, require_secure=False))

    async def test_timeout_returns_empty_list(self):
        self.cfg.upstream_timeout = 0.15
        self.upstream.delay = 0.6
        started = time.monotonic()
        self.assertEqual(await self.call(), [])
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.55)


if __name__ == "__main__":
    unittest.main()