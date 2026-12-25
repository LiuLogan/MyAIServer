# 运维脚本静态审查报告：`scripts/backup.sh` 与 `scripts/service.ps1`

> **后续状态（2026-12-25）**：本报告为子智能体静态审查原文，文中的 `scripts/backup.review.sh` 已合并进主工程 `scripts/backup.sh`（并补充 `seccomp/terminal.json` 备份与链接校验调整），`scripts/service.ps1` 已按建议重写并实测启停/保活；实测记录见 `docs/restore.md` 第 5 节与本文件末尾“处理结果”。以下保留原始审查发现，供追溯。

审查日期：2026-12-25  
审查方式：**仅静态代码审查**。未执行 `backup.sh`、`service.ps1` 或任何部署、安装、备份、还原命令；未联网、未安装、未登录、未修改原脚本与配置。  
审查对象：`scripts/backup.sh`（125 行）、`scripts/service.ps1`（27 行）。  
上下文只读核对：`SPEC.md`、`TASK.md`、同目录 `compose.yaml`、`.env.example`、`images.lock`、`docs/mobile.md`、`scripts/bootstrap.sh`、`scripts/install-docker.sh`、`scripts/probe.sh`、`scripts/pull.sh`、`scripts/Install-Host.ps1`、`gateway/nginx.conf.example`。

相关交付物（当时审查草稿）：
- 修正版备份/校验还原脚本：`scripts/backup.review.sh`（已合并到 `scripts/backup.sh`）
- 独立还原操作说明：`docs/restore.md`（已按实测更新）

---

## 1. 结论摘要

两脚本整体结构可读、已有基本安全意识（`umask 077`、拒绝覆盖已有备份、停止服务后备份、拒绝还原到生产目录、目标路径检查），但存在以下需要修正的问题：

