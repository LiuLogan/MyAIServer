#!/usr/bin/env bash
# edgeops/stage.sh - isolated WSL loopback deployment for LocalGPT UI on 127.0.0.1:18089.
# Scope: /opt/localgpt-ui and /etc/systemd/system/localgpt-ui.service only.
# No downloads, no dependency installs, no gateway/Funnel/auth/data/container changes.
set -Eeuo pipefail
umask 077

SERVICE="localgpt-ui"
UNIT_MARKER="# edgeops-localgpt-ui-managed"
UNIT_FILE="/etc/systemd/system/${SERVICE}.service"
APP_ROOT="/opt/localgpt-ui"
RELEASES_DIR="${APP_ROOT}/releases"
CURRENT_LINK="${APP_ROOT}/current"
APP_MARKER="${APP_ROOT}/.edgeops-managed"
PORT="18089"
BIND_HOST="127.0.0.1"
ENV_FILE="/etc/owu-remote/gateway.env"
PYTHON_BIN="/opt/owu-remote/venv/bin/python"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
FORK_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
BUILD_SRC="${FORK_DIR}/source/Local-GPT-UI/build"
EDGE_SRC="${FORK_DIR}/edge/serve.py"

PUBLIC_ORIGIN=""
PUBLIC_HOST=""
REL_VERSION=""
RELEASE_DIR=""
STAGE_DIR=""
BACKUP_DIR=""
TMP_UNIT=""
TMP_LINK=""

APP_ROOT_CREATED=0
MARKER_CREATED=0
RELEASE_CREATED=0
UNIT_INSTALLED=0
CURRENT_SWITCHED=0
SERVICE_MODIFIED=0

HAD_UNIT=0
HAD_CURRENT=0
OLD_CURRENT_TARGET=""
OLD_ACTIVE=0
OLD_ENABLED=0

