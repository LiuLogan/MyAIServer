#!/usr/bin/env bash
# edgeops/exclude-maps.sh
# Move *.map files from <release>/build into <release>/excluded-maps (not served).
# Safety: only operates when /opt/localgpt-ui/current resolves directly to
# /opt/localgpt-ui/releases/<single-release>; build and private dir must be real dirs;
# never follows symlinks, never deletes files, never overwrites, idempotent; never touches
# Windows source build artifacts or anything outside that release.
set -Eeuo pipefail
umask 077

APP_ROOT="/opt/localgpt-ui"
RELEASES_DIR="${APP_ROOT}/releases"
CURRENT_LINK="${APP_ROOT}/current"
PRIVATE_NAME="excluded-maps"

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "[exclude-maps] $*"; }

[[ "${EUID}" -eq 0 ]] || die "must run as root"
for c in realpath find mkdir mv chmod; do
  command -v "${c}" >/dev/null 2>&1 || die "missing required command: ${c}"
done

# 1. Strictly validate the deployment layout without following unexpected symlinks.
[[ -d "${APP_ROOT}" && ! -L "${APP_ROOT}" ]] || die "${APP_ROOT} must be a real directory"
[[ -d "${RELEASES_DIR}" && ! -L "${RELEASES_DIR}" ]] || die "${RELEASES_DIR} must be a real directory"
[[ "$(realpath -e -- "${APP_ROOT}" 2>/dev/null || true)" == "${APP_ROOT}" ]] || die "${APP_ROOT} realpath mismatch"
[[ "$(realpath -e -- "${RELEASES_DIR}" 2>/dev/null || true)" == "${RELEASES_DIR}" ]] || die "${RELEASES_DIR} realpath mismatch"

