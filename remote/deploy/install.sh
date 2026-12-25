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
while [ $# -gt 0 ]; do
  case "$1" in
    --upstream) [ $# -ge 2 ] || die "--upstream needs a value"; UPSTREAM="$2"; shift 2 ;;
    --listen) [ $# -ge 2 ] || die "--listen needs a value"; LISTEN="$2"; shift 2 ;;
    --public-origin) [ $# -ge 2 ] || die "--public-origin needs a value (use \"\" to clear)"; PUBLIC_ORIGIN="$2"; PUBLIC_ORIGIN_SET=1; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) die "unknown arg: $1" ;;
  esac
done

[ "$(id -u)" = "0" ] || die "must run as root in WSL"
[ -f "$SRC_GATEWAY/requirements.txt" ] || die "missing $SRC_GATEWAY/requirements.txt"
[ -f "$SRC_GATEWAY/owu_remote/__main__.py" ] || die "missing gateway source under $SRC_GATEWAY/owu_remote"

env_existing() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 || true; }
if [ -z "$UPSTREAM" ]; then UPSTREAM="$(env_existing OWU_REMOTE_UPSTREAM)"; fi
UPSTREAM="${UPSTREAM:-http://127.0.0.1:18080}"
if [ -z "$LISTEN" ]; then LISTEN="$(env_existing OWU_REMOTE_LISTEN)"; fi
LISTEN="${LISTEN:-127.0.0.1:18443}"
if [ "$PUBLIC_ORIGIN_SET" = 0 ] && [ -f "$ENV_FILE" ]; then
  PUBLIC_ORIGIN="$(env_existing OWU_REMOTE_PUBLIC_ORIGIN)"
fi

# ---- 配置值校验（写盘前拒绝非法值，避免网关误监听非回环地址）----
if ! [[ "$UPSTREAM" =~ ^(http|https)://(127\.0\.0\.1|localhost|\[::1\]):[0-9]{1,5}/?$ ]]; then
  die "invalid --upstream (loopback http/https only): $UPSTREAM"
fi
if ! [[ "$LISTEN" =~ ^(127\.0\.0\.1|localhost|\[::1\]):[0-9]{1,5}$ ]]; then
  die "invalid --listen (loopback host:port only): $LISTEN"
fi
if [ -n "$PUBLIC_ORIGIN" ]; then
  if ! [[ "$PUBLIC_ORIGIN" =~ ^https://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] && \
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
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3.12-venv
fi
if [ ! -x "$VENV_DIR/bin/python" ]; then
  python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/python" -m pip install -q --disable-pip-version-check --no-cache-dir -r "$SRC_GATEWAY/requirements.txt"

echo "[3/8] copy app to $APP_DIR"
rm -rf "$APP_DIR.new"
install -d -m 0755 "$APP_DIR.new"
cp -a "$SRC_GATEWAY/owu_remote" "$APP_DIR.new/owu_remote"
chown -R root:root "$APP_DIR.new"
rm -rf "$APP_DIR"
mv "$APP_DIR.new" "$APP_DIR"

echo "[4/8] write $ENV_FILE (no secrets)"
tmp_env="$(mktemp "$ETC_DIR/.gateway.env.XXXXXX")"
trap 'rm -f "$tmp_env"' EXIT
cat >"$tmp_env" <<EOF
# OwuMobile remote 网关运行配置（install.sh 生成；不含密钥/令牌；不要提交进仓库）
OWU_REMOTE_UPSTREAM=$UPSTREAM
OWU_REMOTE_LISTEN=$LISTEN
OWU_REMOTE_PUBLIC_ORIGIN=$PUBLIC_ORIGIN
OWU_REMOTE_STATE_DIR=$STATE_DIR
OWU_REMOTE_RP_NAME=OwuMobile
OWU_REMOTE_SESSION_TTL=43200
OWU_REMOTE_SESSION_IDLE=14400
OWU_REMOTE_CHALLENGE_TTL=300
OWU_REMOTE_ENROLL_TTL=600
OWU_REMOTE_MAX_BODY=23068672
OWU_REMOTE_UPSTREAM_TIMEOUT=300
OWU_REMOTE_COOKIE_SECURE=1
OWU_REMOTE_REQUIRE_UV=1
OWU_REMOTE_FORCE_COOKIE_SECURE=1
OWU_REMOTE_LOG_LEVEL=INFO
OWU_REMOTE_MAX_FAILURES=10
OWU_REMOTE_FAILURE_WINDOW=300
EOF
chmod 0640 "$tmp_env"
chown root:"$SERVICE_USER" "$tmp_env"
mv -f "$tmp_env" "$ENV_FILE"
trap - EXIT

echo "[5/8] install admin wrapper"
install -m 0750 -o root -g root "$REMOTE_DIR/deploy/owu-remote-admin.sh" "$ADMIN_BIN"

echo "[6/8] install systemd unit"
install -m 0644 -o root -g root "$REMOTE_DIR/deploy/owu-remote-gateway.service" "$UNIT"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME" >/dev/null

echo "[7/8] restart $SERVICE_NAME"
systemctl restart "$SERVICE_NAME"

echo "[8/8] health check"
LISTEN_PORT="${LISTEN##*:}"
HEALTH_URL="http://${LISTEN}/__owu_remote/healthz"
ok=0
for _ in $(seq 1 30); do
  if curl -fsS -m 2 "$HEALTH_URL" >/dev/null 2>&1; then ok=1; break; fi
  sleep 0.5
done
if [ "$ok" != 1 ]; then
  echo "gateway health check failed: $HEALTH_URL" >&2
  journalctl -u "$SERVICE_NAME" -n 30 --no-pager >&2 || true
  exit 1
fi
echo "gateway active: $(systemctl is-active "$SERVICE_NAME")  listen=$LISTEN  upstream=$UPSTREAM  public_origin=${PUBLIC_ORIGIN:-<unconfigured>}"
if [ -z "$PUBLIC_ORIGIN" ]; then
  echo "note: public origin 未配置（fail-closed：只提供 /__owu_remote/healthz，代理与认证端点返回 503）。"
  echo "      Tailscale 登录后运行 remote-ctl.sh funnel-up 会自动配置。"
fi
exit 0