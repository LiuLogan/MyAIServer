"""Diagnostic logging: per-component rotating files with redaction (OWU-014).

Rules:
- One file per probe component under ``<data_dir>/logs/<component>.log``.
- Rotation: 1 MB per file, 3 backups (about 4 MB total ceiling).
- Everything written is redacted; tails are redacted a second time as a
  safety net. Plaintext passwords / tokens / cookies / OAuth codes never
  reach disk, logs, reports or exceptions.
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Mapping

REDACTED = "[REDACTED]"

# Keys whose values must never be logged.
_SECRET_KEY_RE = re.compile(
    r"^(password|passwd|secret|token|cookie|authorization|api[_-]?key|apikey|bearer|"
    r"access_token|refresh_token|id_token|code|client_secret|private_key|key)$",
    re.IGNORECASE,
)

# ``key=value`` / ``key: value`` forms, including JSON header-ish text.
_PAIR_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|cookie|authorization|api[_-]?key|apikey|bearer|"
    r"access_token|refresh_token|id_token|code|client_secret|private_key|key)"
    r"\s*[:=]\s*\"?([^\s,;&\"']+)"
)

# JSON ``"key": "value"`` form.
_JSON_FIELD_RE = re.compile(
    r'(?i)("(?:password|passwd|secret|token|cookie|authorization|api[_-]?key|apikey|bearer|'
    r'access_token|refresh_token|id_token|code|client_secret|private_key|key)")\s*:\s*"([^"]*)"'
)

_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]+")
_COOKIE_RE = re.compile(r"(?i)\bCookie\s*:\s*[^\r\n]+")


def _is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY_RE.match(key.strip()))


def redact(text: Any) -> str:
    """Return ``text`` with every credential-shaped substring replaced."""
    if text is None:
        return ""
    out = str(text)
    out = _JSON_FIELD_RE.sub(lambda m: f'{m.group(1)}: "{REDACTED}"', out)
    # Bearer/Cookie headers first: the pair regex must not swallow the scheme
    # word as the secret value.
    out = _BEARER_RE.sub(f"Bearer {REDACTED}", out)
    out = _COOKIE_RE.sub(f"Cookie: {REDACTED}", out)
    out = _PAIR_RE.sub(lambda m: f"{m.group(1)}={REDACTED}", out)
    out = _JWT_RE.sub(REDACTED, out)
    out = _SK_RE.sub(REDACTED, out)
    return out


def redact_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    """Redact a dict: secret keys are masked, other values pass through."""
    result: dict[str, Any] = {}
    for key, value in data.items():
        if _is_secret_key(str(key)):
            result[str(key)] = REDACTED
        elif isinstance(value, Mapping):
            result[str(key)] = redact_mapping(value)
        else:
            result[str(key)] = redact(value)
    return result


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class DiagnosticsLogger:
    """Rotating file logger for one probe component."""

    def __init__(
        self,
        log_dir: Path | str,
        component: str,
        max_bytes: int = 1_048_576,
        backup_count: int = 3,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.component = component
        self.log_path = self.log_dir / f"{component}.log"
        self._lock = threading.Lock()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._handler = RotatingFileHandler(
            self.log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
            delay=True,
        )
        self._logger = logging.getLogger(f"owu.diag.{component}")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        if not self._logger.handlers:
            self._logger.addHandler(self._handler)

    def log(self, level: str, message: str, code: str | None = None, **details: Any) -> None:
        level_norm = level.upper()
        if level_norm not in ("INFO", "WARN", "ERROR"):
            level_norm = "INFO"
        parts = [redact(message)]
        if code:
            parts.append(f"[{redact(code)}]")
        safe_details = redact_mapping(details)
        if safe_details:
            detail_str = " ".join(f"{k}={v}" for k, v in safe_details.items())
            parts.append(detail_str)
        line = f"{_iso_now()} {level_norm:<5} {self.component} {' '.join(parts)}"
        with self._lock:
            self._handler.emit(logging.LogRecord(
                name=self._logger.name,
                level=getattr(logging, level_norm),
                pathname=__file__,
                lineno=0,
                msg=line,
                args=(),
                exc_info=None,
            ))

    def tail(self, lines: int = 200) -> list[str]:
        """Return the last ``lines`` records, redacted as a safety net."""
        if not self.log_path.exists():
            return []
        try:
            with self._lock:
                with self.log_path.open("r", encoding="utf-8", errors="replace") as fh:
                    all_lines = fh.readlines()
        except OSError:
            return []
        return [redact(line.rstrip("\n")) for line in all_lines[-lines:]]

    def close(self) -> None:
        with self._lock:
            self._handler.close()
            self._logger.removeHandler(self._handler)
