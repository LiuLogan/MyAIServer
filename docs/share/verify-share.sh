#!/usr/bin/env bash
#
# 自部署线路验收脚本（在 WSL 内以 root 执行）。
# 逐项输出 PASS / FAIL，末行汇总；全部通过退出码 0，否则 1。
# 本脚本只做只读探测：不登录、不创建账号、不发真实模型补全、不改服务配置。
#
# 用法：
#   1. 按本机环境修改下方“可调变量”；
#   2. bash verify-share.sh
#
set -u

# ---------------- 可调变量（按本机环境替换） ----------------
PUBLIC_ORIGIN="https://<your-domain>"          # 与网关 OWU_REMOTE_PUBLIC_ORIGIN 一致
PUBLIC_HOST="<your-domain>"                    # 公网主机名部分（不含 scheme）
EXPECTED_RELEASE="v0.14.3-20261227T071136Z-093d52a0"

GW_PORT=18443
EDGE_PORT=18089
WEBUI_PORT=18080
WEBUI_CONTAINER="owu_mobile-webui-1"
TERMINAL_CONTAINER="owu_mobile-terminal-1"
SOCKET="/run/owu-remote/provision.sock"
STATE_DIR="/var/lib/owu-remote"

# ---------------- 内部状态 ----------------
PASS=0
FAIL=0

ok()   { printf 'PASS  %s\n' "$1"; PASS=$((PASS+1)); }
bad()  { printf 'FAIL  %s\n' "$1"; FAIL=$((FAIL+1)); }

# 取 HTTP 状态码（不跟随跳转）；输出 "STATUS <body>"
probe() {
  # probe <port> <path> [host-header] [origin-header] [method]
  local port="$1" path="$2" host="${3:-}" origin="${4:-}" method="${5:-GET}"
  local args=(-s -o /tmp/verify_body.$$ -w '%{http_code}' -m 5 --noproxy '*' -X "$method")
  [ -n "$host" ]   && args+=(-H "Host: $host")
  [ -n "$origin" ] && args+=(-H "Origin: $origin")
  [ "$method" = "POST" ] && args+=(-H "Content-Type: application/json" -d '{}')
  curl "${args[@]}" "http://127.0.0.1:${port}${path}"
}

body_has() { grep -q "$1" /tmp/verify_body.$$ 2>/dev/null; }

echo "=== 环境变量核对 ==="
if [ "$PUBLIC_ORIGIN" = "https://<your-domain>" ] || [ "$PUBLIC_HOST" = "<your-domain>" ]; then
  echo "WARN  仍使用占位符 PUBLIC_ORIGIN/PUBLIC_HOST，请先在脚本顶部替换为本机值。"
fi

echo "=== 1. systemd 服务状态 ==="
for svc in owu-remote-gateway.service owu-remote-provision.service localgpt-ui.service tailscaled.service; do
  if systemctl is-active --quiet "$svc"; then
    ok "$svc active"
  else
    bad "$svc 未处于 active（systemctl status $svc 查看详情）"
  fi
done

echo "=== 2. 回环监听端口 ==="
for spec in "127.0.0.1:${GW_PORT}" "127.0.0.1:${EDGE_PORT}" "127.0.0.1:${WEBUI_PORT}"; do
  if ss -ltn | grep -q " ${spec} "; then
    ok "监听 ${spec}"
  else
    bad "未监听 ${spec}"
  fi
done
if ss -ltn | grep -q ':443 '; then
  ok "443 已监听（tailscaled）"
else
  bad "443 未监听（tailscaled）"
fi

echo "=== 3. 网关健康检查（18443）==="
code=$(probe "$GW_PORT" /__owu_remote/healthz "$PUBLIC_HOST")
if [ "$code" = "200" ] && body_has '"ok": true' && body_has '"configured": true'; then
  ok "healthz 200，ok=true，configured=true"
else
  bad "healthz 异常（status=$code，body=$(cat /tmp/verify_body.$$ 2>/dev/null)）"
fi

echo "=== 4. 边缘服务（18089）==="
code=$(probe "$EDGE_PORT" /health "$PUBLIC_HOST")
if [ "$code" = "200" ] && body_has '"status":true'; then
  ok "带 Host 头 /health 200"
else
  bad "带 Host 头 /health 异常（status=$code）"
fi
code=$(probe "$EDGE_PORT" /health)
if [ "$code" = "403" ]; then
  ok "裸回环 /health 返回 403（Host 守卫预期）"
