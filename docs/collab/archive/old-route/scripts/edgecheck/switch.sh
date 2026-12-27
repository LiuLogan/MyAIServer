#!/usr/bin/env bash
# Controlled upstream switch for owu-remote-gateway.service only.
# Usage: switch.sh to-localgpt | rollback   (run as root)
set -euo pipefail
umask 077

ENV_FILE=/etc/owu-remote/gateway.env
BACKUP=/etc/owu-remote/gateway.env.edge.bak
SERVICE=owu-remote-gateway.service
GATEWAY=http://127.0.0.1:18443
BACKEND=http://127.0.0.1:18080
EDGE=http://127.0.0.1:18089

die() { echo "ERROR: $*" >&2; exit 1; }

[ "$#" -eq 1 ] || die "usage: $0 to-localgpt|rollback"
case "$1" in
  to-localgpt) SRC=http://127.0.0.1:18080; DST=http://127.0.0.1:18089 ;;
  rollback)    SRC=http://127.0.0.1:18089; DST=http://127.0.0.1:18080 ;;
  *) die "usage: $0 to-localgpt|rollback" ;;
esac

[ "$(id -u)" -eq 0 ] || die "must run as root"
[ -f "$ENV_FILE" ] || die "env file missing"
command -v curl >/dev/null 2>&1 || die "curl missing"
command -v python3 >/dev/null 2>&1 || die "python3 missing"

PUBLIC_HOST=$(
python3 - "$ENV_FILE" <<'PY'
import sys, urllib.parse
vals = []
with open(sys.argv[1], encoding='utf-8') as f:
    for line in f:
        if line.startswith('OWU_REMOTE_PUBLIC_ORIGIN='):
            vals.append(line.rstrip('\r\n').split('=', 1)[1].strip())
if len(vals) != 1:
    raise SystemExit(1)
p = urllib.parse.urlsplit(vals[0].rstrip('/'))
netloc = p.netloc or ''
bad = any(c in netloc for c in ' /\\@?#%') or any(ord(c) < 33 or ord(c) == 127 for c in netloc)
if (p.scheme != 'https' or not netloc or p.username is not None or p.password is not None
        or p.path not in ('', '/') or p.query or p.fragment or bad):
    raise SystemExit(1)
print(netloc.lower())
PY
) || die "cannot read valid OWU_REMOTE_PUBLIC_ORIGIN"
[ -n "$PUBLIC_HOST" ] || die "empty public host"

count=$(grep -c '^OWU_REMOTE_UPSTREAM=' "$ENV_FILE" || true)
[ "$count" = "1" ] || die "env file must contain exactly one OWU_REMOTE_UPSTREAM line"
current=$(grep -m1 '^OWU_REMOTE_UPSTREAM=' "$ENV_FILE" || true)
source_line="OWU_REMOTE_UPSTREAM=$SRC"
target_line="OWU_REMOTE_UPSTREAM=$DST"

http_code() {
  curl -q --noproxy '*' -sS -o /dev/null --max-time 5 -w '%{http_code}' "$@" 2>/dev/null || true
}

wait_healthz() {
  local tries="$1" i=0 body=""
  while [ "$i" -lt "$tries" ]; do
    body=$(curl -q --noproxy '*' -sS --max-time 3 -H "Host: $PUBLIC_HOST" "$GATEWAY/__owu_remote/healthz" 2>/dev/null || true)
    if [ -n "$body" ] && printf '%s' "$body" | python3 -c 'import json,sys
d = json.load(sys.stdin)
raise SystemExit(0 if d.get("configured") is True else 1)' >/dev/null 2>&1; then
      return 0
    fi
    i=$((i + 1))
    sleep 0.5
  done
  return 1
}

check_unauth() {
  [ "$(http_code -H "Host: $PUBLIC_HOST" -H 'Accept: text/html' "$GATEWAY/")" = "302" ] || return 1
  [ "$(http_code -H "Host: $PUBLIC_HOST" -H 'Accept: application/json' "$GATEWAY/api/config")" = "401" ] || return 1
  return 0
}

