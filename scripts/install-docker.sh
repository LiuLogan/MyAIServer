set -euo pipefail
test -f /etc/owu-mobile-host
source /etc/os-release
echo "$PRETTY_NAME $(uname -r)"
test "$VERSION_CODENAME" = noble
cat /etc/wsl.conf || true
ps -p 1 -o comm=
df -h /
export DEBIAN_FRONTEND=noninteractive
if ! command -v docker >/dev/null; then
    if test -e /etc/apt/sources.list.d/ubuntu.sources; then
        sed -i 's|http://\([a-z.]*ubuntu.com\)/|https://\1/|g' /etc/apt/sources.list.d/ubuntu.sources
    fi
    install -d -m 0755 /etc/apt/keyrings
    curl -fsSL --max-time 60 --retry 2 https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod 0644 /etc/apt/keyrings/docker.asc
    echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable' > /etc/apt/sources.list.d/docker.list
    apt-get -o Acquire::Retries=2 -o Acquire::https::Timeout=30 update
    apt-get -y --no-install-recommends install docker-ce docker-ce-cli containerd.io docker-compose-plugin age
fi
if test "$(ps -p 1 -o comm=)" = systemd; then
    systemctl enable --now docker
else
    service docker start
fi
docker version --format '{{.Client.Version}} {{.Server.Version}}'
docker compose version
docker ps -a --format '{{.Names}} {{.Image}} {{.Ports}}'
docker volume ls
docker network ls
ss -lnt
exit 0
