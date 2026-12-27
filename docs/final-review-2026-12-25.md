# OwuMobile 收尾独立复审与修复结果（2026-12-25）

复审范围：机主登录前可完成的全部收尾与加固。约束：不降低隔离、不启用付费、不覆盖数据、不把未测写成通过、不代做机主登录/授权。

复审方式：主控先建基线（仓库 38 文件 SHA256、WSL 运行态与监听快照、`probe.sh` 基线输出）→ 4 路**并行只读**独立审计 → 主控逐条复核证据、去重、定性 → 只修已确认问题 → 复测与终检。

## 1. 结论摘要

- 4 路审计原始 25 条发现，去重后 21 条；主控复核追加 1 条（`probe.sh` 断网断言假通过）→ **去重后共 22 条：P0 0 / P1 2 / P2 6 / P3 14**。**已修 17 条，保留不改 5 条**（理由见 §6）。
- **隔离与暴露面没有被降低**：`compose.yaml`（SHA256 `029189cb…`）与 `seccomp/terminal.json`（`ede37829…`）与基线字节一致，`/opt/owu-mobile` 部署副本与仓库一致；terminal 的 `user:1000:1000`、`read_only`、`cap_drop:[ALL]`、`no-new-privileges`、pids 384 / mem 2g / cpus 2、tmpfs、卷挂载、无 docker.sock、无 `/mnt/c` 均与基线一致；seccomp 相对 moby 上游除顶部 2 条无条件 allow 外，其余 62 条规则逐条等价；Windows 与 WSL 监听仅 `127.0.0.1:18080`（`docker-proxy`），terminal `8000` 未发布。
- **修复后复测**：离线 17 项 `Ran 17 tests in 0.223s` OK（exit 0）；回调 8 项 `Ran 8 tests in 2.465s` OK（exit 0）；`scripts/probe.sh` exit 0 且检查项输出与基线一致；`service.ps1 start`/`status` exit 0；`docker compose config` OK；全部 `.sh` `bash -n` 通过、`service.ps1` AST 解析 0 错误。
- **T01–T11 结论不变：通过 0 / 失败 0 / 阻塞 11**。本轮未做任何 ChatGPT/Codex 授权登录，未发任何模型请求，未验证任何真实连通性。
- 复审期间（17:23 起）主智能体完成了**不需机主点击**的本机上线配置（管理员、2 个 Functions、`/openai/config`、Machine 连接、重启 webui 后 `/siwc` 路由就绪）；**ChatGPT OAuth、Codex device-auth、外网 HTTPS+MFA、安卓真机仍未完成**（§5）。

## 2. 编排方式（为什么这样分）

| 阶段 | 执行者 | 内容 |
|---|---|---|
| 0 基线（串行） | 主控 | 拷贝待审文本基线到 `.local/review/2026-12-25/baseline/files/`；生成 `repo-sha256.txt`（38 文件）、`runtime.txt`（容器/监听/健康/隔离 inspect）、`probe-baseline.txt`。目的：修复后能精确证明"只改了该改的" |
| 1 独立审计（4 路并行，只读） | 4 个子智能体 | **A 隔离与暴露面**（compose/seccomp/运行态 inspect/监听/端点鉴权/文档声明）；**B 运维脚本与数据安全**（backup/restore/service/keepalive/pull/probe 行为与文档对照）；**C 文档与验收声明一致性**（README/ACCEPTANCE/docs 逐条声明→证据）；**D 测试/回调/网关**（实跑 17+8、测试质量、callback.py 安全、nginx 示例、vendor 校验）。四路互不重叠，统一输出 schema（发现编号 F-x-n、等级 P0–P3、状态 confirmed/suspected、位置、证据、影响、最小修复、是否降低隔离），各写独立报告；全程禁止改文件/容器/卷/secrets、禁止跑会改状态的脚本 |
| 2 归并（串行） | 主控 | 逐条复核（关键项自己重跑命令）、去重（4 组重复）、合并编号、区分"确认必修 / 仅文档 / 仅机主 / 保留不改"；对 D 的超额建议做了修正（见 FR-05） |
| 3 修复（串行） | 主控 | 只改确认项：4 个代码/配置文件 + 6 个文档；`compose.yaml`/`seccomp`/`backup.sh`/`bootstrap.sh`/`callback.py`/测试/vendor 未动 |
| 4 复测与终检（串行） | 主控 | 重跑 `probe.sh`（新版本）、离线/回调测试、`service.ps1 start/status`、`bash -n`、PS 解析、`docker compose config`；用基线 SHA256 做 diff；重新 inspect 隔离参数与监听端口 |

