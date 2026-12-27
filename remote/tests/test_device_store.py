"""Universal one-time device invite store coverage.

An invite is not bound to any account: any existing ordinary account can pair
it with its own native credentials, exactly once, atomically.  The invite row
still stores only digests, never plaintext codes or account addresses.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest

from owu_remote.store import Store


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _db_path(state_dir: str) -> str:
    return os.path.join(state_dir, "state.db")


def _table_columns(db_path: str, table: str) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(f"PRAGMA table_info({table})").fetchall()
    finally:
        conn.close()


class DeviceInviteStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="owu-device-store-")
        self.now = 1000.0
        self.store = Store(self.tmp, clock=lambda: self.now)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_create_invite_format_default_ttl_and_no_plaintext(self):
        code = self.store.create_device_invite()
        self.assertIsInstance(code, str)
        self.assertGreaterEqual(len(code), 16)
        self.assertRegex(code, r"^[A-Za-z0-9_-]+$")

        code2 = self.store.create_device_invite()
        self.assertNotEqual(code, code2)

        conn = sqlite3.connect(_db_path(self.tmp))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT * FROM device_invites").fetchall()
            # New code replaces the single active universal slot.
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(
                set(row.keys()),
                {"account_hash", "code_hash", "created_at", "expires_at", "used_at"},
            )
            self.assertEqual(row["code_hash"], _sha256(code2))
            self.assertEqual(row["created_at"], 1000)
            self.assertEqual(row["expires_at"], 1600)
            self.assertIsNone(row["used_at"])
            for r in rows:
                for value in tuple(r):
                    text = "" if value is None else str(value)
                    self.assertNotIn("example.com", text)
                    self.assertNotIn(code, text)
                    self.assertNotIn(code2, text)
        finally:
            conn.close()

    def test_check_is_read_only_and_consume_creates_session_once(self):
        code = self.store.create_device_invite()
        self.assertIs(self.store.check_device_invite(code), True)
        self.assertIs(self.store.check_device_invite(code), True)
        self.assertIs(self.store.check_device_invite("wrong"), False)
        self.assertEqual(self.store.count_active_sessions(), 0)

        self.assertIs(
            self.store.consume_device_invite("alice@example.com", "wrong", "bad-token", 600),
            False,
        )
        self.assertIsNone(self.store.get_session("bad-token", idle=600))
        self.assertIs(self.store.check_device_invite(code), True)

        token = "alice-device-token"
        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code, token, 300), True
        )
        sess = self.store.get_session(token, idle=600, touch=False)
        self.assertIsNotNone(sess)
        self.assertEqual(sess["device_account_hash"], _sha256("alice@example.com"))
        self.assertEqual(sess["created_at"], 1000)
        self.assertEqual(sess["expires_at"], 1300)
        self.assertEqual(sess["token_hash"], _sha256(token))

        self.assertIs(self.store.check_device_invite(code), False)
        self.assertIs(
            self.store.consume_device_invite("bob@example.com", code, "second-token", 300),
            False,
        )
        self.assertIsNone(self.store.get_session("second-token", idle=600))
        self.assertEqual(self.store.count_active_sessions(), 1)

    def test_universal_code_works_for_any_account_but_only_once(self):
        code = self.store.create_device_invite()
        self.assertIs(self.store.check_device_invite(code), True)

        # Universal code is consumed by whichever ordinary account uses it,
        # recording that actual account hash in the resulting session.
        self.assertIs(
            self.store.consume_device_invite(
                "  ALICE@Example.COM ", code, "alice-token", 600
            ),
            True,
        )
        alice_sess = self.store.get_session("alice-token", idle=600, touch=False)
        self.assertEqual(alice_sess["device_account_hash"], _sha256("alice@example.com"))

        # Same code cannot be used by anyone else afterwards.
        self.assertIs(self.store.check_device_invite(code), False)
        self.assertIs(
            self.store.consume_device_invite("bob@example.com", code, "bob-token", 600),
            False,
        )
        self.assertIsNone(self.store.get_session("bob-token", idle=600))
        self.assertEqual(self.store.count_active_sessions(), 1)

    def test_new_invite_replaces_old_code(self):
        code1 = self.store.create_device_invite()
        code2 = self.store.create_device_invite()
        self.assertNotEqual(code1, code2)

        self.assertIs(self.store.check_device_invite(code1), False)
        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code1, "tok1", 600),
            False,
        )
        self.assertIsNone(self.store.get_session("tok1", idle=600))
        self.assertIs(self.store.check_device_invite(code2), True)

        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code2, "tok2", 600), True
        )
        sess = self.store.get_session("tok2", idle=600, touch=False)
        self.assertEqual(sess["device_account_hash"], _sha256("alice@example.com"))

        code3 = self.store.create_device_invite()
        self.assertIs(self.store.check_device_invite(code2), False)
        self.assertIs(self.store.check_device_invite(code3), True)
        self.assertIs(
            self.store.consume_device_invite("bob@example.com", code3, "tok3", 600), True
        )

    def test_legacy_account_bound_invite_row_is_ignored_and_cleaned(self):
        conn = sqlite3.connect(_db_path(self.tmp))
        try:
            conn.execute(
                "INSERT INTO device_invites (account_hash, code_hash, created_at, expires_at, used_at) "
                "VALUES (?, ?, ?, ?, NULL)",
                (_sha256("legacy@example.com"), _sha256("legacy-code"), 900, 9999),
            )
            conn.commit()
        finally:
            conn.close()
        self.assertIs(self.store.check_device_invite("legacy-code"), False)
        new_code = self.store.create_device_invite()
        conn = sqlite3.connect(_db_path(self.tmp))
        try:
            rows = conn.execute("SELECT account_hash FROM device_invites").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertIs(self.store.check_device_invite("legacy-code"), False)
        self.assertIs(self.store.check_device_invite(new_code), True)

    def test_remark_and_usage_history_records_actual_account(self):
        code = self.store.create_device_invite("给张三的")
        history = self.store.list_device_invites()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["remark"], "给张三的")
        self.assertEqual(history[0]["status"], "active")
        self.assertIsNone(history[0]["used_account"])

        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code, "hist-tok", 600),
            True,
        )
        history = self.store.list_device_invites()
        self.assertEqual(history[0]["status"], "used")
        self.assertEqual(history[0]["used_account"], "alice@example.com")
        self.assertEqual(history[0]["used_at"], 1000)

        code2 = self.store.create_device_invite("李四")
        self.assertEqual(self.store.check_device_invite(code), False)
        self.assertEqual(self.store.check_device_invite(code2), True)
        history = self.store.list_device_invites()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["remark"], "李四")
        self.assertEqual(history[0]["status"], "active")
        self.assertEqual(history[1]["remark"], "给张三的")
        self.assertEqual(history[1]["status"], "used")
        self.assertEqual(history[1]["used_account"], "alice@example.com")

        self.store.create_device_invite("王五")
        history = self.store.list_device_invites()
        replaced = [row for row in history if row["remark"] == "李四"][0]
        self.assertEqual(replaced["status"], "replaced")
        self.assertIsNone(replaced["used_account"])

        with self.assertRaises(ValueError):
            self.store.create_device_invite("bad\nremark")
        with self.assertRaises(ValueError):
            self.store.create_device_invite("x" * 65)

    def test_expired_invite_is_rejected_without_session(self):
        code = self.store.create_device_invite(ttl=10)
        self.assertEqual(self.store.check_device_invite(code), True)
        self.now = 1009.5
        self.assertIs(self.store.check_device_invite(code), True)

        self.now = 1010.5
        self.assertIs(self.store.check_device_invite(code), False)
        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code, "expired-tok", 600),
            False,
        )
        self.assertIsNone(self.store.get_session("expired-tok", idle=600))
        self.assertEqual(self.store.count_active_sessions(), 0)

        new_code = self.store.create_device_invite(ttl=60)
        self.assertIs(self.store.check_device_invite(new_code), True)
        self.assertIs(
            self.store.consume_device_invite("alice@example.com", new_code, "fresh-tok", 60),
            True,
        )

    def test_failed_session_insert_rolls_back_invite_consumption(self):
        self.store.create_session("dup-token", 600)
        code = self.store.create_device_invite()

        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code, "dup-token", 600),
            False,
        )
        self.assertIs(self.store.check_device_invite(code), True)
        self.assertEqual(self.store.count_active_sessions(), 1)
        original = self.store.get_session("dup-token", idle=600, touch=False)
        self.assertIsNone(original["device_account_hash"])

        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code, "fresh-token", 600),
            True,
        )
        self.assertEqual(self.store.count_active_sessions(), 2)
        fresh = self.store.get_session("fresh-token", idle=600, touch=False)
        self.assertEqual(fresh["device_account_hash"], _sha256("alice@example.com"))
        self.assertIsNone(
            self.store.get_session("dup-token", idle=600, touch=False)["device_account_hash"]
        )

    def test_device_trust_binding_is_hashed_account_scoped_and_expires(self):
        self.assertIs(
            self.store.create_device_session(
                "alice@example.com",
                "trust-sess-token",
                600,
                device_token="device-token-1",
                device_ttl=100,
            ),
            True,
        )
        self.assertIsNotNone(
            self.store.get_session("trust-sess-token", idle=600, touch=False)
        )
        self.assertIs(self.store.device_trust_valid("alice@example.com", "device-token-1"), True)
        self.assertIs(self.store.device_trust_valid("  ALICE@Example.COM ", "device-token-1"), True)
        self.assertIs(self.store.device_trust_valid("bob@example.com", "device-token-1"), False)
        self.assertIs(self.store.device_trust_valid("alice@example.com", "wrong-token"), False)
        self.assertIs(self.store.device_trust_valid("alice@example.com", None), False)
        self.assertIs(self.store.device_trust_valid("alice@example.com", ""), False)

        conn = sqlite3.connect(_db_path(self.tmp))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT * FROM device_trust").fetchall()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(
                set(row.keys()),
                {"token_hash", "account_hash", "created_at", "last_used_at", "expires_at"},
            )
            self.assertEqual(row["token_hash"], _sha256("device-token-1"))
            self.assertEqual(row["account_hash"], _sha256("alice@example.com"))
            self.assertEqual(row["created_at"], 1000)
            self.assertEqual(row["expires_at"], 1100)
            for value in tuple(row):
                text = "" if value is None else str(value)
                self.assertNotIn("device-token-1", text)
                self.assertNotIn("alice", text)
        finally:
            conn.close()

        # last_used_at is touched on each successful check.
        self.now = 1050.0
        self.assertIs(self.store.device_trust_valid("alice@example.com", "device-token-1"), True)
        conn = sqlite3.connect(_db_path(self.tmp))
        try:
            last_used = conn.execute(
                "SELECT last_used_at FROM device_trust WHERE token_hash = ?",
                (_sha256("device-token-1"),),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(last_used, 1050)

        # Expired binding is rejected.
        self.now = 1100.5
        self.assertIs(self.store.device_trust_valid("alice@example.com", "device-token-1"), False)

        # Revocation is account-scoped and deletes only the matching row.
        self.assertIs(
            self.store.create_device_session(
                "alice@example.com",
                "trust-sess-2",
                600,
                device_token="device-token-2",
                device_ttl=1000,
            ),
            True,
        )
        self.assertIs(self.store.revoke_device_trust("bob@example.com", "device-token-2"), False)
        self.assertIs(self.store.device_trust_valid("alice@example.com", "device-token-2"), True)
        self.assertIs(self.store.revoke_device_trust("alice@example.com", "device-token-2"), True)
        self.assertIs(self.store.device_trust_valid("alice@example.com", "device-token-2"), False)

    def test_invite_consume_and_registration_bind_device_trust_atomically(self):
        # Invalid device_token args are rejected without consuming the invite.
        code = self.store.create_device_invite()
        self.assertIs(
            self.store.consume_device_invite(
                "alice@example.com", code, "tok-bad", 600,
                device_token="", device_ttl=1000,
            ),
            False,
        )
        self.assertIs(
            self.store.consume_device_invite(
                "alice@example.com", code, "tok-bad", 600,
                device_token="dev-tok-bad", device_ttl=0,
            ),
            False,
        )
        self.assertIs(self.store.check_device_invite(code), True)
        self.assertIsNone(self.store.get_session("tok-bad", idle=600))

        self.assertIs(
            self.store.consume_device_invite(
                "alice@example.com", code, "tok-ok", 600,
                device_token="dev-tok-ok", device_ttl=1000,
            ),
            True,
        )
        self.assertIs(self.store.check_device_invite(code), False)
        self.assertIs(self.store.device_trust_valid("alice@example.com", "dev-tok-ok"), True)
        self.assertIs(self.store.device_trust_valid("bob@example.com", "dev-tok-ok"), False)

        # Session insert failure rolls back invite AND device trust binding.
        self.store.create_session("dup-token", 600)
        code2 = self.store.create_device_invite()
        self.assertIs(
            self.store.consume_device_invite(
                "alice@example.com", code2, "dup-token", 600,
                device_token="dev-tok-rollback", device_ttl=1000,
            ),
            False,
        )
        self.assertIs(self.store.check_device_invite(code2), True)
        self.assertIs(self.store.device_trust_valid("alice@example.com", "dev-tok-rollback"), False)

        # complete_device_registration binds device trust and resolves by email.
        code3 = self.store.create_device_invite("新账号")
        email = "owu-u-test@owu.local"
        self.assertIs(
            self.store.complete_device_registration(
                "新账号", email, code3, "reg-session", 600,
                device_token="reg-device-token", device_ttl=2000,
            ),
            True,
        )
        mapped = self.store.get_device_user_by_email("OWU-U-TEST@OWU.LOCAL")
        self.assertIsNotNone(mapped)
        self.assertEqual(mapped["username"], "新账号")
        self.assertIsNone(self.store.get_device_user_by_email("missing@example.com"))
        self.assertIs(self.store.device_trust_valid(email, "reg-device-token"), True)
        self.assertIs(self.store.device_trust_valid("other@example.com", "reg-device-token"), False)

        # Duplicate registration rolls back device trust and keeps invite usable.
        code4 = self.store.create_device_invite()
        self.assertIs(
            self.store.complete_device_registration(
                "新账号", "owu-u-other@owu.local", code4, "reg-session-2", 600,
                device_token="reg-dup-token", device_ttl=2000,
            ),
            False,
        )
        self.assertIs(self.store.check_device_invite(code4), True)
        self.assertIs(self.store.device_trust_valid("owu-u-other@owu.local", "reg-dup-token"), False)

    def test_purge_and_reset_clear_device_trust(self):
        self.assertIs(
            self.store.create_device_session(
                "alice@example.com", "exp-sess", 5000,
                device_token="exp-device", device_ttl=10,
            ),
            True,
        )
        self.assertIs(
            self.store.create_device_session(
                "bob@example.com", "live-sess", 5000,
                device_token="live-device", device_ttl=2000,
            ),
            True,
        )
        self.now = 1100.0
        self.store.purge_expired()
        conn = sqlite3.connect(_db_path(self.tmp))
        try:
            hashes = [r[0] for r in conn.execute("SELECT token_hash FROM device_trust").fetchall()]
        finally:
            conn.close()
        self.assertEqual(hashes, [_sha256("live-device")])
        self.assertIs(self.store.device_trust_valid("bob@example.com", "live-device"), True)

        self.store.reset_all()
        conn = sqlite3.connect(_db_path(self.tmp))
        try:
            count = conn.execute("SELECT COUNT(*) FROM device_trust").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 0)

    def test_passkey_sessions_have_none_device_account_hash_and_revoke_works(self):
        self.store.create_session("passkey-token", 600)
        passkey = self.store.get_session("passkey-token", idle=600, touch=False)
        self.assertIsNotNone(passkey)
        self.assertIn("device_account_hash", passkey)
        self.assertIsNone(passkey["device_account_hash"])

        code = self.store.create_device_invite()
        self.assertIs(
            self.store.consume_device_invite("alice@example.com", code, "device-token", 600),
            True,
        )
        self.store.revoke_session("device-token")
        self.assertIsNone(self.store.get_session("device-token", idle=600))
        self.assertIsNotNone(self.store.get_session("passkey-token", idle=600, touch=False))
        self.assertEqual(self.store.count_active_sessions(), 1)

    def test_purge_and_reset_keep_credentials_and_passkey_mode(self):
        self.store.add_credential(
            credential_id=b"\x01" * 32,
            public_key=b"public-key",
            sign_count=0,
            label="passkey",
            transports=["internal"],
            device_type="singleDevice",
            backed_up=False,
        )
        self.store.create_session("pass-session", 1000)
        short_code = self.store.create_device_invite(ttl=10)

        self.now = 1500.0
        self.store.purge_expired()
        self.assertIs(self.store.check_device_invite(short_code), False)
        long_code = self.store.create_device_invite(ttl=600)
        self.assertIsNotNone(self.store.get_session("pass-session", idle=5000, touch=False))
        self.assertEqual(len(self.store.list_credentials()), 1)

        self.store.reset_all(purge_credentials=False)
        self.assertEqual(self.store.count_active_sessions(), 0)
        self.assertIs(self.store.check_device_invite(long_code), False)
        self.assertEqual(len(self.store.list_credentials()), 1)

        self.store.create_session("pass-after-reset", 600)
        sess = self.store.get_session("pass-after-reset", idle=600, touch=False)
        self.assertIsNone(sess["device_account_hash"])

        self.store.revoke_all_sessions()
        self.assertEqual(self.store.count_active_sessions(), 0)
        self.assertEqual(len(self.store.list_credentials()), 1)

        self.store.reset_all(purge_credentials=True)
        self.assertEqual(self.store.list_credentials(), [])


class DeviceInviteConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="owu-device-race-")
        self.now = 1000.0
        self.clock = lambda: self.now

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_same_store_concurrent_consume_succeeds_once(self):
        store = Store(self.tmp, clock=self.clock)
        try:
            code = store.create_device_invite()
            n = 8
            barrier = threading.Barrier(n)
            results = [None] * n
            errors = []

            def worker(i):
                try:
                    barrier.wait(timeout=5)
                    results[i] = store.consume_device_invite(
                        f"race{i}@example.com", code, f"tok-{i}", 600
                    )
                except Exception as exc:  # pragma: no cover
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            self.assertEqual(errors, [])
            self.assertEqual(results.count(True), 1)
            self.assertEqual(store.count_active_sessions(), 1)
            self.assertIs(store.check_device_invite(code), False)
            winner = results.index(True)
            sess = store.get_session(f"tok-{winner}", idle=600, touch=False)
            self.assertIsNotNone(sess)
            self.assertEqual(
                sess["device_account_hash"], _sha256(f"race{winner}@example.com")
            )
            for i in range(n):
                if i != winner:
                    self.assertIsNone(store.get_session(f"tok-{i}", idle=600, touch=False))
        finally:
            store.close()

    def test_multiple_connections_concurrent_consume_succeeds_once(self):
        stores = [Store(self.tmp, clock=self.clock) for _ in range(6)]
        try:
            code = stores[0].create_device_invite()
            n = len(stores)
            barrier = threading.Barrier(n)
            results = [None] * n
            errors = []

            def worker(i):
                try:
                    barrier.wait(timeout=5)
                    results[i] = stores[i].consume_device_invite(
                        f"multi{i}@example.com", code, f"conn-tok-{i}", 600
                    )
                except Exception as exc:  # pragma: no cover
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)

            self.assertEqual(errors, [])
            self.assertEqual(results.count(True), 1)
            winner = results.index(True)
            conn = sqlite3.connect(_db_path(self.tmp))
            conn.row_factory = sqlite3.Row
            try:
                sessions = conn.execute("SELECT * FROM sessions").fetchall()
                self.assertEqual(len(sessions), 1)
                self.assertEqual(
                    sessions[0]["device_account_hash"],
                    _sha256(f"multi{winner}@example.com"),
                )
                invite = conn.execute("SELECT * FROM device_invites").fetchone()
                self.assertIsNotNone(invite["used_at"])
            finally:
                conn.close()
            self.assertIs(stores[0].check_device_invite(code), False)
        finally:
            for s in stores:
                s.close()


class OldDatabaseMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="owu-device-olddb-")
        self.now = 1000.0
        self._create_old_db()
        self.store = Store(self.tmp, clock=lambda: self.now)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _create_old_db(self):
        conn = sqlite3.connect(_db_path(self.tmp))
        conn.executescript(
            """
            CREATE TABLE credentials (
                id_prefix TEXT PRIMARY KEY,
                credential_id BLOB UNIQUE NOT NULL,
                public_key BLOB NOT NULL,
                sign_count INTEGER NOT NULL,
                label TEXT NOT NULL,
                transports TEXT,
                device_type TEXT,
                backed_up INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                last_used_at INTEGER NOT NULL
            );
            CREATE TABLE sessions (
                token_hash TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE enroll_tokens (
                token_hash TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                used_at INTEGER
            );
            """
        )
        conn.execute(
            """
            INSERT INTO credentials
                (id_prefix, credential_id, public_key, sign_count, label,
                 transports, device_type, backed_up, created_at, last_used_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "0101010101010101",
                b"\x01" * 32,
                b"old-public-key",
                0,
                "old-passkey",
                "internal",
                "singleDevice",
                0,
                900,
                900,
            ),
        )
        conn.execute(
            "INSERT INTO sessions (token_hash, created_at, last_seen_at, expires_at) VALUES (?, ?, ?, ?)",
            (_sha256("passkey-token"), 900, 990, 2000),
        )
        conn.execute(
            "INSERT INTO enroll_tokens (token_hash, created_at, expires_at, used_at) VALUES (?, ?, ?, NULL)",
            (_sha256("enroll-token"), 900, 2000),
        )
        conn.commit()
        conn.close()

    def test_migration_adds_nullable_column_and_preserves_old_state(self):
        cols = {row["name"]: row for row in _table_columns(_db_path(self.tmp), "sessions")}
        self.assertIn("device_account_hash", cols)
        self.assertEqual(cols["device_account_hash"]["notnull"], 0)
        self.assertIsNone(cols["device_account_hash"]["dflt_value"])
        trust_cols = {
            row["name"] for row in _table_columns(_db_path(self.tmp), "device_trust")
        }
        self.assertEqual(
            trust_cols,
            {"token_hash", "account_hash", "created_at", "last_used_at", "expires_at"},
        )
        self.assertIs(self.store.device_trust_valid("old@example.com", "never-bound"), False)

        sess = self.store.get_session("passkey-token", idle=100, touch=False)
        self.assertIsNotNone(sess)
        self.assertEqual(sess["created_at"], 900)
        self.assertEqual(sess["last_seen_at"], 990)
        self.assertEqual(sess["expires_at"], 2000)
        self.assertIsNone(sess["device_account_hash"])

        creds = self.store.list_credentials()
        self.assertEqual(len(creds), 1)
        self.assertEqual(creds[0]["label"], "old-passkey")
        self.assertEqual(creds[0]["credential_id"], b"\x01" * 32)
        self.assertIs(self.store.peek_enroll_token("enroll-token"), True)

        code = self.store.create_device_invite(ttl=100)
        self.assertIs(
            self.store.consume_device_invite("Old@Example.COM", code, "device-token", 120),
            True,
        )
        dev_sess = self.store.get_session("device-token", idle=600, touch=False)
        self.assertEqual(dev_sess["device_account_hash"], _sha256("old@example.com"))
        self.assertEqual(dev_sess["expires_at"], 1120)
        self.assertIsNone(
            self.store.get_session("passkey-token", idle=100, touch=False)[
                "device_account_hash"
            ]
        )
        self.assertEqual(self.store.count_active_sessions(), 2)

        self.store.revoke_session("device-token")
        self.assertIsNone(self.store.get_session("device-token", idle=600))
        self.assertIsNotNone(self.store.get_session("passkey-token", idle=100, touch=False))
        self.assertEqual(len(self.store.list_credentials()), 1)

    def test_migrated_db_purge_and_reset_preserve_passkey_credential(self):
        code = self.store.create_device_invite(ttl=10)
        self.assertIs(self.store.check_device_invite(code), True)
        self.now = 3000.0
        self.store.purge_expired()
        self.assertEqual(self.store.count_active_sessions(), 0)
        self.assertIs(self.store.check_device_invite(code), False)
        self.assertEqual(len(self.store.list_credentials()), 1)

        self.store.reset_all()
        self.assertEqual(self.store.count_active_sessions(), 0)
        self.assertEqual(len(self.store.list_credentials()), 1)

        self.store.create_session("new-passkey-session", 600)
        sess = self.store.get_session("new-passkey-session", idle=600, touch=False)
        self.assertIsNotNone(sess)
        self.assertIsNone(sess["device_account_hash"])


if __name__ == "__main__":
    unittest.main()