| 级别 | 编号 | 位置 | 问题 | 结论 |
|---|---|---|---|---|
| 高 | B1 | `scripts/backup.sh:49,77` | `mktemp` 先创建空文件，再交给 `age -p -o` 作为输出；若本机 `age` 对已存在输出文件采取拒绝覆盖（`O_EXCL`），备份会稳定失败；即便允许覆盖也依赖版本隐式行为 | 需修正，已在 `backup.review.sh` 改为私有临时目录内不存在的输出名 |
| 高 | B2 | `scripts/backup.sh:104,107,112` | `restore` 二次调用 `age -d`，口令要输两遍，且列表校验与解包之间归档可被替换（TOCTOU）；失败时遗留已创建的半成品/空目标目录 | 需修正，已改为单次解密到私有临时文件 + 暂存目录原子落位 |
| 高 | B3 | `scripts/backup.sh:107-112` | 还原只按文本列表检查成员名中的 `..` 和绝对路径，未检查符号链接/硬链接目标与特殊文件类型；以 root 直接用 tar 解包到目标目录存在写出目标目录、创建特殊文件的风险；`tar -tf` 未指定 `--quoting-style=escape` | 需修正，已改为白名单顶层路径、类型检查、链接目标检查，并在 root 下降权到 nobody 解包 |
| 高 | S1 | `scripts/service.ps1:6,12` | `stop` 停止全部 compose 服务，但 `start` 只启动 `webui`，不启动 `terminal`；`stop` 后再 `start` 会导致 Codex/终端服务缺失，而健康检查只测 webui 仍显示就绪 | 需修正 `service.ps1`（本次仅审查，未改原文件） |
| 中 | B4 | `scripts/backup.sh:30-39,82-85` | `cleanup` 中服务重启失败被 `|| true` 静默吞掉；脚本异常退出时可能留下服务停止且无告警；被 SIGKILL/断电中断时无恢复状态记录 | 已在修正版中加入显式告警与手动恢复命令；SIGKILL/断电风险需按 `docs/restore.md` 和运维流程处理 |
| 中 | B5 | `scripts/backup.sh:18-28,59-74` | 仅按 `docker compose ps --status running` 记录服务，未检查是否有其他运行中容器挂载待备份卷（如 restarting/paused 或手工容器），存在热拷贝不一致风险 | 已在修正版停止后增加 `docker ps --filter volume=...` 检查 |
| 中 | B6 | `scripts/backup.sh:43-47,60-64` | 备份目标只排除 `/opt/owu-mobile/*` 与 `/var/lib/docker/*`，未覆盖 Docker 自定义 `DockerRootDir`/卷挂载路径；`--transform` 未转义卷路径中的正则元字符；`realpath` 失败未显式报错；`-e` 检测不到悬空符号链接 | 已在修正版补全 |
| 中 | S2 | `scripts/service.ps1:17-24` | `$ok` 未初始化、未每轮显式清空，依赖非严格模式下对 `$null` 属性和解的宽松行为；最多 60 次 ×（3 秒超时 + 3 秒 sleep）约 6 分钟无明确总超时提示 | 建议修正 `service.ps1` |
| 中 | S3 | `scripts/service.ps1:11-13` | `start` 未确认/确保 WSL 内 Docker daemon 已启动；`install-docker.sh:21-25` 在非 systemd 环境下只执行一次 `service docker start`，WSL 重启后 Docker 可能未自启，直接 `compose up` 会失败 | 建议修正并在 T11 记录重启恢复条件 |
| 中 | S4 | `scripts/service.ps1:16,8` | 保活依赖 `Start-Process -ArgumentList` 单个字符串中的嵌套双引号经 `wsl.exe` 转发，跨 Windows/WSL 参数解析较脆弱，且未检查保活进程是否真正启动；`stop` 第二个 `wsl.exe`（删除 active 标记）未检查退出码 | 建议将保活逻辑放到 WSL 内脚本/校验启动结果，并检查 unlink 退出码 |
| 中 | S5 | `scripts/service.ps1:26` | 最终 `docker compose ps` 未检查 `$LASTEXITCODE`；`status` 分支 WSL/项目异常时可能不报失败或返回 0；`status` 会冷启动 WSL 发行版，且不展示 health/active 标记/保活状态 | 建议修正 |
| 低 | B7 | `scripts/backup.sh:79-81` | `ln` 后 `unlink "$TMP"` 若失败，归档实际已落位但脚本会报失败；落位前未 fsync，崩溃/断电后可能名字存在而数据未完全落盘 | 已在修正版加入 `sync -f` 与落位校验，统一用临时目录清理 |
| 低 | B8 | `scripts/backup.sh:7-8` | 备份范围未含网关配置/证书、Windows 侧脚本与启动任务、WSL 配置；`images.lock` 虽已并入 `.env`，但网关等恢复需要另备 | 属范围缺口，已在 `docs/restore.md` 明确列出，需在 README/验收记录补全 |
| 低 | S6 | `scripts/service.ps1` 整体 | 无 Windows 开机/登录自启注册；Windows 重启后需人工执行 `start`，与 `SPEC.md` T11“注明重启后何时恢复、是否需要本机登录”需在文档中明确 | 文档要求，不代表一定需要新增代码 |
| 低 | S7 | `scripts/service.ps1:6-8` | `stop` 先停容器再删 `/run/owu-mobile-active`，第二步失败未检查，保活进程可能持续循环、WSL 不退出 | 建议调整/补充检查 |

---

## 2. `scripts/backup.sh` 详细发现

### B1（高）`mktemp` 预建空文件与 `age -o` 兼容性风险