log() { echo "[stage] $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

cleanup() {
  if [[ -n "${STAGE_DIR}" && -d "${STAGE_DIR}" ]]; then rm -rf -- "${STAGE_DIR}" 2>/dev/null || true; fi
  if [[ -n "${TMP_UNIT}" && -e "${TMP_UNIT}" ]]; then rm -f -- "${TMP_UNIT}" 2>/dev/null || true; fi
  if [[ -n "${TMP_LINK}" && -L "${TMP_LINK}" ]]; then rm -f -- "${TMP_LINK}" 2>/dev/null || true; fi
  if [[ -n "${BACKUP_DIR}" && -d "${BACKUP_DIR}" ]]; then rm -rf -- "${BACKUP_DIR}" 2>/dev/null || true; fi
}

rollback() {
  set +e
  log "rollback: restoring only edgeops localgpt-ui resources"

  if (( UNIT_INSTALLED == 1 || SERVICE_MODIFIED == 1 )); then
    systemctl stop "${SERVICE}.service" >/dev/null 2>&1 || true
    systemctl disable "${SERVICE}.service" >/dev/null 2>&1 || true
    systemctl reset-failed "${SERVICE}.service" >/dev/null 2>&1 || true
  fi

  if (( UNIT_INSTALLED == 1 )); then
    if (( HAD_UNIT == 1 )) && [[ -f "${BACKUP_DIR}/localgpt-ui.service" ]]; then
      local restore_tmp
      restore_tmp="$(mktemp /etc/systemd/system/.localgpt-ui.restore.XXXXXX 2>/dev/null || true)"
      if [[ -n "${restore_tmp}" ]]; then
        if cp -a -- "${BACKUP_DIR}/localgpt-ui.service" "${restore_tmp}" 2>/dev/null; then
          chmod 0644 -- "${restore_tmp}" 2>/dev/null || true
          mv -Tf -- "${restore_tmp}" "${UNIT_FILE}" 2>/dev/null || rm -f -- "${restore_tmp}" 2>/dev/null || true
        else
          rm -f -- "${restore_tmp}" 2>/dev/null || true
        fi
      fi
    else
      if [[ -f "${UNIT_FILE}" ]] && grep -qF -- "${UNIT_MARKER}" "${UNIT_FILE}" 2>/dev/null; then
        rm -f -- "${UNIT_FILE}" 2>/dev/null || true
      fi
    fi
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi

  if (( CURRENT_SWITCHED == 1 )); then
    if (( HAD_CURRENT == 1 )) && [[ -n "${OLD_CURRENT_TARGET}" ]]; then
      ln -sfn -- "${OLD_CURRENT_TARGET}" "${CURRENT_LINK}" 2>/dev/null || true
    elif [[ -L "${CURRENT_LINK}" ]]; then
      rm -f -- "${CURRENT_LINK}" 2>/dev/null || true
    fi
  fi

  if (( RELEASE_CREATED == 1 )) && [[ -n "${RELEASE_DIR}" && "${RELEASE_DIR}" == "${RELEASES_DIR}/"* ]]; then
    rm -rf -- "${RELEASE_DIR}" 2>/dev/null || true
  fi

  if (( UNIT_INSTALLED == 1 )) && (( HAD_UNIT == 1 )); then
    if (( OLD_ENABLED == 1 )); then systemctl enable "${SERVICE}.service" >/dev/null 2>&1 || true; fi
    if (( OLD_ACTIVE == 1 )); then systemctl restart "${SERVICE}.service" >/dev/null 2>&1 || true; fi
  fi

  if (( APP_ROOT_CREATED == 1 )); then
    rmdir -- "${RELEASES_DIR}" 2>/dev/null || true
    rm -f -- "${APP_MARKER}" 2>/dev/null || true
    rmdir -- "${APP_ROOT}" 2>/dev/null || true
  elif (( MARKER_CREATED == 1 )); then
    rm -f -- "${APP_MARKER}" 2>/dev/null || true
  fi
  log "rollback: done"
}

on_exit() {
  local rc=$?
  trap - EXIT
  if (( rc != 0 )); then
    if (( APP_ROOT_CREATED || MARKER_CREATED || RELEASE_CREATED || UNIT_INSTALLED || CURRENT_SWITCHED || SERVICE_MODIFIED )); then
      echo "STAGE_FAILED rc=${rc}; rolling back only resources created/changed by this run" >&2
      rollback
    fi
  fi
  cleanup
  exit "${rc}"
}
trap on_exit EXIT
trap 'exit 130' INT TERM

read_public_origin() {
  local count line value host
  [[ -r "${ENV_FILE}" ]] || die "cannot read ${ENV_FILE}"
  count="$(grep -c '^OWU_REMOTE_PUBLIC_ORIGIN=' -- "${ENV_FILE}" || true)"
  [[ "${count}" == "1" ]] || die "expected exactly one OWU_REMOTE_PUBLIC_ORIGIN entry in gateway.env"
  line="$(grep -m1 '^OWU_REMOTE_PUBLIC_ORIGIN=' -- "${ENV_FILE}")"
  value="${line#OWU_REMOTE_PUBLIC_ORIGIN=}"
  # Strict public origin: https:// + valid DNS labels, no port/path/query/whitespace/trailing slash.
  [[ "${value}" =~ ^https://([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$ ]] \
    || die "OWU_REMOTE_PUBLIC_ORIGIN is not a strict https://hostname origin"
  host="${value#https://}"
  (( ${#host} <= 253 )) || die "OWU_REMOTE_PUBLIC_ORIGIN hostname too long"
  printf '%s\n' "${value}"
}

preflight() {
  [[ "${EUID}" -eq 0 ]] || die "must run as root inside WSL OwuMobile"
  local c
  for c in systemctl curl ss setpriv sha256sum awk grep sed install cp mv ln mktemp ps id tr sort tar find; do
    command -v "${c}" >/dev/null 2>&1 || die "missing required command: ${c}"
  done

  [[ -d "${BUILD_SRC}" ]] || die "missing built frontend: ${BUILD_SRC}"
  [[ -f "${BUILD_SRC}/index.html" ]] || die "missing built frontend index.html"
  [[ -f "${EDGE_SRC}" && -s "${EDGE_SRC}" ]] || die "missing edge/serve.py (nothing changed; wait until the edge artifact exists)"

  [[ -x "${PYTHON_BIN}" ]] || die "python interpreter not executable: ${PYTHON_BIN}"
  "${PYTHON_BIN}" -c 'import aiohttp' >/dev/null 2>&1 || die "aiohttp unavailable in ${PYTHON_BIN}"
  # Verify DynamicUser-style unprivileged access without changing any permissions.
  setpriv --reuid=65534 --regid=65534 --clear-groups "${PYTHON_BIN}" -c 'import aiohttp' >/dev/null 2>&1 \
    || die "python/aiohttp not usable by an unprivileged user; refusing to widen permissions"

  PUBLIC_ORIGIN="$(read_public_origin)"
  PUBLIC_HOST="${PUBLIC_ORIGIN#https://}"

  if [[ -e "${APP_ROOT}" || -L "${APP_ROOT}" ]]; then
    [[ -d "${APP_ROOT}" && ! -L "${APP_ROOT}" ]] || die "${APP_ROOT} exists but is not a directory"
    [[ -f "${APP_MARKER}" ]] || die "refusing existing ${APP_ROOT} without edgeops management marker"
  fi

  if [[ -e "${UNIT_FILE}" || -L "${UNIT_FILE}" ]]; then
    [[ -f "${UNIT_FILE}" ]] || die "${UNIT_FILE} exists but is not a regular file"
    grep -qF -- "${UNIT_MARKER}" "${UNIT_FILE}" || die "refusing to replace unmanaged unit ${UNIT_FILE}"
    HAD_UNIT=1
    if systemctl is-active --quiet "${SERVICE}.service" 2>/dev/null; then OLD_ACTIVE=1; fi
    if systemctl is-enabled --quiet "${SERVICE}.service" 2>/dev/null; then OLD_ENABLED=1; fi
  fi

  if [[ -L "${CURRENT_LINK}" ]]; then
    HAD_CURRENT=1
    OLD_CURRENT_TARGET="$(readlink -- "${CURRENT_LINK}")"
  elif [[ -e "${CURRENT_LINK}" ]]; then
    die "${CURRENT_LINK} exists but is not a symlink"
  fi

  if ss -ltnH "sport = :${PORT}" 2>/dev/null | grep -q .; then
    if [[ "${HAD_UNIT}" != "1" ]] || ! systemctl is-active --quiet "${SERVICE}.service" 2>/dev/null; then
      die "port ${PORT} is already in use by another process"
    fi
  fi

  [[ -d /etc/systemd/system ]] || die "/etc/systemd/system is missing"
  log "preflight ok: build and serve.py present; origin format valid; port ${PORT} available"
}

compute_release_version() {
  local ver_base stamp fp pkg
  if [[ -n "${LOCALGPT_UI_VERSION:-}" ]]; then
    REL_VERSION="${LOCALGPT_UI_VERSION}"
  else
    pkg="${FORK_DIR}/source/Local-GPT-UI/package.json"
    ver_base=""
    if [[ -f "${pkg}" ]]; then
      ver_base="$(grep -m1 -E '"version"[[:space:]]*:[[:space:]]*"' -- "${pkg}" 2>/dev/null | sed -E 's/.*"version"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/' || true)"
    fi
    ver_base="${ver_base:-0.14.3}"
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    fp="$( { sha256sum "${BUILD_SRC}/index.html"; sha256sum "${EDGE_SRC}"; } | sha256sum | awk '{print substr($1,1,8)}' )"
    REL_VERSION="v${ver_base}-${stamp}-${fp}"
  fi
  [[ "${REL_VERSION}" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] || die "invalid release version"
  RELEASE_DIR="${RELEASES_DIR}/${REL_VERSION}"
  [[ ! -e "${RELEASE_DIR}" && ! -L "${RELEASE_DIR}" ]] || die "release already exists: ${REL_VERSION}"
}

deploy_release() {
  if [[ ! -e "${APP_ROOT}" ]]; then
    install -d -m 0755 -- "${APP_ROOT}"
    APP_ROOT_CREATED=1
  fi
  install -d -m 0755 -- "${RELEASES_DIR}"
  if [[ ! -f "${APP_MARKER}" ]]; then
    printf '%s\n' "managed by mobile-webui/work/fork/edgeops/stage.sh" > "${APP_MARKER}"
    chmod 0644 -- "${APP_MARKER}"
    MARKER_CREATED=1
  fi

  STAGE_DIR="$(mktemp -d "${RELEASES_DIR}/.staging-${REL_VERSION}.XXXXXX")"
  install -d -m 0755 -- "${STAGE_DIR}/build"
  tar --exclude='*.map' -C "${BUILD_SRC}" -cf - . | tar -C "${STAGE_DIR}/build" -xf -
  if [[ -n "$(find -P "${STAGE_DIR}/build" -mindepth 1 -name '*.map' -print -quit)" ]]; then
    die "source map files remained in staged build"
  fi
  cp -a -- "${EDGE_SRC}" "${STAGE_DIR}/serve.py"
  chmod -R a+rX,go-w -- "${STAGE_DIR}"
  chmod 0755 -- "${STAGE_DIR}"
  [[ -f "${STAGE_DIR}/build/index.html" && -f "${STAGE_DIR}/serve.py" ]] || die "staged release incomplete"

  mv -T -- "${STAGE_DIR}" "${RELEASE_DIR}"
  RELEASE_CREATED=1
  STAGE_DIR=""
  log "release staged: ${REL_VERSION}"
}

install_unit() {
  TMP_UNIT="$(mktemp /etc/systemd/system/.localgpt-ui.service.tmp.XXXXXX)"
  cat > "${TMP_UNIT}" <<EOF
${UNIT_MARKER}
# Managed by mobile-webui/work/fork/edgeops/stage.sh; do not edit by hand.
[Unit]
Description=LocalGPT UI loopback service (${BIND_HOST}:${PORT})
After=network.target

[Service]
Type=simple
DynamicUser=yes
SupplementaryGroups=
WorkingDirectory=${APP_ROOT}/current
ExecStart=${PYTHON_BIN} serve.py --dist ${APP_ROOT}/current/build --public-origin ${PUBLIC_ORIGIN}
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=2
TimeoutStartSec=20
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
CapabilityBoundingSet=
AmbientCapabilities=
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 -- "${TMP_UNIT}"
  mv -Tf -- "${TMP_UNIT}" "${UNIT_FILE}"
  UNIT_INSTALLED=1
  TMP_UNIT=""
  log "unit installed: ${UNIT_FILE}"
}

switch_current() {
  TMP_LINK="${APP_ROOT}/.current.new.$$"
  rm -f -- "${TMP_LINK}"
  ln -s -- "releases/${REL_VERSION}" "${TMP_LINK}"
  mv -Tf -- "${TMP_LINK}" "${CURRENT_LINK}"
  TMP_LINK=""
  CURRENT_SWITCHED=1
  [[ "$(readlink -- "${CURRENT_LINK}")" == "releases/${REL_VERSION}" ]] || die "symlink switch verification failed"
  log "current symlink switched atomically"
}

health_check() {
  local attempt path code ok=0 fail_detail="" addrs addr pid uid gw_uid
  for attempt in {1..20}; do
    ok=1
    if ! systemctl is-active --quiet "${SERVICE}.service"; then
      ok=0
      fail_detail="service-not-active"
      sleep 0.5
      continue
    fi
    for path in /health / /api/config; do
      code="$(curl --noproxy '*' --silent --show-error --max-time 5 --output /dev/null --write-out '%{http_code}' -H "Host: ${PUBLIC_HOST}" "http://${BIND_HOST}:${PORT}${path}" 2>/dev/null || true)"
      if [[ "${code}" != "200" ]]; then
        ok=0
        fail_detail="http${path}:${code:-000}"
        break
      fi
    done
    if [[ "${ok}" == "1" ]]; then break; fi
    sleep 0.5
  done
  if [[ "${ok}" != "1" ]]; then
    echo "health_check_failed=${fail_detail}" >&2
    return 1
  fi

  addrs="$(ss -ltnH "sport = :${PORT}" 2>/dev/null | awk '{print $4}' | sort -u)"
  [[ -n "${addrs}" ]] || { echo "listener missing on port ${PORT}" >&2; return 1; }
  while IFS= read -r addr; do
    if [[ "${addr}" != "${BIND_HOST}:${PORT}" ]]; then
      echo "unexpected listener address on port ${PORT}" >&2
      return 1
    fi
  done <<< "${addrs}"

  pid="$(systemctl show -p MainPID --value "${SERVICE}.service" 2>/dev/null || true)"
  if ! [[ "${pid}" =~ ^[0-9]+$ ]] || (( pid <= 1 )); then
    echo "invalid service MainPID" >&2
    return 1
  fi
  uid="$(ps -o uid= -p "${pid}" 2>/dev/null | tr -d ' ' || true)"
  if ! [[ "${uid}" =~ ^[0-9]+$ ]] || (( uid == 0 )); then
    echo "service must not run as root" >&2
    return 1
  fi
  if id -u owu-remote >/dev/null 2>&1; then
    gw_uid="$(id -u owu-remote)"
    if [[ "${uid}" == "${gw_uid}" ]]; then
      echo "service must not run as gateway user" >&2
      return 1
    fi
  fi
  return 0
}

activate_and_verify() {
  systemctl daemon-reload
  SERVICE_MODIFIED=1
  systemctl enable "${SERVICE}.service" >/dev/null 2>&1
  systemctl restart "${SERVICE}.service"
  if ! health_check; then
    die "health check failed for ${SERVICE} on ${BIND_HOST}:${PORT}"
  fi
  systemctl is-enabled --quiet "${SERVICE}.service" || die "service is not persistently enabled"
  log "health checks passed: /health / /api/config with Host header; listener ${BIND_HOST}:${PORT}"
}

main() {
  preflight
  compute_release_version
  BACKUP_DIR="$(mktemp -d /tmp/localgpt-ui-stage.XXXXXX)"
  chmod 0700 -- "${BACKUP_DIR}"
  if (( HAD_UNIT == 1 )); then
    cp -a -- "${UNIT_FILE}" "${BACKUP_DIR}/localgpt-ui.service"
  fi
  deploy_release
  install_unit
  switch_current
  activate_and_verify
  log "STAGE_OK release=${REL_VERSION} service=${SERVICE} bind=${BIND_HOST}:${PORT}"
}

main "$@"