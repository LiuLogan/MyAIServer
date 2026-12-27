"""SQLite persistence for credentials, sessions and enroll tokens.

Only SHA-256 hashes of bearer tokens are stored; credential secrets (public
keys, IDs) are stored as blobs. All access goes through a single lock and
parameterized SQL.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from typing import Any, Optional


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class CredentialExistsError(Exception):
    """Raised when a credential with the same credential_id is already stored."""


class Store:
    def __init__(self, state_dir: str, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
        self._db_path = os.path.join(state_dir, "state.db")
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._apply_permissions()
        self._init_schema()

    def _apply_permissions(self) -> None:
        try:
            os.chmod(self._db_path, 0o600)
            os.chmod(os.path.dirname(self._db_path), 0o700)
        except OSError:
            # Permissions are best-effort on platforms without POSIX modes.
            pass

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS credentials (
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
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    device_account_hash TEXT
                );
                CREATE TABLE IF NOT EXISTS enroll_tokens (
                    token_hash TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS device_invites (
                    account_hash TEXT PRIMARY KEY,
                    code_hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS device_invite_records (
                    code_hash TEXT PRIMARY KEY,
                    remark TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used_at INTEGER,
                    used_account TEXT,
                    invalidated_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS device_users (
                    username TEXT NOT NULL,
                    username_key TEXT PRIMARY KEY,
                    native_email TEXT NOT NULL UNIQUE,
                    remark TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    invite_code_hash TEXT
                );
                CREATE TABLE IF NOT EXISTS device_trust (
                    token_hash TEXT PRIMARY KEY,
                    account_hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_used_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_device_trust_account
                    ON device_trust(account_hash);
                CREATE TABLE IF NOT EXISTS manage_sessions (
                    token_hash TEXT PRIMARY KEY,
                    credential_prefix TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_model_permissions (
                    username_key TEXT PRIMARY KEY,
                    models TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            session_columns = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(sessions)").fetchall()
            }
            if "device_account_hash" not in session_columns:
                self._conn.execute(
                    "ALTER TABLE sessions ADD COLUMN device_account_hash TEXT"
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- credentials -----------------------------------------------------

    @staticmethod
    def prefix_for(credential_id: bytes) -> str:
        return credential_id.hex()[:16]

    def add_credential(
        self,
        credential_id: bytes,
        public_key: bytes,
        sign_count: int,
        label: str,
        transports: Optional[list[str]],
        device_type: Optional[str],
        backed_up: bool,
    ) -> str:
        now = int(self._clock())
        prefix = self.prefix_for(credential_id)
        transports_text = ",".join(transports) if transports else None
        with self._lock, self._conn:
            try:
                self._conn.execute(
                    """
                    INSERT INTO credentials
                        (id_prefix, credential_id, public_key, sign_count, label,
                         transports, device_type, backed_up, created_at, last_used_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        prefix,
                        credential_id,
                        public_key,
                        int(sign_count),
                        label,
                        transports_text,
                        device_type,
                        1 if backed_up else 0,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise CredentialExistsError("credential already exists") from exc
        return prefix

    def list_credentials(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM credentials ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_credential(row) for row in rows]

    def get_credential(self, id_prefix: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM credentials WHERE id_prefix = ?", (id_prefix,)
            ).fetchone()
        return self._row_to_credential(row) if row else None

    def get_credential_by_id(self, credential_id: bytes) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM credentials WHERE credential_id = ?", (credential_id,)
            ).fetchone()
        return self._row_to_credential(row) if row else None

    def delete_credential(self, id_prefix: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM credentials WHERE id_prefix = ?", (id_prefix,)
            )
        return cur.rowcount > 0

    def update_usage(self, credential_id: bytes, sign_count: int) -> None:
        now = int(self._clock())
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE credentials SET sign_count = ?, last_used_at = ? WHERE credential_id = ?",
                (int(sign_count), now, credential_id),
            )

    @staticmethod
    def _row_to_credential(row: sqlite3.Row) -> dict[str, Any]:
        transports = row["transports"].split(",") if row["transports"] else []
        return {
            "id_prefix": row["id_prefix"],
            "credential_id": bytes(row["credential_id"]),
            "public_key": bytes(row["public_key"]),
            "sign_count": row["sign_count"],
            "label": row["label"],
            "transports": transports,
            "device_type": row["device_type"],
            "backed_up": bool(row["backed_up"]),
            "created_at": row["created_at"],
            "last_used_at": row["last_used_at"],
        }

    # --- sessions --------------------------------------------------------

    def create_session(self, token: str, ttl: int) -> None:
        now = int(self._clock())
        token_hash = _hash_token(token)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO sessions (token_hash, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (token_hash, now, now, now + int(ttl)),
            )

    def get_session(self, token: str, idle: int, *, touch: bool = True) -> Optional[dict[str, Any]]:
        now = self._clock()
        token_hash = _hash_token(token)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < now or row["last_seen_at"] + idle < now:
                return None
            if touch:
                self._conn.execute(
                    "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
                    (int(now), token_hash),
                )
        return {
            "token_hash": row["token_hash"],
            "created_at": row["created_at"],
            "last_seen_at": int(now) if touch else row["last_seen_at"],
            "expires_at": row["expires_at"],
            "device_account_hash": row["device_account_hash"],
        }

    def revoke_session(self, token: str) -> None:
        token_hash = _hash_token(token)
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def revoke_all_sessions(self) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM sessions")
        return cur.rowcount

    def count_active_sessions(self) -> int:
        now = self._clock()
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM sessions WHERE expires_at >= ?", (now,)
            ).fetchone()
        return int(row["n"])

    # --- administrator manage-page sessions --------------------------------
    # Separate from ordinary login sessions: only a SHA-256 hash of the bearer
    # token is stored, each row is bound to the pinned manage credential
    # prefix, and the TTL is absolute (a page entry is verified once).

    def create_manage_session(
        self, token: str, credential_prefix: str, ttl: int
    ) -> None:
        now = int(self._clock())
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO manage_sessions
                    (token_hash, credential_prefix, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    _hash_token(token),
                    credential_prefix,
                    now,
                    now,
                    now + int(ttl),
                ),
            )

    def get_manage_session(
        self, token: str, credential_prefix: str, *, touch: bool = True
    ) -> Optional[dict[str, Any]]:
        if (
            not isinstance(token, str)
            or not token
            or not isinstance(credential_prefix, str)
            or not credential_prefix
        ):
            return None
        now = self._clock()
        token_hash = _hash_token(token)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM manage_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if row["credential_prefix"] != credential_prefix:
                return None
            if row["expires_at"] < now:
                return None
            if touch:
                self._conn.execute(
                    "UPDATE manage_sessions SET last_seen_at = ? WHERE token_hash = ?",
                    (int(now), token_hash),
                )
        return {
            "token_hash": row["token_hash"],
            "credential_prefix": row["credential_prefix"],
            "created_at": row["created_at"],
            "last_seen_at": int(now) if touch else row["last_seen_at"],
            "expires_at": row["expires_at"],
        }

    def revoke_manage_session(self, token: str) -> None:
        if not isinstance(token, str) or not token:
            return
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM manage_sessions WHERE token_hash = ?",
                (_hash_token(token),),
            )

    # --- enroll tokens ----------------------------------------------------

    def create_enroll_token(self, ttl: int) -> str:
        import secrets

        token = secrets.token_urlsafe(32)
        now = int(self._clock())
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO enroll_tokens (token_hash, created_at, expires_at, used_at)
                VALUES (?, ?, ?, NULL)
                """,
                (_hash_token(token), now, now + int(ttl)),
            )
        return token

    def peek_enroll_token(self, token: str) -> bool:
        now = self._clock()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM enroll_tokens WHERE token_hash = ?", (_hash_token(token),)
            ).fetchone()
        if not row or row["used_at"] is not None:
            return False
        return row["expires_at"] >= now

    def consume_enroll_token(self, token: str) -> bool:
        now = int(self._clock())
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                UPDATE enroll_tokens SET used_at = ?
                WHERE token_hash = ? AND used_at IS NULL AND expires_at >= ?
                """,
                (now, _hash_token(token), now),
            )
        return cur.rowcount > 0

    def count_pending_tokens(self) -> int:
        now = self._clock()
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM enroll_tokens WHERE used_at IS NULL AND expires_at >= ?",
                (now,),
            ).fetchone()
        return int(row["n"])

    # --- device invites ---------------------------------------------------

    # Single global slot for universal one-time invites.  The legacy schema
    # keys rows by account_hash; this sentinel keeps the existing table
    # migratable without ever binding an invite to a real account.
    _GLOBAL_INVITE_KEY = "__owu_global_invite__"

    @staticmethod
    def _normalize_device_account(account: str) -> str:
        return account.strip().lower()

    @classmethod
    def _device_account_hash(cls, account: str) -> str:
        return _hash_token(cls._normalize_device_account(account))

    @staticmethod
    def _valid_device_token(token: Any) -> bool:
        return isinstance(token, str) and 1 <= len(token) <= 512

    def _insert_device_trust(
        self,
        account_hash: str,
        token: str,
        ttl: int,
        now_int: int,
    ) -> None:
        """Insert a device trust token hash.  Caller holds the lock/tx."""
        self._conn.execute(
            """
            INSERT INTO device_trust
                (token_hash, account_hash, created_at, last_used_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                _hash_token(token),
                account_hash,
                now_int,
                now_int,
                now_int + int(ttl),
            ),
        )

    def _check_device_binding_args(
        self, device_token: Any, device_ttl: Any
    ) -> bool:
        if device_token is None:
            return True
        if not self._valid_device_token(device_token):
            return False
        return isinstance(device_ttl, (int, float)) and int(device_ttl) > 0

    def device_trust_valid(self, account: str, token: object) -> bool:
        """Return whether a device cookie token is bound to ``account`` and live."""
        if not isinstance(account, str) or not self._valid_device_token(token):
            return False
        token_hash = _hash_token(token)
        account_hash = self._device_account_hash(account)
        now = self._clock()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1 FROM device_trust
                WHERE token_hash = ? AND account_hash = ? AND expires_at >= ?
                """,
                (token_hash, account_hash, now),
            ).fetchone()
            if row is None:
                return False
            try:
                with self._conn:
                    self._conn.execute(
                        """
                        UPDATE device_trust SET last_used_at = ?
                        WHERE token_hash = ? AND account_hash = ?
                        """,
                        (int(now), token_hash, account_hash),
                    )
            except sqlite3.Error:
                pass
        return True

    def revoke_device_trust(self, account: str, token: object) -> bool:
        """Delete a device trust binding (only for the matching account)."""
        if not isinstance(account, str) or not self._valid_device_token(token):
            return False
        token_hash = _hash_token(token)
        account_hash = self._device_account_hash(account)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM device_trust WHERE token_hash = ? AND account_hash = ?",
                (token_hash, account_hash),
            )
            return cur.rowcount > 0

    def create_device_session(
        self,
        account: str,
        token: str,
        ttl: int,
        *,
        device_token: Optional[str] = None,
        device_ttl: int = 0,
    ) -> bool:
        """Open a device-bound session, optionally binding a trusted device token."""
        if (
            not isinstance(account, str)
            or not isinstance(token, str)
            or not token
            or not self._check_device_binding_args(device_token, device_ttl)
        ):
            return False
        account_hash = self._device_account_hash(account)
        token_hash = _hash_token(token)
        now = self._clock()
        now_int = int(now)
        with self._lock:
            try:
                with self._conn:
                    self._conn.execute(
                        """
                        INSERT INTO sessions
                            (token_hash, created_at, last_seen_at, expires_at, device_account_hash)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (token_hash, now_int, now_int, now_int + int(ttl), account_hash),
                    )
                    if device_token is not None:
                        self._insert_device_trust(
                            account_hash, device_token, device_ttl, now_int
                        )
            except sqlite3.IntegrityError:
                return False
        return True

    def create_device_invite(self, remark: str = "", ttl: int = 600) -> str:
        import secrets

        if not isinstance(remark, str):
            raise ValueError("remark must be a string")
        remark = remark.strip()
        if len(remark) > 64 or any(ord(ch) < 32 or ord(ch) == 127 for ch in remark):
            raise ValueError("invalid remark")
        # 16 random bytes (128 bits) -> 22 URL-safe characters, easy to forward.
        code = secrets.token_urlsafe(16)
        code_hash = _hash_token(code)
        now = int(self._clock())
        with self._lock, self._conn:
            # New code replaces the previous active code; legacy account-bound
            # rows are removed so only the current universal code can work.
            self._conn.execute(
                "DELETE FROM device_invites WHERE account_hash != ?",
                (self._GLOBAL_INVITE_KEY,),
            )
            self._conn.execute(
                """
                INSERT INTO device_invites
                    (account_hash, code_hash, created_at, expires_at, used_at)
                VALUES (?, ?, ?, ?, NULL)
                ON CONFLICT(account_hash) DO UPDATE SET
                    code_hash = excluded.code_hash,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at,
                    used_at = NULL
                """,
                (self._GLOBAL_INVITE_KEY, code_hash, now, now + int(ttl)),
            )
            self._conn.execute(
                """
                UPDATE device_invite_records
                SET invalidated_at = ?
                WHERE used_at IS NULL AND invalidated_at IS NULL
                """,
                (now,),
            )
            self._conn.execute(
                """
                INSERT INTO device_invite_records
                    (code_hash, remark, created_at, expires_at, used_at, used_account, invalidated_at)
                VALUES (?, ?, ?, ?, NULL, NULL, NULL)
                """,
                (code_hash, remark, now, now + int(ttl)),
            )
        return code

    def check_device_invite(self, code: str) -> bool:
        if not isinstance(code, str):
            return False
        code_hash = _hash_token(code)
        now = self._clock()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1 FROM device_invites
                WHERE account_hash = ? AND code_hash = ?
                  AND used_at IS NULL AND expires_at >= ?
                """,
                (self._GLOBAL_INVITE_KEY, code_hash, now),
            ).fetchone()
        return row is not None

    def peek_device_invite(self, code: str) -> Optional[dict[str, Any]]:
        """Return {remark, created_at, expires_at} for a usable invite, else None."""
        if not isinstance(code, str):
            return None
        code_hash = _hash_token(code)
        now = self._clock()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT remark FROM device_invite_records
                WHERE code_hash = ? AND used_at IS NULL AND invalidated_at IS NULL
                  AND expires_at >= ?
                """,
                (code_hash, now),
            ).fetchone()
            if row is None:
                return None
            live = self._conn.execute(
                """
                SELECT 1 FROM device_invites
                WHERE account_hash = ? AND code_hash = ?
                  AND used_at IS NULL AND expires_at >= ?
                """,
                (self._GLOBAL_INVITE_KEY, code_hash, now),
            ).fetchone()
        if live is None:
            return None
        return {"remark": row["remark"] or ""}

    def consume_device_invite(
        self, account: str, code: str, token: str, ttl: int,
        *, display_account: Optional[str] = None,
        device_token: Optional[str] = None, device_ttl: int = 0,
    ) -> bool:
        if not isinstance(account, str) or not isinstance(code, str):
            return False
        if not self._check_device_binding_args(device_token, device_ttl):
            return False
        account_hash = self._device_account_hash(account)
        display = (
            display_account.strip()
            if isinstance(display_account, str) and display_account.strip()
            else self._normalize_device_account(account)
        )
        code_hash = _hash_token(code)
        token_hash = _hash_token(token)
        now = self._clock()
        now_int = int(now)
        with self._lock:
            try:
                with self._conn:
                    cur = self._conn.execute(
                        """
                        UPDATE device_invites SET used_at = ?
                        WHERE account_hash = ? AND code_hash = ?
                          AND used_at IS NULL AND expires_at >= ?
                        """,
                        (now_int, self._GLOBAL_INVITE_KEY, code_hash, now),
                    )
                    if cur.rowcount != 1:
                        return False
                    self._conn.execute(
                        """
                        INSERT INTO sessions
                            (token_hash, created_at, last_seen_at, expires_at, device_account_hash)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (token_hash, now_int, now_int, now_int + int(ttl), account_hash),
                    )
                    if device_token is not None:
                        self._insert_device_trust(
                            account_hash, device_token, device_ttl, now_int
                        )
                    rec = self._conn.execute(
                        """
                        UPDATE device_invite_records
                        SET used_at = ?, used_account = ?
                        WHERE code_hash = ? AND used_at IS NULL
                        """,
                        (now_int, display, code_hash),
                    )
                    if rec.rowcount == 0:
                        self._conn.execute(
                            """
                            INSERT OR IGNORE INTO device_invite_records
                                (code_hash, remark, created_at, expires_at, used_at, used_account, invalidated_at)
                            VALUES (?, '', ?, ?, ?, ?, NULL)
                            """,
                            (code_hash, now_int, now_int, now_int, display),
                        )
            except sqlite3.IntegrityError:
                return False
        return True

    # --- ordinary username -> random native email map ---------------------

    @staticmethod
    def _normalize_username(username: str) -> str:
        return username.strip().casefold()

    def get_device_user(self, username: str) -> Optional[dict[str, Any]]:
        if not isinstance(username, str) or not username.strip():
            return None
        key = self._normalize_username(username)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM device_users WHERE username_key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        return {
            "username": row["username"],
            "native_email": row["native_email"],
            "remark": row["remark"] or "",
            "created_at": row["created_at"],
        }

    def get_device_user_by_email(self, native_email: str) -> Optional[dict[str, Any]]:
        """Look up a newly registered ordinary user by its native email alias."""
        if not isinstance(native_email, str) or not native_email.strip():
            return None
        email = native_email.strip().lower()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM device_users WHERE native_email = ?", (email,)
            ).fetchone()
        if row is None:
            return None
        return {
            "username": row["username"],
            "native_email": row["native_email"],
            "remark": row["remark"] or "",
            "created_at": row["created_at"],
        }

    def device_username_exists(self, username: str) -> bool:
        return self.get_device_user(username) is not None

    def resolve_device_account(self, account: str) -> tuple[str, Optional[str]]:
        """Map a gateway username to its random native email.

        Email-shaped input is passed through as a native account (legacy/direct).
        Returns (native_email, display_username_or_None).
        """
        value = account.strip()
        if "@" in value:
            return value.lower(), None
        user = self.get_device_user(value)
        if user is None:
            return value.lower(), None
        return user["native_email"], user["username"]

    def complete_device_registration(
        self, username: str, native_email: str, code: str, token: str, ttl: int,
        *, device_token: Optional[str] = None, device_ttl: int = 0,
    ) -> bool:
        """Atomically consume invite, map username -> fake email and open session."""
        if not isinstance(username, str) or not isinstance(native_email, str):
            return False
        if not self._check_device_binding_args(device_token, device_ttl):
            return False
        code_hash = _hash_token(code)
        token_hash = _hash_token(token)
        account_hash = self._device_account_hash(native_email)
        now = self._clock()
        now_int = int(now)
        with self._lock:
            try:
                with self._conn:
                    cur = self._conn.execute(
                        """
                        UPDATE device_invites SET used_at = ?
                        WHERE account_hash = ? AND code_hash = ?
                          AND used_at IS NULL AND expires_at >= ?
                        """,
                        (now_int, self._GLOBAL_INVITE_KEY, code_hash, now),
                    )
                    if cur.rowcount != 1:
                        return False
                    rec = self._conn.execute(
                        """
                        SELECT remark FROM device_invite_records
                        WHERE code_hash = ? AND used_at IS NULL
                        """,
                        (code_hash,),
                    ).fetchone()
                    remark = (rec["remark"] or "") if rec is not None else ""
                    self._conn.execute(
                        """
                        INSERT INTO device_users
                            (username, username_key, native_email, remark, created_at, invite_code_hash)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            username,
                            self._normalize_username(username),
                            native_email.lower(),
                            remark,
                            now_int,
                            code_hash,
                        ),
                    )
                    self._conn.execute(
                        """
                        INSERT INTO sessions
                            (token_hash, created_at, last_seen_at, expires_at, device_account_hash)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (token_hash, now_int, now_int, now_int + int(ttl), account_hash),
                    )
                    if device_token is not None:
                        self._insert_device_trust(
                            account_hash, device_token, device_ttl, now_int
                        )
                    updated = self._conn.execute(
                        """
                        UPDATE device_invite_records
                        SET used_at = ?, used_account = ?
                        WHERE code_hash = ? AND used_at IS NULL
                        """,
                        (now_int, username.strip(), code_hash),
                    )
                    if updated.rowcount == 0:
                        self._conn.execute(
                            """
                            INSERT OR IGNORE INTO device_invite_records
                                (code_hash, remark, created_at, expires_at, used_at, used_account, invalidated_at)
                            VALUES (?, '', ?, ?, ?, ?, NULL)
                            """,
                            (code_hash, now_int, now_int, now_int,
                             username.strip()),
                        )
            except sqlite3.IntegrityError:
                return False
        return True

    def list_device_users(self, limit: int = 100) -> list[dict[str, Any]]:
        try:
            limit = max(1, min(int(limit), 300))
        except (TypeError, ValueError):
            limit = 100
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT username, remark, created_at FROM device_users
                ORDER BY created_at DESC, rowid DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "username": row["username"],
                "remark": row["remark"] or "",
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def list_device_invites(self, limit: int = 50) -> list[dict]:
        """Return recent invite records without codes/hashes (admin history)."""
        try:
            limit = max(1, min(int(limit), 200))
        except (TypeError, ValueError):
            limit = 50
        now = int(self._clock())
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT remark, created_at, expires_at, used_at, used_account, invalidated_at
                FROM device_invite_records
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out = []
        for row in rows:
            if row["used_at"] is not None:
                status = "used"
            elif row["invalidated_at"] is not None:
                status = "replaced"
            elif row["expires_at"] < now:
                status = "expired"
            else:
                status = "active"
            out.append(
                {
                    "remark": row["remark"] or "",
                    "status": status,
                    "created_at": row["created_at"],
                    "expires_at": row["expires_at"],
                    "used_at": row["used_at"],
                    "used_account": row["used_account"],
                }
            )
        return out

    # --- per-user model permissions (stage 1: frontend visibility) ---------
    #
    # A row means "explicitly restricted": ``models`` is the JSON list of
    # allowed model ids (``[]`` = no model selectable).  No row means default
    # open (all models).  New users therefore default to all models.

    def device_username_key(self, username: str) -> Optional[str]:
        if not isinstance(username, str) or not username.strip():
            return None
        return self._normalize_username(username)

    def get_user_model_permissions(self, username: str) -> Optional[dict[str, Any]]:
        key = self.device_username_key(username)
        if key is None:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT models, updated_at FROM user_model_permissions WHERE username_key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        try:
            models = json.loads(row["models"])
        except Exception:
            models = []
        if not isinstance(models, list):
            models = []
        return {
            "restricted": True,
            "models": [m for m in models if isinstance(m, str)],
            "updated_at": row["updated_at"],
        }

    def list_user_model_permissions(self) -> dict[str, list[str]]:
        """Return {username_key: [allowed model ids]} for explicitly restricted users."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT username_key, models FROM user_model_permissions"
            ).fetchall()
        out: dict[str, list[str]] = {}
        for row in rows:
            try:
                models = json.loads(row["models"])
            except Exception:
                models = []
            if not isinstance(models, list):
                models = []
            out[row["username_key"]] = [m for m in models if isinstance(m, str)]
        return out

    def set_user_model_permissions(self, username: str, models: list[str]) -> bool:
        key = self.device_username_key(username)
        if key is None or not isinstance(models, list):
            return False
        clean: list[str] = []
        for item in models:
            if not isinstance(item, str) or not item:
                return False
            if item not in clean:
                clean.append(item)
        now = int(self._clock())
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO user_model_permissions (username_key, models, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(username_key) DO UPDATE SET
                    models = excluded.models,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(clean, ensure_ascii=False), now),
            )
        return True

    def clear_user_model_permissions(self, username: str) -> bool:
        key = self.device_username_key(username)
        if key is None:
            return False
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM user_model_permissions WHERE username_key = ?", (key,)
            )
        return cur.rowcount > 0

    def get_model_permission_by_account_hash(
        self, account_hash: str
    ) -> Optional[dict[str, Any]]:
        """Resolve a gateway session's device_account_hash to a restriction.

        Returns ``None`` when the account is unknown or unrestricted (default
        open); otherwise ``{"username_key": ..., "models": [...]}``.
        """
        if not isinstance(account_hash, str) or not account_hash:
            return None
        with self._lock:
            users = self._conn.execute(
                "SELECT username_key, native_email FROM device_users"
            ).fetchall()
            key = None
            for row in users:
                if self._device_account_hash(row["native_email"]) == account_hash:
                    key = row["username_key"]
                    break
            if key is None:
                return None
            perm = self._conn.execute(
                "SELECT models FROM user_model_permissions WHERE username_key = ?",
                (key,),
            ).fetchone()
        if perm is None:
            return None
        try:
            models = json.loads(perm["models"])
        except Exception:
            models = []
        if not isinstance(models, list):
            models = []
        return {
            "username_key": key,
            "models": [m for m in models if isinstance(m, str)],
        }

    # --- maintenance ------------------------------------------------------

    def purge_expired(self) -> None:
        now = self._clock()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            self._conn.execute(
                "DELETE FROM enroll_tokens WHERE expires_at < ?", (now,)
            )
            self._conn.execute(
                "DELETE FROM device_invites WHERE expires_at < ?", (now,)
            )
            self._conn.execute(
                "DELETE FROM device_trust WHERE expires_at < ?", (now,)
            )
            self._conn.execute(
                "DELETE FROM manage_sessions WHERE expires_at < ?", (now,)
            )

    def reset_all(self, purge_credentials: bool = False) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions")
            self._conn.execute("DELETE FROM enroll_tokens")
            self._conn.execute("DELETE FROM device_invites")
            self._conn.execute("DELETE FROM device_invite_records")
            self._conn.execute("DELETE FROM device_trust")
            self._conn.execute("DELETE FROM manage_sessions")
            self._conn.execute("DELETE FROM device_users")
            self._conn.execute("DELETE FROM user_model_permissions")
            if purge_credentials:
                self._conn.execute("DELETE FROM credentials")
