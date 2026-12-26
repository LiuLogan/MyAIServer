#!/usr/bin/env python3
"""OWU-013 内部凭据保险箱 CLI。

子命令：
- ``init``                  初始化保险箱（设置主密码）
- ``set <凭据名>``           写入/覆盖一条内部凭据（值从环境变量/stdin/getpass 读，不进命令行）
- ``status``                查看保险箱状态（未配置/已锁定/正常/损坏，不显示凭据内容）
- ``rotate``                更换主密码（旧密码校验通过后生效）
- ``export-redacted-check`` 解锁后只列凭据名与条目数，校验完整性，不导出任何凭据值

安全约定：
- 主密码与凭据值**不作为命令行参数**传入（避免进入进程列表与 shell 历史）。
- 主密码读取顺序：环境变量 ``OWU_VAULT_PASSWORD`` → ``OWU_VAULT_PASSWORD_FILE`` 指向的受保护文件
  → 交互式 getpass 输入。
- 本脚本不打印、不回显任何凭据值；异常信息仅含中文状态说明。

测试/非交互场景可通过环境变量注入：``OWU_VAULT_PASSWORD``、``OWU_VAULT_NEW_PASSWORD``、
``OWU_VAULT_SECRET_VALUE``；不得在真实环境把它们写进仓库或启动脚本明文。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shell"))

from owu_shell.vault import (  # noqa: E402
    META_NAME,
    Vault,
    VaultError,
    probe_vault,
    describe_status,
)

PASSWORD_ENV = "OWU_VAULT_PASSWORD"
PASSWORD_FILE_ENV = "OWU_VAULT_PASSWORD_FILE"
NEW_PASSWORD_ENV = "OWU_VAULT_NEW_PASSWORD"
SECRET_VALUE_ENV = "OWU_VAULT_SECRET_VALUE"


def _default_data_dir() -> Path:
    raw = os.environ.get("OWU_SHELL_DATA_DIR", "").strip()
    return Path(raw).expanduser() if raw else ROOT / ".local" / "shell"


def _read_password_file(path: str) -> str:
    return Path(path).expanduser().read_text(encoding="utf-8").strip()


def _get_master_password(prompt: str) -> str:
    """读取当前主密码：环境变量 > 受保护文件 > 交互输入。"""
    env_value = os.environ.get(PASSWORD_ENV, "").strip()
    if env_value:
        return env_value
    file_path = os.environ.get(PASSWORD_FILE_ENV, "").strip()
    if file_path:
        return _read_password_file(file_path)
    return getpass.getpass(prompt)


def _get_new_password() -> str:
    """读取新主密码：环境变量 > 交互输入（两次确认）。"""
    env_value = os.environ.get(NEW_PASSWORD_ENV, "").strip()
    if env_value:
        return env_value
    first = getpass.getpass("设置新主密码（4–128 位）：")
    second = getpass.getpass("再次输入新主密码：")
    if first != second:
        raise VaultError("两次输入的新主密码不一致")
    return first


def _get_secret_value() -> str:
    """读取凭据值：环境变量 > 非交互 stdin 首行 > 交互 getpass。"""
    env_value = os.environ.get(SECRET_VALUE_ENV, "").strip()
    if env_value:
        return env_value
    if not sys.stdin.isatty():
        line = sys.stdin.readline().rstrip("\n").rstrip("\r")
        return line
    return getpass.getpass("凭据值（不回显）：")


def _meta_count(data_dir: Path) -> int | None:
    meta_path = data_dir / META_NAME
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        count = meta.get("secret_count")
        return int(count) if isinstance(count, int) else None
    except (OSError, json.JSONDecodeError, ValueError, AttributeError):
        return None


def _cmd_init(args: argparse.Namespace) -> int:
    vault = Vault(args.data_dir)
    if vault.exists():
        print("保险箱已存在，不会覆盖；如需重置请备份后手动删除 vault.enc/vault.meta", file=sys.stderr)
        return 1
    password = _get_new_password()
    vault.create(password)
    print("保险箱初始化完成（空载荷）。后续用 `owu-vault set <凭据名>` 录入内部凭据。")
    return 0


def _cmd_set(args: argparse.Namespace) -> int:
    vault = Vault(args.data_dir)
    password = _get_master_password("请输入主密码解锁保险箱：")
    vault.unlock(password)
    value = _get_secret_value()
    vault.set_secret(args.name, value)
    print(f"凭据 {args.name} 已保存（共 {len(vault.list_names())} 条，值不回显）。")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    status = probe_vault(args.data_dir)
    count = _meta_count(args.data_dir)
    extra = f"，凭据条目数：{count}" if count is not None else ""
    print(f"保险箱状态：{describe_status(status)}{extra}")
    if status.value == "corrupted":
        print("提示：密文或元数据损坏，请从备份恢复 vault.enc/vault.meta。", file=sys.stderr)
        return 2
    if status.value == "unconfigured":
        print("提示：尚未初始化，执行 `owu-vault init`。")
    return 0


def _cmd_rotate(args: argparse.Namespace) -> int:
    vault = Vault(args.data_dir)
    old = _get_master_password("请输入旧主密码：")
    new = _get_new_password()
    vault.rotate_master_password(old, new)
    print("主密码已更换；旧密码随即失效。")
    return 0


def _cmd_export_redacted_check(args: argparse.Namespace) -> int:
    vault = Vault(args.data_dir)
    password = _get_master_password("请输入主密码解锁保险箱：")
    vault.unlock(password)
    ok, message = vault.check_integrity()
    names = vault.list_names()
    print(f"完整性校验：{'正常' if ok else '异常'}（{message}）")
    print(f"凭据条目数：{len(names)}")
    for name in names:
        print(f"- {name}")
    print("（仅列凭据名，未导出任何凭据值）")
    return 0 if ok else 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OWU-013 内部凭据保险箱：初始化、写入、状态、改密与脱敏体检",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="保险箱目录（默认 OWU_SHELL_DATA_DIR 或仓库 .local/shell）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="初始化保险箱并设置主密码")

    p_set = sub.add_parser("set", help="写入/覆盖一条内部凭据（值不进命令行）")
    p_set.add_argument("name", help="凭据名，如 openwebui_admin / terminal_bearer")

    sub.add_parser("status", help="查看保险箱状态（不显示凭据内容）")
    sub.add_parser("rotate", help="更换主密码")
    sub.add_parser(
        "export-redacted-check",
        help="解锁后只列凭据名并校验完整性，不导出凭据值",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    args.data_dir = Path(args.data_dir).expanduser() if args.data_dir else _default_data_dir()

    handlers = {
        "init": _cmd_init,
        "set": _cmd_set,
        "status": _cmd_status,
        "rotate": _cmd_rotate,
        "export-redacted-check": _cmd_export_redacted_check,
    }
    try:
        return handlers[args.command](args)
    except VaultError as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"操作失败：文件读写错误（{exc.__class__.__name__}）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