- **代码**：第 49 行 `TMP="$(mktemp "$d/.owu-backup.XXXXXX")"` 先创建空文件；第 77 行 `age -p -o "$TMP"` 把归档写到此已存在文件。
- **风险**：部分 `age` 版本对 `-o` 指定的输出文件使用排他创建，遇到已存在文件会报错（`file exists`），导致每次备份都在加密阶段失败；即便目标版本允许覆盖，这也依赖未声明的版本行为。
- **影响**：备份功能可能在目标机器上不可用；且失败时临时文件在 cleanup 中删除，不易定位。
- **修正**：使用 `mktemp -d` 创建私有临时目录，归档写到目录内不存在的文件名 `$WORK/archive.age`，成功后再硬链接到最终路径。见 `backup.review.sh` 的 `WORK` 与 `archive` 逻辑。

### B2（高）`restore` 二次解密、口令重复输入、TOCTOU 与失败残留

- **代码**：第 104 行先 `mkdir -p -- "$dest"`；第 107 行 `age -d "$arc" | tar -tf -` 列清单；第 112 行再次 `age -d "$arc" | tar -xf -` 解包。
- **问题**：
  1. `age -p` 的归档每次解密都要输入口令，校验与解包分离导致口令要输两遍，操作体验差且容易误操作。
  2. 列表校验针对第一次解密流，解包使用第二次解密流；两次之间归档若被替换（TOCTOU），校验与解包的不是同一份数据。
  3. 第 104 行先创建目标目录，后续任一步失败（口令错误、归档损坏、路径校验失败、解包失败）都会留下空目录或半成品目录，且脚本不清理。
  4. 第 107 行 `2>/dev/null` 只挂在 `tar` 上，失败统一报“解密失败”，错误定位不够准确。
- **修正**（`backup.review.sh`）：`age -d "$arc" > "$tarfile"` 只解密一次到 `0700` 临时目录；先完整校验临时 tar，再解包到 `$WORK/extract`，全部成功后 `mv -T` 原子落位到 `$dest`；任何失败由 `cleanup` 删除临时目录，不留下空目标目录。额外要求目标父目录存在可写，避免 `mkdir -p` 留下多级空目录。

### B3（高）归档路径/链接/文件类型校验不充分，且以 root 直接解包

- **代码**：第 107-110 行只用 `grep -Eq '(^|/)\.\.(/|$)|^/'` 检查成员名；第 112 行以 root 执行 `tar -xf - -C "$dest" --no-same-owner --no-same-permissions`。
- **问题**：
  1. 仅检查名字中 `..` 与绝对路径，未检查归档内符号链接/硬链接的目标；链接指向 `/etc` 或 `../../` 时，后续成员或恢复后的使用可能越界。
  2. 未拒绝设备节点、FIFO 等特殊成员类型；root 解包时可能创建特殊文件。
  3. `tar -tf` 未指定 `--quoting-style=escape`，文件名含换行等控制字符时，按行文本校验可能被绕过或误判。
  4. 未限制归档顶层结构，任意路径都会被解包到 `$dest`。
- **修正**（`backup.review.sh`）：
  1. 列出成员名时统一使用 `tar --quoting-style=escape`，拒绝 `..`、绝对路径、空行，并按白名单只允许 `config/` 与 `volumes/owu_mobile_{data,codex,project}`；
  2. 读取 `tar -tvf` 类型列，仅允许 `-`（普通文件）、`d`（目录）、`l`（符号链接）、`h`（硬链接）；
  3. 检查详细列表中链接目标不得以 `/` 开头或含 `..` 路径段；
  4. 解包到临时暂存目录；若以 root 运行且系统有 `setpriv`，将暂存目录属主设为 `65534:65534` 并以 nobody 降权解包，使特殊条目无法写出暂存目录；非 root 时直接解包本来也无特权。

### B4（中）服务恢复失败被吞掉与异常中断后的残留状态

- **代码**：第 30-39 行 `cleanup` 中 `docker compose start "${RESTART[@]}" >/dev/null 2>&1 || true`；第 82-85 行正常路径重启失败时 `die` 又会再次进入 cleanup 重试。
- **问题**：
  - 重启失败不输出任何提示，脚本退出码只反映原错误，运维人员可能不知道服务仍停着。
  - 第 73 行 `docker compose stop` 之后到第 83 行重启之前，若进程被 `SIGKILL`、WSL 崩溃或主机断电，`cleanup` 不会运行，服务会保持停止且无状态文件提示。
