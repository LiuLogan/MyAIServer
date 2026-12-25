#!/usr/bin/env bash
# 卸载 OwuMobile remote 网关（仅移除本模块；默认保留 /var/lib/owu-remote 状态，--purge 一并删除）。
# 不修改 Open WebUI 的 compose/卷/容器，也不卸载 Tailscale 软件包。
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

PURGE=0
for a in "$@"; do
  case "$a" in
    --purge) PURGE=1 ;;
    *) echo "unknown arg: $a" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" = "0" ] || { echo "must run as root in WSL" >&2; exit 1; }

systemctl disable --now owu-remote-gateway.service >/dev/null 2>&1 || true
rm -f /etc/systemd/system/owu-remote-gateway.service /usr/local/sbin/owu-remote-admin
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