#!/usr/bin/env python3
r"""One-click health check for OwuMobile (OWU-014).

Read-only self-check: prints each dependency's traffic-light status, impact,
next step, verification method and log location. It never restarts services,
refreshes tokens, deletes volumes or exposes anything publicly.

Usage (Windows PowerShell):

    ..\.local\shell-venv\Scripts\python.exe scripts\doctor.py
    python scripts\doctor.py --json
    python scripts\doctor.py --report diagnosis-report.txt
    python scripts\doctor.py --component webui
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SHELL_DIR = REPO_ROOT / "shell"
if str(SHELL_DIR) not in sys.path:
    sys.path.insert(0, str(SHELL_DIR))

from owu_shell.diagnostics import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
