#!/bin/bash
set -euo pipefail
umask 077
test -f /etc/owu-mobile-host
test "$(id -u)" = 0
cd "$(dirname "$0")/.."
root=/opt/owu-mobile
if test -e "$root" || docker ps -a --filter label=com.docker.compose.project=owu_mobile -q | grep -q .; then
    echo 'Existing deployment, aborting.' >&2
    exit 1
fi
for key in data project codex; do
    if docker volume inspect "owu_mobile_$key" >/dev/null 2>&1; then echo 'Volume in use'; exit 1; fi
done
sha256sum -c vendor/SHA256SUMS
docker compose --env-file .env.example --env-file images.lock config --quiet
install -d -m 0700 "$root" "$root/secrets" "$root/seccomp"
install -m 0600 compose.yaml "$root"
install -m 0600 seccomp/terminal.json "$root/seccomp/terminal.json"
cat .env.example images.lock | tr -d '\r' > "$root/.env"
cd "$root"
for key in webui terminal siwc; do
    openssl rand -hex 32 > "secrets/$key"
done
chown 1000:1000 secrets/terminal
chmod 0400 secrets/*
printf 'Isolation check. Read only.\n' > guard.txt
chmod 444 guard.txt
for key in data project codex; do
    docker volume create --label owner=owu_mobile "owu_mobile_$key" >/dev/null
done
p=$(docker volume inspect owu_mobile_project --format '{{.Mountpoint}}')
c=$(docker volume inspect owu_mobile_codex --format '{{.Mountpoint}}')
printf '# Sandbox\nsample=%s\n' "$(openssl rand -hex 5)" > "$p/README.md"
cp "$p/README.md" README.original
cat > "$c/config.toml" <<'EOF'
forced_login_method = "chatgpt"
approval_policy = "on-request"
sandbox_mode = "workspace-write"
[sandbox_workspace_write]
network_access = false
EOF
chown 1000:1000 "$p" "$p/README.md" "$c" "$c/config.toml"
chmod 700 "$p" "$c"
install -m 0755 scripts/owu-mobile-keepalive.sh /usr/local/sbin/owu-mobile-keepalive
docker compose config --quiet
echo 'Prepared /opt/owu-mobile'