- **修正**：修正版在 `cleanup` 中重启失败时向 stderr 输出告警和手动启动命令；正常路径重启失败也输出明确提示。SIGKILL/断电属于脚本无法捕获的场景，需在运维流程中记录：备份期间不要强制结束进程/关闭 WSL，异常中断后先检查 `docker compose ps -a` 并手动启动；`docs/restore.md` 已写明相关检查。

### B5（中）停服范围与卷一致性检查不完整

- **代码**：第 18-28 行 `running()` 只用 `docker compose ps --status running -q "$s"` 检查 `webui`、`terminal`；第 71-74 行只停止记录到的服务。
- **问题**：
  - 若容器处于 `restarting`/`paused` 等状态，未被记录为 running，不会停止，卷仍可能被写入。
  - 若另有手工容器或其他 compose 项目容器挂载了 `owu_mobile_*` 卷，脚本不会发现，热拷贝会得到不一致的数据。
- **修正**：修正版在停止已记录服务后，对三个卷执行 `docker ps -q --filter "volume=$v"`，仍有运行中容器挂载时中止并恢复已停服务。仍建议生产中不要给这些卷挂载额外容器。

### B6（中）备份目标路径保护与 tar 转换的边界问题

- **代码**：第 43-47 行、第 60-64 行。
- **问题**：
  1. 只禁止 `/opt/owu-mobile/*` 与 `/var/lib/docker/*`；若 Docker 使用自定义 `data-root`，或卷挂载路径不在默认目录下，可能把归档写进备份源/Docker 数据目录，导致递归包含或污染卷。
  2. `--transform "s,^${rel},volumes/${v},"` 直接拼接卷挂载路径，未转义正则元字符（如 `.`、`+`、`[`）和 sed 分隔符 `,`。
  3. `case "$(realpath "$d")/"` 未检查 `realpath` 失败，失败时 case 词为空不匹配但不会显式报错。
  4. `[[ -e "$out" ]]` 对悬空符号链接返回假，依赖后续 `ln` 失败兜底。
  5. 未确认 `out` 父目录可写（后续 mktemp 会失败，但报错信息不够直接）。
- **修正**：修正版用 `realpath -e` 显式解析目录并校验；除默认路径外查询 `docker info --format '{{.DockerRootDir}}'` 并禁止写入其下；卷路径拒绝逗号/换行并转义 sed 正则与替换字符；目标存在性检查同时使用 `-e` 与 `-L`；备份文件名拒绝 `.`/`..`。

### B7（低）落位后 `unlink` 失败与缺少 fsync

- **代码**：第 79-81 行 `ln -T "$TMP" "$out"`、`unlink "$TMP"`。
- **问题**：`ln` 成功后若 `unlink` 因权限/IO 异常失败，脚本以失败退出，但最终归档实际已生成在 `$out`，容易误判；归档落位前未 fsync，断电后可能出现目录项存在但文件数据未完全落盘。
- **修正**：修正版先 `sync -f "$archive"`（失败容忍），硬链接后校验 `$out` 为普通文件，最后删除整个临时目录；清理失败不影响成功判定。

### B8（低）备份覆盖范围缺口（对照 `SPEC.md` §3、§4、§7、T06）

- **代码**：第 7-8 行备份清单不含网关配置与 Windows 侧启动配置。
- **说明**：
  - `bootstrap.sh:19` 将 `.env.example` 与 `images.lock` 合并写入 `/opt/owu-mobile/.env`，因此镜像摘要实际已随 `config/.env` 进入备份，这一点无问题。
  - `gateway/nginx.conf.example` 是示例，生产网关实际配置、TLS 证书、MFA 网关配置、Windows 侧 `service.ps1`/计划任务、WSL 的 `/etc/wsl.conf` 与 `/etc/owu-mobile-host` 不在备份归档内。
