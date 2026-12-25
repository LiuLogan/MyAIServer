"""Rendered page/JS coverage.

Two layers, both offline (no device, no live request):

- ``PageStaticTest``: pure Python assertions on the rendered HTML and the
  shared inline script. Runs anywhere the package imports -- no Node.js.
- ``PageScriptTest``: executes the exact inline script in a stubbed browser
  VM via ``pages.cjs``. Skipped when Node.js is absent (WSL); run it on the
  Windows host where Node.js is available.
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from owu_remote import pages


class PageStaticTest(unittest.TestCase):
    """Static contract checks that do not need a JS engine."""

    def test_login_page_elements_and_endpoints(self):
        html = pages.login_page("/foo?a=1&b=2")
        for token in (
            "doLogin",
            'id="msg"',
            "/__owu_remote/auth/options",
            "/__owu_remote/auth/verify",
        ):
            self.assertIn(token, html)

    def test_enroll_page_elements_and_endpoints(self):
        html = pages.enroll_page()
        for token in (
            "doEnroll",
            'id="label"',
            "enroll/options",
            "enroll/verify",
            "URLSearchParams",
            "token",
        ):
            self.assertIn(token, html)

    def test_account_page_elements_and_endpoints(self):
        html = pages.account_page([])
        for token in (
            "doAdd",
            "doLogout",
            "doLogoutAll",
            "account/passkey/options",
            "account/passkey/verify",
        ):
            self.assertIn(token, html)

    def test_csp_allows_inline_and_same_origin(self):
        csp = pages.CSP
        self.assertIn("script-src 'unsafe-inline'", csp)
        self.assertIn("connect-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("base-uri 'none'", csp)

    def test_shared_js_fetch_contract_and_b64url(self):
        shared = pages._SHARED_JS
        # postJSON must stay same-origin and post JSON.
        self.assertIn("credentials:'same-origin'", shared)
        self.assertIn("'Content-Type':'application/json'", shared)
        # Base64URL helpers used to bridge ArrayBuffers and JSON.
        self.assertIn("function b64urlToBuf", shared)
        self.assertIn("function bufToB64url", shared)
        # Serializers keep the WebAuthn camelCase response shape.
        self.assertIn("function serializeGet", shared)
        self.assertIn("function serializeCreate", shared)


@unittest.skipUnless(shutil.which("node"), "run separately on the Windows host with Node.js")
class PageScriptTest(unittest.TestCase):
    def test_browser_ceremonies(self):
        target = "/c/chat?one=1&two=2</script>"
        scripts = []
        for page in (pages.enroll_page(), pages.login_page(target), pages.account_page([])):
            script, = re.findall(r"<script>(.*?)</script>", page, re.S)
            scripts.append(script)
        subprocess.run(
            ["node", str(Path(__file__).with_name("pages.cjs"))],
            input=json.dumps([target, scripts]), text=True, check=True, timeout=10,
        )
