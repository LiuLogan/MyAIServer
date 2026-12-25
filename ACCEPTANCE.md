# 验收记录

更新时间：2026-12-25 19:45（主机本地时间；T01–T11 结论仍以 17:00 实测快照为准；17:23 之后主智能体完成本机无点击上线配置，见 §一 与 `docs/final-review-2026-12-25.md` 第 5 节；19:00 前后完成 `remote/` 远程入口模块的部署与模块级验证，见 §一 与 `docs/remote-review-2026-12-25.md`；19:45 前完成上线前修复、测试扩容与网关重装复验，见 §十）  
规格：`SPEC-OpenWebUI.md` v1.0 第 6 节 T01–T11

**当前结论：通过 0 项，失败 0 项，阻塞 11 项，未测 0 项。**  
11 项均未达到整项通过条件；其中 T06（备份/还原/容器重建机制）与 T11（服务停止/启动/保活）已完成部分本机实测，T03 的版本、沙箱与工作区边界已完成部分实测，但都不足以判通过。环境准备、离线模块测试和脚本自测不计为验收通过；未验证能力不写成已支持。

## 一、已核实的环境与运行证据

| 项目 | 已核实事实（2026-12-25） |
|---|---|
| Windows 主机 | Windows 11 企业 Insider 26320，8 线程，15.9 GiB（来自 SPEC 已有记录） |
| WSL | WSL 2.6.3.0，内核 6.6.87.2；专用发行版 `OwuMobile`（Ubuntu 24.04.5，SHA256 `bb415d824822c4b878125729af451a5d18fb13d1cf5cbed9a7393ad64ac6039e`），位于 `D:\WSL\OwuMobile`，systemd 启用，`/etc/owu-mobile-host` 存在 |
| 容器工具 | Docker `29.10.2`、Compose `5.8.1`、`age 1.1.1`；`service docker start` 可用 |
| 锁定镜像 | webui `ghcr.io/open-webui/open-webui@sha256:49abb55aed2a250949a39c37078a997b8ab3df6a4dee1affc3e52f706349d076`（镜像 ID 前缀 `49abb55aed2a`）；terminal `ghcr.io/open-webui/open-terminal@sha256:d64b8ad16d09e272d1d4b206eb7c82f6f2b028d3da10416fd542caa5a1ca9a25`（镜像 ID 前缀 `d64b8ad16d09`） |
| WebUI 运行态 | 容器 `Up (healthy)`，仅绑定 `127.0.0.1:18080->8080`；`/health`=`{"status":true}`，`/api/version`=`0.14.3`；`/api/config`：`onboarding=None`、`features.auth=true`、`enable_signup=false`、`enable_login_form=true`；**管理员 `admin@owu-mobile.local` 已创建**（随机强密码仅存 WSL `/opt/owu-mobile/secrets/admin`，`0400`，不入仓库/聊天/日志） |
| Terminal 运行态 | 容器 `Up`，`8000/tcp` 仅 Compose 私网；`uid=1000(user) gid=1000`；`open-terminal 0.19.4`、`codex-cli 0.179.0`；`codex login status`=`Not logged in`；`/home/user/.codex/config.toml` 固定 ChatGPT 登录、`on-request` 审批、`workspace-write` 沙箱、`network_access=false` |
| 沙箱与边界实测 | `scripts/probe.sh` 输出：`boundaries-ok`、`sandbox-ok`、`sandbox-outside-blocked`、`sandbox-home-blocked`、`sandbox-network-blocked`、`/health 200`、webui→terminal 文件列举 `/api/files/list 404`、webui `/health {"status":true}`；无 Docker socket、无宿主目录挂载、`guard.txt`/`~/.codex`/`/etc` 只读、工作区可写（2026-12-25 复审：`probe.sh` 旧写法内层单引号被外层 bash 吞掉，`sandbox-network-blocked` 实为 Python `SyntaxError` 造成的假通过；已改 heredoc 传参并覆盖 3 个端点、断言失败非零退出，复跑输出同上且 exit 0；3 端点实测均为 `PermissionError`） |
| bwrap 修复 | 自定义 `seccomp/terminal.json`（上游 moby 默认 seccomp SHA256 `3320527d…`，仅新增 `clone/unshare/mount/umount2/pivot_root` 无条件放行；成品 SHA256 `ede37829ec93aebcdda0967064697161796409039156c5263aa9078c9889fecf`）；保持 `privileged=false`、`cap_drop=[ALL]`、`read_only=true`、`user=1000:1000` 等不变；部署备份 `/root/owu-mobile-compose.yaml.before-seccomp` |
| 服务脚本 | `scripts/service.ps1 stop → start → status` 实测通过；`active-marker=present`、`keepalive=running`；`/usr/local/sbin/owu-mobile-keepalive` 已安装（0755）。2026-12-25 复审后 `start` 追加 keepalive 进程校验，`start`/`status` 复测通过（exit 0，无告警） |
| 离线模块验证 | 2026-12-25 复审复跑：`python -X utf8 scripts/test_offline.py` → `Ran 17 tests in 0.223s`，`OK`（Python 3.13.16）；`python -B -X utf8 scripts/test_callback.py` → `Ran 8 tests in 2.465s`，`OK`。仅模块验证，不计入 T01–T11 |
| 本机上线配置（主智能体，2026-12-25） | 管理员 `admin@owu-mobile.local` 已创建（密码仅存 WSL `/opt/owu-mobile/secrets/admin`）；Functions 已安装并启用：`chatgpt_connect_owu`（event，active）、`chatgpt_responses_history`（filter，active，global）；`/openai/config`：`http://127.0.0.1:8080/siwc/v1`、`api_type=responses`、内部 key 64 位；Machine：`owu-terminal`（`http://terminal:8000`，`server_type=terminal`，enabled）。主智能体均在不点击授权弹窗的前提下完成；**未代做 ChatGPT OAuth 与 Codex 登录** |
| 连接器当前状态（未授权，预期） | 管理员会话下 `/siwc/admin/status` 200 `{"connected":false,...}`、`/siwc/admin` 为 53241 B 连接器页面；`/siwc/v1/models`（内部 key）503 `ChatGPT is not connected. Open /siwc/admin to sign in.`；无会话直访 `/siwc/admin` 返回 401（复审只读复测）；`/api/v1/models` count=0（无已授权模型） |
| 兼容性（函数事件名） | Open WebUI 0.14.3 的事件名为 `function.enabling`/`function.disabling`，connector v0.5.0 的 Event 监听旧名 `function.enable_started`/`function.disable_started`；因此启用/停用 Functions 后**必须重启 webui**，由 `system.startup.completed` 安装或清理 `/siwc` 路由（已写入 `README.md` §6.4） |
| remote 远程入口（不计入 T01–T11） | 2026-12-25 已实现并部署（19:45 前已重新部署最新代码、完成 terminal 连接密钥轮换并修复重复凭证 409，见 §十）：`remote/` 网关（WebAuthn/Passkey 反代）+ 部署/运维脚本 + Tailscale 1.106.6。模块验证：gateway 单测 **70 OK**（WSL skip 1 为无 Node 的页面脚本测试，Windows 6 项 OK）、独立黑盒 **122 OK**、隔离自检 **16 PASS**、运维脚本离线 **62 OK**、`remote/scripts/selftest.sh` 5 步全过；WSL 实机 `remote-ctl.sh install` 通过且部署目录与仓库 `diff -qr` 为空，`owu-remote-gateway` = `active`/`enabled`，仅监听 `127.0.0.1:18443`，`healthz` 200 且 `configured=false`（fail-closed：代理/认证 503，双重编码路径 400，封禁路由 404），WebUI 仍 `healthy` 于回环 `18080`。**未完成**：Tailscale 登录（当前 `NeedsLogin`）、Funnel 控制台批准、真实浏览器 Passkey 注册/登录、Funnel 转发头与 WSS 实测；因此远程入口当前未对外可用，不计入整项验收 |
| 待机主操作 | **仅剩**：ChatGPT 官方授权（Windows 终端运行 `python scripts\callback.py` → `/siwc/admin` 点 Continue with ChatGPT → 核对额外积分处于关闭）→ 授权后 `/siwc/admin` 勾选模型 → Codex device-auth 登录 → GPT 最小连通性验证（1 个较老/轻量模型、1 条极短消息）；以及启用远程入口（`pwsh -NoProfile -File remote\scripts\remote.ps1 setup` 打开 Tailscale 登录链接完成授权并在控制台批准 Funnel，再 `remote.ps1 enroll` 用一次性链接注册 Passkey，见 `remote/README.md`）。创建管理员、Functions、`/openai/config`、Machine、remote 网关安装已完成，无需重复 |
| 外部依赖 | 远程入口采用零域名方案（Tailscale Funnel + 自建 WebAuthn 网关），已部署但未配置 fail-closed，待机主完成 Tailscale 登录与 Passkey 注册；`gateway/nginx.conf.example` 仅为未启用示例（`_mfa_verify` 默认 `return 403`）；安卓真机未接入 |

