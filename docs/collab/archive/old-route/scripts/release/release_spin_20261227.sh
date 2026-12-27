#!/usr/bin/env bash
# 发布 spin-release/build 到 /opt/localgpt-ui/releases/<新版本>（剔除 *.map，原子切 current，重启 localgpt-ui.service）
# 用法：wsl -d OwuMobile -- bash /mnt/c/.../work/fork/captain/release_spin_20261227.sh
set -euo pipefail

WIN_ROOT=/mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui
BUILD_SRC="$WIN_ROOT/work/fork/source/spin-release/build"
EDGE_SRC="$WIN_ROOT/work/fork/edge/serve.py"
RELEASES=/opt/localgpt-ui/releases
CURRENT=/opt/localgpt-ui/current
ROOT=/opt/localgpt-ui
SERVICE=localgpt-ui.service
HOST=owu-mobile.tail8a0432.ts.net
PREV_TARGET="$(readlink "$CURRENT")"

echo "== precheck =="
test -f "$BUILD_SRC/index.html"
test -s "$EDGE_SRC"
SERVE_WIN="$(sha256sum "$EDGE_SRC" | awk '{print $1}')"
SERVE_CUR="$(sha256sum "$CURRENT/serve.py" | awk '{print $1}')"
echo "serve.py win=$SERVE_WIN"
echo "serve.py cur=$SERVE_CUR"
if [[ "$SERVE_WIN" != "$SERVE_CUR" ]]; then
  echo "ERROR: serve.py mismatch between edge/serve.py and current/serve.py" >&2
  exit 1
fi
echo "prev current -> $PREV_TARGET"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FP="$( { sha256sum "$BUILD_SRC/index.html"; sha256sum "$CURRENT/serve.py"; } | sha256sum | awk '{print substr($1,1,8)}' )"
VER="v0.14.3-${STAMP}-${FP}"
echo "new version: $VER"
test ! -e "$RELEASES/$VER"
test ! -L "$RELEASES/$VER"

echo "== staging (tar --exclude='*.map') =="
STAGE="$(mktemp -d "$RELEASES/.staging-$VER.XXXXXX")"
trap 'if [[ -n "${STAGE:-}" && -d "$STAGE" ]]; then rm -rf -- "$STAGE"; fi' EXIT
mkdir -p "$STAGE/build"
tar --exclude='*.map' -C "$BUILD_SRC" -cf - . | tar -C "$STAGE/build" -xf -
cp -a -- "$CURRENT/serve.py" "$STAGE/serve.py"
MAPS="$(find -P "$STAGE/build" -mindepth 1 -name '*.map' | wc -l)"
echo "map_count_in_stage=$MAPS"
test "$MAPS" -eq 0
chmod 0755 "$STAGE"
chmod -R a+rX,go-w "$STAGE"

STAGE_INDEX="$(sha256sum "$STAGE/build/index.html" | awk '{print $1}')"
SRC_INDEX="$(sha256sum "$BUILD_SRC/index.html" | awk '{print $1}')"
echo "stage_index=$STAGE_INDEX"
echo "src_index=$SRC_INDEX"
test "$STAGE_INDEX" = "$SRC_INDEX"
echo "stage_files=$(find -P "$STAGE" -mindepth 1 | wc -l)"

echo "== move staging into releases =="
mv -T -- "$STAGE" "$RELEASES/$VER"
STAGE=""

echo "== atomic switch current =="
ln -s -- "releases/$VER" "$ROOT/.current.new.$$"
mv -Tf -- "$ROOT/.current.new.$$" "$CURRENT"
readlink "$CURRENT"

echo "== restart service =="
systemctl restart "$SERVICE"
sleep 2

echo "== verify =="
systemctl is-active "$SERVICE"
systemctl show "$SERVICE" -p ActiveState,SubState,MainPID,NRestarts,ExecMainStatus,WorkingDirectory,ExecStart
ss -ltnp | grep 18089 || true
for p in /health / /api/config; do
  code="$(curl -sS -o /dev/null -w '%{http_code}' -H "Host: $HOST" "http://127.0.0.1:18089$p" || true)"
  echo "$p -> $code"
done
echo "live_index=$(sha256sum "$CURRENT/build/index.html" | awk '{print $1}')"
echo "maps_in_live=$(find -P "$CURRENT/build" -mindepth 1 -name '*.map' | wc -l)"
echo "RELEASE_VERSION=$VER"
echo "PREV_RELEASE=$PREV_TARGET"