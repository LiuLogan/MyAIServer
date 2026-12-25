#!/usr/bin/env bash
# OwuMobile remote 网关管理命令（由 deploy/install.sh 安装到 /usr/local/sbin/owu-remote-admin）。
# 以 root 调用；内部降权到 owu-remote 用户运行 python -m owu_remote.admin。
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
if [ ! -x /opt/owu-remote/venv/bin/python ]; then
  echo "owu-remote not installed (missing /opt/owu-remote/venv)" >&2
  exit 1
fi
exec runuser -u owu-remote -- env \
  OWU_REMOTE_CONFIG_FILE=/etc/owu-remote/gateway.env \
  /opt/owu-remote/venv/bin/python -m owu_remote.admin "$@"