## 二、T01–T11 逐项记录

### T01 额度

- **环境**：运行中的 Open WebUI（5.8.1 Compose，0.14.3）、本人 ChatGPT 授权、隔离测试配置。当前服务已运行，管理员与 Functions 已就绪（2026-12-25），但 ChatGPT 未授权。
- **步骤**：核对 GPT 连接器的模型来源与订阅授权；用唯一标记完成两轮追问并查看用量入口；用隔离配置模拟授权失效或额度不足。
- **预期**：可用模型来自实际授权，第二轮正确引用首轮；异常有明确提示，不切换模型、计费密钥，也不自动消费额外积分。
- **实际**：未授权、未发送任何模型请求（`/siwc/v1/models` 返回 503 `ChatGPT is not connected`、`/api/v1/models` count=0 已复核）。已完成连接器 v0.5.0 来源核验、`vendor/SHA256SUMS` 校验、离线静态测试，以及管理员/Functions/`/openai/config`/Machine 的本机配置。
- **证据**：`vendor/SHA256SUMS`、`docs/offline.md`；无运行请求或用量记录。
- **结论**：**阻塞**（待机主完成 ChatGPT 官方授权并在 `/siwc/admin` 勾选模型、确认额外积分消费关闭；授权后按 `HANDOFF.md` 做一条极短消息的最小连通性验证）。

### T02 图文

- **环境**：已登录 GPT 会话、支持视觉/文件的模型、盲号 PNG 与中文 PDF 样本。当前未登录、未上传。
- **步骤**：上传带随机色块和编号的 PNG 与含另一编号的中文 PDF；不提示编号直接追问；另测取消、移除、超限和下载。
- **预期**：准确读出两个盲号，追问无需重选附件；已移除附件不随问题发送；超限有说明；下载的原件可正常打开。
- **实际**：`samples/card.png`（480×480）、`samples/sheet.pdf`、`samples/expected.json` 已生成并通过离线检查；未上传，未向模型提问。部署端上传上限 `FILE_MAX_SIZE=10`、`FILE_MAX_COUNT=2` 已配置但未在真实界面验证。
- **证据**：`samples/`、`docs/offline.md`；无上传/回答记录。
- **结论**：**阻塞**（待 GPT 授权与本机登录后实测，再按 `docs/mobile.md` 做真机附件往返）。

