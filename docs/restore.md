# 备份与独立还原（OwuMobile / Open WebUI 个人服务）

本文对应主工程 `scripts/backup.sh` 的当前实现，已按 2026-12-25 的实测结果更新：备份→独立位置还原、错误口令/已存在目标拒绝、容器重建后数据保留均已实跑；**生产目录的原位覆盖恢复未执行**，需要时按第 4 节人工逐步操作。

## 1. 备份里有什么

备份是 `age -p` 口令加密的 tar 流，归档内不含绝对路径：

| 归档内路径 | 对应生产位置 | 说明 |
|---|---|---|
| `config/compose.yaml` | `/opt/owu-mobile/compose.yaml` | 编排文件（含自定义 seccomp 引用） |
| `config/.env` | `/opt/owu-mobile/.env` | 环境变量；含锁定的两个镜像摘要与 `ORIGIN` |
| `config/seccomp/terminal.json` | `/opt/owu-mobile/seccomp/terminal.json` | 终端容器自定义 seccomp 文件（见 `seccomp/README.md`） |
| `config/secrets/*` | `/opt/owu-mobile/secrets/*` | 明文密钥（`webui` / `terminal` / `siwc`），仅解密后可见 |
| `config/guard.txt` | `/opt/owu-mobile/guard.txt` | 终端隔离只读文件 |
| `config/README.original` | `/opt/owu-mobile/README.original` | 项目样例文件原件 |
| `volumes/owu_mobile_data/` | Docker 卷 `owu_mobile_data` 的 `_data` | Open WebUI 数据库、配置、上传附件、模型缓存（体积最大） |
| `volumes/owu_mobile_codex/` | Docker 卷 `owu_mobile_codex` 的 `_data` | Codex CLI 状态（`config.toml`、登录凭证等） |
| `volumes/owu_mobile_project/` | Docker 卷 `owu_mobile_project` 的 `_data` | 隔离项目目录 |

**不在备份内**：HTTPS 网关配置与证书、Windows 侧脚本与计划任务、WSL 发行版本身（`D:\WSL\OwuMobile`）、`/etc/owu-mobile-host`、镜像文件（`.env` 只记录摘要，恢复时本机 Docker 需已有同摘要镜像或另行拉取）。

## 2. 生成备份

在 WSL `OwuMobile` 内以 root 执行（工程挂在 `/mnt/c/.../mobile-webui`；经 `wsl.exe` 调用时建议设 `WSL_UTF8=1`）：

```powershell
wsl.exe -d OwuMobile -u root -- bash -lc `
  "mkdir -p /srv/owu-backups && cd /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui && bash scripts/backup.sh backup /srv/owu-backups/owu-20261225-1700.age"
```

- `age -p` 会交互式要求输入并确认口令；口令不要与归档放在同一目录、同一台机器的同一备份介质。建议自行保管在密码管理器；忘记口令无法恢复。
- 脚本行为：目标必须是不存在的绝对路径，拒绝落在 `/opt/owu-mobile` 或 Docker 数据目录；先停 `webui`、`terminal`，确认没有其他运行中容器仍挂载这三卷，再 tar 打包并加密；归档在目标同目录的私有临时目录生成（`umask 077`，最终文件 `0600`），硬链接落位（不覆盖已有文件）；失败时 `trap` 会尝试恢复已停服务；成功后自动重启被停的服务。
- 归档文件名示例 `owu-YYYYMMDD-HHMM.age`；本次实测归档约 279 MB（主要是 `owu_mobile_data` 内约 278 MB 的模型缓存）。
- 建议备份完成后另拷一份到离线加密介质；不要把解密产物放到代码库、聊天记录或 Windows 共享目录。

## 3. 校验性还原（推荐每次备份后执行）

`restore` 只用于把归档解包到**独立目录**做核对，不触碰生产目录和 Docker 卷。

```powershell
wsl.exe -d OwuMobile -u root -- bash -lc `
  "cd /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui && bash scripts/backup.sh restore /srv/owu-backups/owu-20261225-1700.age /srv/owu-restore-check"
```

要求：归档为绝对路径且存在；目标是绝对路径、尚不存在；父目录存在且可写；目标不能是 `/`、`/opt/owu-mobile` 或 Docker 数据目录（含自定义 `DockerRootDir`）；不需要提前停服务。

脚本内置的保护与处理顺序：

