set -eu
set -o pipefail
test -f /etc/owu-mobile-host
: "${WEBUI_IMAGE:?先在 WSL 内 source images.lock（set -a && . ./images.lock && set +a）}"
: "${TERMINAL_IMAGE:?先在 WSL 内 source images.lock（set -a && . ./images.lock && set +a）}"
for n in $(seq 1 90); do
    if docker info >/dev/null 2>&1; then break; fi
    sleep 4
done
docker info --format '{{.ServerVersion}}'
docker ps -a --format '{{.Names}} {{.Ports}}'
docker volume ls
docker network ls
fail=0
for img in "$WEBUI_IMAGE" "$TERMINAL_IMAGE"; do
    ok=0
    for n in 1 2; do
        # 拉取失败不中断重试；最终以本地是否已有该锁定镜像为准，失败必须非零退出。
        docker pull --quiet "$img" 2>&1 | sed -E 's|https?://[^ ]+|[registry-url]|g' || true
        if docker image inspect "$img" --format '{{.Id}} {{.Size}}'; then ok=1; break; fi
        sleep 3
    done
    if [ "$ok" -ne 1 ]; then
        echo "镜像不可用（拉取失败或本地不存在）：$img" >&2
        fail=1
    fi
done
exit "$fail"