- **建议**：README/验收记录中单列“不随数据备份恢复的部件”；生产网关配置另行加密备份。`docs/restore.md` 已列出这些缺口。

### 已核对且判定合理的点

- `set -Eeuo pipefail` 与 `umask 077` 合理；`tar | age` 在 `pipefail` 下任一失败会使管道失败。
- 使用 `ln -T` 在同目录临时文件与最终路径间硬链接，且先检查 `$out` 不存在，正常路径不会覆盖已有备份。
- `trap cleanup EXIT` 能覆盖 `die`/普通错误/INT/TERM（非 SIGKILL），并恢复已停服务、清理临时文件的主要路径。
- 还原禁止 `/opt/owu-mobile` 与 `/var/lib/docker` 及根目录、要求目标不存在，基本方向正确；详见 B2、B3 的补强。
- `restore` 拒绝绝对目标路径、要求归档存在，参数个数检查完整。

---

## 3. `scripts/service.ps1` 详细发现

### S1（高）`start` 只启动 `webui`，与 `stop` 的全服务停止不对称

- **代码**：第 6 行 `docker compose stop` 停止全部服务（`webui` + `terminal`）；第 12 行 `docker compose up -d --pull never webui` 只启动 `webui`。
- **影响**：执行过 `stop` 后再执行 `start`，`terminal` 容器保持停止状态，Codex 相关功能不可用；第 17-24 行健康检查只访问 `http://127.0.0.1:18080/health`（Open WebUI），仍会输出 `Ready`，掩盖终端服务缺失。对照 `SPEC.md` T03/T11，Codex 能力属于首版必要范围。
- **建议**：改为不带服务过滤的 `docker compose up -d --pull never`，或显式列出 `webui terminal`。若确实希望只启动 `webui`，应拆成明确参数并在帮助/README 中说明，同时健康检查应覆盖两个服务。**本次未修改原脚本。**

### S2（中）健康检查 `$ok` 变量与超时行为

- **代码**：第 17-24 行：
  ```powershell
  for ($i=0;$i -lt 60;$i++) {
      try {
          $ok=Invoke-RestMethod http://127.0.0.1:18080/health -NoProxy -TimeoutSec 3
          if ($ok.status) {Write-Output 'Ready http://127.0.0.1:18080'; break}
      } catch {}
      Start-Sleep -Seconds 3
  }
  if (!$ok.status) {throw 'WebUI health check failed'}
  ```
- **问题**：
  1. `$ok` 未在循环前初始化；若 60 次请求全部抛异常，`$ok` 为 `$null`，`$ok.status` 依赖未启用 `Set-StrictMode` 的宽松属性访问；开启严格模式后会直接报属性不存在。
  2. 若某次请求返回 `$ok` 对象但 `.status` 为假，之后请求全部异常，`$ok` 保留旧对象，逻辑仍能抛错；但若响应结构变化，错误信息不直观。
  3. 单次超时 3 秒 + 固定 sleep 3 秒，循环 60 次最坏约 6 分钟，没有总截止时间提示；失败时用户等待时间长且不知处于哪个阶段。
- **建议**：循环前 `$ok=$null`；每轮将结果写入临时变量，仅在成功且 `.status` 为真时赋值；循环后判断 `if ($null -eq $ok -or -not $ok.status)`；增加总耗时或进度提示；可选在超时后输出 `docker compose ps -a` 便于定位。

### S3（中）未确保 WSL 内 Docker daemon 就绪

