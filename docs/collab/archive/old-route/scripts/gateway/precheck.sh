#!/usr/bin/env bash
set -euo pipefail
echo "=== id/permissions ==="
id
ls -ld /opt/owu-remote /opt/owu-remote/app /opt/owu-remote/app/owu_remote /etc/owu-remote
stat -c '%U:%G %a %n' /opt/owu-remote/app/owu_remote/app.py /etc/owu-remote/gateway.env
echo "=== service ==="
systemctl is-active owu-remote-gateway.service
echo "=== env keys (names only) ==="
cut -d= -f1 /etc/owu-remote/gateway.env | sed '/^[[:space:]]*#/d;/^[[:space:]]*$/d'
echo "=== upstream line (non-secret) ==="
grep -E '^OWU_REMOTE_UPSTREAM=' /etc/owu-remote/gateway.env || true
echo "=== ports ==="
ss -lntp 2>/dev/null | grep -E ':(18080|18083|18089|18443)[[:space:]]' || true
echo "=== local health ==="
for addr in 127.0.0.1:18080 127.0.0.1:18089 127.0.0.1:18443; do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://$addr/healthz" || true)
  echo "$addr /healthz -> $code"
done
echo "=== gateway listen/upstream process ==="
systemctl show owu-remote-gateway.service -p MainPID -p User -p Group -p ActiveState --no-pager