原始只读报告（证据，保留在工作区，不在交付范围）：

- `.local/review/2026-12-25/reports/A-isolation.md`
- `.local/review/2026-12-25/reports/B-ops.md`
- `.local/review/2026-12-25/reports/C-docs.md`
- `.local/review/2026-12-25/reports/D-tests-gateway.md`
- 基线/复测输出：`.local/review/2026-12-25/baseline/`、`probe-after-fix.txt`、`verify-after.txt`、`post-init-state.txt`

## 3. 发现总表（去重后 22 条）

| 编号 | 等级 | 发现（主控复核后） | 来源 | 处置 |
|---|---|---|---|---|
| FR-01 | P1 | README §4 把 keepalive 写成"定时检查并 `docker compose up -d` 拉起容器"；实际脚本只是 `while test -f /run/owu-mobile-active; do sleep 5; done` 的驻留循环（保 WSL 不空闲关闭，不检查/不重启容器） | B / C | 已改 README §4；容器自愈归 compose `restart: unless-stopped` 与 `service.ps1 start` |
| FR-02 | P1 | `scripts/probe.sh:25` 的断网断言把单引号嵌套进外层单引号字符串，被 bash 吞掉后成为 `socket.create_connection((1.1.1.1, 80), 2)` → Python `SyntaxError` → 恒打印 `sandbox-network-blocked`。**基线里"断网通过"是假通过**（隔离本身未破：主控改用 heredoc 实测 3 端点均为 `PermissionError`） | 主控复核追加 | 已重写 `probe.sh`（heredoc 传参、3 端点、失败 `exit 1`）并复跑 |
| FR-03 | P2 | README 称 terminal `/openapi.json`、`/api/config` 需 Bearer；实测无 Bearer 也 200（内容仅规范与功能开关），受保护端点 `/files/list` 无 Bearer 401、带 Bearer 200 | A | 已改 README §2 |
| FR-04 | P2 | `probe.sh` 沙箱失败（`sandbox-failed`/`sandbox-outside-writable`/`sandbox-home-writable`）只打印不改变退出码，脚本仍可能 exit 0 | B | 已随重写改为任一断言失败 `exit 1`；webui→terminal 状态码也做了 200/404 断言 |
| FR-05 | P2 | `gateway/nginx.conf.example` 的 `client_max_body_size 32m` 与上传配置口径不一致 | D | 已改 `22m` 并加注释。**主控修正 D 的"改成 10m"建议**：应用上限是 `FILE_MAX_SIZE=10MB × FILE_MAX_COUNT=2`（两个文件各 10MB 属合法请求，合计约 20MB），改 10m 会误拒合法上传 |
| FR-06 | P2 | README 称 `sha256sum -c vendor/SHA256SUMS` "应输出 4 行 OK"，实际 3 行（两个 `.py` + `LICENSE`） | C / D | 已改 README §2 |
| FR-07 | P2 | `docs/callback-check.md` 记 Python 3.13.13，实际 3.13.16 | C / D | 已改 |
| FR-08 | P2 | ACCEPTANCE T10 称 "`scripts/traffic.py` 通过 17 项离线测试"，实际是 7 项（包含在整套 17 项内） | C | 已改 ACCEPTANCE |
| FR-09 | P3 | `probe.sh` 断网只测 `1.1.1.1:80` 一个端点，Docker socket 只查 `! -S` | B | 已随重写扩展为 3 端点（`1.1.1.1:80`、`8.8.8.8:53`、`1.1.1.1:443`）与 `! -e /var/run/docker.sock` |
| FR-10 | P3 | `scripts/pull.sh` 两次拉取失败后仍 `exit 0`（静默成功） | B | 已改：`set -o pipefail`、镜像最终不可用则 `exit 1`、缺 `WEBUI_IMAGE/TERMINAL_IMAGE` 明确报错 |
| FR-11 | P3 | `scripts/service.ps1 start` 不校验 keepalive 进程（`flock -n` 抢锁失败会静默退出） | B | 已加 `pgrep` 校验（最多等 5 秒，失败仅 `Write-Warning`）；`start`/`status` 复测 exit 0 无告警 |
| FR-12 | P3 | `backup.sh restore` 在 `setpriv` 降权失败时回退到 root 解包 | B | **保留不改**：`docs/restore.md` 已明示该回退（无 `setpriv` 的环境），且类型/链接/目标白名单校验在解包前已执行；属已知取舍 |
| FR-13 | P3 | `restore` 的父目录 `-w` 检查对 root 语义有限 | B | **保留不改**：属"只收窄、不放宽"的保护，不构成风险 |
| FR-14 | P3 | `callback.py main()` 固定端口 1455 的进程生命周期没被 8 项单测覆盖 | D | 不改代码（原设计如此、文档已列局限）；`HANDOFF.md` 增加机主实跑时的检查点 |
| FR-15 | P3 | 上游畸形归档 / 限额未测 | D | 已知局限，不改 |
| FR-16 | P3 | 多处测试耗时与实跑不一致（0.244 / 2.474 / 2.454 等） | C / D | 复跑后统一回填最新值（`0.223s` / `2.465s`）并注明耗时随负载浮动 |
| FR-17 | P3（疑似） | `docs/traffic.csv` 模板未被 `test_offline.py` 解析校验 | D | 未证实为缺陷（`traffic.py docs/traffic.csv` 本身可校验）；记为已知覆盖缺口，不改 |
| FR-18 | P3 | README / ACCEPTANCE 把镜像 ID 前缀写成"容器 ID" | C | 已改为"镜像 ID 前缀" |
| FR-19 | P3 | 文档"更新于 17:00"与文件 mtime（17:10/17:11）不符 | C | 已改为本次收尾实际时间，并注明 17:00 为快照时点 |
| FR-20 | P3 | `docs/offline.md` 把 256 KiB 阈值写成"上下行方向边界"；实际函数只按单轮 `up + down > 262144` 判定 | C（疑似，主控核实为真） | 已改措辞 |
| FR-21 | P3 | `docs/callback-check.md` 复跑命令用 `-v` 且无 `-X utf8`，与 README/ACCEPTANCE 不一致 | C | 已统一为 `python -B -X utf8 scripts/test_callback.py` |
| FR-22 | P3 | README 验收结论行未把 T03 标为部分实测（ACCEPTANCE 已标） | C（疑似，主控核实为真） | 已改 README 验收结论行 |

