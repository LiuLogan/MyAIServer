#!/usr/bin/env bash
# OwuMobile remote 入口控制脚本（WSL 内以 root 运行）。
# 由 Windows 侧 remote/scripts/remote.ps1 调用，也可在 WSL 里直接执行。
#
# 动作：
#   install [--public-origin URL] [--upstream URL] [--listen host:port]
#                                   安装/更新网关（幂等）
#   configure --public-origin URL   更新 public origin 并重启网关
#   start|stop|restart             控制 owu-remote-gateway systemd 服务
#   status                          汇总状态（服务/健康/配置/Tailscale/Funnel/最终 URL）
#   tailscale-install               安装 Tailscale 软件包并启动 tailscaled（不登录）
#   tailscale-up [--hostname N] [--auth-key-file F]
#                                   登录 Tailscale；未登录时打印一次性登录链接并返回 10
#   funnel-up                       确保 public origin 已配置并启用 Tailscale Funnel（未登录返回 10；需控制台批准返回 11）
#   funnel-down                     关闭 Funnel（网关继续只监听回环）
#   enroll [--ttl N]                生成一次性 Passkey 注册链接（token 在 URL fragment，默认 600 秒）
#   list-credentials                列出已录入的 Passkey（admin CLI 透传）
#   delete-credential <prefix>      删除指定 Passkey（admin CLI 透传）
#   revoke-sessions                 撤销全部会话（admin CLI 透传）
#   reset [--purge-credentials]     撤销全部会话与未用注册令牌（可选清空 Passkey）
#   test                            在 WSL 内运行网关单元测试
#   selftest                        部署自检（单元测试 + 本机集成自检 + 已部署服务/上游健康）
#   uninstall [--purge]             卸载网关（含 funnel reset；不动 Open WebUI/Tailscale 包）
#
# 退出码约定：0 成功；10 需要机主本人打开 Tailscale 登录链接；11 需要机主本人在 Tailscale 控制台批准 Funnel。
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

REMOTE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="/etc/owu-remote/gateway.env"
ADMIN_BIN="/usr/local/sbin/owu-remote-admin"
SERVICE="owu-remote-gateway"
VENV_PY="/opt/owu-remote/venv/bin/python"
TS_PIDFILE="/run/owu-remote-tailscale-up.pid"
TS_LOGFILE="/run/owu-remote-tailscale-up.log"
TS_HOSTNAME_DEFAULT="owu-mobile"
LISTEN_DEFAULT="127.0.0.1:18443"

die() { echo "remote-ctl: $*" >&2; exit 1; }
require_root() { [ "$(id -u)" = "0" ] || die "must run as root in WSL"; }

env_get() {
  [ -f "$ENV_FILE" ] || return 0
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed "s/^[\"']//; s/[\"']$//"
}

ts_field() {
  command -v tailscale >/dev/null 2>&1 || return 0
  tailscale status --json 2>/dev/null | python3 -c '
import sys, json
key = sys.argv[1]
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
if key in ("BackendState", "AuthURL"):
    value = data.get(key) or ""
else:
    value = (data.get("Self") or {}).get(key) or ""
print(value)
' "$1" 2>/dev/null || true
}

require_tailscale() {
  command -v tailscale >/dev/null 2>&1 || die "Tailscale 未安装：先运行 remote-ctl.sh tailscale-install"
}

