"""Admin CLI: enroll-token fragment URL, hashed-only token storage, status output
must not leak tokens or key material.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from harness import GATEWAY_DIR, PUBLIC_ORIGIN
from owu_remote.store import Store


class AdminCliTest(unittest.TestCase):
    def _run(self, tmp: str, *argv: str) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["PYTHONPATH"] = GATEWAY_DIR
        env["OWU_REMOTE_STATE_DIR"] = tmp
        env["OWU_REMOTE_PUBLIC_ORIGIN"] = PUBLIC_ORIGIN
        env["OWU_REMOTE_LISTEN"] = "127.0.0.1:18443"
        return subprocess.run(
            [sys.executable, "-m", "owu_remote.admin", *argv],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )

    def test_enroll_token_fragment_url_and_hashed_storage(self):
        tmp = tempfile.mkdtemp(prefix="owu-admin-")
        proc = self._run(tmp, "enroll-token")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        url_lines = [l for l in proc.stdout.splitlines() if l.startswith("ENROLL_URL=")]
        self.assertEqual(len(url_lines), 1, proc.stdout)
        url = url_lines[0].split("=", 1)[1]
        self.assertTrue(
            url.startswith(PUBLIC_ORIGIN + "/__owu_remote/enroll#token="), url
        )
        token = url.split("#token=", 1)[1].strip()
        self.assertGreater(len(token), 16)

        conn = sqlite3.connect(os.path.join(tmp, "state.db"))
        rows = conn.execute("SELECT token_hash FROM enroll_tokens").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], hashlib.sha256(token.encode()).hexdigest())

        raw = open(os.path.join(tmp, "state.db"), "rb").read()
        self.assertNotIn(token.encode(), raw)

    def test_token_only_output(self):
        tmp = tempfile.mkdtemp(prefix="owu-admin-")
        proc = self._run(tmp, "enroll-token", "--token-only")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        token = proc.stdout.strip()
        self.assertTrue(token)
        self.assertNotIn("#", token)
        self.assertNotIn("=", token)

    def test_status_does_not_leak(self):
        tmp = tempfile.mkdtemp(prefix="owu-admin-")
        store = Store(tmp)
        secret = b"SECRET_PUBKEY_BYTES_xyz"
        store.add_credential(
            credential_id=b"\x01" * 32,
            public_key=secret,
            sign_count=0,
            label="phone",
            transports=["internal"],
            device_type="platform",
            backed_up=False,
        )
        store.close()

        proc = self._run(tmp, "status")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("configured=True", proc.stdout)
        self.assertIn("credentials=1", proc.stdout)
        self.assertNotIn(secret.decode(), proc.stdout)

        proc = self._run(tmp, "list-credentials")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("phone", proc.stdout)
        self.assertNotIn(secret.decode(), proc.stdout)

    def test_enroll_token_without_config_fails(self):
        tmp = tempfile.mkdtemp(prefix="owu-admin-")
        env = os.environ.copy()
        env["PYTHONPATH"] = GATEWAY_DIR
        env["OWU_REMOTE_STATE_DIR"] = tmp
        env.pop("OWU_REMOTE_PUBLIC_ORIGIN", None)
        proc = subprocess.run(
            [sys.executable, "-m", "owu_remote.admin", "enroll-token"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