## 4. 修复内容与复测证据

### 4.1 改动文件（相对基线）

- 代码/配置 4 个：`scripts/probe.sh`、`scripts/pull.sh`、`scripts/service.ps1`、`gateway/nginx.conf.example`
- 文档 8 个（含状态同步）：`README.md`、`ACCEPTANCE.md`、`docs/offline.md`、`docs/callback-check.md`、`docs/mobile.md`、`docs/restore.md`，另新增 `docs/final-review-2026-12-25.md`、`HANDOFF.md`
- **未动（与基线同 SHA256）**：`compose.yaml`（`029189cb…`）、`seccomp/terminal.json`（`ede37829…`）、`scripts/backup.sh`、`scripts/bootstrap.sh`、`scripts/callback.py`、`scripts/test_offline.py`、`scripts/test_callback.py`、`scripts/traffic.py`、`scripts/owu-mobile-keepalive.sh`、`vendor/*`、`images.lock`、`.env.example`、`.gitignore`、`.gitattributes`

### 4.2 `probe.sh` 修复要点（FR-02 / FR-04 / FR-09）

| | 内容 |
|---|---|
| 旧写法 | `docker compose exec -T terminal sh -ec '… python3 -c "socket.create_connection(('1.1.1.1', 80), 2)" …'`：外层单引号被内层单引号截断，传给 Python 的表达式变成 `((1.1.1.1, 80), 2)` → `SyntaxError`，`if` 走 else 分支打印 `sandbox-network-blocked` |
| 主控证明 | 模拟同一引号结构：Python 报 SyntaxError、rc=1；改用 heredoc 在沙箱内直接跑 `socket.create_connection`：3 端点均 `PermissionError`（真阻断）；另用 heredoc 打印 `SANDBOX_PYTHON_RAN` + rc 0，证明 stdin 脚本确实在沙箱内执行（不是又一次静默失败） |
| 新写法 | 整个容器内检查经 `docker compose exec -T terminal sh -e <<'EOS' … EOS` 以 stdin 传入，内部再无引号嵌套；断网断言改用 `$SB python3 - <<'PY'`；`test ! -e /var/run/docker.sock`；任一失败（sandbox-failed / outside-writable / home-writable / network-open）立即 `exit 1`；webui→terminal 的 `/health`(200) 与 `/api/files/list`(404) 变为断言而非仅打印 |
| 复测 | `bash scripts/probe.sh` → exit 0；输出 `boundaries-ok`、`sandbox-ok`、`sandbox-outside-blocked`、`sandbox-home-blocked`、`sandbox-network-blocked`、`/health 200`、`/api/files/list 404`、`{"status":true}`（与基线一致，但这次断网是真断言） |

