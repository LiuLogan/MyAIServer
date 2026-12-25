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
case "$#:${1:-}" in
  0:) offline=false ;;
  1:--offline) offline=true ;;
  *) echo 'usage: selftest.sh [--offline]' >&2; exit 2 ;;
esac

[ -x "$VENV_PY" ] || { echo "missing venv: $VENV_PY" >&2; exit 1; }

echo "== [1/5] implementation unit tests =="
( cd "$REMOTE_DIR/gateway" && "$VENV_PY" -m unittest discover -s tests )

echo "== [2/5] independent black-box tests =="
( cd "$REMOTE_DIR/tests" && PYTHONPATH="$REMOTE_DIR/gateway" "$VENV_PY" -m unittest discover -s . )

echo "== [3/5] isolated integration selftest =="
"$VENV_PY" "$REMOTE_DIR/scripts/selftest.py" --app-dir "$REMOTE_DIR/gateway" --python "$VENV_PY"
if "$offline"; then
  echo "OFFLINE_SOURCE_OK"
  exit 0
fi

# A healthy old process must not stand in for an uninstalled source change.
diff -qr --exclude='__pycache__' --exclude='*.pyc' "$REMOTE_DIR/gateway/owu_remote" "$APP_DIR/owu_remote" >/dev/null || {
  echo 'deployed gateway differs from source, verify installation' >&2; exit 1;
}
LISTEN="$(sed -n 's/^OWU_REMOTE_LISTEN=//p' /etc/owu-remote/gateway.env | tail -n1)"
LISTEN="${LISTEN:-127.0.0.1:18443}"
UPSTREAM="$(sed -n 's/^OWU_REMOTE_UPSTREAM=//p' /etc/owu-remote/gateway.env | tail -n1)"
UPSTREAM="${UPSTREAM:-http://127.0.0.1:18080}"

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