cmd_status() {
  local active cfg_origin cfg_upstream cfg_listen health ts_ver ts_state ts_dns url
  active="$(systemctl is-active "$SERVICE" 2>/dev/null || true)"
  cfg_origin="$(env_get OWU_REMOTE_PUBLIC_ORIGIN)"
  cfg_upstream="$(env_get OWU_REMOTE_UPSTREAM)"; cfg_upstream="${cfg_upstream:-http://127.0.0.1:18080}"
  cfg_listen="$(env_get OWU_REMOTE_LISTEN)"; cfg_listen="${cfg_listen:-$LISTEN_DEFAULT}"
  health="$(curl -fsS -m 3 "http://${cfg_listen}/__owu_remote/healthz" 2>/dev/null || echo 'unreachable')"
  echo "service=$SERVICE active=${active:-unknown}"
  echo "listen=$cfg_listen upstream=$cfg_upstream public_origin=${cfg_origin:-<unconfigured>}"
  echo "healthz=$health"
  if [ -x "$ADMIN_BIN" ]; then
    echo "--- admin status ---"
    "$ADMIN_BIN" status 2>/dev/null || true
  fi
  echo "--- tailscale ---"
  if command -v tailscale >/dev/null 2>&1; then
    ts_ver="$(tailscale version 2>/dev/null | head -n 1 || true)"
    ts_state="$(ts_field BackendState)"
    ts_dns="$(ts_field DNSName | sed 's/\.$//')"
    echo "version=${ts_ver:-unknown} backend_state=${ts_state:-unknown} dns_name=${ts_dns:-<none>}"
    if [ "$ts_state" = "Running" ]; then
      echo "--- funnel ---"
      tailscale funnel status 2>&1 | sed -n '1,12p' || true
    else
      echo "funnel=not-evaluated (tailscale not logged in)"
    fi
  else
    echo "version=<not installed> backend_state=<none>"
  fi
  echo "--- url ---"
  if [ -n "$cfg_origin" ]; then
    url="$cfg_origin/"
  elif [ -n "${ts_dns:-}" ]; then
    url="https://${ts_dns}/ (尚未启用 Funnel：运行 funnel-up)"
  else
    url="<pending: 完成 Tailscale 登录并运行 funnel-up 后确定>"
  fi
  echo "REMOTE_URL=$url"
}

cmd_tailscale_install() {
  require_root
  export DEBIAN_FRONTEND=noninteractive
  # 按发行版代号选 Tailscale 源；取不到代号时回退 noble（Ubuntu 24.04）。
  # shellcheck disable=SC1091
  . /etc/os-release 2>/dev/null || true
  codename="${VERSION_CODENAME:-noble}"
  if ! command -v tailscale >/dev/null 2>&1; then
    echo "installing tailscale (official apt repo, $codename)..."
    apt-get update -qq
    apt-get install -y -qq ca-certificates curl gnupg
    install -d -m 0755 /usr/share/keyrings
    curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${codename}.noarmor.gpg" -o /usr/share/keyrings/tailscale-archive-keyring.gpg
    curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${codename}.tailscale-keyring.list" -o /etc/apt/sources.list.d/tailscale.list
    apt-get update -qq
    apt-get install -y -qq tailscale
  else
    echo "tailscale already installed: $(tailscale version 2>/dev/null | head -n 1)"
  fi
  systemctl enable --now tailscaled >/dev/null 2>&1 || systemctl start tailscaled
  echo "tailscaled: $(systemctl is-active tailscaled)"
}

# 后台 tailscale up 是否仍在运行；pidfile 指向的进程已退出则清理残留 pidfile。
ts_up_pid_alive() {
  [ -f "$TS_PIDFILE" ] || return 1
  local pid
  pid="$(cat "$TS_PIDFILE" 2>/dev/null || true)"
  [ -n "$pid" ] || { rm -f "$TS_PIDFILE"; return 1; }
  if kill -0 "$pid" >/dev/null 2>&1; then return 0; fi
  rm -f "$TS_PIDFILE"
  return 1
}

