"""Run the rendered JS with browser stubs. No device access or live requests."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from owu_remote import pages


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