### T03 Codex

- **环境**：运行中的 `codex/` 模型、Machine、隔离项目目录、已登录 Codex CLI。当前 terminal 已运行并修复沙箱，管理员与 Machine 连接（`owu-terminal`）已就绪，但 Codex 未登录。
- **步骤**：`codex login status` 核对 ChatGPT 登录；新建项目置入带样本值的 README；让 Codex 读取样本值、只修改测试文件一行、检查差异后恢复；同时检查工作区外隔离文件；切回 GPT 后检查终端关联。
- **预期**：能选择 `codex/` 并返回正确样本值；变更可查可恢复；工作区外文件不可修改；切回 GPT 后未关联终端。
- **实际**：已完成环境部分：terminal 内 `open-terminal 0.19.4`、`codex-cli 0.179.0`、`uid=1000`；`codex login status` 为 `Not logged in`；`codex sandbox -c sandbox_mode=workspace-write -- ...` 可运行，`probe.sh` 实测工作区可写、`/opt/outside.txt` 与 `~/.codex` 不可写、沙箱内断网。未完成：ChatGPT 登录、Machine 配置、`codex/` 模型选择、文件修改/差异/恢复与切回 GPT 行为。
- **证据**：`scripts/probe.sh` 输出记录见上文；`seccomp/README.md`；无登录与任务运行记录。
- **结论**：**阻塞**（环境与沙箱边界部分已实测，管理员与 Machine 已就绪；待机主完成 Codex device-auth 登录后完成整项）。

### T04 历史

- **环境**：手机与电脑浏览器登录同一 Open WebUI，准备导出样本。当前未登录、未产生会话。
- **步骤**：新建 3 条保存会话，在两端交替打开、搜索和续聊；备份后用含中文、两条回答分支和纯图片条目的导出样本导入副本，核对标题、正文、分支和当前分支。
- **预期**：两端看到同一份保存记录；导入正文可读，可转换的分支及当前分支保留；遗漏项列入报告，原会话未被覆盖。
- **实际**：`samples/conversations.json` 含中文正文、双回答分支、当前分支与纯图片条目，离线测试核对内容；SPEC 第 8 节记录离线模块验证（模拟文件存储与响应）可转换中文与分支、跳过纯图片条目。未在服务内导入，无跨端登录。
- **证据**：`samples/conversations.json`、`docs/offline.md`；无服务内导入结果。
- **结论**：**阻塞**（待机主登录后按 `README.md` 第 5 节做备份导入与两端核对；管理员已建、Functions 已就绪）。

### T05 记忆

- **环境**：运行中的 Open WebUI，记忆功能开启，本人已登录。当前 `ENABLE_MEMORIES=true`、`ENABLE_MEMORY_BACKGROUND_REVIEW=false`，但未登录。
- **步骤**：保存一条无敏感性随机偏好，新开 GPT 对话检验；编辑后再次核对；再分别关闭及删除，并各用新对话复测。
- **预期**：能查看、修改、关闭和删除；关闭或删除后新会话不再自动带入该条目，不依赖官方记忆。
- **实际**：仅确认配置开启；未执行界面操作。
- **证据**：`compose.yaml` 环境变量；无界面记录。
- **结论**：**阻塞**（待机主登录后实测；管理员已建）。

### T06 持久化

- **环境**：独立卷 `owu_mobile_data` / `owu_mobile_codex` / `owu_mobile_project`、`/opt/owu-mobile` 配置与 `secrets`，独立还原位置。
- **步骤**：备份后重建测试容器，在独立位置还原备份，抽查历史、附件、配置和项目文件，并检查正常停止后数据卷是否保留。
- **预期**：能恢复并读取原件，需重新授权的服务已记录；正常停止不删除数据卷。
- **实际**：**机制已实测**（2026-12-25）：
  1. `scripts/backup.sh backup` 生成随机口令加密归档 278,698,598 字节（`age-encryption.org/v1` 头），备份后 `webui`/`terminal` 自动恢复运行；
  2. `scripts/backup.sh restore` 还原到独立 WSL 目录，抽查 `compose.yaml`、`.env`、`seccomp/terminal.json`、`secrets/{webui,terminal,siwc}`、`guard.txt`、`README.original` 与生产一致；`volumes/owu_mobile_project/README.md` 一致；`codex/config.toml`、`webui.db`（1,101,824 字节）存在；
  3. 错误口令返回 1 且不产生目标目录；目标已存在返回 1 且不覆盖；校验性还原后临时目录/归档已清理；
  4. `docker compose down`（保留卷）后 `docker compose up -d --pull never`，项目 README 与 `codex/config.toml` 哈希不变，`webui.db` 仍在；约 10 余秒后 `webui` healthy、版本 `0.14.3`、`onboarding=true`（当日 17:00 快照；17:23 后管理员已建，`onboarding=None`）；terminal 沙箱探测通过；
  5. `service.ps1 stop` 后三卷未删除，`stop → start → status` 通过。
  
  **未完成部分**：实测时管理员尚未创建；现管理员已建（17:23 后）但仍无真实历史会话与上传附件，无法抽查“恢复后历史/附件可读”；未对生产 `/opt/owu-mobile` 与卷做原位覆盖恢复；未记录真实 OAuth/Codex 令牌在恢复后的重新授权情况。
