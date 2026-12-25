"""Shared helpers for offline operations tests.

Only reads repository text; never installs, uninstalls, starts services,
touches /etc /opt /var/lib /run, or talks to the network.
"""
from pathlib import Path

# tests_ops -> remote -> repo root
REPO_ROOT = Path(__file__).resolve().parents[2]
REMOTE_DIR = REPO_ROOT / "remote"


def read(rel: str) -> str:
    """Read a file under remote/ as UTF-8 text."""
    return (REMOTE_DIR / rel).read_text(encoding="utf-8")


def lines(rel: str) -> list[str]:
    return read(rel).splitlines()


def index_of(lines_list: list[str], needle: str) -> int:
    for i, line in enumerate(lines_list):
        if needle in line:
            return i
    raise AssertionError(f"line containing {needle!r} not found")


def contains(rel: str, needle: str) -> bool:
    return needle in read(rel)
