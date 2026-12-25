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
#   funnel-up [--trust-funnel-proxy]  启用 Tailscale Funnel（未登录返回 10，需控制台批准返回 11）
#   funnel-down                     关闭 Funnel（网关继续只监听回环）
#   enroll [--ttl N]                生成一次性 Passkey 注册链接（token 在 URL fragment，默认 600 秒）
#   list-credentials                列出已录入的 Passkey（admin CLI 透传）
#   delete-credential <prefix>      删除指定 Passkey（admin CLI 透传）
#   revoke-sessions                 撤销全部会话（admin CLI 透传）
#   reset [--purge-credentials]     撤销全部会话与未用注册令牌（可选清空 Passkey）
#   test                            在 WSL 内运行网关单元测试
#   selftest                        部署自检（单元测试 + 本机集成自检 + 已部署服务/上游健康）
#   uninstall [--purge]             卸载网关（仅关闭匹配的网关映射，不动 Open WebUI/Tailscale 包）
#
# 退出码约定：0 成功；10 需要机主本人打开 Tailscale 登录链接；11 需要机主本人在 Tailscale 控制台批准 Funnel。
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

REMOTE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="/etc/owu-remote/gateway.env"
ADMIN_BIN="/usr/local/sbin/owu-remote-admin"
SERVICE="owu-remote-gateway"
VENV_PY="/opt/owu-remote/venv/bin/python"
GUARD="$REMOTE_DIR/deploy/funnel_guard.py"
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
  timeout 10 tailscale status --json 2>/dev/null | python3 -I -c '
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
  local active cfg_origin cfg_upstream cfg_listen health ts_ver ts_state ts_dns url routes=unknown
  active="$(systemctl is-active "$SERVICE" 2>/dev/null || true)"
  cfg_origin="$(env_get OWU_REMOTE_PUBLIC_ORIGIN)"
  cfg_upstream="$(env_get OWU_REMOTE_UPSTREAM)"; cfg_upstream="${cfg_upstream:-http://127.0.0.1:18080}"
  cfg_listen="$(env_get OWU_REMOTE_LISTEN)"; cfg_listen="${cfg_listen:-$LISTEN_DEFAULT}"
  health="$(curl --noproxy '*' -fsS -m 3 "http://${cfg_listen}/__owu_remote/healthz" 2>/dev/null || echo 'unreachable')"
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
      routes="$(funnel_routes "$ts_dns" "$cfg_listen")" || routes=unknown
      echo "funnel_443=$routes"
    else
      echo "funnel=not-evaluated (tailscale not logged in)"
    fi
  else
    echo "version=<not installed> backend_state=<none>"
  fi
  echo "--- url ---"
  if [ "$routes" = "ours" ] && [ "$cfg_origin" = "https://${ts_dns:-}" ]; then
    url="$cfg_origin/"
  elif [ -n "${ts_dns:-}" ]; then
    url="https://${ts_dns}/ (候选地址，尚未确认本网关映射)"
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

# Public login/enrollment URLs belong only on the owner's terminal.
owner_url() {
  if [ -t 2 ]; then
    printf '%s\n' "$1" >&2
  else
    echo '当前不是交互终端，已隐藏授权链接。请机主在本机 PowerShell 重新执行。' >&2
  fi
}

funnel_routes() {
  timeout 10 tailscale serve status --json 2>/dev/null |
    python3 -I "$GUARD" routes "$1" "$2"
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
  local state reply link
  state="$(ts_field BackendState)"
  case "$state" in
    Running) echo "Tailscale 已登录，保留原节点名。"; return 0 ;;
    NeedsMachineAuth) echo "TAILSCALE_LOGIN_REQUIRED 请机主在 Tailscale 控制台批准本机。"; return 10 ;;
    NeedsLogin|NoState|Stopped|Starting) ;;
    *) die "无法确认 Tailscale 状态，请先检查 tailscaled" ;;
  esac

  # Keep login material out of process arguments, files and diagnostic output.
  local args=(up --timeout=12s --json)
  if [ "$state" = NeedsLogin ]; then
    args+=(--hostname="$hostname" --accept-routes=false --accept-dns=false)
  fi
  if [ -n "$auth_key_file" ]; then
    [ -f "$auth_key_file" ] && [ -r "$auth_key_file" ] || die "auth key file not readable"
    args+=(--auth-key="file:$auth_key_file")
  fi
  reply="$(timeout 20 tailscale "${args[@]}" 2>/dev/null)" || true
  state="$(ts_field BackendState)"
  case "$state" in
    Running) echo 'Tailscale 登录成功'; return 0 ;;
    NeedsMachineAuth) echo 'TAILSCALE_LOGIN_REQUIRED 请机主在 Tailscale 控制台批准本机。'; return 10 ;;
  esac
  [ -z "$auth_key_file" ] || die '未能使用授权文件登录 Tailscale'
  link="$(ts_field AuthURL)"
  if [ -z "$link" ]; then
    link="$(printf '%s' "$reply" | python3 -I -c '
import json, sys
try:
    print(json.JSONDecoder().raw_decode(sys.stdin.read().lstrip())[0].get("AuthURL",""))