### 4.3 其它修复

- `pull.sh`：`set -eo pipefail` 语义；两轮拉取后 `docker image inspect` 仍失败 → 打印镜像名并 `exit 1`；`WEBUI_IMAGE/TERMINAL_IMAGE` 未设置时提示先 `source images.lock`。
- `service.ps1 start`：健康与 terminal 检查后，最多 5 秒轮询 `pgrep -f "[o]wu-mobile-keepalive"`，未运行则 `Write-Warning`（不失败，因为容器仍健康，只是 WSL 可能空闲关闭）。
- `gateway/nginx.conf.example`：`client_max_body_size 22m`（≥ 10MB × 2 + multipart 余量；>20MB 由网关拦截，<20MB 交应用校验），注释写明同步要求。
- 文档：见 §3 处置列；`README.md` 新增 §6.4 兼容性注意；`HANDOFF.md` 为本轮新增。

### 4.4 复测记录

| 检查 | 命令/方式 | 结果 |
|---|---|---|
| 验收探针（修复后） | WSL: `bash scripts/probe.sh` | exit 0；输出同基线；断网 3 端点真阻断（`PermissionError`） |
| 离线测试 | `python -X utf8 scripts\test_offline.py` | exit 0；`Ran 17 tests in 0.223s` `OK` |
| 回调测试 | `python -B -X utf8 scripts\test_callback.py` | exit 0；`Ran 8 tests in 2.465s` `OK` |
| 服务脚本 | `pwsh -NoProfile -File scripts\service.ps1 start` / `status` | 均 exit 0；`Ready http://127.0.0.1:18080`；`health.status=True`；`active-marker=present keepalive=running`；`terminal Up`、`webui Up (healthy)` |
| compose 语法 | WSL: `cd /opt/owu-mobile && docker compose config --quiet` | `CONFIG_OK` |
| Shell 语法 | `bash -n scripts/*.sh` 与 `/usr/local/sbin/owu-mobile-keepalive` | 7/7 syntax ok |
| PS 语法 | `Parser::ParseFile scripts/service.ps1` | 0 errors |
| 部署一致性 | sha256 对比 `/opt/owu-mobile/compose.yaml`、`seccomp/terminal.json` 与仓库 | `SAME`（`029189cb…`、`ede37829…`） |
| 隔离参数 | `docker inspect` terminal/webui | `User=1000:1000 ReadOnly=true CapDrop=["ALL"] Priv=false Pids=384 Mem=2147483648 NanoCpus=2000000000 Binds=[codex, project, guard.txt:ro]`；webui `Ports 127.0.0.1:18080->8080`；与基线一致 |
| 监听 | WSL `ss -lntp` + Windows `Get-NetTCPConnection` | 仅 `127.0.0.1:18080`；无 8000/1455/0.0.0.0 异常监听 |
| 改动面 | 基线 `repo-sha256.txt` vs 终检 | 仅 §4.1 所列文件变化；其余文件哈希不变 |

## 5. 复审期间的状态变化（主智能体完成，非本复审发起）

本节开始时（17:00 基线）状态为"管理员未创建、连接器未安装"。17:23–17:25 观测到 `onboarding` 由 true 变为 null、`/opt/owu-mobile/secrets/admin` 出现、`/siwc/admin` 返回 401、`siwc-connect/` 出现、webui 重启；经主智能体确认，这是其完成的**不需机主点击**的本机上线配置：