else
  bad "裸回环 /health 期望 403，实际 $code"
fi

echo "=== 5. 管理页（18443）==="
code=$(probe "$GW_PORT" /__owu_remote/manage "$PUBLIC_HOST")
if [ "$code" = "200" ] && body_has '设备邀请码'; then
  ok "管理页 200 且含关键文案"
else
  bad "管理页异常（status=$code，期望 200 且含“设备邀请码”）"
fi

# 未登录访问管理数据接口（带正确 Origin，避免先触发 CSRF 403）：应 401
code=$(probe "$GW_PORT" /__owu_remote/manage/data "$PUBLIC_HOST" "$PUBLIC_ORIGIN" POST)
if [ "$code" = "401" ]; then
  ok "未登录 POST /manage/data 返回 401"
else
  bad "未登录 POST /manage/data 期望 401，实际 $code"
fi

# 错误 Origin 的 POST：应 403
code=$(probe "$GW_PORT" /__owu_remote/manage/options "$PUBLIC_HOST" "https://evil.example" POST)
if [ "$code" = "403" ]; then
  ok "错误 Origin 的 POST 返回 403（CSRF 校验）"
else
  bad "错误 Origin 的 POST 期望 403，实际 $code"
fi

echo "=== 6. Open WebUI 后端（18080）==="
code=$(probe "$WEBUI_PORT" /health)
if [ "$code" = "200" ] && body_has '"status":true'; then
  ok "18080 /health 200"
else
  bad "18080 /health 异常（status=$code）"
fi

echo "=== 7. provisioner socket 与状态目录 ==="
if [ -S "$SOCKET" ]; then
  owner=$(stat -c '%U:%G' "$SOCKET")
  mode=$(stat -c '%a' "$SOCKET")
  if [ "$owner" = "root:owu-remote" ] && [ "$mode" = "660" ]; then
    ok "socket $SOCKET 属主 $owner 模式 $mode"
  else
    bad "socket 权限异常：$owner $mode（期望 root:owu-remote 660）"
  fi
else
  bad "socket 不存在：$SOCKET"
fi
if [ -d "$STATE_DIR" ]; then
  owner=$(stat -c '%U:%G' "$STATE_DIR")
  mode=$(stat -c '%a' "$STATE_DIR")
  if [ "$owner" = "owu-remote:owu-remote" ] && [ "$mode" = "700" ]; then
    ok "状态目录 $STATE_DIR 属主 $owner 模式 $mode"
  else
    bad "状态目录权限异常：$owner $mode（期望 owu-remote:owu-remote 700）"
  fi
else
  bad "状态目录不存在：$STATE_DIR"
fi

echo "=== 8. 容器状态 ==="
if command -v docker >/dev/null 2>&1; then
  webui_h=$(docker inspect --format '{{.State.Health.Status}}' "$WEBUI_CONTAINER" 2>/dev/null || echo "missing")
  if [ "$webui_h" = "healthy" ]; then
    ok "$WEBUI_CONTAINER healthy"
  else
    bad "$WEBUI_CONTAINER 状态=$webui_h（期望 healthy）"
  fi
  term_s=$(docker inspect --format '{{.State.Status}}' "$TERMINAL_CONTAINER" 2>/dev/null || echo "missing")
  if [ "$term_s" = "running" ]; then
    ok "$TERMINAL_CONTAINER running"
  else
    bad "$TERMINAL_CONTAINER 状态=$term_s（期望 running）"
  fi
else
  bad "docker 命令不可用，无法核对容器状态"
fi

echo "=== 9. 前端 release 软链 ==="
link=$(readlink -f /opt/localgpt-ui/current 2>/dev/null || echo "")
case "$link" in
  *"$EXPECTED_RELEASE"*) ok "current 指向 $EXPECTED_RELEASE" ;;
  "") bad "无法读取 /opt/localgpt-ui/current 软链" ;;
  *) bad "current 指向 $link，期望含 $EXPECTED_RELEASE" ;;
esac

rm -f /tmp/verify_body.$$

echo "=== 汇总 ==="
echo "PASS=$PASS  FAIL=$FAIL"
if [ "$FAIL" -eq 0 ]; then
  echo "RESULT: ALL_PASS"
  exit 0
else
  echo "RESULT: HAS_FAIL"
  exit 1
fi