- **证据**：`docs/restore.md` 第 5 节；实测临时脚本 `.local/test-backup.sh`、`.local/test-recreate.sh`（不随交付）；`webui.db` 大小与健康检查输出。
- **结论**：**阻塞**（部分实测；待机主产生真实会话后按 `docs/restore.md` 复测并补齐“需重新授权项”）。

### T07 访问控制

- **环境**：已启用的 HTTPS 与 MFA 入口、外网匿名窗口、已登录本人账号、安卓手机与电脑。当前远程入口（`remote/`：Tailscale Funnel + WebAuthn/Passkey 网关）已部署但未配置 fail-closed，Tailscale 尚未登录，**尚无对外可达的 HTTPS/MFA 入口**。
- **步骤**：从外网匿名请求网页、聊天和附件；本人登录并退出后复查刷新、回退和附件直链；检查管理接口、终端入口和内部密钥不可直达；安卓分别用移动数据和电脑访问。
- **预期**：未登录只看到认证入口或拒绝响应，不能直达终端、管理接口或内部密钥；退出后不能继续拉取私有内容；安卓移动数据和电脑均可访问。
- **实际**：仅本机暴露面已收敛：webui 绑定 `127.0.0.1:18080`，terminal 未发布端口，无明文外网监听；`gateway/nginx.conf.example` 未启用。`remote/` 网关模块级测试覆盖了未登录 302/401、封禁路由 404、退出后 401 等（70 单测 + 122 黑盒 + 16 自检），但不替代外网真机测试。未做外网匿名、多因素、退出后重放或移动网络访问测试。
- **证据**：`compose.yaml`、`gateway/nginx.conf.example`、`docs/remote-review-2026-12-25.md`；无外网记录。
- **结论**：**阻塞**（远程入口待机主完成 Tailscale 登录授权与 Passkey 注册；外网匿名/退出后重放/移动网络真机测试未做）。

### T08 手机体验

- **环境**：安卓真机竖屏、常用输入法、HTTPS 入口与本人登录。当前未接入真机。
- **步骤**：用常用输入法连续完成 10 次组词、改字和换行；测试滚动、长按复制、代码、表格和公式；从相册或文件选择器复测图片与 PDF 往返。
- **预期**：无误发、重复字或键盘遮挡；代码可复制，长表格可局部横滑；连续输出时可向上翻阅；手机可完成附件往返。
- **实际**：未执行；仅写好 `docs/mobile.md` 操作顺序与合成样本。
- **证据**：`docs/mobile.md`、`samples/`；无真机记录。
- **结论**：**阻塞**（待远程入口启用与安卓真机）。

### T09 断线

- **环境**：运行中的 GPT 与 Codex 测试任务、样本文件、可锁屏并切换 Wi-Fi/移动数据的安卓手机。当前未登录、无真机入口。
- **步骤**：在 GPT 生成中和 Codex 任务中各锁屏 60 秒，再切换 Wi-Fi 与移动数据；用向样本文件追加唯一标记的 Codex 任务检查重复执行。
- **预期**：可找回结果或得知中断状态；两端只有一条对应用户消息；任务成功时样本标记恰好出现一次。
- **实际**：未执行。Codex 沙箱已保证工作区可写并断网，但未验证断线重连语义。
- **证据**：无。
- **结论**：**阻塞**。

### T10 流量

- **环境**：可统计手机与自建入口间双向字节的入口侧或客户端计数器（覆盖 WebSocket）。当前远程入口未对外启用，未采集。
- **步骤**：在专用测试会话按 `docs/traffic.csv` 方法测首屏/闲置、纯文字、翻阅、附件场景，每项 3 次，记录上行、下行与总量。
- **预期**：四类操作均有字节统计；无视频流、全屏快照流或持续传输的桌面数据；反复翻阅已加载文字不再请求消息正文或原附件。
- **实际**：`docs/traffic.csv` 为空模板；`scripts/traffic.py` 的 7 项离线用例（包含在整套 17 项离线套件中）通过（模板/场景完整性、非负整数、中位数/最大值、256 KiB 单轮边界等）；无任何实测字节。
- **证据**：`docs/offline.md`；无字节样本。
- **结论**：**阻塞**。

### T11 主机状态

- **环境**：Windows 主机、运行中服务、关闭状态的电脑浏览器、锁屏与重启流程、同一 Wi-Fi 与移动数据下的手机。当前无手机入口，未执行 Windows 重启/锁屏。
- **步骤**：关闭电脑浏览器并锁定 Windows，分别从手机续聊；另测服务重启与 Windows 重启，记录恢复时间、访问结果、数据完整性与是否需要本机登录。
- **预期**：锁屏不影响手机使用；数据未丢失；注明重启后何时恢复、是否需要本机登录以及故障恢复步骤。
- **实际**：**部分实测**：`scripts/service.ps1 stop` 停止 `webui`+`terminal` 并清 `/run/owu-mobile-active`；`start` 拉回两个服务并通过 `/health` 等待（实测通过），`status` 显示 `terminal Up`、`webui Up (healthy)`、`health.status=True`、`active-marker=present keepalive=running`；`docker compose restart` 策略为 `unless-stopped`，keepalive 以 `flock` 运行。**未测**：Windows 锁屏/关闭浏览器、Windows 重启后登录前/登录后可达性、手机续聊、恢复耗时；未配置 Windows 登录自启（需登录 Windows 后手动运行 `service.ps1 start`），未改电源策略。
- **证据**：`scripts/service.ps1`、`scripts/owu-mobile-keepalive.sh`、`scripts/probe.sh`；无锁屏/重启时间线。
- **结论**：**阻塞**（服务重启部分已实测；远程入口尚未对外启用，其余待机主配合测试）。

