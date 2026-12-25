"""No-session behaviour: HTML pages redirect to login with a safe ``next``;
API/WS requests get 401.
"""

from __future__ import annotations

import unittest
from urllib.parse import quote

from harness import Harness, PUBLIC_ORIGIN, SELF


class NoSessionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.harness = Harness(upstream_port=0)
        await self.harness.start()

    async def asyncTearDown(self):
        await self.harness.stop()

    async def test_html_get_redirects_to_login(self):
        r = await self.harness.get("/dashboard", headers={"Accept": "text/html"})
        self.assertEqual(r.status, 302)
        location = r.headers["Location"]
        self.assertTrue(location.startswith(f"{SELF}/login?next="), location)
        # same-origin: must not be protocol-relative or absolute
        self.assertFalse(location.startswith("//"))
        self.assertNotIn(":\\", location)

    async def test_login_next_encoded(self):
        target = "/foo?a=1&b=2"
        r = await self.harness.get(target, headers={"Accept": "text/html"})
        self.assertEqual(r.status, 302)
        location = r.headers["Location"]
        self.assertIn(quote(target, safe="/?"), location)

    async def test_api_get_401(self):
        r = await self.harness.get("/api/v1/models", headers={"Accept": "application/json"})
        self.assertEqual(r.status, 401)

    async def test_api_post_401(self):
        r = await self.harness.post("/api/v1/chat/completions", {}, origin=None)
        self.assertEqual(r.status, 401)

    async def test_login_page_200(self):
        r = await self.harness.get(f"{SELF}/login")
        self.assertEqual(r.status, 200)

    async def test_malicious_next_is_sanitized(self):
        r = await self.harness.get(f"{SELF}/login?next=//evil.example/path")
        self.assertEqual(r.status, 200)
        body = await r.text()
        self.assertNotIn("//evil.example", body)

        r = await self.harness.get(f"{SELF}/login?next=/\\evil.example")
        self.assertEqual(r.status, 200)
        body = await r.text()
        self.assertNotIn("evil.example", body)

    async def test_account_page_redirects_to_login(self):
        r = await self.harness.get(f"{SELF}/account", headers={"Accept": "text/html"})
        self.assertEqual(r.status, 302)
        self.assertTrue(r.headers["Location"].startswith(f"{SELF}/login?"))

    async def test_origin_absent_on_get_is_allowed(self):
        # Origin is CSRF-relevant for POST only; a plain GET without Origin must
        # not be rejected as forbidden.
        r = await self.harness.get("/api/v1/models", origin=None,
                                   headers={"Accept": "application/json"})
        self.assertEqual(r.status, 401)


if __name__ == "__main__":
    unittest.main()
