"""SQLite persistence for credentials, sessions and enroll tokens.

Only SHA-256 hashes of bearer tokens are stored; credential secrets (public
keys, IDs) are stored as blobs. All access goes through a single lock and
parameterized SQL.
"""

from __future__ import annotations

import hashlib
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
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS enroll_tokens (
                    token_hash TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used_at INTEGER
                );
                """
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

    # --- maintenance ------------------------------------------------------

    def purge_expired(self) -> None:
        now = self._clock()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            self._conn.execute(
                "DELETE FROM enroll_tokens WHERE expires_at < ?", (now,)
            )

    def reset_all(self, purge_credentials: bool = False) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions")
            self._conn.execute("DELETE FROM enroll_tokens")
            if purge_credentials:
                self._conn.execute("DELETE FROM credentials")
