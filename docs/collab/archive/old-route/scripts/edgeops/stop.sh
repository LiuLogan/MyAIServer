#!/usr/bin/env bash
# edgeops/stop.sh - stop/disable/remove only the edgeops-managed localgpt-ui unit.
# Leaves /opt/localgpt-ui releases/current in place for inspection; touches nothing else.
set -Eeuo pipefail
umask 077

SERVICE="localgpt-ui"
UNIT_MARKER="# edgeops-localgpt-ui-managed"
UNIT_FILE="/etc/systemd/system/${SERVICE}.service"

die() { echo "ERROR: $*" >&2; exit 1; }

[[ "${EUID}" -eq 0 ]] || die "must run as root inside WSL OwuMobile"
command -v systemctl >/dev/null 2>&1 || die "systemctl not found"

if [[ ! -e "${UNIT_FILE}" && ! -L "${UNIT_FILE}" ]]; then
  echo "STOP_OK service=${SERVICE} already_absent=true"
  exit 0
fi

[[ -f "${UNIT_FILE}" ]] || die "refusing non-regular unit file: ${UNIT_FILE}"
grep -qF -- "${UNIT_MARKER}" "${UNIT_FILE}" || die "refusing to touch unmanaged unit: ${UNIT_FILE}"

systemctl stop "${SERVICE}.service" >/dev/null 2>&1 || true
systemctl disable "${SERVICE}.service" >/dev/null 2>&1 || true
if systemctl is-active --quiet "${SERVICE}.service" 2>/dev/null; then
  die "service still active; unit file left untouched"
fi
systemctl reset-failed "${SERVICE}.service" >/dev/null 2>&1 || true
rm -f -- "${UNIT_FILE}"
systemctl daemon-reload >/dev/null 2>&1 || true

echo "STOP_OK service=${SERVICE} stopped=true unit_removed=true releases_kept=true"