1. 在目标父目录下建私有临时工作目录，**只解密一次**到 `archive.tar`（避免二次口令与 TOCTOU）。
2. 用内嵌 `python3` + `tarfile` 预检归档：只允许 `config`、`volumes/owu_mobile_data`、`volumes/owu_mobile_codex`、`volumes/owu_mobile_project` 四个顶层路径；禁止绝对路径、`..`、重复成员、设备/管道/未知类型；符号链接与硬链接目标不得越出各自顶层目录；绝对符号链接只有在没有任何其他成员经过它时才作为惰性条目保留（用于 `~/.codex/tmp` 这类临时链接，模型缓存中的相对链接如 `snapshots/* → ../../blobs/*` 可正常通过）。
3. 父目录对 `nobody`（65534）可穿越时降权解包（`setpriv`）；否则（例如 `/root` 下 `0700` 目录）由已通过白名单校验的 root 解包；解包使用 `--no-same-owner --no-same-permissions`，归档里的 setuid 位或特权属主不生效。
4. 暂存目录校验为目录后，用 `mv -T` 原子落位为目标目录；任何失败都会清理临时目录并保留原目标（目标不存在时不会留下半成品）。

核对解包结果：

```bash
R=/srv/owu-restore-check
ls -la "$R/config" "$R/config/secrets" "$R/config/seccomp"
du -sh "$R"/volumes/owu_mobile_*
cmp "$R/config/README.original" "$R/volumes/owu_mobile_project/README.md" && echo project-sample-ok
test -f "$R/volumes/owu_mobile_codex/config.toml" && echo codex-config-ok
test -f "$R/volumes/owu_mobile_data/webui.db" && echo webui-db-ok
python3 - "$R/volumes/owu_mobile_data/webui.db" <<'PY'
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print("integrity:", con.execute("PRAGMA integrity_check").fetchone()[0])
PY
```

`config` 应含 6 个顶层条目：`compose.yaml`、`.env`、`seccomp/`、`secrets/`（`webui`、`terminal`、`siwc` 三份，`terminal` 原属主 `1000:1000`）、`guard.txt`、`README.original`；解包文件属主是执行解包的用户（nobody 或 root），仅用于核对，不要直接覆盖生产。

核对完成后立即删除明文解包目录（内含密钥与聊天数据）：`rm -rf /srv/owu-restore-check`。只保留脱敏后的清单、大小和哈希。

错误口令、目标已存在、归档路径/类型/链接异常时脚本返回非 0 并中止；实测错误口令返回 1 且不会创建目标目录。

## 4. 生产恢复（人工逐步执行）

生产恢复会停止服务、替换配置与数据卷，风险较高；当前仅完成“独立目录还原”实测，未在真实生产上覆盖恢复。动手前先按第 2 节再备份一份当前状态，并接受停机。

### 4.1 停止服务并确认停稳

```powershell
pwsh -NoProfile -File scripts\service.ps1 stop
```

该命令会停止 `webui` 与 `terminal`、删除 `/run/owu-mobile-active`（保活循环检测到标记缺失后退出）。随后在 WSL 确认：

```bash
cd /opt/owu-mobile && docker compose ps -a --format '{{.Service}} {{.State}}'
for v in owu_mobile_data owu_mobile_codex owu_mobile_project; do
  docker ps -q --filter "volume=$v"
done
```

`compose ps` 应无 `running` 容器；三个 `docker ps -q` 均无输出。

### 4.2 保留当前生产回退副本

```bash
TS=$(date +%Y%m%d-%H%M)
mv /opt/owu-mobile "/opt/owu-mobile.pre-restore-$TS"
for v in owu_mobile_data owu_mobile_codex owu_mobile_project; do
  mp=$(docker volume inspect --format '{{.Mountpoint}}' "$v")
  echo "$v mountpoint=$mp mode=$(stat -c '%a %u:%g' "$mp")"
  mv "$mp" "${mp}.pre-restore-$TS"
  mkdir -p "$mp"
  chmod --reference="${mp}.pre-restore-$TS" "$mp"
  chown --reference="${mp}.pre-restore-$TS" "$mp"
done
```

回滚：再次停服务，把新目录移走、`.pre-restore-$TS` 移回原名、`/opt/owu-mobile.pre-restore-$TS` 移回 `/opt/owu-mobile`，再启动服务。

### 4.3 解密并校验、按原属主权限解包

先按第 3 节把归档还原到独立目录并完成核对（推荐直接 `restore` 到 `/srv/owu-restore-prod`，拿到已校验的目录树；或者手工 `age -d` 一次到私有文件后按第 3 节清单检查再 `tar -xpf`）。保留属主/权限的生产解包只用已经通过白名单校验的归档：

```bash
install -d -m 0700 /srv/owu-restore-prod
age -d /srv/owu-backups/owu-20261225-1700.age > /srv/owu-restore-prod/archive.tar
chmod 0600 /srv/owu-restore-prod/archive.tar
# 可选：复用第 3 节的 python tarfile 校验逻辑检查 archive.tar 后再解包
mkdir -m 0700 /srv/owu-restore-prod/root
tar -xpf /srv/owu-restore-prod/archive.tar -C /srv/owu-restore-prod/root
```

### 4.4 放回配置与卷

