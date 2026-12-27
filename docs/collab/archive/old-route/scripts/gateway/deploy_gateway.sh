#!/usr/bin/env bash
# Reversible invite-mode gateway deployment/rollback for WSL OwuMobile.
# DO NOT RUN until the owner explicitly approves gateway health checks + switch.
# Usage: deploy_gateway.sh deploy | deploy_gateway.sh rollback [BACKUP_TS]
set -euo pipefail

SRC=/mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/remote/gateway/owu_remote
SRC_PROV=/mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/remote/scripts/provision_server.py
APP=/opt/owu-remote/app
PROV=/opt/owu-remote/provision
ENVFILE=/etc/owu-remote/gateway.env
SERVICE=owu-remote-gateway.service
PROV_SERVICE=owu-remote-provision.service
PIN=f6af73049ba81dd2
PY=/opt/owu-remote/venv/bin/python

PUBLIC_ORIGIN=$(grep -E '^OWU_REMOTE_PUBLIC_ORIGIN=' "$ENVFILE" | tail -1 | cut -d= -f2-)
PUBLIC_HOST=${PUBLIC_ORIGIN#https://}; PUBLIC_HOST=${PUBLIC_HOST#http://}; PUBLIC_HOST=${PUBLIC_HOST%%/*}
PROV_SOCKET=$(grep -E '^OWU_REMOTE_PROVISION_SOCKET=' "$ENVFILE" | tail -1 | cut -d= -f2-)
PROV_SOCKET=${PROV_SOCKET:-/run/owu-remote/provision.sock}

http_check() {
  # http_check <port> <path> <expected_status_csv> <Host header> [required_substring] [accept]
  "$PY" - "$@" <<'PY'
import sys, urllib.request, urllib.error
port, path, expected, host = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
needle = sys.argv[5] if len(sys.argv) > 5 else ""
accept = sys.argv[6] if len(sys.argv) > 6 else "*/*"
url = f"http://127.0.0.1:{port}{path}"
req = urllib.request.Request(url, headers={"Host": host, "Accept": accept})
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
try:
    with opener.open(req, timeout=5) as r:
        status = r.status
        body = r.read().decode("utf-8", "replace")
except urllib.error.HTTPError as e:
    status = e.code
    body = ""
ok = str(status) in expected.split(",")
if ok and needle:
    ok = needle in body
print(f"check port={port} path={path} status={status} ok={ok}")
raise SystemExit(0 if ok else 1)
PY
}

gateway_health() {
  "$PY" - "$PUBLIC_HOST" <<'PY'
import json, sys, urllib.request, urllib.error
host = sys.argv[1]
req = urllib.request.Request("http://127.0.0.1:18443/__owu_remote/healthz", headers={"Host": host, "Accept": "application/json"})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open(req, timeout=5) as r:
    data = json.loads(r.read().decode())
ok = r.status == 200 and data.get("ok") is True and data.get("configured") is True
print(f"gateway healthz status={r.status} configured={data.get('configured')} ok={ok}")
raise SystemExit(0 if ok else 1)
PY
}

rollback() {
  local ts="${1:-}"
  if [ -z "$ts" ]; then
    ts=$(ls -1dt /opt/owu-remote/app.captain-backup-* 2>/dev/null | head -1 | sed 's#.*/app.captain-backup-##')
  fi
  [ -n "$ts" ] || { echo "no backup found" >&2; exit 1; }
  local bapp="/opt/owu-remote/app.captain-backup-$ts"
  local benv="/etc/owu-remote/gateway.env.captain-backup-$ts"
  local bprov="/opt/owu-remote/provision.captain-backup-$ts"
  [ -d "$bapp/owu_remote" ] && [ -f "$benv" ] || { echo "backup incomplete: $ts" >&2; exit 1; }
  local tmp="/opt/owu-remote/app.rollback-$ts"
  rm -rf "$tmp"
  cp -a "$bapp" "$tmp"
  mv "$APP" "/opt/owu-remote/app.failed-$ts"
  mv "$tmp" "$APP"
  if [ -d "$bprov" ]; then
    local tmpprov="/opt/owu-remote/provision.rollback-$ts"
    rm -rf "$tmpprov"
    cp -a "$bprov" "$tmpprov"
    mv "$PROV" "/opt/owu-remote/provision.failed-$ts"
    mv "$tmpprov" "$PROV"
  fi
  local envtmp="/etc/owu-remote/.gateway.env.rollback-$ts"
  cp -a "$benv" "$envtmp"
  chown root:owu-remote "$envtmp"; chmod 640 "$envtmp"
  mv -f "$envtmp" "$ENVFILE"
  if [ -d "$bprov" ]; then
    systemctl restart "$PROV_SERVICE"
    for _ in $(seq 1 30); do [ -S "$PROV_SOCKET" ] && break; sleep 0.1; done
    systemctl is-active --quiet "$PROV_SERVICE"
    [ -S "$PROV_SOCKET" ]
  fi
  systemctl restart "$SERVICE"
  sleep 2
  systemctl is-active --quiet "$SERVICE"
  gateway_health
  echo "rollback_ok ts=$ts"
}

if [ "${1:-}" = "rollback" ]; then
  rollback "${2:-}"
  exit 0
fi

if [ "${1:-}" != "deploy" ]; then
  echo "usage: $0 deploy | $0 rollback [BACKUP_TS]" >&2
  exit 2
fi

TS=$(date +%Y%m%d-%H%M%S)
BACKUP_APP=/opt/owu-remote/app.captain-backup-$TS
BACKUP_ENV=/etc/owu-remote/gateway.env.captain-backup-$TS
BACKUP_PROV=/opt/owu-remote/provision.captain-backup-$TS
STAGE=/opt/owu-remote/app.candidate
PROV_STAGE=/opt/owu-remote/provision.candidate-$TS
CAND_ENV=/etc/owu-remote/.gateway.env.candidate-$TS
APP_SWAPPED=0
ENV_SWAPPED=0
PROV_SWAPPED=0

restore_on_failure() {
  set +e
  echo "DEPLOY FAILED: restoring previous config/code" >&2
  if [ "$PROV_SWAPPED" = "1" ] && [ -d "$BACKUP_PROV" ]; then
    rm -rf /opt/owu-remote/provision.restore
    cp -a "$BACKUP_PROV" /opt/owu-remote/provision.restore
    rm -rf "$PROV"
    mv /opt/owu-remote/provision.restore "$PROV"
  fi
  if [ "$APP_SWAPPED" = "1" ] && [ -d "$BACKUP_APP/owu_remote" ]; then
    rm -rf /opt/owu-remote/app.restore
    cp -a "$BACKUP_APP" /opt/owu-remote/app.restore
    rm -rf "$APP"
    mv /opt/owu-remote/app.restore "$APP"
  fi
  if [ "$ENV_SWAPPED" = "1" ] && [ -f "$BACKUP_ENV" ]; then
    cp -a "$BACKUP_ENV" /etc/owu-remote/.gateway.env.restore
    chown root:owu-remote /etc/owu-remote/.gateway.env.restore
    chmod 640 /etc/owu-remote/.gateway.env.restore
    mv -f /etc/owu-remote/.gateway.env.restore "$ENVFILE"
  fi
  if [ "$PROV_SWAPPED" = "1" ]; then
    systemctl restart "$PROV_SERVICE" || true
  fi
  if [ "$APP_SWAPPED" = "1" ] || [ "$ENV_SWAPPED" = "1" ]; then
    systemctl restart "$SERVICE" || true
  fi
}
trap 'restore_on_failure' ERR

echo "precheck_start ts=$TS"
gateway_health
http_check 18089 "/" "200" "$PUBLIC_HOST" "" "text/html"
http_check 18080 "/healthz" "200" "$PUBLIC_HOST" "" "application/json"
systemctl is-active --quiet "$SERVICE"
systemctl is-active --quiet "$PROV_SERVICE"
[ -S "$PROV_SOCKET" ]

rm -rf "$STAGE"
mkdir -p "$STAGE/owu_remote"
cp "$SRC"/*.py "$STAGE/owu_remote/"
chown -R root:root "$STAGE"
find "$STAGE" -type f -exec chmod 644 {} +

rm -rf "$PROV_STAGE"
mkdir -p "$PROV_STAGE"
cp "$SRC_PROV" "$PROV_STAGE/provision_server.py"
chown -R root:root "$PROV_STAGE"
chmod 644 "$PROV_STAGE/provision_server.py"
"$PY" - "$PROV_STAGE/provision_server.py" <<'PY'
import sys
with open(sys.argv[1], encoding="utf-8") as fh:
    compile(fh.read(), sys.argv[1], "exec")
print("candidate_provision_syntax_ok")
PY

cp -a "$ENVFILE" "$CAND_ENV"
chown root:owu-remote "$CAND_ENV"
chmod 640 "$CAND_ENV"
grep -v -E '^(OWU_REMOTE_AUTH_MODE|OWU_REMOTE_MANAGE_CREDENTIAL_ID|OWU_REMOTE_PROVISION_SOCKET)=' "$CAND_ENV" > "${CAND_ENV}.tmp"
mv "${CAND_ENV}.tmp" "$CAND_ENV"
chown root:owu-remote "$CAND_ENV"
chmod 640 "$CAND_ENV"
printf '\nOWU_REMOTE_AUTH_MODE=invite\nOWU_REMOTE_MANAGE_CREDENTIAL_ID=%s\nOWU_REMOTE_PROVISION_SOCKET=/run/owu-remote/provision.sock\n' "$PIN" >> "$CAND_ENV"

# Validate staged config using staged code without touching live files.
"$PY" - "$CAND_ENV" "$STAGE" "$PIN" <<'PY'
import sys
cand_env, stage, pin = sys.argv[1], sys.argv[2], sys.argv[3]
env = {}
with open(cand_env, encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
sys.path.insert(0, stage)
from owu_remote.config import Config
cfg = Config.from_env(env)
assert cfg.auth_mode == "invite"
assert cfg.manage_credential_id == pin
assert cfg.configured
assert cfg.upstream == "http://127.0.0.1:18089"
assert cfg.provision_socket == "/run/owu-remote/provision.sock"
print("candidate_config_ok")
PY

cp -a "$APP" "$BACKUP_APP"
cp -a "$ENVFILE" "$BACKUP_ENV"
cp -a "$PROV" "$BACKUP_PROV"
chown root:root "$BACKUP_APP/owu_remote" 2>/dev/null || true
chown -R root:root "$BACKUP_PROV" 2>/dev/null || true

mv "$PROV" "/opt/owu-remote/provision.replaced-$TS"
mv "$PROV_STAGE" "$PROV"
PROV_SWAPPED=1
systemctl restart "$PROV_SERVICE"
for _ in $(seq 1 30); do [ -S "$PROV_SOCKET" ] && break; sleep 0.1; done
systemctl is-active --quiet "$PROV_SERVICE"
[ -S "$PROV_SOCKET" ]

mv -f "$CAND_ENV" "$ENVFILE"
ENV_SWAPPED=1
mv "$APP" "/opt/owu-remote/app.replaced-$TS"
mv "$STAGE" "$APP"
APP_SWAPPED=1
systemctl restart "$SERVICE"
sleep 2
systemctl is-active --quiet "$SERVICE"

gateway_health
# Unauthenticated root must redirect to the device login page (not Passkey).
http_check 18443 "/" "302" "$PUBLIC_HOST" "" "text/html"
http_check 18443 "/__owu_remote/login" "200" "$PUBLIC_HOST" "注册并登录" "text/html"
http_check 18443 "/__owu_remote/manage" "200" "$PUBLIC_HOST" "普通用户列表" "text/html"
http_check 18443 "/api/v1/auths/" "401" "$PUBLIC_HOST" "" "application/json"
systemctl is-active --quiet "$PROV_SERVICE"
[ -S "$PROV_SOCKET" ]

trap - ERR
echo "deploy_ok ts=$TS backup_app=$BACKUP_APP backup_env=$BACKUP_ENV backup_prov=$BACKUP_PROV"