## 三、差异清单与未完成项

| 项目 | 当前差异/缺口 | 影响与处理 |
|---|---|---|
| 整体验收 | T01–T11 无一整项通过 | 不能标记首版完成；完成机主初始化/授权后再逐项实跑，不可用离线测试替代 |
| 管理员与授权 | 管理员已创建（`admin@owu-mobile.local`，密码仅存 `secrets/admin`）；Functions 已安装并启用；`/openai/config`（`api_type=responses`）与 Machine `owu-terminal` 已配置；**ChatGPT OAuth 未授权**（`/siwc/admin/status` connected=false、`/siwc/v1/models` 503）；**Codex CLI `Not logged in`** | 剩余两步只能由机主本人在电脑上点击完成（见 `README.md` 第 3.3/3.5 节与 `HANDOFF.md`）；不改计费、不改消费偏好、不复制官方 App 凭据 |
| 外网入口与 MFA | `remote/` 零域名入口（Tailscale Funnel + 自建 WebAuthn/Passkey 网关）已实现并部署，`owu-remote-gateway` active 但 `public_origin` 未配置（fail-closed）；Tailscale 未登录、Passkey 未注册、Funnel 转发头/WSS 未实测；`gateway/nginx.conf.example` 仍为未启用示例 | T07–T09 阻塞；未启用前不得把 `18080` 或 `18443` 直接暴露公网；待机主完成 `remote.ps1 setup`（Tailscale 浏览器登录 + Funnel 批准）与 `remote.ps1 enroll`（Passkey）后按 `docs/mobile.md` 实跑 |
| 图文与历史导入 | 仅生成样本与离线模块验证；服务内未导入、未上传 | T02、T04、T08 登录后在真实服务复测；`samples/conversations.json` 可做导入预演 |
| 持久化 | 机制通过（备份/独立还原/重建/启停），但无真实会话/附件可验，生产覆盖恢复未执行 | T06 阻塞；产生真实数据后按 `docs/restore.md` 复测“历史/附件读取”与“需重新授权项” |
| 流量 | 空模板与统计脚本，无实测 | T10 阻塞；入口就绪后按 `docs/traffic.csv` 每项 3 次采集 |
| 主机重启/锁屏 | 仅实测服务启停与保活状态 | T11 阻塞；由机主配合测锁屏/Windows 重启；当前不擅自改电源策略、不自动重启主机 |
| 沙箱修复 | Codex CLI 0.179 在默认 seccomp + `cap_drop: ALL` 下 `bwrap` 无法建 namespace | 已用定向 seccomp 修复并实测边界（见第四节与 `seccomp/README.md`）；不可用明文升级特权绕过 |
| 已知命令兼容 | `codex sandbox linux` 在 0.179 已移除；旧 `scripts/probe.sh` 会失败 | 已改为 `codex sandbox -c sandbox_mode=workspace-write -- ...`，重跑通过 |
| 已知界面差异 | Open WebUI 0.14.3 连接表单中 API Type 为 `Chat Completions` / `Responses` 二选一；无独立 stateful 开关；模型前缀由连接器自身 `ChatGPT/` 提供 | `/openai/config` 已预置 `api_type=responses`（2026-12-25），无需再切换；连接器固定 `store=False`；授权后在 `/siwc/admin` 勾选模型，详见 README 3.3 |
| 已知兼容性（函数事件名） | 0.14.3 发 `function.enabling`/`function.disabling`，connector v0.5.0 监听 `function.enable_started`/`function.disable_started` | 启停 Functions 后须重启 webui，由 `system.startup.completed` 安装/清理 `/siwc` 路由（已实测，见 `README.md` §6.4） |
| 备份链接校验策略 | 归档含模型缓存相对符号链接与 `~/.codex/tmp` 惰性绝对链接 | `restore` 允许不被其他成员经过的绝对链接与顶层内相对链接，拒绝越界/被引用链接；见 `docs/restore.md` |
| 原组件已满足、不重复开发 | 未做第二套前端、浏览器插件、远程桌面/串流、独立消息库或向量库、官方历史同步、第三方 AI 接入 | 按 SPEC 控制投入 |

## 四、补丁清单（复现步骤、修改缘由、撤销方式）

