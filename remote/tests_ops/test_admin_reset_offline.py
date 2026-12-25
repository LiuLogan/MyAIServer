"""Offline admin CLI reset-all semantics, run in-process against a temp STATE_DIR.

The gateway code under remote/gateway is imported, but every state file lives
in a freshly created temp directory. /etc/owu-remote and /var/lib/owu-remote
are never touched, and no subprocess, systemd or network call is involved.
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REMOTE_DIR = Path(__file__).resolve().parents[1]
GATEWAY_DIR = REMOTE_DIR / "gateway"
sys.path.insert(0, str(GATEWAY_DIR))

from owu_remote import admin  # noqa: E402
from owu_remote.store import Store  # noqa: E402

ENV_BASE = {
    "OWU_REMOTE_PUBLIC_ORIGIN": "http://localhost:18443",
    "OWU_REMOTE_LISTEN": "127.0.0.1:18443",
    "OWU_REMOTE_UPSTREAM": "http://127.0.0.1:18080",
}


class AdminResetOfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="owu-reset-offline-")
        self._saved_env = os.environ.copy()
        os.environ.update(ENV_BASE)
        os.environ["OWU_REMOTE_STATE_DIR"] = self.tmp

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = admin.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def _seed(self, credential_id: bytes, public_key: bytes, label: str) -> None:
        store = Store(self.tmp)
        store.add_credential(credential_id, public_key, 0, label,
                             ["internal"], "platform", False)
        store.create_session("session-token-seed", 120)
        store.create_enroll_token(300)
        store.close()

    def test_reset_all_default_keeps_passkey_and_clears_sessions_and_tokens(self):
        secret = b"RESET_DEFAULT_PUBKEY_SECRET"
        self._seed(b"\x01" * 32, secret, "phone")

        rc, out, err = self._run("reset-all")
        self.assertEqual(rc, 0, err)
        self.assertIn("已清空会话与注册令牌", out)
        self.assertNotIn("删除全部 Passkey", out)

        store = Store(self.tmp)
        self.assertEqual(len(store.list_credentials()), 1)
        self.assertEqual(store.count_active_sessions(), 0)
        self.assertEqual(store.count_pending_tokens(), 0)
        store.close()

    def test_reset_all_purge_credentials_deletes_passkey(self):
        secret = b"RESET_PURGE_PUBKEY_SECRET"
        self._seed(b"\x02" * 32, secret, "laptop")

        rc, out, err = self._run("reset-all", "--purge-credentials")
        self.assertEqual(rc, 0, err)
        self.assertIn("删除全部 Passkey", out)

        store = Store(self.tmp)
        self.assertEqual(len(store.list_credentials()), 0)
        store.close()

    def test_status_after_reset_does_not_print_key_material(self):
        secret = b"STATUS_PUBKEY_SECRET_xyz"
        self._seed(b"\x03" * 32, secret, "phone")
        self._run("reset-all")

        rc, out, err = self._run("status")
        self.assertEqual(rc, 0, err)
        self.assertIn("credentials=1", out)
        self.assertNotIn(secret.decode(), out)
        self.assertNotIn("session-token-seed", out)
        self.assertNotIn("private_key", out.lower())


if __name__ == "__main__":
    unittest.main()
