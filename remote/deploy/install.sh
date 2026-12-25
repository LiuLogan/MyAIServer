#!/usr/bin/env bash
# OwuMobile remote 网关安装/更新脚本（在 WSL 内以 root 运行；幂等，可反复执行）。
# 只负责 remote 网关自身：系统用户、venv、/opt/owu-remote/app、/etc/owu-remote/gateway.env
# 与 systemd 单元；不触碰 Open WebUI 的 compose/卷/容器，不生成也不打印任何密钥。
#
# 用法:
#   install.sh [--upstream http://127.0.0.1:18080] [--listen 127.0.0.1:18443] [--public-origin https://<host>.<tailnet>.ts.net]
# 未提供的项沿用已有 /etc/owu-remote/gateway.env，否则用默认值。
# --public-origin "" 表示清空（回到未配置 fail-closed 模式）。
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

REMOTE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_GATEWAY="$REMOTE_DIR/gateway"
SERVICE_USER="owu-remote"
PREFIX="/opt/owu-remote"
APP_DIR="$PREFIX/app"
VENV_DIR="$PREFIX/venv"
ETC_DIR="/etc/owu-remote"
ENV_FILE="$ETC_DIR/gateway.env"
STATE_DIR="/var/lib/owu-remote"
UNIT="/etc/systemd/system/owu-remote-gateway.service"
ADMIN_BIN="/usr/local/sbin/owu-remote-admin"
SERVICE_NAME="owu-remote-gateway"

die() { echo "install: $*" >&2; exit 1; }

UPSTREAM=""
LISTEN=""
PUBLIC_ORIGIN=""
PUBLIC_ORIGIN_SET=0
TRUST_FUNNEL_PROXY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --upstream) [ $# -ge 2 ] || die "--upstream needs a value"; UPSTREAM="$2"; shift 2 ;;
    --listen) [ $# -ge 2 ] || die "--listen needs a value"; LISTEN="$2"; shift 2 ;;
    --public-origin) [ $# -ge 2 ] || die "--public-origin needs a value (use \"\" to clear)"; PUBLIC_ORIGIN="$2"; PUBLIC_ORIGIN_SET=1; shift 2 ;;
    --trust-funnel-proxy) TRUST_FUNNEL_PROXY=1; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) die "unknown arg: $1" ;;
  esac
done

[ "$(id -u)" = "0" ] || die "must run as root in WSL"
exec 9>/run/owu-remote-install.lock
flock -n 9 || die 'another gateway install is in progress'
[ -f "$SRC_GATEWAY/requirements.txt" ] || die "missing $SRC_GATEWAY/requirements.txt"
[ -f "$SRC_GATEWAY/owu_remote/__main__.py" ] || die "missing gateway source under $SRC_GATEWAY/owu_remote"

# 读取已有 env 文件中的某个键值；去掉首尾引号，文件缺失或键不存在时返回空。
env_existing() {
  [ -f "$ENV_FILE" ] || return 0
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 \
    | sed "s/^[\"']//; s/[\"']$//"
}

if [ -z "$UPSTREAM" ]; then UPSTREAM="$(env_existing OWU_REMOTE_UPSTREAM)"; fi
UPSTREAM="${UPSTREAM:-http://127.0.0.1:18080}"
if [ -z "$LISTEN" ]; then LISTEN="$(env_existing OWU_REMOTE_LISTEN)"; fi
LISTEN="${LISTEN:-127.0.0.1:18443}"
if [ "$PUBLIC_ORIGIN_SET" = 0 ] && [ -f "$ENV_FILE" ]; then
  PUBLIC_ORIGIN="$(env_existing OWU_REMOTE_PUBLIC_ORIGIN)"