- **代码**：第 11-13 行直接 `docker compose up -d --pull never webui`。
- **上下文**：`scripts/install-docker.sh:21-25` 判断 PID 1 是否为 systemd：是则 `systemctl enable --now docker`，否则只执行 `service docker start`。在非 systemd 的 WSL 会话中，WSL 重启后 Docker 不会自动启动，此时 `service.ps1 start` 的 compose 命令会失败并抛出 `Startup failed`。
- **建议**：`start` 前用 `docker info` 探测并在失败时尝试 `service docker start` 或明确提示先在 WSL 内启动 Docker；同时在 `SPEC.md` T11 验收记录里注明当前 WSL 是否启用 systemd、Windows 重启后是“登录前/登录后/手动执行后”恢复。

### S4（中）保活进程参数传递脆弱且无启动校验；`stop` 第二步未检查退出码

- **代码**：第 16 行：
  ```powershell
  Start-Process -FilePath wsl.exe -ArgumentList '-d OwuMobile -u root --cd / -- flock -n /run/owu-mobile.lock sh -c "while test -f /run/owu-mobile-active; do sleep 5; done"' -WindowStyle Hidden
  ```
  第 8 行 `& wsl.exe @base sh -c 'if test -f /run/owu-mobile-active; then unlink /run/owu-mobile-active; fi'` 后未检查 `$LASTEXITCODE`。
- **问题**：
  1. `-ArgumentList` 是单个字符串，内部依赖双引号把 `sh -c` 脚本整体传给 `wsl.exe`；不同 PowerShell/wsl.exe 版本与引号解析下，存在脚本被拆分传入（`sh -c` 只拿到 `while`）的风险，导致保活进程立即退出、WSL 随后自动关闭，服务在锁屏/空闲后不可用。本次仅静态审查，无法验证目标机实际解析结果。
  2. `Start-Process` 不等待、不返回退出码，脚本未确认保活进程是否真正启动（`flock -n` 抢锁失败会静默退出，这本身是有意设计，但应至少能区分“已有保活进程在跑”与“启动失败”）。
  3. `stop` 的第二节 `wsl.exe` 命令失败时未抛出，active 标记可能残留，保活循环持续，WSL 不会按预期退出；反之若先删标记再停容器，又存在容器仍在运行时保活退出的风险，需按顺序并检查两步退出码。
- **建议**：将保活循环写入 WSL 内的只读/固定脚本（例如部署时放置 `/usr/local/sbin/owu-keepalive.sh`），`wsl.exe` 只传简单路径参数，避免嵌套引号；启动后用 `wsl.exe ... pgrep -af owu-keepalive` 或检查 `/run/owu-mobile.lock` 占用情况确认；`stop` 增加 `if ($LASTEXITCODE) { throw 'Deactivate marker failed' }`，并考虑在 stop 前输出明确提示。

### S5（中）`status` 与最终 `compose ps` 未检查退出码，且会唤醒 WSL

- **代码**：第 26 行 `& wsl.exe @base docker compose ps -a --format ...` 未检查 `$LASTEXITCODE`，也未显式设置脚本退出码。
- **问题**：
  1. WSL 发行版不存在、`/opt/owu-mobile` 不存在或 Docker 不可用时，`wsl.exe`/`docker compose` 失败只输出错误文本，脚本可能仍以 0 退出（PowerShell 默认不一定把原生命令非零退出码转换为终止错误/脚本退出码），不利于脚本化检查。
  2. `status` 调用 `wsl.exe` 会启动已停止的发行版（冷启动），这不是纯只读查询；如果用户以为只是查看状态，可能触发 WSL/Docker 启动。
  3. 状态输出只有 compose 容器列表，没有 `/health` 结果、`/run/owu-mobile-active` 标记、保活锁状态，无法判断“容器在跑但入口不可用”或“保活是否生效”。
- **建议**：包裹 `try/finally` 并在每次 `wsl.exe` 后检查 `$LASTEXITCODE`，最终 `exit $LASTEXITCODE`；`status` 增加可选 `-NoWake` 或明确说明会唤醒发行版；增加 health、active 标记与 compose 摘要输出。

### S6（低）缺少 Windows 重启后自启说明/机制

