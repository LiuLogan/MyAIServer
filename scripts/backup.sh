#!/usr/bin/env bash
# OwuMobile 加密备份与校验性还原（已吸收 docs/ops-review.md 的修正项）。
# 需在 WSL 内以 root 从工程目录执行：bash scripts/backup.sh ...
# 用法：
#   backup.sh backup  /绝对路径/name.age
#   backup.sh restore /绝对路径/name.age /父目录已存在的全新绝对目录
set -Eeuo pipefail
umask 077

ROOT=/opt/owu-mobile
cd "$ROOT" || exit 1

CONF=(compose.yaml .env seccomp/terminal.json secrets guard.txt README.original)
VOLS=(owu_mobile_data owu_mobile_codex owu_mobile_project)
SVCS=(webui terminal)

WORK=""
STOPPED=()

die(){ printf '错误：%s\n' "$*" >&2; exit 1; }
warn(){ printf '警告：%s\n' "$*" >&2; }

need_age(){ command -v age >/dev/null 2>&1 || die '未找到 age 命令'; }
need_tar(){ command -v tar >/dev/null 2>&1 || die '未找到 tar 命令'; }

sed_re_escape(){ printf '%s' "$1" | sed 's/[][\\.^$*+?(){}|]/\\&/g'; }
sed_repl_escape(){ printf '%s' "$1" | sed 's/[\\&]/\\&/g'; }

