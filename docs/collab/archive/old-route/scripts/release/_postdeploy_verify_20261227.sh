#!/usr/bin/env bash
set -euo pipefail
echo "== releases =="
ls -la /opt/localgpt-ui/releases/
echo "== current =="
readlink /opt/localgpt-ui/current
echo "== live vs local new chunk =="
sha256sum /opt/localgpt-ui/current/build/_app/immutable/chunks/DUU4ykdd.js
sha256sum /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/work/fork/source/spin-release/build/_app/immutable/chunks/DUU4ykdd.js
echo "== live index =="
sha256sum /opt/localgpt-ui/current/build/index.html
echo "== counts live =="
echo "files_total=$(find -P /opt/localgpt-ui/current/build -type f | wc -l)"
echo "files_excl_maps=$(find -P /opt/localgpt-ui/current/build -type f ! -name '*.map' | wc -l)"
echo "maps=$(find -P /opt/localgpt-ui/current/build -type f -name '*.map' | wc -l)"
echo "chunks_js=$(ls /opt/localgpt-ui/current/build/_app/immutable/chunks/*.js | wc -l)"
echo "== local build counts (excl maps) =="
echo "local_excl_maps=$(find -P /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/work/fork/source/spin-release/build -type f ! -name '*.map' | wc -l)"
echo "== release perms =="
stat -c '%U:%G %a %n' /opt/localgpt-ui/current /opt/localgpt-ui/releases/v0.14.3-20261227T071136Z-093d52a0 /opt/localgpt-ui/releases/v0.14.3-20261227T071136Z-093d52a0/build /opt/localgpt-ui/releases/v0.14.3-20261227T071136Z-093d52a0/serve.py
echo "== service props =="
systemctl is-active localgpt-ui.service
systemctl show localgpt-ui.service -p ActiveState,SubState,MainPID,NRestarts,User,Group,WorkingDirectory
echo "== listener =="
ss -ltnp | grep 18089 || true
echo "== old rollback release still present =="
ls -ld /opt/localgpt-ui/releases/v0.14.3-20261226T142307Z-97601b0a
echo "== health with host =="
for p in /health / /api/config; do
  echo "$p -> $(curl -sS -o /dev/null -w '%{http_code}' -H 'Host: owu-mobile.tail8a0432.ts.net' http://127.0.0.1:18089$p || true)"
done