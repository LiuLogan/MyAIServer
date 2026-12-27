"""Synthetic tests for the invite-mode administrator manage page.

The admin page verifies the pinned credential ONCE per page entry and keeps a
short-lived administrator-only session for the page's data / invite calls.
All tests use temporary state directories, virtual authenticators, and a fake
native sign-in. No production service, database, credential, or network is
touched.
"""

from __future__ import annotations

import base64
import hashlib
import unittest

from harness import EVIL_ORIGIN, PUBLIC_ORIGIN, SELF, Harness
from test_device_gateway import FakeDeviceSignIn, install_fake_sign_in
from va import VirtualAuthenticator

MANAGE = f"{SELF}/manage"
SESSION = f"{SELF}/manage/session"
OPTIONS = f"{SELF}/manage/options"
VERIFY = f"{SELF}/manage/verify"
DATA = f"{SELF}/manage/data"
ISSUE = f"{SELF}/manage/issue"
LOGOUT = f"{SELF}/manage/logout"

MANAGE_COOKIE = "owu_remote_manage"
MANAGE_TTL = 1800


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def cookie_rows(resp, name: str) -> list[str]:
    return [
        raw
        for raw in resp.headers.getall("Set-Cookie", [])
        if raw.partition("=")[0].strip() == name
    ]


class ManageGatewayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.account = "alice@example.test"
        self.password = "synthetic-pass-1"
        self.h1 = Harness(upstream_port=0)
        await self.h1.start()
        self.va_phone = VirtualAuthenticator(
            rp_id=self.h1.cfg.rp_id, origin=PUBLIC_ORIGIN
        )
        r, _ = await self.h1.enroll(self.va_phone, label="phone")
        self.assertEqual(r.status, 200)
        self.va_other = VirtualAuthenticator(
            rp_id=self.h1.cfg.rp_id, origin=PUBLIC_ORIGIN
        )
        r, _ = await self.h1.enroll(self.va_other, label="other")
        self.assertEqual(r.status, 200)
        creds = {c["label"]: c for c in self.h1.store.list_credentials()}
        self.phone = creds["phone"]
        self.other = creds["other"]

        self.h2 = Harness(
            env_extra={
                "OWU_REMOTE_AUTH_MODE": "invite",
                "OWU_REMOTE_MANAGE_CREDENTIAL_ID": self.phone["id_prefix"],
                "OWU_REMOTE_MAX_FAILURES": "3",
                "OWU_REMOTE_LOG_LEVEL": "WARNING",
            },
            upstream_port=self.h1.internal_upstream.port,
        )
        self.shared_tmp = self.h1.tmp
        self.h2.tmp = self.shared_tmp
        await self.h2.start()
        self.assertEqual(self.h2.cfg.manage_credential_id, self.phone["id_prefix"])
        self.h2.clear_cookies()
        self.fake = FakeDeviceSignIn({self.account: self.password})
        install_fake_sign_in(self, self.fake)

    async def asyncTearDown(self):
        try:
            if getattr(self, "h2", None) is not None:
                self.h2.clear_cookies()
                await self.h2.stop()
        finally:
            if getattr(self, "h1", None) is not None:
                await self.h1.stop()

    async def _options(self, payload=None, *, origin=PUBLIC_ORIGIN):
        return await self.h2.post(OPTIONS, {} if payload is None else payload, origin=origin)

    async def _enter(self, va=None, *, origin=PUBLIC_ORIGIN, h=None):
        """One verification: options -> assertion -> verify (opens admin session)."""
        h = h or self.h2
        va = va or self.va_phone
        r = await h.post(OPTIONS, {}, origin=origin)
        if r.status != 200:
            return r, None
        data = await r.json()
        assertion = va.authenticate(data["options"])
        v = await h.post(
            VERIFY,
            {"flow": data["flow"], "credential": assertion},
            origin=origin,
        )
        return v, data

    def _manage_token(self, resp) -> str | None:
        return Harness.parse_set_cookies(resp).get(MANAGE_COOKIE)

    def _set_cookie_names(self, resp) -> list[str]:
        return [
            c.split(";", 1)[0].split("=", 1)[0].strip()
            for c in resp.headers.getall("Set-Cookie", [])
        ]

    def _expire_manage_sessions(self) -> None:
        self.h2.store._conn.execute("UPDATE manage_sessions SET expires_at = 0")
        self.h2.store._conn.commit()

    async def _issue(self, remark=""):
        return await self.h2.post(ISSUE, {"remark": remark})

    async def test_manage_page_and_single_verification_flow(self):
        # --- static page: gate first, console hidden, no per-tab verify copy ---
        r = await self.h2.get(MANAGE)
        self.assertEqual(r.status, 200)
        text = await r.text()
        for expected in (
            "设备邀请码",
            "通用一次性邀请码",
            "不绑定邮箱",
            "备注（给谁用",
            "未使用邀请码",
            "查看用户",
            "验证并进入管理页",
            "退出管理",
            "生成邀请码",
            "刷新未使用邀请码",
            "刷新用户列表",
            'id="gatePanel"',
            'id="console" hidden',
            "/__owu_remote/manage/session",
            "/__owu_remote/manage/data",
            "/__owu_remote/manage/issue",
            "/__owu_remote/manage/logout",
        ):
            self.assertIn(expected, text)
        for forbidden in (
            "验证并生成邀请码",
            "验证并查看用户",
            "验证并查看未使用邀请码",
            'id="account"',
            "普通账号邮箱",
            "Passkey",
        ):
            self.assertNotIn(forbidden, text)
        # Only the one-time gate may invoke the WebAuthn prompt.
        self.assertEqual(text.count("navigator.credentials.get"), 1)
        self.assertIn("default-src 'none'", r.headers.get("Content-Security-Policy", ""))

        # Wrong origin rejected before any challenge/invite.
        self.assertEqual((await self.h2.get(MANAGE, origin=EVIL_ORIGIN)).status, 403)
        self.assertEqual((await self._options(origin=EVIL_ORIGIN)).status, 403)
        self.assertEqual(
            (await self.h2.post(OPTIONS, {}, origin=None)).status, 403
        )

        # --- unverified: only status is readable, no data / invite leaked ----
        r = await self.h2.get(SESSION)
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.json(), {"ok": True, "authenticated": False})
        self.assertEqual((await self.h2.post(DATA, {})).status, 401)
        self.assertEqual((await self._issue("未验证")).status, 401)
        self.assertEqual(self.h2.store.list_device_invites(), [])
        self.assertEqual(self.h2.store.list_device_users(), [])

        # --- single verification opens the admin session --------------------
        r = await self._options()
        self.assertEqual(r.status, 200)
        data = await r.json()
        allow = data["options"].get("allowCredentials", [])
        self.assertEqual(len(allow), 1)
        self.assertEqual(allow[0]["id"], b64u(self.phone["credential_id"]))
        self.assertEqual(data["options"].get("userVerification"), "required")
        self.assertTrue(cookie_rows(r, "owu_remote_flow"))
        self.assertEqual(cookie_rows(r, MANAGE_COOKIE), [])

        assertion = self.va_phone.authenticate(data["options"])
        v = await self.h2.post(
            VERIFY, {"flow": data["flow"], "credential": assertion}
        )
        self.assertEqual(v.status, 200)
        body = await v.json()
        self.assertEqual(body.get("ok"), True)
        self.assertEqual(body.get("authenticated"), True)
        self.assertEqual(body.get("session_expires_in"), MANAGE_TTL)
        self.assertEqual(body.get("history"), [])
        self.assertEqual(body.get("users"), [])
        self.assertNotIn("code", body)
        self.assertIsNone(Harness.session_token(v))
        self.assertNotIn("owu_remote_session", self._set_cookie_names(v))
        token = self._manage_token(v)
        self.assertTrue(token)
        raw_cookie = cookie_rows(v, MANAGE_COOKIE)[0]
        lowered = raw_cookie.lower()
        self.assertIn("httponly", lowered)
        self.assertIn("secure", lowered)
        self.assertIn("samesite=strict", lowered)
        self.assertIn("path=/__owu_remote/manage", lowered)
        self.assertIn(f"max-age={MANAGE_TTL}", lowered)
        # Only the hash of the admin token is stored, bound to the pinned key.
        rows = self.h2.store._conn.execute(
            "SELECT token_hash, credential_prefix FROM manage_sessions"
        ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["token_hash"], hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(rows[0]["credential_prefix"], self.phone["id_prefix"])
        # Flow challenge is consumed and its cookie cleared.
        self.assertNotIn("owu_remote_flow", self.h2._cookies)
        replay = await self.h2.post(
            VERIFY, {"flow": data["flow"], "credential": assertion}
        )
        self.assertEqual(replay.status, 401)
        self.assertIsNone(self._manage_token(replay))

        # --- refresh / page re-entry within TTL: no second verification -----
        r = await self.h2.get(SESSION)
        self.assertEqual(r.status, 200)
        status = await r.json()
        self.assertTrue(status["authenticated"])
        self.assertGreater(status["session_expires_in"], 0)
        self.assertLessEqual(status["session_expires_in"], MANAGE_TTL)
        page = await self.h2.get(MANAGE)
        self.assertEqual(page.status, 200)

        # --- session-gated operations never touch the credential again -----
        r = await self.h2.post(DATA, {})
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertEqual(body["history"], [])
        self.assertEqual(body["users"], [])
        self.assertGreater(body.get("session_expires_in"), 0)
        self.assertLessEqual(body.get("session_expires_in"), MANAGE_TTL)

        r = await self._issue("给张三的")
        self.assertEqual(r.status, 200)
        body = await r.json()
        code = body.get("code")
        self.assertIsInstance(code, str)
        self.assertGreaterEqual(len(code), 12)
        self.assertEqual(body.get("expires_in"), 600)
        self.assertEqual(body.get("remark"), "给张三的")
        self.assertEqual(body["history"][0]["remark"], "给张三的")
        self.assertEqual(body["history"][0]["status"], "active")
        self.assertIsNone(body["history"][0]["used_account"])

        # Second issue in the same session (no verify, no WebAuthn prompt).
        r = await self._issue("给李四的")
        self.assertEqual(r.status, 200)
        body2 = await r.json()
        code2 = body2["code"]
        self.assertNotEqual(code2, code)
        self.assertEqual(body2["history"][0]["remark"], "给李四的")
        self.assertEqual(body2["history"][0]["status"], "active")
        self.assertEqual(body2["history"][1]["remark"], "给张三的")
        self.assertEqual(body2["history"][1]["status"], "replaced")

        # Issued code works for ordinary device login and is single-use.
        self.h2.clear_cookies()
        login = await self.h2.post(
            f"{SELF}/device/login",
            {"account": self.account, "password": self.password, "code": code2},
        )
        self.assertEqual(login.status, 200)
        self.assertTrue(Harness.session_token(login))
        self.h2.clear_cookies()
        reuse = await self.h2.post(
            f"{SELF}/device/login",
            {"account": self.account, "password": self.password, "code": code2},
        )
        self.assertNotEqual(reuse.status, 200)
        self.assertIsNone(Harness.session_token(reuse))

    async def test_unverified_and_forged_cookie_rejected(self):
        # Forged / unknown admin cookie behaves exactly like no session.
        forged = f"{MANAGE_COOKIE}=forged-token-value"
        r = await self.h2.get(SESSION, cookie=forged)
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.json(), {"ok": True, "authenticated": False})
        for path in (DATA, ISSUE):
            payload = {"remark": "伪造"} if path == ISSUE else {}
            resp = await self.h2.post(path, payload, cookie=forged)
            self.assertEqual(resp.status, 401)
            self.assertNotIn("code", await resp.json())
            # Stale/forged cookie is expired client-side on the 401 response.
            cleared = cookie_rows(resp, MANAGE_COOKIE)
            self.assertTrue(cleared)
            self.assertIn("max-age=0", cleared[0].lower())
        self.assertEqual(self.h2.store.list_device_invites(), [])
        # The page itself stays a static gate when a stale cookie is present.
        page = await self.h2.get(MANAGE, cookie=forged)
        self.assertEqual(page.status, 200)
        html = await page.text()
        self.assertIn("验证并进入管理页", html)
        self.assertIn('id="console" hidden', html)

        # CSRF still enforced on session endpoints even with a valid session.
        v, _ = await self._enter()
        self.assertEqual(v.status, 200)
        for path in (DATA, ISSUE, LOGOUT):
            payload = {"remark": "x"} if path == ISSUE else {}
            resp = await self.h2.post(path, payload, origin=EVIL_ORIGIN)
            self.assertEqual(resp.status, 403)
        self.assertEqual(
            (await self.h2.post(LOGOUT, {}, origin=None)).status, 403
        )
        # Session survived rejected cross-origin calls.
        self.assertEqual((await self.h2.post(DATA, {})).status, 200)
        self.assertEqual(self.h2.store.list_device_invites(), [])

    async def test_other_credential_rejected_and_challenge_consumed(self):
        r = await self._options()
        self.assertEqual(r.status, 200)
        data = await r.json()
        assertion = self.va_other.authenticate(data["options"])
        v = await self.h2.post(
            VERIFY, {"flow": data["flow"], "credential": assertion}
        )
        self.assertEqual(v.status, 401)
        body = await v.json()
        self.assertNotIn("code", body)
        self.assertIsNone(self._manage_token(v))
        # Challenge consumed; same flow cannot be retried even with pinned key.
        v2 = await self.h2.post(
            VERIFY,
            {
                "flow": data["flow"],
                "credential": self.va_phone.authenticate(data["options"]),
            },
        )
        self.assertNotEqual(v2.status, 200)
        self.assertIsNone(self._manage_token(v2))
        # No admin session was created by the failures.
        rows = self.h2.store._conn.execute(
            "SELECT COUNT(*) AS n FROM manage_sessions"
        ).fetchone()
        self.assertEqual(int(rows["n"]), 0)
        self.assertEqual((await self.h2.post(DATA, {})).status, 401)

    async def test_manage_flow_cookie_binding(self):
        # Missing browser-bound flow cookie is rejected (no session opened).
        r = await self._options()
        self.assertEqual(r.status, 200)
        data = await r.json()
        assertion = self.va_phone.authenticate(data["options"])
        self.h2.clear_cookies()
        v = await self.h2.post(
            VERIFY, {"flow": data["flow"], "credential": assertion}
        )
        self.assertEqual(v.status, 401)
        self.assertIsNone(self._manage_token(v))
        # A fresh verification still works afterwards.
        v2, _ = await self._enter()
        self.assertEqual(v2.status, 200)
        self.assertTrue(self._manage_token(v2))

    async def test_manage_session_expires_and_requires_reverification(self):
        v, _ = await self._enter()
        self.assertEqual(v.status, 200)
        old_token = self._manage_token(v)
        self.assertEqual((await self.h2.post(DATA, {})).status, 200)
        self.assertEqual((await self._issue("过期前")).status, 200)

        self._expire_manage_sessions()

        r = await self.h2.get(SESSION)
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.json(), {"ok": True, "authenticated": False})
        self.assertEqual((await self.h2.post(DATA, {})).status, 401)
        resp = await self._issue("过期后")
        self.assertEqual(resp.status, 401)
        self.assertNotIn("code", await resp.json())
        history = self.h2.store.list_device_invites()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["remark"], "过期前")

        # Expired token cannot be replayed even if re-attached manually.
        stale = await self.h2.post(
            DATA, {}, cookie=f"{MANAGE_COOKIE}={old_token}"
        )
        self.assertEqual(stale.status, 401)

        # Re-verify: new session works and differs from the expired one.
        v2, _ = await self._enter()
        self.assertEqual(v2.status, 200)
        new_token = self._manage_token(v2)
        self.assertTrue(new_token)
        self.assertNotEqual(new_token, old_token)
        self.assertEqual((await self.h2.post(DATA, {})).status, 200)

    async def test_manage_session_bound_to_pinned_credential(self):
        v, _ = await self._enter()
        self.assertEqual(v.status, 200)
        self.assertEqual((await self.h2.post(DATA, {})).status, 200)
        self.h2.store._conn.execute(
            "UPDATE manage_sessions SET credential_prefix = ?", ("0" * 16,)
        )
        self.h2.store._conn.commit()
        r = await self.h2.get(SESSION)
        self.assertEqual(r.status, 200)
        self.assertFalse((await r.json())["authenticated"])
        self.assertEqual((await self.h2.post(DATA, {})).status, 401)
        self.assertEqual((await self._issue("换凭据")).status, 401)

    async def test_manage_logout_revokes_session(self):
        v, _ = await self._enter()
        self.assertEqual(v.status, 200)
        token = self._manage_token(v)
        self.assertEqual((await self.h2.post(DATA, {})).status, 200)

        # Cross-origin logout is rejected and leaves the session intact.
        self.assertEqual(
            (await self.h2.post(LOGOUT, {}, origin=EVIL_ORIGIN)).status, 403
        )
        self.assertEqual((await self.h2.post(DATA, {})).status, 200)

        out = await self.h2.post(LOGOUT, {})
        self.assertEqual(out.status, 200)
        cleared = cookie_rows(out, MANAGE_COOKIE)
        self.assertTrue(cleared)
        self.assertIn("max-age=0", cleared[0].lower())
        self.assertNotIn(MANAGE_COOKIE, self.h2._cookies)
        # Old token is revoked server-side, even if replayed manually.
        stale = await self.h2.post(
            DATA, {}, cookie=f"{MANAGE_COOKIE}={token}"
        )
        self.assertEqual(stale.status, 401)
        stale_issue = await self.h2.post(
            ISSUE, {"remark": "退出后"}, cookie=f"{MANAGE_COOKIE}={token}"
        )
        self.assertEqual(stale_issue.status, 401)
        self.assertEqual(self.h2.store.list_device_invites(), [])
        # Re-verification is required after logout.
        v2, _ = await self._enter()
        self.assertEqual(v2.status, 200)
        self.assertEqual((await self.h2.post(DATA, {})).status, 200)

    async def test_ordinary_session_coexists_with_manage_page(self):
        h = Harness(
            env_extra={
                "OWU_REMOTE_AUTH_MODE": "invite",
                "OWU_REMOTE_MANAGE_CREDENTIAL_ID": self.phone["id_prefix"],
                "OWU_REMOTE_LOG_LEVEL": "WARNING",
            },
            upstream_port=self.h1.internal_upstream.port,
        )
        h.tmp = self.h1.tmp
        await h.start()
        fake = FakeDeviceSignIn({self.account: self.password})
        install_fake_sign_in(self, fake)
        try:
            # Open an ordinary device session first.
            code = h.store.create_device_invite(ttl=600)
            login = await h.post(
                f"{SELF}/device/login",
                {"account": self.account, "password": self.password, "code": code},
            )
            self.assertEqual(login.status, 200)
            session_token = Harness.session_token(login)
            self.assertTrue(session_token)
            h.clear_cookies()
            session_cookie = f"owu_remote_session={session_token}"

            # The ordinary session coexists with the admin page: the page
            # opens, the status reads, and options start without being rejected.
            self.assertEqual(
                (await h.get(MANAGE, cookie=session_cookie)).status, 200
            )
            status = await h.get(SESSION, cookie=session_cookie)
            self.assertEqual(status.status, 200)
            self.assertEqual(
                await status.json(), {"ok": True, "authenticated": False}
            )
            self.assertEqual(
                (await h.post(OPTIONS, {}, cookie=session_cookie)).status, 200
            )
            # Unverified manage data/issue stay 401 despite the ordinary cookie.
            self.assertEqual(
                (await h.post(DATA, {}, cookie=session_cookie)).status, 401
            )
            self.assertEqual(
                (
                    await h.post(
                        ISSUE, {"remark": "绕过"}, cookie=session_cookie
                    )
                ).status,
                401,
            )
            # Manage logout only clears the manage cookie; it must not touch
            # the ordinary session.
            out = await h.post(LOGOUT, {}, cookie=session_cookie)
            self.assertEqual(out.status, 200)
            self.assertEqual(
                (await h.get("/echo", cookie=session_cookie)).status, 200
            )

            # Verify the pinned admin credential while the ordinary cookie is
            # attached; the admin session opens alongside the ordinary login.
            r = await h.post(OPTIONS, {}, cookie=session_cookie)
            self.assertEqual(r.status, 200)
            data = await r.json()
            assertion = self.va_phone.authenticate(data["options"])
            v = await h.post(
                VERIFY,
                {"flow": data["flow"], "credential": assertion},
                cookie=session_cookie,
            )
            self.assertEqual(v.status, 200)
            manage_token = self._manage_token(v)
            self.assertTrue(manage_token)
            # The admin verify call does not issue an ordinary login cookie.
            self.assertIsNone(Harness.session_token(v))
            # Ordinary session still works after admin verification.
            self.assertEqual(
                (await h.get("/echo", cookie=session_cookie)).status, 200
            )

            # Session-gated manage operations work with the admin session.
            self.assertEqual(
                (await h.post(DATA, {}, cookie=session_cookie)).status, 200
            )
            issue = await h.post(
                ISSUE, {"remark": "共存测试"}, cookie=session_cookie
            )
            self.assertEqual(issue.status, 200)

            # Admin logout revokes only the admin session; ordinary login stays.
            out2 = await h.post(LOGOUT, {}, cookie=session_cookie)
            self.assertEqual(out2.status, 200)
            self.assertNotIn(MANAGE_COOKIE, h._cookies)
            self.assertEqual(
                (await h.get("/echo", cookie=session_cookie)).status, 200
            )

            # The admin token is not an ordinary login session ...
            self.assertIsNone(
                h.store.get_session(manage_token, 10 ** 6, touch=False)
            )
            unauth = await h.get(
                "/echo", cookie=f"owu_remote_session={manage_token}"
            )
            self.assertEqual(unauth.status, 401)
            # ... and an ordinary session token is not an admin session.
            self.assertEqual(
                (
                    await h.post(
                        DATA, {}, cookie=f"{MANAGE_COOKIE}={session_token}"
                    )
                ).status,
                401,
            )
        finally:
            h.tmp = ""
            h.clear_cookies()
            await h.stop()

    async def test_remark_history_records_actual_account_after_use(self):
        v, _ = await self._enter()
        self.assertEqual(v.status, 200)
        token = self._manage_token(v)

        r = await self.h2.post(ISSUE, {"remark": "给张三的"})
        self.assertEqual(r.status, 200)
        body = await r.json()
        code = body["code"]
        self.assertEqual(body.get("remark"), "给张三的")
        self.assertEqual(body["history"][0]["remark"], "给张三的")
        self.assertEqual(body["history"][0]["status"], "active")
        self.assertIsNone(body["history"][0]["used_account"])

        self.h2.clear_cookies()
        login = await self.h2.post(
            f"{SELF}/device/login",
            {"account": self.account, "password": self.password, "code": code},
        )
        self.assertEqual(login.status, 200)
        self.h2.clear_cookies()

        # Same admin session (no second credential prompt) sees the used record.
        r = await self.h2.post(
            DATA, {}, cookie=f"{MANAGE_COOKIE}={token}"
        )
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertNotIn("code", body)
        history = body["history"]
        self.assertEqual(history[0]["remark"], "给张三的")
        self.assertEqual(history[0]["status"], "used")
        self.assertEqual(history[0]["used_account"], self.account)

    async def test_universal_code_works_for_any_ordinary_account_once(self):
        bob = "bob@example.test"
        self.fake.valid[bob] = self.password
        v, _ = await self._enter()
        self.assertEqual(v.status, 200)
        r = await self._issue("给 bob")
        self.assertEqual(r.status, 200)
        code = (await r.json())["code"]
        self.h2.clear_cookies()
        login = await self.h2.post(
            f"{SELF}/device/login",
            {"account": bob, "password": self.password, "code": code},
        )
        self.assertEqual(login.status, 200)
        self.assertTrue(Harness.session_token(login))
        self.h2.clear_cookies()
        reuse = await self.h2.post(
            f"{SELF}/device/login",
            {"account": self.account, "password": self.password, "code": code},
        )
        self.assertNotEqual(reuse.status, 200)
        self.assertIsNone(Harness.session_token(reuse))

    async def test_manage_rate_limited_after_failures(self):
        for _ in range(3):
            r = await self._options()
            self.assertEqual(r.status, 200)
            data = await r.json()
            v = await self.h2.post(
                VERIFY,
                {
                    "flow": data["flow"],
                    "credential": self.va_other.authenticate(data["options"]),
                },
            )
            self.assertEqual(v.status, 401)
        r = await self._options()
        self.assertEqual(r.status, 429)

    async def test_unconfigured_manage_rejected(self):
        h = Harness(
            env_extra={"OWU_REMOTE_AUTH_MODE": "invite", "OWU_REMOTE_LOG_LEVEL": "WARNING"},
            upstream_port=0,
        )
        await h.start()
        try:
            h.clear_cookies()
            self.assertEqual((await h.get(MANAGE)).status, 404)
            self.assertEqual((await h.get(SESSION)).status, 404)
            self.assertEqual((await h.post(OPTIONS, {})).status, 404)
            self.assertEqual(
                (await h.post(VERIFY, {"flow": "x", "credential": {}})).status,
                404,
            )
            self.assertEqual((await h.post(DATA, {})).status, 404)
            self.assertEqual((await h.post(ISSUE, {"remark": "x"})).status, 404)
            self.assertEqual((await h.post(LOGOUT, {})).status, 404)
        finally:
            await h.stop()

    async def test_manage_disabled_in_passkey_mode(self):
        r = await self.h1.get(MANAGE)
        self.assertEqual(r.status, 404)
        self.assertEqual((await self.h1.get(SESSION)).status, 404)
        self.assertEqual((await self.h1.post(DATA, {})).status, 404)
        self.assertEqual((await self.h1.post(ISSUE, {"remark": "x"})).status, 404)


if __name__ == "__main__":
    unittest.main()