cleanup(){
  local rc=$?
  trap - EXIT INT TERM
  if [[ ${#STOPPED[@]} -gt 0 ]]; then
    if ! docker compose start "${STOPPED[@]}" >/dev/null 2>&1; then
      warn "自动恢复服务失败：cd $ROOT && docker compose start ${STOPPED[*]}"
    fi
  fi
  if [[ -n "$WORK" && -d "$WORK" ]]; then
    rm -rf -- "$WORK"
  fi
  exit "$rc"
}

stop_services(){
  STOPPED=()
  local s id v cid
  for s in "${SVCS[@]}"; do
    id="$(docker compose ps --status running -q "$s")" || die "服务状态未知：$s"
    if [[ -n "$id" ]]; then
      STOPPED+=("$s")
    fi
  done
  if [[ ${#STOPPED[@]} -gt 0 ]]; then
    docker compose stop -t 30 "${STOPPED[@]}" >/dev/null || die '停止服务失败'
  fi
  # 停止后确认没有其他运行中的容器仍挂载待备份卷，避免热拷贝得到不一致数据
  for v in "${VOLS[@]}"; do
    cid="$(docker ps -q --filter "volume=$v")" || die "无法检查挂载卷 $v 的容器"
    [[ -z "$cid" ]] || die "仍有运行中的容器挂载卷 $v，拒绝继续备份"
  done
}

restart_services(){
  if [[ ${#STOPPED[@]} -gt 0 ]]; then
    docker compose start "${STOPPED[@]}" >/dev/null || return 1
    STOPPED=()
  fi
}

backup(){
  local out="$1" d base droot mp rel f v
  [[ "$out" == /* ]] || die '备份目标必须是绝对路径'
  [[ ! -e "$out" && ! -L "$out" ]] || die "目标已存在，拒绝覆盖：$out"
  base="$(basename -- "$out")"
  [[ "$base" != "." && "$base" != ".." ]] || die '备份文件名无效'
  d="$(dirname -- "$out")"
  [[ -d "$d" ]] || die "目标目录不存在：$d"
  d="$(realpath -e -- "$d")" || die "无法解析目标目录：$d"

  case "$d/" in
    "$ROOT"/*|/opt/owu-mobile/*|/var/lib/docker/*) die '禁止在备份源或 Docker 数据目录中写归档';;
  esac
  droot="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  if [[ -n "$droot" ]]; then
    droot="$(realpath -m -- "$droot")" || true
    if [[ -n "$droot" ]]; then
      case "$d/" in "$droot"/*) die '禁止在 Docker 数据目录中写归档';; esac
    fi
  fi

  need_age
  need_tar

  local srcs=() tf=(--transform 's,^opt/owu-mobile/,config/,')
  for f in "${CONF[@]}"; do
    [[ -e "$f" ]] || die "缺少 $f"
    srcs+=("opt/owu-mobile/$f")
  done
  for v in "${VOLS[@]}"; do
    mp="$(docker volume inspect --format '{{.Mountpoint}}' "$v" 2>/dev/null || true)"
    if [[ -n "$mp" && -d "$mp" ]]; then
      mp="$(realpath -e -- "$mp")" || die "无法解析卷路径：$v"
      [[ "$mp" == /* && "$mp" != "/" ]] || die "卷路径无效：$v"
      rel="${mp#/}"
      [[ "$rel" != *,* && "$rel" != *$'\n'* ]] || die "卷路径含不支持字符：$v"
      srcs+=("$rel")
      tf+=(--transform "s,^$(sed_re_escape "$rel"),volumes/$(sed_repl_escape "$v"),")
    else
      die "卷不可用 $v"
    fi
  done
  [[ ${#srcs[@]} -gt 0 ]] || die '没有可备份的内容'

  # 用全新私有临时目录承接归档；归档文件名在写入前不存在，避免 age -o 对已存在文件的覆盖策略差异
  WORK="$(mktemp -d "$d/.owu-backup.XXXXXX")" || die '创建临时目录失败'
  trap cleanup EXIT
  trap 'exit 1' INT TERM

  stop_services

  local archive="$WORK/archive.age"
  tar -C / -cf - "${tf[@]}" -- "${srcs[@]}" | age -p -o "$archive" || die '加密或打包失败'
  [[ -s "$archive" ]] || die '生成的归档为空'

  # 尽量确保归档内容落盘后再以同文件系统硬链接方式落位，目标已存在时 ln 会失败而不覆盖
  sync -f "$archive" 2>/dev/null || true
  ln -T -- "$archive" "$out" || die '备份文件落位失败'
  [[ -e "$out" && ! -L "$out" ]] || die '备份文件落位校验失败'

  if ! restart_services; then
    die "重启服务失败（归档已生成：$out）；请手动执行：cd $ROOT && docker compose start ${STOPPED[*]}"
  fi

  local size
  size="$(stat -c '%s' -- "$out" 2>/dev/null || true)"
  trap - EXIT INT TERM
  rm -rf -- "$WORK"
  WORK=""
  printf '备份完成：%s（%s 字节）\n' "$out" "${size:-大小未知}"
}

restore(){
  local arc="$1" dest="$2" dest_abs dparent droot tarfile stage
  [[ "$arc" == /* && -f "$arc" ]] || die "归档不存在：$arc"
  [[ "$dest" == /* ]] || die '还原目录必须是绝对路径'
  [[ "$dest" != *$'\n'* ]] || die '还原路径包含非法字符'

  need_age
  need_tar

  dest_abs="$(realpath -m -- "$dest")" || die '无法解析还原路径'
  dest="$dest_abs"
  [[ "$dest" != "/" ]] || die '禁止还原到根目录'

  case "$dest/" in
    "$ROOT"/*|/opt/owu-mobile/*|/var/lib/docker/*) die "禁止还原到生产目录或 Docker 数据目录：$dest";;
  esac
  droot="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  if [[ -n "$droot" ]]; then
    droot="$(realpath -m -- "$droot")" || true
    if [[ -n "$droot" ]]; then
      case "$dest/" in "$droot"/*) die "禁止还原到 Docker 数据目录：$dest";; esac
    fi
  fi

  [[ ! -e "$dest" && ! -L "$dest" ]] || die "目标已存在：$dest"
  dparent="$(dirname -- "$dest")"
  [[ -d "$dparent" && -w "$dparent" ]] || die "还原目标的父目录不存在或不可写：$dparent"

  WORK="$(mktemp -d "$dparent/.owu-restore.XXXXXX")" || die '创建临时目录失败'
  trap cleanup EXIT
  trap 'exit 1' INT TERM

  # 只解密一次到私有临时文件，避免二次输入口令与 TOCTOU
  tarfile="$WORK/archive.tar"
  age -d "$arc" > "$tarfile" || die '解密失败'
  [[ -s "$tarfile" ]] || die '解密结果为空'

  # 归档结构校验：路径白名单、成员类型、链接目标不得越出各自顶层目录（如模型缓存内的相对链接允许保留）。
  command -v python3 >/dev/null 2>&1 || die '还原校验需要 python3'
  python3 - "$tarfile" <<'PY' || die '归档路径、类型或链接校验失败，已中止'
import posixpath, sys, tarfile

ALLOWED = ("config", "volumes/owu_mobile_data", "volumes/owu_mobile_codex", "volumes/owu_mobile_project")

def fail(msg):
    sys.stderr.write(msg + "\n")
    raise SystemExit(1)

def under(path, prefix):
    return path == prefix or path.startswith(prefix + "/")

def top(name):
    parts = name.split("/")
    return parts[0] if parts[0] == "config" else "/".join(parts[:2])

try:
    tf = tarfile.open(sys.argv[1], mode="r:")
except Exception as exc:
    fail("无法读取归档：" + type(exc).__name__)

members = []
with tf:
    for m in tf:
        raw = m.name
        if "\x00" in raw or raw.startswith("/"):
            fail("归档包含非法路径")
        name = raw.rstrip("/")
        if not name or posixpath.normpath(name) != name or not any(under(name, a) for a in ALLOWED):
            fail("归档包含预期之外的路径：" + name[:120])
        if not (m.isdir() or m.isreg() or m.issym() or m.islnk()):
            fail("归档包含不支持的文件类型：" + name[:120])
        members.append((name, m.issym(), m.islnk(), m.linkname))
if not members:
    fail("归档为空")
names = {name for name, _, _, _ in members}
if len(names) != len(members):
    fail("归档包含重复成员")

def used_as_parent(name):
    prefix = name + "/"
    return any(other.startswith(prefix) for other in names)

for name, issym, islnk, link in members:
    if not link and (issym or islnk):
        fail("链接目标为空：" + name[:120])
    if "\x00" in link:
        fail("链接目标非法：" + name[:120])
    if issym:
        if link.startswith("/"):
            # 绝对符号链接只有在没有其他成员经过它时才允许保留为惰性条目（例如工具运行时临时链接）。
            if used_as_parent(name):
                fail("绝对符号链接被其他成员引用：" + name[:120])
            continue
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), link))
        if resolved.startswith("/") or not under(resolved, top(name)):
            if used_as_parent(name):
                fail("符号链接指向允许目录之外且被后续成员引用：" + name[:120])
    if islnk:
        if link.startswith("/") or posixpath.normpath(link) != link or not under(link, top(name)):
            fail("硬链接目标非法：" + name[:120])
PY

  stage="$WORK/extract"
  mkdir -m 0700 -- "$stage" || die '创建还原暂存目录失败'

  chmod 0711 -- "$WORK" || die '设置临时目录权限失败'

  # 父目录对 nobody 可穿越时降权解包；否则（如 /root 下 0700 目录）由已通过白名单校验的 root 解包。
  can_drop=0
  if [[ "$(id -u)" -eq 0 ]] && command -v setpriv >/dev/null 2>&1; then
    if setpriv --reuid=65534 --regid=65534 --clear-groups test -x "$dparent" 2>/dev/null; then
      can_drop=1
    fi
  fi
  if [[ "$can_drop" -eq 1 ]]; then
    chown 65534:65534 -- "$stage" || die '设置暂存目录属主失败'
    setpriv --reuid=65534 --regid=65534 --clear-groups \
      tar -xf - -C "$stage" --no-same-owner --no-same-permissions \
      < "$tarfile" || die '还原失败'
  else
    tar -xf - -C "$stage" --no-same-owner --no-same-permissions < "$tarfile" || die '还原失败'
  fi

  chmod 0700 -- "$stage" 2>/dev/null || true
  mv -T -- "$stage" "$dest" || die '还原文件落位失败'
  [[ -d "$dest" ]] || die '还原结果校验失败'

  trap - EXIT INT TERM
  rm -rf -- "$WORK"
  WORK=""
  printf '已还原到：%s（仅校验用，未触碰生产；文件属主为解包账户）\n' "$dest"
}

main(){
  case "${1:-}" in
    backup)  [[ $# -eq 2 ]] || die '用法：backup.sh backup /绝对路径/name.age'; backup "$2" ;;
    restore) [[ $# -eq 3 ]] || die '用法：backup.sh restore /路径/name.age /父目录已存在的全新绝对目录'; restore "$2" "$3" ;;
    *)       die '用法：backup.sh backup <out.age> | backup.sh restore <in.age> <dest>' ;;
  esac
}

main "$@"