1. 创建 Open WebUI 首个管理员 `<your-native-admin-email>`（随机强密码仅存 WSL `/opt/owu-mobile/secrets/admin`，`0400`，不进仓库/聊天/日志）；
2. 通过 `/api/v1/functions` 安装并启用 `chatgpt_connect_owu`（event，active）与 `chatgpt_responses_history`（filter，active，global）；
3. `/openai/config` 已设 `http://127.0.0.1:8080/siwc/v1`、`api_type=responses`、内部 key 长度 64；
4. `/api/v1/configs/machines` 已验证并保存 `owu-terminal`（`http://terminal:8000`，`server_type=terminal`，enabled）；
5. 兼容性实测：Open WebUI 0.14.3 的事件名为 `function.enabling` / `function.disabling`，而 connector v0.5.0 Event 监听旧名 `function.enable_started` / `function.disable_started`；因此启停函数后需**重启 webui**，由 `system.startup.completed` 安装或清理 `/siwc` 路由。重启后实测：`/siwc/admin/status` 200 `{"connected":false,...}`、`/siwc/admin` 为 53241 B 连接器页面、`/siwc/v1/models`（内部 key）503 `ChatGPT is not connected. Open /siwc/admin to sign in.`、`/api/config` `onboarding=None` / `enable_signup=False` / `enable_login_form=True`、`/api/v1/models` count=0。

主控只读复核（不依赖会话 cookie 的部分）：`/api/config` 为 `onboarding=None, enable_signup=false, enable_login_form=true`；`/siwc/v1/models`（内部 key）503 且 body 同上；无会话直访 `/siwc/admin` 与 `/siwc/admin/status` 返回 401；`secrets/admin` 为 `-r-------- root root 34B`；`codex login status` = `Not logged in`；只读 SQL 看到 `user` 1 行（`<your-native-admin-email>`, admin）、`function` 2 行（`chatgpt_connect_owu` event active=1，`chatgpt_responses_history` filter active=1 global=1）。

**仍未完成（保持阻塞，不写成通过）**：ChatGPT OAuth 授权（故 `/siwc/admin/status` 的 `connected=false`、`/siwc/v1/models` 503、`/api/v1/models` count=0 均为未授权预期）、授权后 `/siwc/admin` 勾选模型、Codex device-auth 登录、外网 HTTPS+MFA 网关（无可用域名/获准网关）、安卓真机与流量测量。本轮**没有**发出任何模型请求、**没有**验证 GPT/Codex 真实连通性，T01–T11 维持"通过 0 / 失败 0 / 阻塞 11"。

复核备注：一次只读 SQL 核对把 `openai`/`machines` 连接配置值（内部 key）误输出到 `.local/review/2026-12-25/post-init-ids.txt` 与工具输出；该临时文件与查询脚本已立即删除，未写入仓库、交付文档或聊天正文，也未进入 git（该次复核时还没有 Git 仓库）。若机主希望更保守，可在授权完成后自行轮换 `secrets/siwc` 与 `secrets/terminal` 并同步更新 Valves 与连接（本次未做，避免破坏已配置状态）。

## 6. 未改项与遗留风险

- **保留不改 5 条**：FR-12（restore 无 `setpriv` 时 root 解包回退）、FR-13（父目录 `-w` root 语义）、FR-14（callback main 生命周期未单测）、FR-15（上游畸形归档/限额未测）、FR-17（traffic.csv 未被离线测试解析）。均为已文档化的取舍/局限，不是缺陷，不为"清零"而改代码。
- 除主智能体已完成的初始化外，以下仍待机主：ChatGPT OAuth、勾选模型、额外积分确认、Codex device-auth、GPT 最小连通性验证（`HANDOFF.md` §2–§3）。
- 外网入口阻塞：无域名/获准 HTTPS+MFA 网关；`gateway/nginx.conf.example` 仅示例，`_mfa_verify` 默认 403，未启用。此前不得把 `18080` 暴露公网。
- 已知运行限制：Windows 重启后需手动 `service.ps1 start`（未配登录自启，T11 未测）；keepalive 只防 WSL 空闲关闭、不做自愈；Windows 睡眠/关机时不可用；callback.py 固定端口 1455；T06 的真实历史/附件恢复与重新授权项待真实会话后补测。

## 7. 交接

机主一次性操作清单（含"上线与体验"范围、本机入口、机主专属步骤、GPT 最小连通性验证）见 [`HANDOFF.md`](../HANDOFF.md)。验收口径见 [`ACCEPTANCE.md`](../ACCEPTANCE.md) 第 8 节。