cmd_tailscale_up() {
  local hostname="$TS_HOSTNAME_DEFAULT" auth_key_file=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --hostname) [ $# -ge 2 ] || die "--hostname needs a value"; hostname="$2"; shift 2 ;;
      --auth-key-file) [ $# -ge 2 ] || die "--auth-key-file needs a value"; auth_key_file="$2"; shift 2 ;;
      *) die "unknown arg for tailscale-up: $1" ;;
    esac
  done
  [[ "$hostname" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || die "invalid --hostname: $hostname"
  require_root
  require_tailscale
  systemctl is-active --quiet tailscaled || systemctl start tailscaled
  local state dns cur
  state="$(ts_field BackendState)"
  if [ "$state" = "Running" ]; then
    dns="$(ts_field DNSName | sed 's/\.$//')"
    cur="${dns%%.*}"
    if [ -n "$cur" ] && [ "$cur" != "$hostname" ]; then
      echo "updating hostname: $cur -> $hostname"
      tailscale set --hostname="$hostname" >/dev/null 2>&1 || echo "warning: tailscale set --hostname failed" >&2
    fi
    echo "Tailscale 已登录：${dns:-$hostname}"
    return 0
  fi

  if [ -n "$auth_key_file" ]; then
    [ -r "$auth_key_file" ] || die "auth key file not readable: $auth_key_file"
    local auth_key
    auth_key="$(sed 's/^[[:space:]]*//; s/[[:space:]]*$//' "$auth_key_file" | head -n 1)"
    [ -n "$auth_key" ] || die "auth key file is empty: $auth_key_file"
    echo "logging in with auth key file..."
    # 密钥只作为命令行参数传给 tailscale，不回显、不落日志。
    tailscale up --hostname="$hostname" --accept-routes=false --accept-dns=false --auth-key="$auth_key" >/dev/null 2>&1 || true
    local i
    for i in $(seq 1 30); do
      [ "$(ts_field BackendState)" = "Running" ] && break
      sleep 1
    done
    if [ "$(ts_field BackendState)" = "Running" ]; then
      echo "Tailscale 登录成功：$(ts_field DNSName)"
      return 0
    fi
    echo "Tailscale 登录未完成（检查 auth key 是否有效）" >&2
    return 1
  fi

  # 需要机主在浏览器完成一次授权：后台运行 tailscale up，并读取 control 返回的 AuthURL。
  if ! ts_up_pid_alive; then
    nohup tailscale up --hostname="$hostname" --accept-routes=false --accept-dns=false \
      >"$TS_LOGFILE" 2>&1 &
    echo $! >"$TS_PIDFILE"
  fi
  local auth="" i
  for i in $(seq 1 20); do
    state="$(ts_field BackendState)"
    if [ "$state" = "Running" ]; then
      rm -f "$TS_PIDFILE"
      echo "Tailscale 已登录：$(ts_field DNSName)"
      return 0
    fi
    auth="$(ts_field AuthURL)"
    [ -n "$auth" ] && break
    sleep 1
  done
  if [ -z "$auth" ]; then
    echo "未能取得 Tailscale 登录链接；稍后重试或查看 $TS_LOGFILE（不打印日志内容以免泄露链接）" >&2
    return 1
  fi
  echo "TAILSCALE_LOGIN_REQUIRED"
  echo "这是唯一需要机主本人在浏览器完成的一次授权：打开下面的 Tailscale 登录链接并同意（链接勿分享/勿贴进聊天）："
  echo ""
  echo "  $auth"
  echo ""
  echo "授权完成后重新运行：pwsh -NoProfile -File remote\\scripts\\remote.ps1 setup"
  return 10
}

cmd_funnel_up() {
  require_root
  require_tailscale
  systemctl is-active --quiet tailscaled || systemctl start tailscaled
  local state dns origin cur_origin cur_listen rc=0 out
  state="$(ts_field BackendState)"
  if [ "$state" != "Running" ]; then
    echo "Tailscale 尚未登录（BackendState=${state:-unknown}）。"
    cmd_tailscale_up --hostname "$TS_HOSTNAME_DEFAULT" || rc=$?
    exit "${rc:-1}"
  fi
  dns="$(ts_field DNSName | sed 's/\.$//')"
  [ -n "$dns" ] || die "无法获取 Tailscale DNSName（检查 Tailscale 状态）"
  origin="https://${dns}"
  cur_origin="$(env_get OWU_REMOTE_PUBLIC_ORIGIN)"
  cur_listen="$(env_get OWU_REMOTE_LISTEN)"; cur_listen="${cur_listen:-$LISTEN_DEFAULT}"
  if [ "$cur_origin" != "$origin" ]; then
    echo "配置 public origin：$origin"
    bash "$REMOTE_DIR/deploy/install.sh" --public-origin "$origin" \
      --upstream "$(env_get OWU_REMOTE_UPSTREAM)" --listen "$cur_listen"
  else
    systemctl is-active --quiet "$SERVICE" || systemctl start "$SERVICE"
  fi

  echo "启用 Tailscale Funnel: https://${dns}/ -> http://${cur_listen}"
  rc=0
  out="$(timeout 90 tailscale funnel --bg --https=443 --yes "http://${cur_listen}" 2>&1)" || rc=$?
  printf '%s\n' "$out"
  if [ "$rc" -ne 0 ]; then
    echo "FUNNEL_APPROVAL_REQUIRED"
    echo "Tailscale 可能需要机主本人在控制台批准启用 Funnel（若上面有 link，请在浏览器打开并批准；仅此一次）。"
    echo "若返回码为超时(124)，稍后直接重跑本动作即可；其他非零返回请检查上方输出。"
    echo "完成后重新运行：pwsh -NoProfile -File remote\\scripts\\remote.ps1 setup"
    exit 11
  fi
  echo "--- funnel status ---"
  tailscale funnel status 2>&1 | sed -n '1,12p' || true
  echo "REMOTE_URL=${origin}/"
  echo "NEXT: 运行 remote.ps1 enroll 生成一次性 Passkey 注册链接，然后用手机浏览器打开该链接创建 Passkey；之后访问上面的 URL。"
}

cmd_funnel_down() {
  require_root
  local cur_listen
  cur_listen="$(env_get OWU_REMOTE_LISTEN)"; cur_listen="${cur_listen:-$LISTEN_DEFAULT}"
  if command -v tailscale >/dev/null 2>&1 && [ "$(ts_field BackendState)" = "Running" ]; then
    tailscale funnel reset 2>&1 | sed -n '1,8p' || true
    echo "funnel reset done (网关仍在 ${cur_listen} 回环监听，未暴露公网)"
  else
    echo "tailscale not running; nothing to reset"
  fi
}

cmd_enroll() {
  local ttl="600"
  while [ $# -gt 0 ]; do
    case "$1" in
      --ttl) [ $# -ge 2 ] || die "--ttl needs a value"; ttl="$2"; shift 2 ;;
      *) die "unknown arg for enroll: $1" ;;
    esac
  done
  case "$ttl" in
    ''|*[!0-9]*) die "--ttl 必须是正整数秒：$ttl" ;;
  esac
  [ "$ttl" -ge 1 ] || die "--ttl 必须是正整数秒：$ttl"
  require_root
  [ -x "$ADMIN_BIN" ] || die "owu-remote-admin 未安装（先运行 install）"
  local origin; origin="$(env_get OWU_REMOTE_PUBLIC_ORIGIN)"
  [ -n "$origin" ] || die "public origin 未配置：先完成 Tailscale 登录并运行 funnel-up"
  "$ADMIN_BIN" enroll-token --ttl "$ttl"
}