# Preflight: gateway healthy, original backend healthy, candidate edge healthy with exact Host.
systemctl is-active --quiet "$SERVICE" || die "gateway service is not active"
wait_healthz 1 || die "gateway healthz is not configured"
[ "$(http_code "$BACKEND/health")" = "200" ] || die "backend 18080 health failed"
[ "$(http_code -H "Host: $PUBLIC_HOST" "$EDGE/health")" = "200" ] || die "edge 18089 health failed"
[ "$(http_code -H "Host: $PUBLIC_HOST" "$EDGE/")" = "200" ] || die "edge 18089 SPA health failed"

if [ "$current" = "$target_line" ]; then
  wait_healthz 20 || die "gateway healthz is not configured"
  check_unauth || die "unauthenticated gateway checks failed"
  echo "OK: already $DST"
  exit 0
fi
[ "$current" = "$source_line" ] || die "current upstream line is unexpected; no changes made"

CHANGED=0
OK=0
NEW=""
PREV=""

cleanup() {
  local rc=$?
  trap - EXIT
  set +e
  if [ "$CHANGED" = 1 ] && [ "$OK" != 1 ]; then
    echo "ERROR: switch failed, restoring previous config and restarting gateway" >&2
    if [ -n "$PREV" ] && [ -f "$PREV" ]; then
      mv -f -- "$PREV" "$ENV_FILE"
      PREV=""
      systemctl restart "$SERVICE" >/dev/null 2>&1
      if wait_healthz 20; then
        echo "ERROR: previous config restored; gateway healthz configured" >&2
      else
        echo "ERROR: previous config restored but gateway healthz check FAILED" >&2
      fi
    else
      echo "ERROR: previous config copy missing; manual recovery required" >&2
    fi
  fi
  [ -n "$NEW" ] && rm -f -- "$NEW"
  [ -n "$PREV" ] && rm -f -- "$PREV"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

# Keep the original pre-switch copy once, with original owner/mode.
if [ ! -e "$BACKUP" ]; then
  cp -p -- "$ENV_FILE" "$BACKUP"
  chown --reference="$ENV_FILE" -- "$BACKUP"
  chmod --reference="$ENV_FILE" -- "$BACKUP"
fi

PREV=$(mktemp "${ENV_FILE}.prev.XXXXXX") || die "mktemp prev failed"
cat -- "$ENV_FILE" > "$PREV"
chown --reference="$ENV_FILE" -- "$PREV"
chmod --reference="$ENV_FILE" -- "$PREV"

NEW=$(mktemp "${ENV_FILE}.new.XXXXXX") || die "mktemp new failed"
awk -v target="$target_line" '
  /^OWU_REMOTE_UPSTREAM=/ { n++; print target; next }
  { print }
  END { if (n != 1) exit 3 }
' "$ENV_FILE" > "$NEW" || die "failed to render new config"
chown --reference="$ENV_FILE" -- "$NEW"
chmod --reference="$ENV_FILE" -- "$NEW"

[ "$(grep -c '^OWU_REMOTE_UPSTREAM=' "$NEW" || true)" = "1" ] || die "rendered config validation failed"
[ "$(grep -m1 '^OWU_REMOTE_UPSTREAM=' "$NEW" || true)" = "$target_line" ] || die "rendered config target mismatch"

# Atomic replace in the same directory (owner/mode preserved on NEW).
mv -f -- "$NEW" "$ENV_FILE"
NEW=""
CHANGED=1

systemctl restart "$SERVICE" || die "gateway restart failed"
wait_healthz 20 || die "post-switch healthz failed"
check_unauth || die "post-switch unauthenticated checks failed"
OK=1
[ -n "$PREV" ] && rm -f -- "$PREV" && PREV=""
echo "OK: upstream switched to $DST"