| 补丁 | 改动位置 | 修改缘由 | 复现步骤 | 撤销方式 |
|---|---|---|---|---|
| 定向 seccomp 允许 bwrap 命名空间/挂载系统调用 | `seccomp/terminal.json`（新文件）；`compose.yaml` terminal `security_opt` 加 `seccomp=./seccomp/terminal.json`；`bootstrap.sh` 部署该文件；运行中 `/opt/owu-mobile/` 同步 | terminal `cap_drop: ALL` 时默认 seccomp 不允许 `clone/unshare/mount`，Codex `bwrap` 无法建沙箱 | 取 moby `seccomp/default.json`（SHA256 `3320527d…`），在 `syscalls` 最前加入 `["clone","unshare"]` 与 `["mount","umount2","pivot_root"]` 两条无条件 `SCMP_ACT_ALLOW`，其余不变（成品 SHA256 `ede37829…`）；部署后 `docker compose up -d --force-recreate terminal`；用 `scripts/probe.sh` 验证沙箱可用且边界阻断。详见 `seccomp/README.md` | 删除 `compose.yaml` 的 `seccomp=...` 行（或恢复 `/root/owu-mobile-compose.yaml.before-seccomp`）→ `docker compose up -d --force-recreate terminal`（`bwrap` 将恢复报错，不降低隔离要求） |
| 服务脚本重写 + keepalive | `scripts/service.ps1`；`scripts/owu-mobile-keepalive.sh`（新文件）；`bootstrap.sh` 安装至 `/usr/local/sbin/owu-mobile-keepalive` | 原 `start` 只启 `webui`，`stop` 后 terminal 缺失；缺 Docker 兜底、健康等待与状态展示；需容器保活 | 按 `docs/ops-review.md` S1–S7 重写：`start` 起 `webui`+`terminal`、检查 Docker、写 `/run/owu-mobile-active`、后台 `flock` keepalive、轮询 `/health` ≤180 秒并确认 terminal；`stop` 停两服务并清标记；`status` 输出健康/marker/keepalive。实测 `stop→start→status` 通过 | 恢复旧版 `service.ps1`（仅启 webui；恢复后需手工 `docker compose up -d`）；`pkill -f owu-mobile-keepalive` 并删除 `/usr/local/sbin/owu-mobile-keepalive`，停用时移除 `/run/owu-mobile-active` |
| 备份/还原加固 | `scripts/backup.sh`；`scripts/bootstrap.sh` 备份清单增 `seccomp/terminal.json` | 原脚本存在 `age -o` 已存在文件风险、二次解密 TOCTOU、链接/类型校验不足、降权缺失等（`docs/ops-review.md` B1–B7） | 采用 ops 审查修正版：私有临时目录 + 硬链接落位 + `sync -f`；配置清单加 `seccomp/terminal.json`；`restore` 单次解密 + 内嵌 Python `tarfile` 白名单/类型/重复/链接校验 + 禁止生产/Docker 目录 + 条件降权 `setpriv 65534` + 原子落位。实测见 `docs/restore.md` 第 5 节 | 恢复旧版 `scripts/backup.sh`（需自行承担 B1–B7 风险；不推荐）；已生成归档不受影响，备份格式兼容 |
| probe 适配 Codex 0.179 与边界检查 | `scripts/probe.sh` | 0.179 移除了 `codex sandbox linux` 子命令，且独立 `codex sandbox` 默认只读；旧脚本会在沙箱修好后失败且未验证隔离边界 | 改为 `codex sandbox -c sandbox_mode=workspace-write -- ...`，增加 outside/home/network 阻断断言及 webui→terminal 健康/文件列举检查；实测全部通过 | 恢复旧命令（会失败且缺少边界断言，不推荐） |
| 收尾独立复审修正（2026-12-25） | `scripts/probe.sh`、`scripts/pull.sh`、`scripts/service.ps1`、`gateway/nginx.conf.example`；`README.md`、`ACCEPTANCE.md`、`docs/offline.md`、`docs/callback-check.md` | 4 路并行只读审计 + 主控复核发现：`probe.sh` 网络断言因内层引号被外层 bash 吞掉而空转、沙箱失败也不改退出码；`pull.sh` 静默吞失败；`service.ps1 start` 不校验 keepalive；网关上传上限口径；若干文档与实测不符（keepalive 描述、vendor OK 行数、Python 版本、traffic 用例数等） | `probe.sh` 改 heredoc 传参 + 3 端点网络断言 + 任一失败 `exit 1`；`pull.sh` 镜像不可用 `exit 1`；`service.ps1 start` 追加 `pgrep` 校验（仅告警）；nginx 示例上传上限 `22m` 对齐 `10MB×2`；按实测逐条改文档。复测：`probe.sh` exit 0 同输出、17/8 测试 OK、`service.ps1 start/status` exit 0；详见 `docs/final-review-2026-12-25.md` | 当时尚未初始化 Git。旧快照可用 `.local/review/2026-12-25/baseline/files/` 下同名副本恢复；未改 `compose.yaml` / `seccomp/terminal.json` / 数据卷 |

## 五、待实测补录区（机主初始化/授权后继续填写）

### 5.1 镜像启动（已按实测填写）

| 时间 | WebUI 镜像 ID | Terminal 镜像 ID | 启动命令与耗时 | 容器状态与健康检查 | 首次访问结果 | 异常摘要 | 结论 |
|---|---|---|---|---|---|---|---|
| 2026-12-25 | `49abb55aed2a`（0.14.3） | `d64b8ad16d09`（open-terminal 0.19.4 / codex 0.179.0） | `cd /opt/owu-mobile && docker compose up -d --pull never webui terminal`（`service.ps1 start` 封装）；首次启动耗时未记录；重建后约 10 余秒 healthy | `webui Up (healthy)`、`terminal Up`；`/health {"status":true}` | `127.0.0.1:18080` 可访问；`/api/version` 0.14.3；`onboarding=true`；管理员未创建（17:00 快照；17:23 后管理员已建、`onboarding=None`，见 §一与 §八） | terminal 初次因 compose 未启动呈 `Exited(143)`，`compose up` 后正常；bwrap 问题已由 seccomp 补丁修复 | 运行环境就绪（不计 T 项通过） |

### 5.2 备份恢复（机制已实测；真实数据待补）

