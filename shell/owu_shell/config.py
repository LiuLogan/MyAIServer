"""Configuration for the OwuMobile thin shell.

Environment variables are validated once at startup. Secrets are never stored
in the repository and are kept out of ``repr`` output.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

DEFAULT_UPSTREAM = "http://127.0.0.1:18080"
DEFAULT_ADMIN_EMAIL = "<your-native-admin-email>"
DEFAULT_QUOTA_URL = "https://chatgpt.com/backend-api/wham/usage"
SHELL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SHELL_DIR.parent


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclasses.dataclass(frozen=True)
class Config:
    upstream: str
    listen_host: str
    listen_port: int
    data_dir: Path
    admin_email: str
    admin_password: str = dataclasses.field(repr=False)
    upstream_timeout: float = 20.0
    cookie_secure: bool = False
    static_dir: Path = SHELL_DIR / "static"
    owner_username: str | None = None
    codex_auth_path: Path | None = None
    quota_url: str = DEFAULT_QUOTA_URL

    @property
    def db_path(self) -> Path:
        return self.data_dir / "shell.db"

    @property
    def secret_path(self) -> Path:
        return self.data_dir / "secret.key"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        source = dict(os.environ if env is None else env)
        upstream = (source.get("OWU_SHELL_UPSTREAM") or DEFAULT_UPSTREAM).strip().rstrip("/")
        if not (upstream.startswith("http://") or upstream.startswith("https://")):
            raise ValueError("OWU_SHELL_UPSTREAM 必须以 http:// 或 https:// 开头")

        listen_host = (source.get("OWU_SHELL_LISTEN_HOST") or "127.0.0.1").strip()
        try:
            listen_port = int((source.get("OWU_SHELL_LISTEN_PORT") or "18081").strip())
        except ValueError as exc:
            raise ValueError("OWU_SHELL_LISTEN_PORT 必须是整数") from exc
        if not (0 <= listen_port <= 65535):
            raise ValueError("OWU_SHELL_LISTEN_PORT 超出端口范围")

        data_dir_raw = (source.get("OWU_SHELL_DATA_DIR") or "").strip()
        data_dir = Path(data_dir_raw).expanduser() if data_dir_raw else REPO_ROOT / ".local" / "shell"

        admin_email = (source.get("OWU_SHELL_ADMIN_EMAIL") or DEFAULT_ADMIN_EMAIL).strip()

        password_file = (source.get("OWU_SHELL_ADMIN_PASSWORD_FILE") or "").strip()
        admin_password = (source.get("OWU_SHELL_ADMIN_PASSWORD") or "").strip()
        if password_file:
            try:
                admin_password = Path(password_file).expanduser().read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValueError(f"无法读取 OWU_SHELL_ADMIN_PASSWORD_FILE：{password_file}") from exc
        if not admin_password:
            raise ValueError(
                "缺少 Open WebUI 管理员密码：请设置 OWU_SHELL_ADMIN_PASSWORD_FILE（推荐）"
                "或仅用于测试的 OWU_SHELL_ADMIN_PASSWORD"
            )

        try:
            timeout = float((source.get("OWU_SHELL_UPSTREAM_TIMEOUT") or "20").strip())
        except ValueError as exc:
            raise ValueError("OWU_SHELL_UPSTREAM_TIMEOUT 必须是数字") from exc
        if timeout <= 0:
            raise ValueError("OWU_SHELL_UPSTREAM_TIMEOUT 必须大于 0")

        owner_username = (source.get("OWU_SHELL_OWNER_USERNAME") or "").strip() or None

        codex_auth_raw = (source.get("OWU_SHELL_CODEX_AUTH_PATH") or "").strip()
        codex_auth_path = Path(codex_auth_raw).expanduser() if codex_auth_raw else None

        quota_url = (source.get("OWU_SHELL_QUOTA_URL") or DEFAULT_QUOTA_URL).strip()
        if not (quota_url.startswith("http://") or quota_url.startswith("https://")):
            raise ValueError("OWU_SHELL_QUOTA_URL 必须以 http:// 或 https:// 开头")

        return cls(
            upstream=upstream,
            listen_host=listen_host,
            listen_port=listen_port,
            data_dir=data_dir,
            admin_email=admin_email,
            admin_password=admin_password,
            upstream_timeout=timeout,
            cookie_secure=_bool(source.get("OWU_SHELL_COOKIE_SECURE"), False),
            owner_username=owner_username,
            codex_auth_path=codex_auth_path,
            quota_url=quota_url,
        )