[[ -L "${CURRENT_LINK}" ]] || die "${CURRENT_LINK} must be a symlink"
RESOLVED_CURRENT="$(realpath -e -- "${CURRENT_LINK}" 2>/dev/null || true)"
[[ -n "${RESOLVED_CURRENT}" ]] || die "cannot resolve ${CURRENT_LINK}"
[[ "${RESOLVED_CURRENT}" == "${RELEASES_DIR}/"* ]] || die "current must resolve under ${RELEASES_DIR}/"
REL_NAME="${RESOLVED_CURRENT#"${RELEASES_DIR}/"}"
[[ "${REL_NAME}" != */* ]] || die "current must resolve to a single release directory"
[[ "${REL_NAME}" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] || die "invalid release directory name"

RELEASE_DIR="${RELEASES_DIR}/${REL_NAME}"
[[ "${RESOLVED_CURRENT}" == "${RELEASE_DIR}" ]] || die "current realpath mismatch"
[[ -d "${RELEASE_DIR}" && ! -L "${RELEASE_DIR}" ]] || die "${RELEASE_DIR} must be a real directory"
[[ "$(realpath -e -- "${RELEASE_DIR}" 2>/dev/null || true)" == "${RELEASE_DIR}" ]] || die "${RELEASE_DIR} realpath mismatch"

BUILD_DIR="${RELEASE_DIR}/build"
[[ -d "${BUILD_DIR}" && ! -L "${BUILD_DIR}" ]] || die "${BUILD_DIR} must be a real directory (not a symlink)"
[[ "$(realpath -e -- "${BUILD_DIR}" 2>/dev/null || true)" == "${BUILD_DIR}" ]] || die "${BUILD_DIR} realpath mismatch"

PRIVATE_DIR="${RELEASE_DIR}/${PRIVATE_NAME}"
if [[ -e "${PRIVATE_DIR}" || -L "${PRIVATE_DIR}" ]]; then
  [[ -d "${PRIVATE_DIR}" && ! -L "${PRIVATE_DIR}" ]] || die "${PRIVATE_DIR} exists but is not a real directory"
  [[ "$(realpath -e -- "${PRIVATE_DIR}" 2>/dev/null || true)" == "${PRIVATE_DIR}" ]] || die "${PRIVATE_DIR} realpath mismatch"
  if [[ -n "$(find -P "${PRIVATE_DIR}" -type l -print -quit)" ]]; then
    die "refusing symlink inside ${PRIVATE_DIR}"
  fi
fi

validate_existing_parent() {
  local rel_dir="$1" cur="${PRIVATE_DIR}" comp
  local -a parts=()
  [[ -n "${rel_dir}" ]] || return 0
  IFS='/' read -r -a parts <<< "${rel_dir}"
  for comp in "${parts[@]}"; do
    [[ -n "${comp}" && "${comp}" != "." && "${comp}" != ".." ]] || die "unsafe destination path component"
    cur="${cur}/${comp}"
    if [[ -L "${cur}" ]]; then die "refusing symlink in destination path"; fi
    if [[ -e "${cur}" ]]; then
      [[ -d "${cur}" ]] || die "destination path component is not a directory"
    else
      break
    fi
  done
}

ensure_dest_parent() {
  local rel_dir="$1" cur="${PRIVATE_DIR}" comp
  local -a parts=()
  [[ -n "${rel_dir}" ]] || return 0
  IFS='/' read -r -a parts <<< "${rel_dir}"
  for comp in "${parts[@]}"; do
    [[ -n "${comp}" && "${comp}" != "." && "${comp}" != ".." ]] || die "unsafe destination path component"
    cur="${cur}/${comp}"
    if [[ -L "${cur}" ]]; then die "refusing symlink in destination path"; fi
    if [[ -e "${cur}" ]]; then
      [[ -d "${cur}" ]] || die "destination path component is not a directory"
    else
      mkdir -m 0700 -- "${cur}" || die "cannot create destination directory"
      if [[ ! -d "${cur}" || -L "${cur}" ]]; then die "created destination directory is invalid"; fi
    fi
  done
}

# 2. Collect *.map entries under build without following symlinks.
map_files=()
while IFS= read -r -d '' path; do
  map_files+=("${path}")
done < <(find -P "${BUILD_DIR}" -mindepth 1 -name '*.map' -print0)

# 3. Preflight every move before touching anything: no symlinks, no overwrites, regular files only.
for src in "${map_files[@]}"; do
  [[ "${src}" == "${BUILD_DIR}/"* ]] || die "unexpected .map path outside build"
  if [[ -L "${src}" ]]; then die "refusing symlink ending in .map"; fi
  [[ -f "${src}" ]] || die "refusing non-regular .map entry"
  [[ "$(realpath -e -- "${src}" 2>/dev/null || true)" == "${src}" ]] || die "source path contains a symlink"
  rel="${src#"${BUILD_DIR}/"}"
  [[ -n "${rel}" && "${rel}" != /* ]] || die "invalid relative .map path"
  if [[ "${rel}" == *$'\n'* || "${rel}" == *$'\r'* ]]; then die "unsupported control character in .map path"; fi
  rel_dir="${rel%/*}"
  if [[ "${rel_dir}" == "${rel}" ]]; then rel_dir=""; fi
  validate_existing_parent "${rel_dir}"
  dest="${PRIVATE_DIR}/${rel}"
  if [[ -e "${dest}" || -L "${dest}" ]]; then die "destination already exists; refusing overwrite"; fi
done

moved=0
if (( ${#map_files[@]} > 0 )); then
  if [[ ! -e "${PRIVATE_DIR}" && ! -L "${PRIVATE_DIR}" ]]; then
    mkdir -m 0700 -- "${PRIVATE_DIR}" || die "cannot create private directory"
  fi
  [[ -d "${PRIVATE_DIR}" && ! -L "${PRIVATE_DIR}" ]] || die "private directory invalid"
  [[ "$(realpath -e -- "${PRIVATE_DIR}" 2>/dev/null || true)" == "${PRIVATE_DIR}" ]] || die "private directory realpath mismatch"
  chmod 0700 -- "${PRIVATE_DIR}"

  for src in "${map_files[@]}"; do
    rel="${src#"${BUILD_DIR}/"}"
    rel_dir="${rel%/*}"
    if [[ "${rel_dir}" == "${rel}" ]]; then rel_dir=""; fi
    ensure_dest_parent "${rel_dir}"
    dest="${PRIVATE_DIR}/${rel}"
    if [[ -e "${dest}" || -L "${dest}" ]]; then die "destination appeared before move; refusing overwrite"; fi
    mv -n -- "${src}" "${dest}"
    if [[ -e "${src}" || -L "${src}" ]]; then die "source still present after move; refusing to continue"; fi
    if [[ ! -f "${dest}" || -L "${dest}" ]]; then die "destination missing or invalid after move"; fi
    moved=$((moved + 1))
  done
fi

remaining=()
while IFS= read -r -d '' path; do
  remaining+=("${path}")
done < <(find -P "${BUILD_DIR}" -mindepth 1 -name '*.map' -print0)
(( ${#remaining[@]} == 0 )) || die "some .map entries remain under build"

log "EXCLUDE_MAPS_OK release=${REL_NAME} moved=${moved} remaining=0 private=${PRIVATE_NAME}"