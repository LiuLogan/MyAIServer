"""Configuration loading and validation for the owu-remote gateway.

All settings come from environment variables (see module-level constants).
``Config.from_env`` validates everything up front and raises ``ValueError`` on
misconfiguration so the gateway fails closed instead of exposing itself.
"""

from __future__ import annotations

import dataclasses
from urllib.parse import urlparse

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

DEFAULT_UPSTREAM = "http://127.0.0.1:18080"
DEFAULT_LISTEN = "127.0.0.1:18443"
DEFAULT_STATE_DIR = "/var/lib/owu-remote"
DEFAULT_AUTH_MODE = "passkey"
DEFAULT_INVITE_SESSION_TTL = 365 * 24 * 60 * 60
DEFAULT_INVITE_SESSION_IDLE = 90 * 24 * 60 * 60


def _is_loopback_host(host: str) -> bool:
    return host.strip().lower() in LOOPBACK_HOSTS


def _bool(env: dict, key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(env: dict, key: str, default: int) -> int:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        return int(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"环境变量 {key} 必须是整数，收到 {raw!r}") from exc


@dataclasses.dataclass(frozen=True)
class Config:
    """Validated gateway configuration."""

    upstream: str
    listen_host: str
    listen_port: int
    public_origin: str
    public_host: str
    public_scheme: str
    rp_id: str
    rp_name: str
    state_dir: str
    session_ttl: int
    session_idle: int
    challenge_ttl: int
    enroll_ttl: int
    max_body: int
    upstream_timeout: int
    cookie_secure: bool
    require_uv: bool
    force_cookie_secure: bool
    log_level: str
    max_failures: int
    failure_window: int
    trust_proxy: bool
    invite_session_ttl: int = DEFAULT_INVITE_SESSION_TTL
    invite_session_idle: int = DEFAULT_INVITE_SESSION_IDLE
    manage_credential_id: str = ""
    auth_mode: str = DEFAULT_AUTH_MODE
    provision_socket: str = ""
    model_catalog_path: str = "/etc/owu-remote/model-catalog.json"

    @property
    def configured(self) -> bool:
        """False when no public origin is configured (fail-closed mode)."""
        return bool(self.public_origin)

    @property
    def is_https(self) -> bool:
        return self.public_scheme == "https"

    @property
    def active_session_ttl(self) -> int:
        """Session lifetime for the selected authentication mode."""
        if self.auth_mode == "invite":
            return self.invite_session_ttl
        return self.session_ttl

    @property
    def active_session_idle(self) -> int:
        """Idle timeout for the selected authentication mode."""
        if self.auth_mode == "invite":
            return self.invite_session_idle
        return self.session_idle

    @classmethod
    def from_env(cls, env: dict) -> "Config":
        # --- upstream -----------------------------------------------------
        upstream = (env.get("OWU_REMOTE_UPSTREAM") or DEFAULT_UPSTREAM).strip()
        up = urlparse(upstream)
        if up.scheme not in ("http", "https"):
            raise ValueError("OWU_REMOTE_UPSTREAM 仅支持 http/https")
        if not up.hostname or not _is_loopback_host(up.hostname):
            raise ValueError("OWU_REMOTE_UPSTREAM 必须指向 loopback 地址")
        if (up.username is not None or up.password is not None or up.path not in ("", "/")
                or up.params or up.query or up.fragment or up.port == 0):
            raise ValueError("OWU_REMOTE_UPSTREAM 必须为不含凭据或路径的回环 origin")
        upstream = up.geturl().rstrip("/")

        # --- listen -------------------------------------------------------
        listen = (env.get("OWU_REMOTE_LISTEN") or DEFAULT_LISTEN).strip()
        if ":" not in listen:
            raise ValueError("OWU_REMOTE_LISTEN 必须是 host:port")
        listen_host, _, listen_port_raw = listen.rpartition(":")
        listen_host = listen_host.strip().lower()
        if not _is_loopback_host(listen_host):
            raise ValueError("OWU_REMOTE_LISTEN 只能绑定 loopback 地址，避免误暴露")
        try:
            listen_port = int(listen_port_raw)
        except ValueError as exc:
            raise ValueError("OWU_REMOTE_LISTEN 端口必须是整数") from exc
        if not 1 <= listen_port <= 65535:
            raise ValueError("OWU_REMOTE_LISTEN 端口超出范围")

        # --- public origin ------------------------------------------------
        public_origin = (env.get("OWU_REMOTE_PUBLIC_ORIGIN") or "").strip()
        public_host = ""
        public_scheme = ""
        rp_id = ""
        if public_origin:
            public_origin = public_origin.rstrip("/")
            po = urlparse(public_origin)
            if po.scheme not in ("http", "https"):
                raise ValueError("OWU_REMOTE_PUBLIC_ORIGIN 仅支持 http/https")
            if po.username or po.password:
                raise ValueError("OWU_REMOTE_PUBLIC_ORIGIN 不允许携带 userinfo")
            if po.path not in ("", "/") or po.query or po.fragment:
                raise ValueError("OWU_REMOTE_PUBLIC_ORIGIN 不允许携带 path/query")
            if not po.hostname:
                raise ValueError("OWU_REMOTE_PUBLIC_ORIGIN 缺少主机名")
            if po.scheme == "http" and not _is_loopback_host(po.hostname):
                raise ValueError("公网 OWU_REMOTE_PUBLIC_ORIGIN 必须使用 https")
            public_scheme = po.scheme
            public_host = po.hostname.lower()

            explicit_rp_id = (env.get("OWU_REMOTE_RP_ID") or "").strip()
            if explicit_rp_id:
                if explicit_rp_id != public_host and not public_host.endswith(
                    "." + explicit_rp_id
                ):
                    raise ValueError(
                        "OWU_REMOTE_RP_ID 必须等于 public host 或为其可注册后缀"
                    )
                rp_id = explicit_rp_id
            else:
                rp_id = public_host

        rp_name = (env.get("OWU_REMOTE_RP_NAME") or "OwuMobile").strip() or "OwuMobile"

        auth_mode = (env.get("OWU_REMOTE_AUTH_MODE") or DEFAULT_AUTH_MODE).strip().lower()
        if auth_mode not in ("passkey", "invite"):
            raise ValueError("OWU_REMOTE_AUTH_MODE 仅支持 passkey 或 invite")

        provision_socket = (env.get("OWU_REMOTE_PROVISION_SOCKET") or "").strip()
        if provision_socket:
            if not provision_socket.startswith("/") or len(provision_socket) > 200:
                raise ValueError("OWU_REMOTE_PROVISION_SOCKET 必须是绝对路径")
            if any(ch.isspace() or ord(ch) < 32 for ch in provision_socket):
                raise ValueError("OWU_REMOTE_PROVISION_SOCKET 含非法字符")

        manage_credential_id = (
            env.get("OWU_REMOTE_MANAGE_CREDENTIAL_ID") or ""
        ).strip().lower()
        if manage_credential_id and (
            len(manage_credential_id) != 16
            or any(ch not in "0123456789abcdef" for ch in manage_credential_id)
        ):
            raise ValueError(
                "OWU_REMOTE_MANAGE_CREDENTIAL_ID 必须是 16 位十六进制凭据标识"
            )

        model_catalog_path = (
            env.get("OWU_REMOTE_MODEL_CATALOG") or "/etc/owu-remote/model-catalog.json"
        ).strip()
        if model_catalog_path and (
            not model_catalog_path.startswith("/")
            or len(model_catalog_path) > 200
            or any(ch.isspace() or ord(ch) < 32 for ch in model_catalog_path)
        ):
            raise ValueError("OWU_REMOTE_MODEL_CATALOG 必须是绝对路径")

        cfg = cls(
            upstream=upstream,
            listen_host=listen_host,
            listen_port=listen_port,
            public_origin=public_origin,
            public_host=public_host,
            public_scheme=public_scheme,
            rp_id=rp_id,
            rp_name=rp_name,
            state_dir=(env.get("OWU_REMOTE_STATE_DIR") or DEFAULT_STATE_DIR).strip(),
            session_ttl=_int(env, "OWU_REMOTE_SESSION_TTL", 43200),
            session_idle=_int(env, "OWU_REMOTE_SESSION_IDLE", 14400),
            challenge_ttl=_int(env, "OWU_REMOTE_CHALLENGE_TTL", 300),
            enroll_ttl=_int(env, "OWU_REMOTE_ENROLL_TTL", 600),
            max_body=_int(env, "OWU_REMOTE_MAX_BODY", 23068672),
            upstream_timeout=_int(env, "OWU_REMOTE_UPSTREAM_TIMEOUT", 300),
            cookie_secure=_bool(env, "OWU_REMOTE_COOKIE_SECURE", True),
            require_uv=_bool(env, "OWU_REMOTE_REQUIRE_UV", True),
            force_cookie_secure=_bool(env, "OWU_REMOTE_FORCE_COOKIE_SECURE", True),
            log_level=(env.get("OWU_REMOTE_LOG_LEVEL") or "INFO").strip().upper(),
            max_failures=_int(env, "OWU_REMOTE_MAX_FAILURES", 10),
            failure_window=_int(env, "OWU_REMOTE_FAILURE_WINDOW", 300),
            trust_proxy=_bool(env, "OWU_REMOTE_TRUST_PROXY", False),
            invite_session_ttl=_int(
                env, "OWU_REMOTE_INVITE_SESSION_TTL", DEFAULT_INVITE_SESSION_TTL
            ),
            invite_session_idle=_int(
                env, "OWU_REMOTE_INVITE_SESSION_IDLE", DEFAULT_INVITE_SESSION_IDLE
            ),
            auth_mode=auth_mode,
            manage_credential_id=manage_credential_id,
            provision_socket=provision_socket,
            model_catalog_path=model_catalog_path,
        )
        if cfg.session_ttl <= 0 or cfg.session_idle <= 0:
            raise ValueError("会话 TTL/空闲超时必须为正数")
        if cfg.invite_session_ttl <= 0 or cfg.invite_session_idle <= 0:
            raise ValueError("设备邀请模式会话 TTL/空闲超时必须为正数")
        if min(cfg.max_body, cfg.upstream_timeout, cfg.max_failures, cfg.failure_window,
               cfg.challenge_ttl, cfg.enroll_ttl) <= 0:
            raise ValueError("请求和验证限额、超时必须为正数")
        if cfg.is_https and not (cfg.require_uv and cfg.force_cookie_secure):
            raise ValueError("HTTPS 必须启用用户验证和上游 Secure Cookie")
        return cfg
