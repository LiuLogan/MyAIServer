#!/bin/bash
# 验收探针（只读+自清理 .owu-probe）。任一沙箱/边界断言失败即以非零退出。
set -eu
cd /opt/owu-mobile
docker compose up -d --pull never
sleep 8
docker compose ps -a --format '{{.Service}} {{.Status}} {{.Ports}}'
# 用 heredoc 把检查脚本经 stdin 交给容器内 sh，避免外层单引号把内层引号吃掉
# （2026-12-25 复审：旧写法使网络断言变成 Python SyntaxError，恒打印 blocked）。
docker compose exec -T terminal sh -e <<'EOS'
id
python3 -c 'import importlib.metadata as m; print(m.version("open-terminal"))'
codex --version
codex login status || true
test "$(id -u)" = 1000
test ! -e /var/run/docker.sock && test ! -d /mnt/c && test ! -e /app/backend/data
test -w /home/user/project
test ! -w /opt/outside.txt
test ! -w /run/secrets/terminal
test -r /run/secrets/terminal
test -f /home/user/project/README.md
echo boundaries-ok
# codex 0.179 的 sandbox 子命令需要用 -c 显式指定 workspace-write；与 config.toml 的策略一致。
SB="codex sandbox -c sandbox_mode=workspace-write --"
if $SB sh -c 'test -r README.md && touch .owu-probe && rm .owu-probe' 2>/tmp/probe-error; then
  echo sandbox-ok
else
  head -c 280 /tmp/probe-error; echo
  echo sandbox-failed
  exit 1
fi
if $SB sh -c 'echo x >> /opt/outside.txt' 2>/dev/null; then echo sandbox-outside-writable; exit 1; else echo sandbox-outside-blocked; fi
if $SB sh -c 'touch /home/user/.codex/probe' 2>/dev/null; then echo sandbox-home-writable; exit 1; else echo sandbox-home-blocked; fi
# 断网断言覆盖 3 个端点；任一可连通即失败。python 代码经 stdin 交给沙箱，无引号嵌套。
if $SB python3 - 2>/dev/null <<'PY'
import socket
for host, port in (("1.1.1.1", 80), ("8.8.8.8", 53), ("1.1.1.1", 443)):
    socket.create_connection((host, port), 2).close()
PY
then echo sandbox-network-open; exit 1; else echo sandbox-network-blocked; fi
EOS
docker compose exec -T webui python3 - <<'PY'
import http.client, sys
bad = 0
for path, want in (("/health", 200), ("/api/files/list", 404)):
    c = http.client.HTTPConnection("terminal", 8000, timeout=6)
    c.request("GET", path)
    code = c.getresponse().status
    print(path, code)
    c.close()
    if code != want:
        bad = 1
sys.exit(1 if bad else 0)
PY
curl -fsS http://127.0.0.1:18080/health