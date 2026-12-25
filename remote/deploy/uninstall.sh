#!/usr/bin/env bash
# 卸载 OwuMobile remote 网关（仅移除本模块；默认保留 /var/lib/owu-remote 状态，--purge 一并删除）。
# 不修改 Open WebUI 的 compose/卷/容器，也不卸载 Tailscale 软件包。
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

PURGE=0
for a in "$@"; do
  case "$a" in
    --purge) PURGE=1 ;;
    *) echo "uninstall: unknown arg: $a" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" = "0" ] || { echo "uninstall: must run as root in WSL" >&2; exit 1; }

SERVICE="owu-remote-gateway"
bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/remote-ctl.sh" funnel-down
if [ -f "/etc/systemd/system/$SERVICE.service" ]; then
  systemctl disable --now "$SERVICE.service" >/dev/null
fi
systemctl reset-failed "$SERVICE.service" >/dev/null 2>&1 || true

rm -f /etc/systemd/system/"$SERVICE.service" /usr/local/sbin/owu-remote-admin
# 清理 ctl 脚本在 /run 下留下的临时 pid/日志（不含密钥）。
rm -f /run/owu-remote-tailscale-up.log /run/owu-remote-tailscale-up.pid
systemctl daemon-reload

rm -rf /opt/owu-remote /etc/owu-remote
if [ "$PURGE" = 1 ]; then
  rm -rf /var/lib/owu-remote
  id -u owu-remote >/dev/null 2>&1 && userdel owu-remote || true
  getent group owu-remote >/dev/null 2>&1 && groupdel owu-remote || true
  echo "owu-remote gateway uninstalled (state purged)"
else
  echo "owu-remote gateway uninstalled (state kept at /var/lib/owu-remote; pass --purge to delete)"
fi