```bash
mkdir -m 0700 /opt/owu-mobile
cp -a /srv/owu-restore-prod/root/config/. /opt/owu-mobile/

set -e
for v in owu_mobile_data owu_mobile_codex owu_mobile_project; do
  src="/srv/owu-restore-prod/root/volumes/$v"
  test -d "$src"
  mp=$(docker volume inspect --format '{{.Mountpoint}}' "$v")
  test -d "$mp"
  cp -a "$src/." "$mp/"
done
```

核对权限与关键文件：

```bash
stat -c '%a %u:%g %n' /opt/owu-mobile /opt/owu-mobile/.env \
  /opt/owu-mobile/seccomp/terminal.json /opt/owu-mobile/secrets/*
test -f "$(docker volume inspect --format '{{.Mountpoint}}' owu_mobile_project)/README.md"
test -f "$(docker volume inspect --format '{{.Mountpoint}}' owu_mobile_codex)/config.toml"
test -f "$(docker volume inspect --format '{{.Mountpoint}}' owu_mobile_data)/webui.db"
```

约定：`/opt/owu-mobile` 为 `0700`；`secrets/siwc`、`secrets/webui` 为 `0400 root:root`；`secrets/terminal` 为 `0400 1000:1000`；`project`/`codex` 卷内文件属主 `1000:1000`。

### 4.5 启动并验收

```powershell
pwsh -NoProfile -File scripts\service.ps1 start
pwsh -NoProfile -File scripts\service.ps1 status
```

`service.ps1 start` 会启动 `webui` 与 `terminal`、写入保活标记、在后台拉起 keepalive，并等待 `/health` 返回 `{"status":true}`（最长 180 秒）；`status` 应显示两个服务 `Up`、`health.status=True`、`active-marker=present keepalive=running`。需要恢复后核对：

```bash
curl -fsS http://127.0.0.1:18080/health
curl -fsS http://127.0.0.1:18080/api/version
cd /opt/owu-mobile && docker compose exec -T terminal codex login status || true
cd /opt/owu-mobile && docker compose exec -T terminal sh -c 'ls -l /home/user/project/README.md'
```

之后再按 `SPEC.md` T06 核对：历史会话可读、附件可打开、记忆仍在、Codex 新建会话与文件修改可用，并记录**是否需要重新授权**（ChatGPT Connect 官方授权与 Codex 登录态分别位于 `owu_mobile_data` 与 `owu_mobile_codex` 卷；同卷恢复通常保留，但令牌过期/撤销或卷被替换时需由机主本人在电脑上重新完成授权）。实测验证应在机主已有真实会话后进行，确认恢复成功后清理 `/srv/owu-restore-prod`（明文）和不再需要的回退副本。

## 5. 本次实测记录（2026-12-25）

- 随机口令经伪终端输入，未落盘；`backup.sh backup` 返回 0：归档 278,698,598 字节、`age-encryption.org/v1` 头；结束后 `webui`/`terminal` 恢复运行。
- `restore` 首次失败两次并修正脚本：一是 Hugging Face 模型缓存相对符号链接与 `~/.codex/tmp` 绝对链接被严格链接校验拒绝；二是 `/root/owu-tests` 为 `0700` 导致降权 `nobody` 无法穿越。修正后 `restore` 返回 0，抽查 `compose.yaml`、`.env`、`seccomp/terminal.json`、三份 secret、项目 `README.md` 内容与生产一致，`codex/config.toml`、`webui.db` 均存在。
- 错误口令：返回 1，未生成目标目录；目标已存在：返回 1，未覆盖。
- T06 容器重建：`compose down`（保留三卷）后 `compose up -d --pull never`，项目 `README.md` 与 `codex/config.toml` 哈希不变，`webui.db` 仍在（1,101,824 字节），`terminal` 沙箱检查通过；约 10 余秒后 `webui` healthy、`version=0.14.3`、`onboarding=true`（该次实测为 17:00 快照，当时管理员尚未创建；之后管理员已建，`onboarding=None`）。
- 测试目录与测试归档已清理，口令未保留。

## 6. 常见故障与边界

- **忘记口令**：`age -p` 归档无法恢复。
- **缺少 `python3`**：`restore` 依赖 `python3` 校验归档；WSL Ubuntu 24.04 自带，不要在 Windows 侧运行。
- **镜像缺失**：`.env` 锁定摘要；本机 Docker 无同摘要镜像时 `docker compose up --pull never` 会失败，应按 `images.lock` 准备同摘要镜像，不用其他版本顶替。
- **Docker 未启动**：`service.ps1 start` 会先 `service docker start` 兜底；手工操作时可先启动 Docker 再 compose。
- **GPT 授权或 Codex 登录失效**：只能由机主本人在电脑侧重新完成；不得复制官方 App Cookie 或复用其他登录文件，不改账号消费偏好。
- **路径边界**：不要把解密后的 `archive.tar`、`secrets/`、`.env` 放进代码库、聊天记录或 Windows 共享目录；不要把还原目标设到 `/opt/owu-mobile`、Docker 根目录或 Docker 数据目录内。