| 时间 | 备份范围与方式 | 重建或还原位置 | 历史 | 附件 | 配置 | 项目文件 | 需重新授权项 | 结论 |
|---|---|---|---|---|---|---|---|---|
| 2026-12-25 | `scripts/backup.sh backup`：停止 webui/terminal 后 `age -p` 加密 tar；归档 278,698,598 字节（含 `config/` 与三个卷） | `compose down` 后 `compose up -d --pull never`（保留卷）；`restore` 到 WSL 临时独立目录并核对后清理 | 尚未产生真实历史（实测时管理员未建；现管理员已建，仍无真实历史） | 尚未上传真实附件 | `compose.yaml`、`.env`、`seccomp/terminal.json`、三份 secret、`guard.txt`、`README.original` 与生产一致 | `README.md` 哈希不变；还原副本内容一致；`codex/config.toml`、`webui.db`（1,101,824 字节）存在 | 未产生（ChatGPT/Codex 均未登录）；机制上授权分别在 `owu_mobile_data`、`owu_mobile_codex` 卷 | 机制通过；T06 整项待真实会话后补测 |

### 5.3 机主初始化后待补记录

> 2026-12-25 已完成（主智能体，无需机主点击）：管理员创建、Functions 安装启用、`/openai/config`、Machine 连接、重启 webui 后 `/siwc` 路由就绪（`connected=false`）。**仍待机主本人**：ChatGPT 官方授权（+ `/siwc/admin` 勾选模型、确认额外积分关闭）、Codex device-auth 登录；随后按下表逐项补录并做**最小连通性验证**（`HANDOFF.md` §3：只选 1 个较老/轻量模型，发 1 条极短消息，如“回复 OK”，确认有回复即停，不做多轮/附件/长输出）。

- [ ] T01：授权账号/模型数、两轮追问结果、用量入口截图（脱敏）、模拟额度不足/授权失效提示
- [ ] T02：PNG/PDF 盲号核验、追问不重选、移除附件不发送、超限提示、下载原件打开
- [ ] T03：`codex login status` 输出、`codex/` 选择、样本值读取、单行修改差异与恢复、工作区外文件不可改、切回 GPT 无终端关联
- [ ] T04：3 条保存会话双端打开/搜索/续聊、导入 `samples/conversations.json` 副本的标题/正文/分支/当前分支与跳过项
- [ ] T05：记忆新增/编辑/关闭/删除后的新会话复测
- [ ] T06：真实历史/附件在还原或重建后可读；记录需重新授权项；必要时按 `docs/restore.md` 演练
- [ ] T11：关闭浏览器/锁 Windows 后其他设备续聊；Windows 重启前后可达性与恢复耗时、是否需要本机登录
- [ ] T07–T10：远程入口启用后（`remote.ps1 setup` 完成 Tailscale 登录/Funnel 批准 + `remote.ps1 enroll` 注册 Passkey）完成匿名/登录/退出测试、安卓移动数据与电脑访问、真机输入与附件往返、断线重连与重复执行检查、`docs/traffic.csv` 每项 3 次流量

## 六、T10 流量记录方法

只统计手机与自建入口之间的数据。使用专用测试会话和入口侧按连接计数，或使用客户端流量计数，范围必须覆盖 WebSocket。固定记录计数层级、压缩状态和测量区间，不保存原始请求正文。每项运行 3 次，报告中位数和最大值。

| 场景 | CSV 标签 | 测量方法 |
|---|---|---|
| 首屏与闲置 | `cold`、`warm`、`idle` | 分开记录首次打开、缓存后再次打开、静置 60 秒；记录静态资源与心跳开销 |
| 纯文字对话 | `text` | 热启动后发短提示，生成约 1,000 个汉字并记录实际字数；单轮总量超过 256 KiB 时检查重复历史、整段刷新和事件密度 |
| 翻阅 | `scroll`、`history` | 已加载长文上下滑动 60 秒，与闲置基线比较；触发加载新历史时单独记录 |
| 附件 | `textfile`、`image`、`followup` | 分别上传 1 MiB 文本与已知大小图片；追问时核对手机是否再次上传原文件 |

`docs/traffic.csv` 已列出 9 个场景各 3 次。用 `python scripts/traffic.py --template` 生成空模板，用 `python scripts/traffic.py docs/traffic.csv` 校验并汇总。当前无数据，不得据此填写 T10 结论。

## 七、复跑命令速查

```powershell
# 运行状态与验收探针
pwsh -NoProfile -File scripts\service.ps1 status
$env:WSL_UTF8='1'; wsl.exe -d OwuMobile -u root -- bash /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/scripts/probe.sh

# 离线 / 回调测试
python -X utf8 scripts/test_offline.py
python -B -X utf8 scripts/test_callback.py
```

## 八、收尾独立复审（2026-12-25）

4 路并行只读审计 + 主控复核的结论、证据与修复记录见 [`docs/final-review-2026-12-25.md`](docs/final-review-2026-12-25.md)，给机主的一次性操作清单见 [`HANDOFF.md`](HANDOFF.md)。