fi
RP_ID="$(env_existing OWU_REMOTE_RP_ID)"
old_origin="$(env_existing OWU_REMOTE_PUBLIC_ORIGIN)"
old_listen="$(env_existing OWU_REMOTE_LISTEN)"
trust="$(env_existing OWU_REMOTE_TRUST_PROXY)"
if [ "$old_origin" != "$PUBLIC_ORIGIN" ] || [ "$old_listen" != "$LISTEN" ]; then
  trust=0
  if [[ "$old_origin" = https://*.ts.net ]]; then
    prior="$(timeout 10 tailscale serve status --json 2>/dev/null |
        python3 -I "$REMOTE_DIR/deploy/funnel_guard.py" routes "${old_origin#https://}" "$old_listen")" ||
        die '无法核实原映射，停止变更。'
    [ "$prior" = absent ] || die '请先执行 funnel-down，再修改域名或监听端口。'
  fi
fi
if [ "$TRUST_FUNNEL_PROXY" = 1 ]; then
  [[ "$PUBLIC_ORIGIN" = https://*.ts.net ]] || die '代理信任仅适用于已确认的本机 Funnel'
  [ "$(tailscale version | sed -n '1p')" = 1.106.6 ] || die 'Tailscale 版本未确认'
  trust=1
fi

valid_port() {
  case "$1" in
    ''|*[!0-9]*) return 1 ;;
    *) [ "$1" -ge 1 ] && [ "$1" -le 65535 ] ;;
  esac
}

# ---- 配置值校验（写盘前拒绝非法值，避免网关误监听非回环地址）----
up_host_re='(127\.0\.0\.1|localhost|\[::1\])'
if ! [[ "$UPSTREAM" =~ ^(http|https)://${up_host_re}:([0-9]{1,5})/?$ ]]; then
  die "invalid --upstream (loopback http/https host:port only): $UPSTREAM"
fi
upstream_port="${BASH_REMATCH[3]}"
valid_port "$upstream_port" || die 'invalid upstream port'
if ! [[ "$LISTEN" =~ ^(127\.0\.0\.1|localhost):([1-9][0-9]{0,4})$ ]]; then
  die "invalid --listen (loopback host:port only): $LISTEN"
fi
valid_port "${BASH_REMATCH[2]}" || die "invalid listen port: ${BASH_REMATCH[2]}"
[ "${BASH_REMATCH[2]}" -ne "$upstream_port" ] || die 'gateway and upstream ports must differ'
if [ -n "$PUBLIC_ORIGIN" ]; then
  if ! [[ "$PUBLIC_ORIGIN" =~ ^https://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])(:[0-9]{1,5})?$ ]] && \
     ! [[ "$PUBLIC_ORIGIN" =~ ^http://(localhost|127\.0\.0\.1)(:[0-9]{1,5})?$ ]]; then
    die "invalid --public-origin (https://host or localhost http for tests): $PUBLIC_ORIGIN"
  fi
fi

echo "[1/8] system user & directories"
getent group "$SERVICE_USER" >/dev/null || groupadd --system "$SERVICE_USER"
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --gid "$SERVICE_USER" --home-dir "$STATE_DIR" --shell /usr/sbin/nologin --no-create-home "$SERVICE_USER"
fi
install -d -m 0755 "$PREFIX"
install -d -m 0750 -o root -g "$SERVICE_USER" "$ETC_DIR"
install -d -m 0700 -o "$SERVICE_USER" -g "$SERVICE_USER" "$STATE_DIR"

echo "[2/8] python venv"
if ! python3 -c 'import ensurepip' >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv
fi
# 复用既有 venv；只有解释器缺失或损坏时才重建。
if [ ! -x "$VENV_DIR/bin/python" ] || ! "$VENV_DIR/bin/python" -c 'import sys' >/dev/null 2>&1; then
  rm -rf "$VENV_DIR"
  python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/python" -m pip install -q --disable-pip-version-check --no-cache-dir -r "$SRC_GATEWAY/requirements.txt"

echo "[3/8] stage app for $APP_DIR"
stage="$(mktemp -d "$PREFIX/.upgrade.XXXXXX")"
chgrp "$SERVICE_USER" "$stage"
chmod 0750 "$stage"
tmp_env="$(mktemp "$ETC_DIR/.gateway.env.XXXXXX")"
rollback=0
was_active=0
systemctl is-active --quiet "$SERVICE_NAME" && was_active=1
cleanup() {
  local rc=$?
  if [ "$rollback" = 1 ]; then
    echo '网关升级失败，回退程序和配置。' >&2
    systemctl stop "$SERVICE_NAME" || true
    if [ -d "$stage/previous" ]; then
      if [ -d "$APP_DIR" ]; then mv "$APP_DIR" "$stage/failed"; fi
      mv "$stage/previous" "$APP_DIR"
    fi
    for entry in "$ENV_FILE" "$ADMIN_BIN" "$UNIT"; do
      if [ -f "$stage/${entry##*/}" ]; then cp -p "$stage/${entry##*/}" "$entry"; fi
    done
    systemctl daemon-reload
    if [ "$was_active" = 1 ]; then systemctl restart "$SERVICE_NAME"; fi
  fi
  rm -f "$tmp_env"
  rm -rf "$stage"
  exit "$rc"
}
trap cleanup EXIT
install -d -m 0755 "$stage/new/owu_remote"
install -m 0644 "$SRC_GATEWAY"/owu_remote/*.py "$stage/new/owu_remote/"

echo "[4/8] write $ENV_FILE (no secrets)"
cat >"$tmp_env" <<EOF
# OwuMobile remote 网关运行配置（install.sh 生成；不含密钥/令牌；不要提交进仓库）
OWU_REMOTE_UPSTREAM=$UPSTREAM
OWU_REMOTE_LISTEN=$LISTEN
OWU_REMOTE_PUBLIC_ORIGIN=$PUBLIC_ORIGIN
OWU_REMOTE_STATE_DIR=$STATE_DIR
OWU_REMOTE_RP_ID=$RP_ID
OWU_REMOTE_COOKIE_SECURE=1
OWU_REMOTE_REQUIRE_UV=1
OWU_REMOTE_FORCE_COOKIE_SECURE=1
OWU_REMOTE_TRUST_PROXY=${trust:-0}
EOF
# Preserve explicit tuning, with missing values supplied by Config.from_env.
if [ -f "$ENV_FILE" ]; then
  sed -nE '/^OWU_REMOTE_(RP_NAME|SESSION_TTL|SESSION_IDLE|CHALLENGE_TTL|ENROLL_TTL|MAX_BODY|UPSTREAM_TIMEOUT|LOG_LEVEL|MAX_FAILURES|FAILURE_WINDOW)=/p' "$ENV_FILE" >> "$tmp_env"
fi
chmod 0640 "$tmp_env"
chown root:"$SERVICE_USER" "$tmp_env"
runuser -u "$SERVICE_USER" -- "$VENV_DIR/bin/python" -I -B -c '
import sys
sys.path.insert(0, sys.argv[1])
from owu_remote.admin import _load_env_file
from owu_remote.config import Config
from owu_remote.app import create_app
Config.from_env(_load_env_file(sys.argv[2]))
' "$stage/new" "$tmp_env"
for entry in "$ENV_FILE" "$ADMIN_BIN" "$UNIT"; do
  if [ -f "$entry" ]; then cp -p "$entry" "$stage/"; fi
done
if [ -d "$APP_DIR" ]; then
  mv "$APP_DIR" "$stage/previous"
  rollback=1
fi
mv "$stage/new" "$APP_DIR"
mv -f "$tmp_env" "$ENV_FILE"

echo "[5/8] install admin wrapper"
install -m 0750 -o root -g root "$REMOTE_DIR/deploy/owu-remote-admin.sh" "$ADMIN_BIN"

echo "[6/8] install systemd unit"
install -m 0644 -o root -g root "$REMOTE_DIR/deploy/owu-remote-gateway.service" "$UNIT"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME" >/dev/null

echo "[7/8] restart $SERVICE_NAME"
systemctl restart "$SERVICE_NAME"

echo "[8/8] health check"
HEALTH_URL="http://${LISTEN}/__owu_remote/healthz"
ok=0
if command -v curl >/dev/null 2>&1; then
  for _ in $(seq 1 30); do
    if curl --noproxy '*' -fsS -m 2 "$HEALTH_URL" 2>/dev/null | python3 -I -c '
import json, sys
try:
    h = json.load(sys.stdin)
    sys.exit(0 if h.get("service") == "owu-remote-gateway" and h.get("ok") is True
             and h.get("configured") == bool(sys.argv[1]) else 1)
except (ValueError, AttributeError):
    sys.exit(1)' "$PUBLIC_ORIGIN" && systemctl is-active --quiet "$SERVICE_NAME"; then ok=1; break; fi
    sleep 0.5
  done
else
  die 'curl is required to verify gateway health'
fi
if [ "$ok" != 1 ]; then
  echo "gateway health check failed: $HEALTH_URL" >&2
  exit 1
fi
rollback=0
echo "gateway active: $(systemctl is-active "$SERVICE_NAME")  listen=$LISTEN  upstream=$UPSTREAM  public_origin=${PUBLIC_ORIGIN:-<unconfigured>}"
if [ -z "$PUBLIC_ORIGIN" ]; then
  echo "note: public origin 未配置（fail-closed：只提供 /__owu_remote/healthz，代理与认证端点返回 503）。"
  echo "      Tailscale 登录后运行 remote-ctl.sh funnel-up 会自动配置。"
fi
exit 0