- `service.ps1` 本身只是手动脚本，未注册 Windows 计划任务/登录启动项；`SPEC.md` §4 与 T11 要求“分别记录 Windows 重启后登录前、登录后的可访问性。若依赖用户登录，明确标注”，并要求故障恢复步骤。
- **建议**：不一定要增加自启（可能涉及改动系统配置），但必须在 README 与验收记录中明确：当前需要用户登录 Windows 后手动执行 `service.ps1 start`（或另行配置计划任务），以及 WSL/Docker 自启条件；不能写成“重启后自动恢复”。

### S7（低）`stop` 顺序与标记残留

- 第 6-8 行先 `docker compose stop` 再删除 active 标记。若第一步成功、第二步失败，保活循环不会退出，WSL 持续运行；若反过来先删标记再停容器，保活先退出但当前 `wsl.exe` 会话仍会等 `docker compose stop` 完成，WSL 在命令结束后才可能空闲关闭。
- **建议**：检查第二步退出码并按失败抛出；或先删标记再停容器但两条都检查退出码；在文档中说明异常时手动检查 `/run/owu-mobile-active` 与保活进程。

---

## 4. 对照 `SPEC.md` 的符合性提示

| SPEC 要求 | 现状 | 缺口/建议 |
|---|---|---|
| §3 存储：数据库、上传文件、配置、密钥、CLI 状态、项目可跨容器重建保留 | `backup.sh` 覆盖 `compose.yaml`、`.env`、`secrets`、`guard.txt`、`README.original` 与三个卷 | 缺少网关配置/证书、Windows 侧脚本与 WSL 基础配置的另行备份说明；见 B8 |
| §4 凭证：备份加密保管并实际试恢复；密钥、令牌不进日志/截图 | 使用 `age -p` 口令加密；还原命令默认只到独立目录 | 原脚本二次解密、口令输两遍、解包以 root 直写；修正版已改善，但仍需实际试恢复并记录（未执行） |
| §4 可用性：关闭浏览器、锁屏后服务继续；重启后状态明确 | `service.ps1` 用保活进程防 WSL 空闲关闭；`restart: unless-stopped` | S1 启动缺 terminal、S3 Docker 自启依赖 systemd、S4 保活引号风险、S6 无 Windows 重启自启说明 |
| §7 交付：可复现安装、启动、停机、备份、恢复、故障处理 | 已有脚本雏形 | 需修正 B1-B3、S1 后按 T06/T11 实测并写入验收记录；本文与 `docs/restore.md` 为静态审查产物，不代表已通过验收 |

---

## 5. 修正版 `scripts/backup.review.sh` 改动清单

| 对应发现 | 改动 |
|---|---|
| B1 | 使用 `mktemp -d` 私有临时目录，归档写到不存在的 `$WORK/archive.age`，再硬链接到 `$out` |
| B2 | `restore` 只解密一次到 `$WORK/archive.tar`；先校验后解包到 `$WORK/extract`，最后 `mv -T` 原子落位；失败只清理临时目录，不残留空/半成品目标目录 |
| B3 | 白名单顶层路径、`--quoting-style=escape`、成员类型限制 `-dlh`、链接目标检查；root 且存在 `setpriv` 时以 65534 降权解包到暂存目录 |
| B4 | `cleanup` 重启失败时输出明确告警与手动启动命令；备份正常路径重启失败也报错并保留归档 |
| B5 | 停服后对三个卷执行 `docker ps -q --filter volume=...` 检查，有运行中容器挂载则中止 |
| B6 | 校验目标目录/DockerRootDir；拒绝目标为悬空链接；卷路径规范化、拒绝逗号/换行并转义 `--transform` 正则与替换字符 |
| B7 | 归档落位前 `sync -f`，落位后校验普通文件存在，最后清理临时目录 |
| B8 | 不改脚本备份范围，缺口写入本文与 `docs/restore.md` |

