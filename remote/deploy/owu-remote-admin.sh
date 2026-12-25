#!/usr/bin/env bash
# OwuMobile remote 网关管理命令（由 deploy/install.sh 安装到 /usr/local/sbin/owu-remote-admin）。
# 以 root 调用；内部降权到 owu-remote 用户运行 python -m owu_remote.admin。
# 不在本 wrapper 里 source env 文件（避免把配置/密钥带进 root 环境）；仅把配置文件路径
# 通过 OWU_REMOTE_CONFIG_FILE 传给 admin CLI，由 admin 以 owu-remote 身份读取。
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

VENV_PY="/opt/owu-remote/venv/bin/python"
CONFIG_FILE="/etc/owu-remote/gateway.env"

if [ ! -x "$VENV_PY" ]; then
  echo "owu-remote not installed (missing $VENV_PY)" >&2
  exit 1
fi
if [ ! -f "$CONFIG_FILE" ]; then
  echo "owu-remote config missing: $CONFIG_FILE (先运行 install)" >&2
  exit 1
fi

# 配置文件权限 0640 root:owu-remote；runuser 同时切换到 owu-remote 主组，具备组读权限。
# admin CLI 以模块方式运行（python -m owu_remote.admin），需要 PYTHONPATH 指向 app 目录；
# runuser 可能把 cwd 切到目标用户家目录，因此不能依赖 cwd 导入。
exec runuser -u owu-remote -- env -i \
  PATH="$PATH" PYTHONSAFEPATH=1 PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH="/opt/owu-remote/app" \
  OWU_REMOTE_CONFIG_FILE="$CONFIG_FILE" \
  "$VENV_PY" -m owu_remote.admin "$@"
