"""Store coverage for administrator manage-page sessions.

Only a SHA-256 hash of the bearer token is stored, every row is bound to the
pinned manage credential prefix, and the lifetime is absolute.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

GATEWAY_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "gateway"))
if GATEWAY_DIR not in sys.path:
    sys.path.insert(0, GATEWAY_DIR)

from owu_remote.store import Store  # noqa: E402


class ManageSessionStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="owu-manage-store-")
        self.now = 1000.0
        self.store = Store(self.tmp, clock=lambda: self.now)
        self.prefix = "f6af73049ba81dd2"

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _rows(self):
        conn = sqlite3.connect(self.store._db_path)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute("SELECT * FROM manage_sessions").fetchall()
        finally:
            conn.close()

    def test_token_stored_as_hash_only_and_bound_to_credential(self):
        token = "opaque-admin-token-value"
        self.store.create_manage_session(token, self.prefix, ttl=1800)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["token_hash"], hashlib.sha256(token.encode("utf-8")).hexdigest()
        )
        self.assertNotEqual(rows[0]["token_hash"], token)
        self.assertEqual(rows[0]["credential_prefix"], self.prefix)
        self.assertEqual(rows[0]["created_at"], 1000)
        self.assertEqual(rows[0]["expires_at"], 2800)

        sess = self.store.get_manage_session(token, self.prefix)
        self.assertIsNotNone(sess)
        self.assertEqual(sess["expires_at"], 2800)
        # Wrong credential binding or unknown token is rejected.
        self.assertIsNone(self.store.get_manage_session(token, "0" * 16))
        self.assertIsNone(self.store.get_manage_session("other-token", self.prefix))
        for bad in ("", None, 123):
            self.assertIsNone(self.store.get_manage_session(bad, self.prefix))

    def test_absolute_expiry_and_purge(self):
        self.store.create_manage_session("tok", self.prefix, ttl=1800)
        self.assertIsNotNone(self.store.get_manage_session("tok", self.prefix))
        self.now = 2801.0
        self.assertIsNone(self.store.get_manage_session("tok", self.prefix))
        self.store.purge_expired()
        self.assertEqual(self._rows(), [])

    def test_revoke_and_reset(self):
        self.store.create_manage_session("tok1", self.prefix, ttl=1800)
        self.store.create_manage_session("tok2", self.prefix, ttl=1800)
        self.store.revoke_manage_session("tok1")
        self.assertIsNone(self.store.get_manage_session("tok1", self.prefix))
        self.assertIsNotNone(self.store.get_manage_session("tok2", self.prefix))
        self.store.revoke_manage_session("")
        self.store.revoke_manage_session(None)
        self.assertEqual(len(self._rows()), 1)
        self.store.reset_all()
        self.assertEqual(self._rows(), [])


if __name__ == "__main__":
    unittest.main()