cmd_configure() {
  local origin=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --public-origin) [ $# -ge 2 ] || die "--public-origin needs a value"; origin="$2"; shift 2 ;;
      *) die "unknown arg for configure: $1" ;;
    esac
  done
  [ -n "$origin" ] || die "configure requires --public-origin URL"
  require_root
  bash "$REMOTE_DIR/deploy/install.sh" --public-origin "$origin" \
    --upstream "$(env_get OWU_REMOTE_UPSTREAM)" --listen "$(env_get OWU_REMOTE_LISTEN)"
}

cmd_uninstall() {
  require_root
  if command -v tailscale >/dev/null 2>&1 && [ "$(ts_field BackendState)" = "Running" ]; then
    tailscale funnel reset >/dev/null 2>&1 || true
  fi
  bash "$REMOTE_DIR/deploy/uninstall.sh" "$@"
}

ACTION="${1:-status}"; shift || true
case "$ACTION" in
  install)           require_root; bash "$REMOTE_DIR/deploy/install.sh" "$@" ;;
  configure)         cmd_configure "$@" ;;
  start)             require_root; systemctl start "$SERVICE"; systemctl is-active "$SERVICE" ;;
  stop)              require_root; systemctl stop "$SERVICE"; systemctl is-active "$SERVICE" || true ;;
  restart)           require_root; systemctl restart "$SERVICE"; systemctl is-active "$SERVICE" ;;
  status)            cmd_status ;;
  tailscale-install) cmd_tailscale_install ;;
  tailscale-up)      cmd_tailscale_up "$@" ;;
  funnel-up)         cmd_funnel_up ;;
  funnel-down)       cmd_funnel_down ;;
  enroll)            cmd_enroll "$@" ;;
  list-credentials)  require_root; [ -x "$ADMIN_BIN" ] || die "owu-remote-admin not installed"; "$ADMIN_BIN" list-credentials ;;
  delete-credential) require_root; [ -x "$ADMIN_BIN" ] || die "owu-remote-admin not installed"; "$ADMIN_BIN" delete-credential "$@" ;;
  revoke-sessions)   require_root; [ -x "$ADMIN_BIN" ] || die "owu-remote-admin not installed"; "$ADMIN_BIN" revoke-sessions ;;
  reset)             require_root; [ -x "$ADMIN_BIN" ] || die "owu-remote-admin not installed"; "$ADMIN_BIN" reset-all "$@" ;;
  test)
    [ -x "$VENV_PY" ] || die "venv missing: $VENV_PY"
    cd "$REMOTE_DIR/gateway"
    exec "$VENV_PY" -m unittest discover -s tests -v
    ;;
  selftest)         require_root; bash "$REMOTE_DIR/scripts/selftest.sh" ;;
  uninstall)        cmd_uninstall "$@" ;;
  *) die "unknown action: $ACTION" ;;
esac