except (ValueError, AttributeError):
    pass')"
  fi
  [[ "$link" =~ ^https://login\.tailscale\.com/[^[:space:]]+$ ]] || die '未获得有效登录链接，请在本机检查 Tailscale 状态。'
  echo 'TAILSCALE_LOGIN_REQUIRED 请机主在浏览器完成授权，随后重新运行 setup。链接勿分享。'
  owner_url "$link"
  return 10
}

cmd_funnel_up() {
  require_root
  require_tailscale
  local state dns origin cur_origin cur_listen routes out rc=0 link key
  local trust=0 args=()
  if [ "${1:-}" = --trust-funnel-proxy ]; then trust=1; shift; fi
  [ "$#" -eq 0 ] || die 'unknown funnel-up option'
  state="$(ts_field BackendState)"
  if [ "$state" != Running ]; then
    [ -n "$state" ] || die '无法获取 Tailscale 状态'
    echo 'TAILSCALE_LOGIN_REQUIRED 请先由机主在本机运行 setup。'
    return 10
  fi
  dns="$(ts_field DNSName | sed 's/\.$//')"
  origin="https://${dns}"
  cur_origin="$(env_get OWU_REMOTE_PUBLIC_ORIGIN)"
  cur_listen="$(env_get OWU_REMOTE_LISTEN)"
  routes="$(funnel_routes "$dns" "$cur_listen")" || die "无法核实 443 路由"
  [ "$routes" != conflict ] || die '443 已有其他 Serve/Funnel 路由，拒绝覆盖或公开其他服务。'
  if [ -n "$cur_origin" ] && [ "$cur_origin" != "$origin" ]; then
    die '当前 public origin 与 Tailscale DNS 不符，请先检查原配置。'
  fi
  if [ "$trust" = 1 ] || [ "$(env_get OWU_REMOTE_TRUST_PROXY)" = 1 ]; then
    [ "$(tailscale version | sed -n '1p')" = 1.106.6 ] || die '当前版本未核验来源头，请关闭代理信任或复核版本。'
    if [ "$(env_get OWU_REMOTE_TRUST_PROXY)" != 1 ]; then args+=(--trust-funnel-proxy); fi
  fi
  if [ -z "$cur_origin" ] || [ "${#args[@]}" -gt 0 ]; then
    bash "$REMOTE_DIR/deploy/install.sh" --public-origin "$origin" "${args[@]}"
  fi
  systemctl is-active --quiet "$SERVICE" || systemctl start "$SERVICE"
  for key in REQUIRE_UV COOKIE_SECURE FORCE_COOKIE_SECURE; do
    [ "$(env_get "OWU_REMOTE_$key")" = 1 ] || die "缺少安全配置 OWU_REMOTE_$key=1"
  done
  python3 -I "$GUARD" check "$dns" "$cur_listen" || die '未通过网关健康及匿名拒绝检查'
  if [ "$routes" = absent ]; then
    [ "$(funnel_routes "$dns" "$cur_listen")" = absent ] || die '路由已改变，停止操作。'
    out="$(timeout 20 tailscale funnel --bg --https=443 "http://$cur_listen" </dev/null 2>&1)" || rc=$?
    if [ "$rc" -ne 0 ]; then
      link="$(printf '%s' "$out" | grep -Eo 'https://(login|admin)\.tailscale\.com/[^[:space:]]+' | head -1 || true)"
      if [ -n "$link" ]; then
        echo 'FUNNEL_APPROVAL_REQUIRED 请机主在浏览器检查并批准 Funnel，然后重试。'
        owner_url "$link"
        return 11
      fi
      die "Funnel 命令未完成（退出码 $rc），请检查本机 Tailscale 配置、网络和状态。"
    fi
  fi
  [ "$(funnel_routes "$dns" "$cur_listen")" = ours ] || die '无法确认目标映射，请在本机核实 Funnel 状态。'
  echo "REMOTE_URL=${origin}/"
  echo 'NEXT: 在机主本机终端执行 remote.ps1 enroll，首次录入 Passkey。'
}

cmd_funnel_down() {
  require_root
  local origin dns listen routes
  origin="$(env_get OWU_REMOTE_PUBLIC_ORIGIN)"
  listen="$(env_get OWU_REMOTE_LISTEN)"
  if [[ "$origin" != https://*.ts.net ]]; then
    echo '未配置 Tailscale origin，未修改任何路由。'
    return 0
  fi
  require_tailscale
  dns="${origin#https://}"
  routes="$(funnel_routes "$dns" "$listen")" || die "无法读取 443 路由"
  case "$routes" in
    absent) echo '当前未发现本网关映射。'; return 0 ;;
    ours) ;;
    *) die '当前 443 路由与本网关不完全匹配，拒绝修改。' ;;
  esac
  timeout 15 tailscale funnel --bg --https=443 "http://$listen" off </dev/null >/dev/null 2>&1 || die '关闭 Funnel 失败'
  [ "$(funnel_routes "$dns" "$listen")" = absent ] || die '无法确认已关闭 Funnel'
  echo '已关闭本网关的 443 映射。'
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
  [ -t 2 ] || die '只允许在机主本机交互终端生成录入链接。'
  "$ADMIN_BIN" enroll-token --ttl "$ttl" >&2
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
  funnel-up)         cmd_funnel_up "$@" ;;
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
  uninstall)        require_root; bash "$REMOTE_DIR/deploy/uninstall.sh" "$@" ;;
  *) die "unknown action: $ACTION" ;;
esac