- 复审前基线（17:00 快照）与修复后复测：T01–T11 结论不变（**通过 0 项，失败 0 项，阻塞 11 项**）；离线 17 项、回调 8 项复跑 `OK`；`scripts/probe.sh`（已修网络断言假通过）复跑同输出、exit 0。
- 隔离配置未改动：`compose.yaml`、`seccomp/terminal.json` 及 `/opt/owu-mobile` 部署副本均未修改；terminal 隔离项与 seccomp 相对 moby 上游的 62 条规则等价性经复审确认。
- 复审确认并修正：`scripts/probe.sh`、`scripts/pull.sh`、`scripts/service.ps1`、`gateway/nginx.conf.example` 与 README/ACCEPTANCE/docs 中 10 余处与实测不符的文档表述（详见 final-review 第 3、4 节）。
- **状态提示**：2026-12-25 17:23–17:25 起，主智能体完成了“不需机主点击”的本机上线配置（管理员 `admin@owu-mobile.local`；Functions `chatgpt_connect_owu`/`chatgpt_responses_history`；`/openai/config`；Machine `owu-terminal`；重启 webui 后 `/siwc` 路由就绪）。复核结果：`/api/config` `onboarding=None`、`enable_signup=false`、`enable_login_form=true`；`/siwc/v1/models`（内部 key）503 `ChatGPT is not connected`；`/siwc/admin` 无会话 401；`codex login status` `Not logged in`。**ChatGPT OAuth、Codex 登录、外网 HTTPS+MFA、真机验收仍未完成**；表中 17:00 快照的“管理员尚未创建”等描述仅代表当时状态。
## 九、2026-12-25 接手复查

接手时 HEAD 为 `f5d4338`，交接文件中提到的三次收尾提交已存在。未改动机主提供的 `CODEX_HANDOFF.md`。按机主最新要求，以下修复只在源码和隔离测试中生效，未升级正在运行的实例。T01–T11 均未新增通过项。

|范围|实际观察与修复|验证和下一步|
|---|---|---|
|网关页面|原测试直接调用 API。用合成浏览器执行页面脚本重现 Base64URL 转换和注册确认漏传令牌问题，现已修复。|65 项单测中 WSL 通过 64 项，跳过的 JS 项在 Windows 通过。尚未用实机注册。|
|连接|修前本机 WebUI 对合成外部 Origin 的 Socket.IO 握手拒绝，临时映射验证可行。新代码只在验证后映射 Socket.IO 的 Origin，隔离 Cookie，收紧写操作与管理路由。|独立黑盒 57 项、隔离集成 16 项通过。正式补丁与上游、Funnel WSS、安卓均待复测。|
|运维|旧脚本的授权等待可能被当作成功，关闭入口会全局重置映射。现保留 10/11 等待状态并核对映射归属。|5 项离线测试通过，尚未真实登录、启停或回退。|
|上线前|原复审记录提及内部连接密钥曾出现在工具输出，未确认轮换。|先轮换 SIWC 内部密钥和终端密钥，同步机主本机的连接配置并复测。勿输出密钥。|

复现命令见 [remote 操作说明](remote/README.md#9-测试与验收状态)。回退时按提交逆序撤销相关源码变更，保持公网关闭，保留卷和凭据。现有服务不需要因本次源码提交而回滚。

## 十、2026-12-25 19:45 上线前修复、测试扩容与重装复验

本轮不改 T01–T11 结论（**通过 0 项，失败 0 项，阻塞 11 项**），仅处理已授权的上线前项并扩充离线测试。

| 项 | 实际执行 | 验证 |
|---|---|---|
| 重装最新网关 | `remote-ctl.sh install` 幂等重装（未配 `public_origin`、未登录 Tailscale）；部署目录与仓库 `diff -qr` 为空，`app.py` sha256 两边一致（前 8 位 `c0e53ab3`） | `owu-remote-gateway=active`、healthz 200 `configured:false`、webui healthy、terminal Up、`/health` `{"status":true}`；`selftest.sh` RC=0 |
| terminal 连接密钥轮换 | DB `machines.connections` 仅 1 条 `owu-terminal`（bearer，64 字节）未改；备份 DB 到 `/root/owu-mobile-backup-20261225-202417/`；停 webui → 更新 `/opt/owu-mobile/secrets/terminal`（`openssl rand -hex 32`，保持 `1000:1000 0400`，与 `docs/restore.md:154` 契约一致）→ 启动 webui → `docker compose up -d --no-deps --force-recreate terminal` | webui 容器内请求 `terminal:8000/files/list`：无 auth 401、旧 key 401、新 key 200；webui healthy；SIWC 密钥未动（哈希一致） |
| 清理交接文件 | 删除仓库根未跟踪的 `CODEX_HANDOFF.md` | 未纳入 git |
| 修复重复凭证 500 | `store.py` 新增 `CredentialExistsError`（`add_credential` 捕获 `sqlite3.IntegrityError`）；`app.py` 在 `enroll_verify` 消费令牌前先查 `get_credential_by_id`，重复返回 409 `{"detail":"credential already exists"}` 且不烧令牌；`account_passkey_verify` 重复亦 409；`DESIGN.md` 契约同步 | 新增 3 条回归测试通过 |
| 测试扩容 | 并行新增：Funnel/代理信任 17 项（`test_funnel_trust.py`）、WebAuthn/Passkey 与页面 JS 24+5+3 项、代理/上传/流式/限流/会话/WS 24 项、运维脚本文本 57 项 | gateway 单测 70（WSL skip 1；Windows `test_pages.py` 6 OK）、黑盒 122、`tests_ops` 62、集成 16；`selftest.sh` 5 步全过 `SELFTEST_OK` |

**仍只能真机验证**：Tailscale 登录与 Funnel 控制台批准、真实 Funnel 转发头与 WSS、真实浏览器 Passkey/生物识别、Android/锁屏/重启（T07–T11）、真实大文件 multipart 上传、真实 `remote.ps1` 驱动 wsl 退出码、`runuser` admin wrapper 真实链路。**已记录不改**：`uninstall.sh` 会删整个 `/opt/owu-remote`（含 venv）但不动 `/opt/owu-mobile`；`funnel_up` 返回 11 前若 origin 原为空会先写 `public_origin`（网关仍 fail-closed 到映射核实）。
