"""OWU-013 凭据保险箱（独立模块）。

把服务端内部使用的平台凭据以加密形式落盘到 ``data_dir``：

- ``vault.enc``：二进制帧（版本 + 盐 + nonce + scrypt 参数 + 密文长度 + tag + 密文）。
- ``vault.meta``：JSON 元数据（格式版本、时间、条目数），不含凭据名与值。

威胁模型见 ``work/vault-design.md``：只保护静态落盘数据，不防御已控主机、
内存抓取或弱口令离线破解。纯标准库实现（scrypt + HMAC-SHA256，encrypt-then-MAC），
不引入第三方加密依赖。

本模块不修改现有 OWU-012 登录行为；后端主线可通过 :func:`probe_vault` 与
:class:`Vault` 轻接口接入 ``/api/status`` 与后续登录集成。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

# ---- 格式常量 -------------------------------------------------------------

FORMAT_VERSION = 1
SALT_LEN = 16
NONCE_LEN = 16
TAG_LEN = 32
# 帧头：VERSION(1) SALT(16) NONCE(16) N(2BE) R(1) P(1) CT_LEN(4BE) TAG(32)
_HEADER_LEN = 1 + SALT_LEN + NONCE_LEN + 2 + 1 + 1 + 4 + TAG_LEN

# scrypt 参数（升级时写入帧头，旧参数按帧头解析）
SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 256 * 1024 * 1024

ENC_NAME = "vault.enc"
META_NAME = "vault.meta"

NAME_RE = re.compile(r"^[\w.-]{1,64}$", re.UNICODE)
MAX_VALUE_LEN = 4096
MIN_PASSWORD_LEN = 4
MAX_PASSWORD_LEN = 128

# ---- 异常类型（中文提示，不携带任何明文凭据） -----------------------------


class VaultError(Exception):
    """保险箱基础错误。"""


class VaultNotConfigured(VaultError):
    """保险箱尚未初始化。"""


class VaultLocked(VaultError):
    """保险箱已锁定，需要先解锁。"""


class VaultWrongPassword(VaultError):
    """主密码错误（标签校验失败）。"""


class VaultCorrupted(VaultError):
    """密文/元数据损坏或格式非法。"""


class VaultNameError(VaultError):
    """凭据名非法。"""


class VaultKeyNotFound(VaultError):
    """凭据不存在。"""


class VaultStatus(str, Enum):
    """保险箱可上报状态（不含任何敏感内容）。"""

    UNCONFIGURED = "unconfigured"
    LOCKED = "locked"
    READY = "ready"
    CORRUPTED = "corrupted"


_STATUS_LABELS = {
    VaultStatus.UNCONFIGURED: "未配置",
    VaultStatus.LOCKED: "已锁定",
    VaultStatus.READY: "正常",
    VaultStatus.CORRUPTED: "损坏",
}


def describe_status(status: VaultStatus) -> str:
    """返回状态的中文标签。"""
    return _STATUS_LABELS[status]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _aad(salt: bytes, nonce: bytes, n: int, r: int, p: int, ct_len: int) -> bytes:
    """认证关联数据（AAD）：帧头中除 tag 外的全部定长字段。"""
    return (
        bytes([FORMAT_VERSION])
        + salt
        + nonce
        + n.to_bytes(2, "big")
        + bytes([r, p])
        + ct_len.to_bytes(4, "big")
    )


class Vault:
    """单进程内的凭据保险箱。

    Parameters
    ----------
    data_dir:
        保险箱目录（与 ``Config.data_dir`` 一致）。
    master_password:
        可选；若保险箱已存在则构造时自动解锁。生产代码建议显式调用
        :meth:`unlock`，便于区分未配置/密码错误/损坏三类状态。
    """

    def __init__(self, data_dir: Path | str, master_password: str | None = None):
        self.data_dir = Path(data_dir)
        self.enc_path = self.data_dir / ENC_NAME
        self.meta_path = self.data_dir / META_NAME
        self._lock = threading.RLock()

        self._unlocked = False
        self._secrets: dict[str, str] = {}
        self._k_enc: bytes | None = None
        self._k_mac: bytes | None = None
        self._salt: bytes | None = None
        self._nonce: bytes | None = None
        self._created_at: str | None = None
        self._updated_at: str | None = None
        self._meta: dict = {}

        if master_password is not None and self.exists():
            self.unlock(master_password)

    # ---- 基础查询（不解锁） ---------------------------------------------

    def exists(self) -> bool:
        """两个落盘文件是否都存在。"""
        return self.enc_path.exists() and self.meta_path.exists()

    def status(self) -> VaultStatus:
        """进程内状态：未配置 / 已锁定 / 正常 / 损坏。"""
        if not self.exists():
            return VaultStatus.UNCONFIGURED
        if self._unlocked:
            return VaultStatus.READY
        ok, _ = self.check_integrity()
        return VaultStatus.LOCKED if ok else VaultStatus.CORRUPTED

    def check_integrity(self) -> tuple[bool, str]:
        """结构与元数据完整性校验（不做主密码校验）。

        返回 ``(是否正常, 中文说明)``，供体检/诊断模块调用。
        """
        with self._lock:
            if not self.exists():
                return False, "保险箱尚未初始化"
            try:
                frame = self.enc_path.read_bytes()
                meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            except OSError:
                return False, "保险箱文件读取失败"
            except json.JSONDecodeError:
                return False, "保险箱元数据损坏"
            if len(frame) < _HEADER_LEN:
                return False, "密文帧长度异常"
            if frame[0] != FORMAT_VERSION:
                return False, "密文格式版本不识别"
            ct_len = int.from_bytes(frame[37:41], "big")
            if len(frame) - _HEADER_LEN != ct_len:
                return False, "密文长度与记录不符"
            if not isinstance(meta, dict) or meta.get("format_version") != FORMAT_VERSION:
                return False, "元数据格式异常"
            return True, "结构完整（未做主密码校验）"

    # ---- 生命周期 -------------------------------------------------------

    @staticmethod
    def _validate_password(password: str) -> None:
        if not isinstance(password, str) or not (MIN_PASSWORD_LEN <= len(password) <= MAX_PASSWORD_LEN):
            raise VaultError(f"主密码长度需为 {MIN_PASSWORD_LEN}–{MAX_PASSWORD_LEN} 位")

    @staticmethod
    def _validate_name(name: str) -> None:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise VaultNameError("凭据名需为 1–64 位字母、数字、下划线、点或连字符")

    @staticmethod
    def _validate_value(value: str) -> None:
        if not isinstance(value, str) or not (1 <= len(value) <= MAX_VALUE_LEN):
            raise VaultError(f"凭据值需为 1–{MAX_VALUE_LEN} 位字符串")

    @staticmethod
    def _derive(
        password: str, salt: bytes, n: int, r: int, p: int
    ) -> tuple[bytes, bytes]:
        master = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=32,
            maxmem=SCRYPT_MAXMEM,
        )
        k_enc = hmac.new(master, b"owu-enc-v1", hashlib.sha256).digest()
        k_mac = hmac.new(master, b"owu-mac-v1", hashlib.sha256).digest()
        return k_enc, k_mac

    @staticmethod
    def _keystream(k_enc: bytes, nonce: bytes, length: int) -> bytes:
        out = bytearray()
        counter = 0
        while len(out) < length:
            block = hmac.new(
                k_enc, nonce + counter.to_bytes(4, "big"), hashlib.sha256
            ).digest()
            out.extend(block)
            counter += 1
        return bytes(out[:length])

    def create(self, master_password: str) -> None:
        """初始化保险箱（空载荷）；已存在则报错，不覆盖。"""
        self._validate_password(master_password)
        with self._lock:
            if self.exists():
                raise VaultError("保险箱已存在，不会覆盖；如需重置请备份后手动删除 vault.enc/vault.meta")
            self._salt = secrets.token_bytes(SALT_LEN)
            self._nonce = secrets.token_bytes(NONCE_LEN)
            self._k_enc, self._k_mac = self._derive(
                master_password, self._salt, SCRYPT_N, SCRYPT_R, SCRYPT_P
            )
            self._secrets = {}
            self._created_at = _now()
            self._updated_at = self._created_at
            self._persist()
            self._unlocked = True

    def unlock(self, master_password: str) -> None:
        """解锁保险箱；失败抛出 :class:`VaultWrongPassword` / :class:`VaultCorrupted`。"""
        with self._lock:
            if not self.exists():
                raise VaultNotConfigured("保险箱尚未初始化，请先执行 owu-vault init")
            try:
                frame = self.enc_path.read_bytes()
                meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            except OSError as exc:
                raise VaultCorrupted("保险箱文件读取失败") from exc
            except json.JSONDecodeError as exc:
                raise VaultCorrupted("保险箱元数据损坏") from exc

            if len(frame) < _HEADER_LEN:
                raise VaultCorrupted("密文帧长度异常")
            version = frame[0]
            salt = frame[1 : 1 + SALT_LEN]
            nonce = frame[1 + SALT_LEN : 1 + SALT_LEN + NONCE_LEN]
            n = int.from_bytes(frame[33:35], "big")
            r = frame[35]
            p = frame[36]
            ct_len = int.from_bytes(frame[37:41], "big")
            tag = frame[41 : 41 + TAG_LEN]
            ct = frame[41 + TAG_LEN :]
            if version != FORMAT_VERSION or len(ct) != ct_len:
                raise VaultCorrupted("密文帧格式与记录不符")

            k_enc, k_mac = self._derive(master_password, salt, n, r, p)
            aad = _aad(salt, nonce, n, r, p, ct_len)
            expected_tag = hmac.new(k_mac, aad + ct, hashlib.sha256).digest()
            if not hmac.compare_digest(expected_tag, tag):
                raise VaultWrongPassword("主密码错误")

            ks = self._keystream(k_enc, nonce, ct_len)
            plaintext = bytes(a ^ b for a, b in zip(ct, ks))
            try:
                payload = json.loads(plaintext.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise VaultCorrupted("保险箱载荷损坏，无法解析") from exc
            if not isinstance(payload, dict) or not isinstance(payload.get("secrets"), dict):
                raise VaultCorrupted("保险箱载荷结构非法")

            secrets: dict[str, str] = {}
            for name, value in payload["secrets"].items():
                self._validate_name(name)
                self._validate_value(value)
                secrets[name] = value

            self._salt = salt
            self._nonce = nonce
            self._k_enc = k_enc
            self._k_mac = k_mac
            self._secrets = secrets
            self._created_at = payload.get("created_at") or _now()
            self._updated_at = payload.get("updated_at") or self._created_at
            self._meta = meta
            self._unlocked = True

    def lock(self) -> None:
        """加锁：释放内存中的凭据与密钥引用，磁盘文件不变。"""
        with self._lock:
            self._secrets.clear()
            self._k_enc = None
            self._k_mac = None
            self._salt = None
            self._nonce = None
            self._unlocked = False

    def rotate_master_password(self, old_password: str, new_password: str) -> None:
        """更换主密码：校验旧密码后用新盐/nonce 重新加密；旧密码随即失效。"""
        self._validate_password(new_password)
        if hmac.compare_digest(old_password.encode("utf-8"), new_password.encode("utf-8")):
            raise VaultError("新主密码不能与旧主密码相同")
        with self._lock:
            self._verify_old_password(old_password)
            self._salt = secrets.token_bytes(SALT_LEN)
            self._nonce = secrets.token_bytes(NONCE_LEN)
            self._k_enc, self._k_mac = self._derive(
                new_password, self._salt, SCRYPT_N, SCRYPT_R, SCRYPT_P
            )
            self._updated_at = _now()
            self._persist()

    # ---- 凭据读写 -------------------------------------------------------

    def _require_unlocked(self) -> None:
        if not self._unlocked:
            raise VaultLocked("保险箱已锁定，请先解锁")

    def set_secret(self, name: str, value: str, *, overwrite: bool = True) -> None:
        """写入/覆盖一条凭据并原子落盘。"""
        self._require_unlocked()
        self._validate_name(name)
        self._validate_value(value)
        with self._lock:
            if not overwrite and name in self._secrets:
                raise VaultError(f"凭据 {name} 已存在；允许覆盖请传 overwrite=True")
            self._secrets[name] = value
            self._updated_at = _now()
            self._persist()

    def get_secret(self, name: str) -> str:
        """读取一条凭据；不存在抛 :class:`VaultKeyNotFound`。"""
        self._require_unlocked()
        self._validate_name(name)
        with self._lock:
            if name not in self._secrets:
                raise VaultKeyNotFound(f"未找到凭据 {name}")
            return self._secrets[name]

    def delete_secret(self, name: str) -> bool:
        """删除一条凭据并落盘；不存在抛 :class:`VaultKeyNotFound`。"""
        self._require_unlocked()
        self._validate_name(name)
        with self._lock:
            if name not in self._secrets:
                raise VaultKeyNotFound(f"未找到凭据 {name}")
            del self._secrets[name]
            self._updated_at = _now()
            self._persist()
            return True

    def list_names(self) -> list[str]:
        """返回排序后的凭据名列表（不含值）。"""
        self._require_unlocked()
        with self._lock:
            return sorted(self._secrets)

    # ---- 内部实现 -------------------------------------------------------

    def _verify_old_password(self, old_password: str) -> None:
        """用磁盘上的旧帧校验旧主密码（不改变内存状态）。"""
        if not self.exists():
            raise VaultNotConfigured("保险箱尚未初始化")
        try:
            frame = self.enc_path.read_bytes()
        except OSError as exc:
            raise VaultCorrupted("保险箱文件读取失败") from exc
        if len(frame) < _HEADER_LEN:
            raise VaultCorrupted("密文帧长度异常")
        salt = frame[1 : 1 + SALT_LEN]
        nonce = frame[1 + SALT_LEN : 1 + SALT_LEN + NONCE_LEN]
        n = int.from_bytes(frame[33:35], "big")
        r = frame[35]
        p = frame[36]
        ct_len = int.from_bytes(frame[37:41], "big")
        tag = frame[41 : 41 + TAG_LEN]
        ct = frame[41 + TAG_LEN :]
        _, k_mac = self._derive(old_password, salt, n, r, p)
        aad = _aad(salt, nonce, n, r, p, ct_len)
        expected_tag = hmac.new(k_mac, aad + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(expected_tag, tag):
            raise VaultWrongPassword("旧主密码错误")

    def _build_frame(self, plaintext: bytes) -> bytes:
        assert self._k_enc is not None and self._k_mac is not None
        assert self._salt is not None and self._nonce is not None
        ks = self._keystream(self._k_enc, self._nonce, len(plaintext))
        ct = bytes(a ^ b for a, b in zip(plaintext, ks))
        aad = _aad(self._salt, self._nonce, SCRYPT_N, SCRYPT_R, SCRYPT_P, len(ct))
        tag = hmac.new(self._k_mac, aad + ct, hashlib.sha256).digest()
        return (
            bytes([FORMAT_VERSION])
            + self._salt
            + self._nonce
            + SCRYPT_N.to_bytes(2, "big")
            + bytes([SCRYPT_R, SCRYPT_P])
            + len(ct).to_bytes(4, "big")
            + tag
            + ct
        )

    def _persist(self) -> None:
        payload = {
            "secrets": self._secrets,
            "created_at": self._created_at,
            "updated_at": self._updated_at,
        }
        plaintext = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self._nonce = secrets.token_bytes(NONCE_LEN)
        frame = self._build_frame(plaintext)
        meta = {
            "format_version": FORMAT_VERSION,
            "kdf": "scrypt",
            "created_at": self._created_at,
            "updated_at": self._updated_at,
            "secret_count": len(self._secrets),
        }
        self._atomic_write(self.enc_path, frame)
        self._atomic_write(
            self.meta_path,
            json.dumps(meta, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        )

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                # Windows 部分句柄不支持 fsync；替换前已落盘缓冲，容错跳过。
                pass
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def __repr__(self) -> str:
        return f"Vault(data_dir={self.data_dir!r}, status={self.status().value})"


def probe_vault(data_dir: Path | str) -> VaultStatus:
    """只读探测保险箱状态，不解锁、不读取凭据内容。

    供后端主线 ``/api/status`` 与体检模块调用。
    """
    base = Path(data_dir)
    enc_path = base / ENC_NAME
    meta_path = base / META_NAME
    if not enc_path.exists() and not meta_path.exists():
        return VaultStatus.UNCONFIGURED
    if not enc_path.exists() or not meta_path.exists():
        return VaultStatus.CORRUPTED
    try:
        frame = enc_path.read_bytes()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return VaultStatus.CORRUPTED
    if len(frame) < _HEADER_LEN or frame[0] != FORMAT_VERSION:
        return VaultStatus.CORRUPTED
    ct_len = int.from_bytes(frame[37:41], "big")
    if len(frame) - _HEADER_LEN != ct_len:
        return VaultStatus.CORRUPTED
    if not isinstance(meta, dict) or meta.get("format_version") != FORMAT_VERSION:
        return VaultStatus.CORRUPTED
    return VaultStatus.LOCKED
