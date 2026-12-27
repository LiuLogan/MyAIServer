"""Administrative CLI: ``python -m owu_remote.admin <command>``.

Reads settings from the environment or an env file (``--config-file`` /
``OWU_REMOTE_CONFIG_FILE``). Output never prints raw tokens or key material.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

from .config import Config
from .store import Store

_DEVICE_INVITE_TTL = 600
_ACCOUNT_RE = re.compile(
    r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)


def _auth_mode(cfg: Config) -> str:
    value = getattr(cfg, "auth_mode", "passkey")
    return str(value).strip().lower() if value is not None else "passkey"


def _valid_account(value: str) -> bool:
    return isinstance(value, str) and len(value) <= 254 and bool(_ACCOUNT_RE.fullmatch(value))


def _load_env_file(path: str | None) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path:
        return env
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export ") :].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="owu_remote.admin")
    parser.add_argument(
        "--config-file",
        default=os.environ.get("OWU_REMOTE_CONFIG_FILE"),
        help="环境变量文件路径（也可用 OWU_REMOTE_CONFIG_FILE 指定）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    enroll = sub.add_parser("enroll-token", help="生成一次性 Passkey 录入令牌")
    enroll.add_argument("--ttl", type=int, default=None, help="令牌有效期（秒）")
    enroll.add_argument("--token-only", action="store_true", help="只输出原始令牌")

    device_invite = sub.add_parser(
        "device-invite", help="生成通用新设备一次性邀请码（仅 invite 模式）"
    )
    # Accepted but ignored for compatibility with older local wrappers.
    device_invite.add_argument("--account", help=argparse.SUPPRESS)

    sub.add_parser("list-credentials", help="列出已录入的 Passkey")
    delete = sub.add_parser("delete-credential", help="删除指定 Passkey")
    delete.add_argument("id_prefix")
    sub.add_parser("revoke-sessions", help="撤销全部会话")

    reset = sub.add_parser("reset-all", help="清空会话与注册令牌")
    reset.add_argument(
        "--purge-credentials", action="store_true", help="同时删除全部 Passkey"
    )
    sub.add_parser("status", help="输出网关状态（不含密钥/令牌）")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    env = dict(os.environ)
    env.update(_load_env_file(args.config_file))
    cfg = Config.from_env(env)

    if args.command == "device-invite":
        if _auth_mode(cfg) != "invite":
            print("错误: 当前认证模式不是 invite，无法生成设备邀请码", file=sys.stderr)
            return 2
        if not cfg.configured:
            print("错误: 未配置 OWU_REMOTE_PUBLIC_ORIGIN，无法生成设备邀请码", file=sys.stderr)
            return 2
        try:
            invite_store = Store(cfg.state_dir)
        except Exception:
            print("错误: 无法打开网关状态以生成设备邀请码", file=sys.stderr)
            return 1
        creator = getattr(invite_store, "create_device_invite", None)
        if not callable(creator):
            print("错误: 当前 Store 不支持设备邀请码接口", file=sys.stderr)
            return 2
        try:
            code = creator(ttl=_DEVICE_INVITE_TTL)
        except Exception:
            print("错误: 无法生成设备邀请码", file=sys.stderr)
            return 1
        if not isinstance(code, str) or not code or any(
            not (33 <= ord(ch) <= 126) for ch in code
        ):
            print("错误: 设备邀请码生成结果无效", file=sys.stderr)
            return 1
        sys.stdout.write(code + "\n")
        return 0

    store = Store(cfg.state_dir)

    if args.command == "enroll-token":
        if not cfg.configured:
            print("错误: 未配置 OWU_REMOTE_PUBLIC_ORIGIN，无法生成录入链接", file=sys.stderr)
            return 2
        ttl = args.ttl if args.ttl is not None else cfg.enroll_ttl
        token = store.create_enroll_token(ttl)
        url = f"{cfg.public_origin}/__owu_remote/enroll#token={token}"
        if args.token_only:
            print(token)
        else:
            print(f"ENROLL_URL={url}")
            print(f"有效期: {ttl} 秒；令牌仅可使用一次，token 位于 URL fragment，不会进入服务端日志。")
        return 0

    if args.command == "list-credentials":
        creds = store.list_credentials()
        if not creds:
            print("(无 Passkey)")
        for cred in creds:
            backup = "是" if cred["backed_up"] else "否"
            print(
                f"{cred['id_prefix']}  label={cred['label']}  "
                f"backed_up={backup}  created_at={cred['created_at']}  "
                f"last_used_at={cred['last_used_at']}"
            )
        return 0

    if args.command == "delete-credential":
        if store.delete_credential(args.id_prefix):
            print(f"已删除 {args.id_prefix}")
            return 0
        print(f"未找到凭证 {args.id_prefix}", file=sys.stderr)
        return 1

    if args.command == "revoke-sessions":
        count = store.revoke_all_sessions()
        print(f"已撤销 {count} 个会话")
        return 0

    if args.command == "reset-all":
        store.reset_all(purge_credentials=args.purge_credentials)
        print("已清空会话与注册令牌" + ("，并删除全部 Passkey" if args.purge_credentials else ""))
        return 0

    if args.command == "status":
        print(f"configured={cfg.configured}")
        print(f"public_origin={cfg.public_origin or '(未配置)'}")
        print(f"listen={cfg.listen_host}:{cfg.listen_port}")
        print(f"upstream={cfg.upstream}")
        print(f"credentials={len(store.list_credentials())}")
        print(f"active_sessions={store.count_active_sessions()}")
        print(f"pending_enroll_tokens={store.count_pending_tokens()}")
        return 0

    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
