#!/usr/bin/env bash
# OwuMobile remote 网关部署自检（WSL 内运行；仅 loopback，不联网、不触碰生产状态目录）。
#
# 步骤：
#   1) 实现方单元测试（remote/gateway/tests）
#   2) 独立黑盒测试（remote/tests，自写 ES256 虚拟认证器 + 真实 aiohttp TestServer）
#   3) 隔离式集成自检（临时端口 + mock 上游子进程，临时状态目录，不碰生产状态）
#   4) 已部署的 owu-remote-gateway 服务健康检查
#   5) Open WebUI 上游 /health（信息性，失败不阻断自检）
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

REMOTE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="/opt/owu-remote/venv/bin/python"
APP_DIR="/opt/owu-remote/app"
LISTEN="$( [ -f /etc/owu-remote/gateway.env ] && sed -n 's/^OWU_REMOTE_LISTEN=//p' /etc/owu-remote/gateway.env | tail -n1 || true )"
LISTEN="${LISTEN:-127.0.0.1:18443}"
UPSTREAM="$( [ -f /etc/owu-remote/gateway.env ] && sed -n 's/^OWU_REMOTE_UPSTREAM=//p' /etc/owu-remote/gateway.env | tail -n1 || true )"
UPSTREAM="${UPSTREAM:-http://127.0.0.1:18080}"

[ -x "$VENV_PY" ] || { echo "missing venv: $VENV_PY" >&2; exit 1; }

echo "== [1/5] implementation unit tests =="
( cd "$REMOTE_DIR/gateway" && "$VENV_PY" -m unittest discover -s tests )

echo "== [2/5] independent black-box tests =="
( cd "$REMOTE_DIR/tests" && PYTHONPATH="$REMOTE_DIR/gateway" "$VENV_PY" -m unittest discover -s . )

echo "== [3/5] isolated integration selftest =="
if [ -d "$APP_DIR/owu_remote" ]; then APP_FOR_TEST="$APP_DIR"; else APP_FOR_TEST="$REMOTE_DIR/gateway"; fi
"$VENV_PY" "$REMOTE_DIR/scripts/selftest.py" --app-dir "$APP_FOR_TEST" --python "$VENV_PY"

echo "== [4/5] deployed gateway service =="
active="$(systemctl is-active owu-remote-gateway 2>/dev/null || true)"
echo "owu-remote-gateway=$active"
[ "$active" = "active" ] || { echo "deployed gateway service is not active" >&2; exit 1; }
curl -fsS -m 3 "http://${LISTEN}/__owu_remote/healthz"; echo

echo "== [5/5] upstream health (informational) =="
if curl -fsS -m 5 "${UPSTREAM%/}/health"; then
  echo
else
  echo "WARN upstream ${UPSTREAM%/}/health unreachable (gateway self-test above still passed)" >&2
fi

echo "SELFTEST_OK"
