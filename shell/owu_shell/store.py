"""Local SQLite store for the thin shell.

Only shell login data lives here. Chat history stays in Open WebUI, keyed by
the upstream user id. Sessions deliberately have no expiry; logging in once on
a device keeps the device logged in until explicit logout.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

PBKDF2_ITERATIONS = 200_000


def normalize_username(username: str) -> str:
    return username.strip().casefold()


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return salt.hex(), digest.hex()


def verify_password(password: str, salt_hex: str, password_hash: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return hmac.compare_digest(digest.hex(), password_hash)


def load_or_create_secret(data_dir: Path) -> bytes:
    """Return the per-install secret used to derive upstream user passwords.

    The secret lives beside ``shell.db`` (never in git). It lets the shell sign
    in again as a mapped Open WebUI user without storing that random password
    in plaintext.
    """
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "secret.key"
    if path.exists():
        secret = path.read_bytes().strip()
        if secret:
            return secret
    secret = secrets.token_hex(32).encode("ascii")
    path.write_bytes(secret)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return secret


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "shell.db"
        self._init_schema()
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(self.db_path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def _init_schema(self) -> None:
        with self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    username_norm TEXT NOT NULL UNIQUE,
                    password_salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    upstream_user_id TEXT NOT NULL,
                    upstream_email TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def username_exists(self, username_norm: str) -> bool:
        with self._connect() as con:
            row = con.execute(
                "SELECT 1 FROM users WHERE username_norm = ?", (username_norm,)
            ).fetchone()
        return row is not None

    def insert_user(
        self,
        *,
        user_id: str,
        username: str,
        username_norm: str,
        password_salt: str,
        password_hash: str,
        upstream_user_id: str,
        upstream_email: str,
    ) -> None:
        with self._connect() as con:
            con.execute(
                """
                INSERT INTO users (
                    id, username, username_norm, password_salt, password_hash,
                    upstream_user_id, upstream_email, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    username,
                    username_norm,
                    password_salt,
                    password_hash,
                    upstream_user_id,
                    upstream_email,
                    self._now(),
                ),
            )

    def get_user_by_username(self, username_norm: str) -> dict | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM users WHERE username_norm = ?", (username_norm,)
            ).fetchone()
        return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def resolve_owner_username(self, configured: str | None) -> str | None:
        """Resolve the quota owner: configured username, else earliest registered user."""
        if configured:
            row = self.get_user_by_username(normalize_username(configured))
            if row:
                return row["username"]
        with self._connect() as con:
            row = con.execute(
                "SELECT username FROM users ORDER BY created_at ASC, rowid ASC LIMIT 1"
            ).fetchone()
        return row["username"] if row else None

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._connect() as con:
            con.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at) VALUES (?, ?, ?)",
                (self._token_hash(token), user_id, self._now()),
            )
        return token

    def get_user_by_session(self, token: str) -> dict | None:
        if not token:
            return None
        with self._connect() as con:
            row = con.execute(
                """
                SELECT u.* FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (self._token_hash(token),),
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token: str) -> None:
        if not token:
            return
        with self._connect() as con:
            con.execute("DELETE FROM sessions WHERE token_hash = ?", (self._token_hash(token),))