使用方式（需自行在目标 WSL 环境实测后再替换/采用）：

```bash
# 备份（交互输入 age 口令；目标目录已存在，归档名不存在）
bash scripts/backup.review.sh backup /path/to/backups/owu-2026-12-25.age

# 校验性还原（不触碰生产；目标父目录已存在，目标目录不存在）
bash scripts/backup.review.sh restore /path/to/backups/owu-2026-12-25.age /srv/owu-restore-check
```

### 修正版仍需注意的限制（静态审查无法消除）

1. 未在目标机执行验证；`age` 版本、GNU tar 版本、`setpriv`/`sync -f` 可用性、docker compose 参数支持（`ps --status running`、`stop -t 30`）需在目标 WSL 实测确认。
2. `restore` 为校验性还原，解包后的属主可能是 nobody 且权限受 umask 影响；生产恢复保留原始属主/权限的步骤见 `docs/restore.md` 第 5 节，未封装进脚本以避免误触生产。
3. 备份期间 SIGKILL、WSL 崩溃、主机断电仍可能使服务停在“已停止”状态；这是停止容器后做一致性备份的固有权衡，需靠运维流程避免，并在异常后手动检查/启动。
4. `age -p` 需要交互式 TTY 输入口令，不适合无人值守计划任务；如需定时备份应另行设计非交互密钥方案，但本次按“不改架构”未扩展。

---

## 6. 未验证项与后续建议

- 本次**未运行** `scripts/backup.sh`、`scripts/service.ps1`、`scripts/backup.review.sh` 或任何 Docker/WSL/安装命令；以上结论均来自静态代码与同目录配置核对。
- 建议实际修复合入前，在隔离测试环境/合成数据上依次验证：
  1. 正常备份：生成 `.age`，确认服务恢复、归档可解密、成员清单与预期一致；
  2. 备份失败路径：故意缺少某配置文件、卷不可用、age 失败、目标已存在，确认服务自动恢复且临时文件清理；
  3. 校验性还原：正确口令、错误口令、损坏归档、目标已存在、归档内危险路径样本；
  4. `service.ps1`：`stop` → `start` 后确认 `webui` 与 `terminal` 都在运行；WSL 重启后 Docker 未启动场景；锁屏/空闲后保活生效；`status` 失败退出码；
  5. 按 `SPEC.md` T06、T11 填写验收记录，并注明本次静态审查未代替实测。

---

## 7. 处理结果（主智能体合并后实测）

- **B1–B7 已合并进 `scripts/backup.sh`**：备份改为私有临时目录 + 不存在的文件名 + 硬链接落位 + `sync -f`；`restore` 单次解密、内嵌 Python `tarfile` 白名单/类型/链接校验、拒绝生产与 Docker 数据目录、原子落位；备份清单加入 `seccomp/terminal.json`（部署后新增文件）。实测结果见 `docs/restore.md` 第 5 节。
- **链接校验的实测调整**：Hugging Face 模型缓存中的相对符号链接（`snapshots/* → ../../blobs/*`）与 `~/.codex/tmp` 的惰性绝对符号链接允许保留；任何被其他成员经过的越界链接仍拒绝。`/root` 下 `0700` 目录无法降权穿越时，由已完成白名单校验的 root 解包。
- **S1–S7 已在 `scripts/service.ps1` 与 `scripts/owu-mobile-keepalive.sh` 处理**：`start` 启动 `webui` + `terminal`，Docker 未运行先 `service docker start`，写 `/run/owu-mobile-active`，后台 `flock` keepalive，轮询 `/health` 最长 180 秒并确认 terminal 运行；`stop` 停全部服务并清标记；`status` 输出 compose、health、marker 与 keepalive 状态。实测 `stop → start → status` 通过，`active-marker=present keepalive=running`。
- 未做：Windows 锁屏/重启下的保活与恢复、`age -p` 非交互定时备份（按 SPEC 不扩展架构，保持人工执行）。