# OwuMobile：手机浏览器访问 GPT 与 Codex

> ## 现网入口与事实来源（2026-12-27 核对，先读）
>
> **唯一事实来源：[`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md)**（第 1 节现网拓扑、第 2 节源码/部署副本、第 3 节链路、第 4 节风险与回滚、第 8 节 2026-12-27 发布/修复/授权记录）。
>
> **现网真实拓扑**：
>
> ```
> 手机/电脑浏览器
>   └─ HTTPS https://owu-mobile.tail8a0432.ts.net（Tailscale Funnel，WSL tailscaled:443）
>       └─ 127.0.0.1:18443 owu-remote-gateway.service（邀请码模式；remote/gateway/owu_remote/）
>           └─ 127.0.0.1:18089 localgpt-ui.service 边缘服务（work/fork/edge/serve.py）
>               ├─ 静态 /opt/localgpt-ui/current/build（LocalGPT UI / SvelteKit；/opt/localgpt-ui/releases/，最新 v0.14.3-20261227T071136Z-093d52a0）
>               └─ 反向代理
>                   └─ 127.0.0.1:18080 Open WebUI 0.14.3 容器 owu_mobile-webui-1
>                       └─ 容器网 terminal:8000 Codex CLI 容器 owu_mobile-terminal-1
> ```
>
> - 浏览器/公网入口是 **18443 邀请码网关 → 18089 localgpt-ui 边缘 → 18080 Open WebUI**；`18080` 是后端回环端口，**不是**可直接对外访问的入口。
> - **18081 / 18082 属新路线 remote-browser-lab**，与本旧路线无关：禁止操作，也不要写成旧路线组件。
> - 现网管理入口：`/__owu_remote/manage`（管理员 Passkey，绑定 credential prefix）；建号由 root 的 `owu-remote-provision.service`（Unix socket）提供。
> - 模型授权：9 个 `chatgpt-connect` 模型已对 `user:*` 开放 read。
> - 下文保留了 2026-12-25/26 首版上线时的初始化与排障记录；其中把 `18080` 直连、shell `18081` 当作入口，以及把网关写成 WebAuthn/Passkey、fail-closed 未对外可用的描述，均为**历史/已过时**，请勿当作现网状态。完整历史档案、恢复/回滚办法见 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md)。

个人自托管的 Open WebUI + Open Terminal（Codex CLI）服务，运行在 Windows 11 的专用 WSL2 发行版 `OwuMobile` 与 Docker Compose 中。手机或电脑浏览器只访问自建服务；GPT 走 ChatGPT 订阅的官方 Sign in with ChatGPT 授权，Codex CLI 走 ChatGPT 登录；不切换独立计费 API、不购买积分、不开启超额付费。

- 规格来源：`SPEC-OpenWebUI.md`（v1.0，实施规格）；逐项验收与未测项见 [`ACCEPTANCE.md`](ACCEPTANCE.md)。
- 薄前端壳（**历史/已过时**，旧路线，已不是现网入口）：`shell/`（方案 A：用户名 + 密码登录、映射独立 Open WebUI 用户、只读对话列表），说明与运行方式见 [`shell/README.md`](shell/README.md)。
- 更新：2026-12-25 17:36（状态表已含 17:23 起主智能体完成的本机无点击上线配置；完整复审与复测见 `docs/final-review-2026-12-25.md`，机主剩余步骤见 `HANDOFF.md`）。

## 1. 当前状态

> ⚠️ 下表为 2026-12-25 首版快照（**历史/已过时**）：现网入口、模型授权与网关模式以顶部提示块和 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md) 为准。下表中“仅本机 18080 可访问”“模型 count=0 / 未授权”“网关 fail-closed 未对外可用”等说法均已不代表现网状态。

| 项目 | 现状 |
|---|---|
| Open WebUI | **（历史快照）** 已启动且 healthy：`http://127.0.0.1:18080`（后端回环），`/health` 返回 `{"status":true}`，版本 `0.14.3`；仅监听本机回环。`/api/config` 显示 `onboarding=None`、`enable_signup=false`、`enable_login_form=true`；**管理员 `admin@owu-mobile.local` 已创建**（随机强密码仅存 WSL `/opt/owu-mobile/secrets/admin`，`0400`，不进仓库/聊天/日志）；旧记录 `/api/v1/models` count=0（无已授权模型）——现网 9 个 `chatgpt-connect` 模型已对 `user:*` read，见 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md) 第 8.2 节 |
| Open Terminal | **已启动**（`restart: unless-stopped`）：`open-terminal 0.19.4`，`codex-cli 0.179.0`，`codex login status` = `Not logged in`；容器内仅 `8000/tcp`，未发布到宿主机；Machine `owu-terminal`（`http://terminal:8000`）已验证并保存（enabled） |
| Codex 沙箱 | **已修复并实测**：自定义 `seccomp/terminal.json` 解决 `bwrap` 在默认 seccomp + `cap_drop: ALL` 下的 EPERM；`scripts/probe.sh` 输出 `boundaries-ok`、`sandbox-ok`、`sandbox-outside-blocked`、`sandbox-home-blocked`、`sandbox-network-blocked`（2026-12-25 复审修正了网络断言的假通过，见 `docs/final-review-2026-12-25.md`） |
| ChatGPT Connect | **（历史快照）** 已安装并启用（当时未授权）：`chatgpt_connect_owu`（event，active）、`chatgpt_responses_history`（filter，active，global）；`/openai/config` 已设 `http://127.0.0.1:8080/siwc/v1`、`api_type=responses`（内部 key 64 位）；`/siwc/admin` 为连接器页面（管理员会话 53241 B），`/siwc/v1/models`（内部 key）返回 503 `ChatGPT is not connected`；旧记录 **ChatGPT OAuth 未完成**（授权与模型开放现状以第 8.2 节为准） |
| 本机上线配置 | 已完成（主智能体，2026-12-25）：创建首个管理员、安装 2 个 Functions、`/openai/config`、Machine 连接——均不需机主点击；**剩余需机主本人点击/登录的只有 ChatGPT 官方授权与 Codex device-auth**（见第 3 节与 `HANDOFF.md`） |
| 备份/恢复/重建 | 机制已实测（见 `docs/restore.md` 第 5 节）；真实会话产生后需按 T06 复测“恢复后读取历史/附件” |
| 服务管理 | `scripts/service.ps1 start/stop/status` 已重写并实测；随服务启动 webui + terminal 并等待健康，keepalive 已安装到 `/usr/local/sbin/owu-mobile-keepalive`；2026-12-25 复审后 `start` 追加 keepalive 进程校验 |
| 外网 HTTPS/MFA 入口、安卓真机、流量 | **（历史/已过时）** 当时未配置/未测；`gateway/nginx.conf.example` 仅为示例（`_mfa_verify` 默认 `return 403`），未启用；旧记录称“目前仅本机 `http://127.0.0.1:18080` 可访问”。现网已走 Tailscale Funnel → 18443 邀请码网关对外（见顶部提示块），18080 仅后端回环 |
| 验收结论 | 0 项“通过”全部 T01–T11；T06、T11 与 T03（环境/沙箱部分）为部分实测，其余阻塞/未测，详见 `ACCEPTANCE.md` |

> 剩余必须由**机主本人**在电脑上完成（都要点击浏览器授权/登录，助手不得代做）：ChatGPT 官方授权（`/siwc/admin` → Continue with ChatGPT，配合本机 `python scripts\callback.py`）→ 授权后在 `/siwc/admin` 勾选模型 → Codex CLI `login --device-auth` → 最小连通性验证。创建管理员、安装 Functions、`/openai/config`、Machine 连接已完成，无需重复。详见 [`HANDOFF.md`](HANDOFF.md)。

## 2. 环境、镜像与目录

| 部件 | 值 |
|---|---|
| WSL 发行版 | `OwuMobile`（Ubuntu 24.04.5，WSL2，位于 `D:\WSL\OwuMobile`；`/etc/owu-mobile-host` 为安装标记） |
| 容器工具 | WSL 内 Docker `29.10.2`、Compose `5.8.1`、`age 1.1.1`；Docker 以 `service docker start` 管理，`/etc/wsl.conf` 启用 systemd |
| Open WebUI 镜像 | `ghcr.io/open-webui/open-webui@sha256:49abb55aed2a250949a39c37078a997b8ab3df6a4dee1affc3e52f706349d076`（镜像 ID 前缀 `49abb55aed2a`，单 worker） |
| Open Terminal 镜像 | `ghcr.io/open-webui/open-terminal@sha256:d64b8ad16d09e272d1d4b206eb7c82f6f2b028d3da10416fd542caa5a1ca9a25`（镜像 ID 前缀 `d64b8ad16d09`） |
| 端口 | `127.0.0.1:18080 -> webui:8080`（本机）；`terminal:8000` 仅在 Compose 私有网络 `private` 内可达 |
| 数据卷 | `owu_mobile_data`（`/app/backend/data`：`webui.db`、配置、附件、模型缓存）、`owu_mobile_codex`（`/home/user/.codex`：Codex 配置与登录态）、`owu_mobile_project`（`/home/user/project`：隔离项目样例，含样例值 `README.md`）——三者均为外部卷，`compose down` 不删除 |
| 部署目录 | `/opt/owu-mobile`（`0700`）：`compose.yaml`、`.env`、`seccomp/terminal.json`、`secrets/{webui,terminal,siwc}`（各 `0400`，随机 64 位十六进制）、`guard.txt`、`README.original` |

容器间调用地址（均为**容器网络/容器本地**地址，不是 Windows 浏览器地址）：

- WebUI → 连接器：`http://127.0.0.1:8080/siwc/v1`（compose 已设 `OPENAI_API_BASE_URLS`）。
- WebUI → Open Terminal：`http://terminal:8000`（已实测：`/health`、`/openapi.json`、`/api/config` 无密钥也返回 200，内容仅为 API 规范与功能开关；`/files/list` 等受保护端点无 bearer 返回 401、带 bearer 返回 200）。
- ChatGPT 授权回调：浏览器 → Windows 本机 `http://127.0.0.1:1455/api/v1/siwc/oauth/callback` → `scripts/callback.py` 转发到 `127.0.0.1:18080` 同路径。

仓库文件：

- `compose.yaml`、`.env.example`、`images.lock`、`seccomp/terminal.json` + `seccomp/README.md`
- `scripts/`：`Install-Host.ps1`、`install-docker.sh`、`pull.sh`、`bootstrap.sh`、`service.ps1`、`probe.sh`、`backup.sh`、`callback.py`、`samples.py`、`traffic.py`、`test_offline.py`、`test_callback.py`、`owu-mobile-keepalive.sh`
- `vendor/`：`openwebui_chatgpt_connect.py`、`chatgpt_responses_history.py`、`SHA256SUMS`、`LICENSE`（上游 `huangboming/openwebui-chatgpt-connect`，提交 `3972fd0d289863c712e25d6f041c42150428400e`）
- `gateway/nginx.conf.example`（示例，未启用）、`samples/`（合成样本）、`docs/`、`README.md`、`ACCEPTANCE.md`

## 3. 机主初始化与授权（本机无点击部分已完成；剩余需本人）

> 2026-12-25 状态：3.1 创建管理员、3.2 安装 Functions、`/openai/config`（Responses）与 3.4 Machine 连接已由主智能体完成，无需重复；**只有 3.3 ChatGPT 官方授权、授权后勾选模型、3.5 Codex device-auth 仍需机主本人在电脑上点击完成**。简版清单见 [`HANDOFF.md`](HANDOFF.md)。
>
> 以下 3.1–3.6 为 2026-12-25 首版初始化的**原始步骤与追溯记录（历史/已过时）**；其中用 `http://127.0.0.1:18080` 直连做管理员配置属后端回环操作，现网浏览器入口与链路以顶部提示块为准。模型授权现状（9 个 `chatgpt-connect` 模型对 `user:*` read）见 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md) 第 8.2 节。

### 3.1 创建管理员（第一个账号）——已完成（2026-12-25）

已创建管理员 `admin@owu-mobile.local`；随机强密码仅存 WSL `/opt/owu-mobile/secrets/admin`（`0400`，不进仓库/聊天/日志），需要时由机主本人读取。`/api/config`：`onboarding=None`、`enable_signup=false`、`enable_login_form=true`。以下为原始步骤，保留作追溯，**无需重复执行**：

1. 电脑浏览器打开 `http://127.0.0.1:18080`，按页面提示创建管理员账号（首个注册用户即管理员；此后 `ENABLE_SIGNUP=false` 关闭自由注册）。
2. 登录后确认：设置中关闭公开分享/聊天分享（compose 已设 `USER_PERMISSIONS_CHAT_SHARE=false`、`ENABLE_COMMUNITY_SHARING=false`、`ENABLE_API_KEYS=false`）；不要开启公开分享。

### 3.2 安装 ChatGPT Connect（Event 函数）与配套 Filter——已完成（2026-12-25）

已通过 `/api/v1/functions` 安装并启用 `chatgpt_connect_owu`（event，active）、`chatgpt_responses_history`（filter，active，global）；`/openai/config` 已指向 `http://127.0.0.1:8080/siwc/v1`、`api_type=responses`，内部 key 长度 64（即 `/opt/owu-mobile/secrets/siwc`）。以下为原始步骤，保留作追溯，**无需重复执行**（若需重装仍须从锁定 `vendor/` 原文粘贴）。

先核对 vendor 文件（应输出 3 行 `OK`：两个 `.py` 与 `LICENSE`）：

```powershell
wsl.exe -d OwuMobile -u root -- bash -lc "cd /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui && sha256sum -c vendor/SHA256SUMS"
```

1. 管理员界面 → **Functions（函数）** → 新建 Function（不要用 Import From Link，确保与锁定版本一致），把 `vendor/openwebui_chatgpt_connect.py` 全文粘贴进去，保存并启用。代码中的 `class Event` 会被自动识别为 Event 函数。
2. 打开该函数的 **Valves** 并保存：
   - `INTERNAL_API_KEY`：来自 `/opt/owu-mobile/secrets/siwc`（64 字符）。
   - `SSH_TARGET`：填占位值 `owu-mobile`（连接器只校验非空并用于生成 SSH 隧道命令；**本项目不使用 SSH 隧道，不要执行页面显示的 `ssh -L ...` 命令**，改用 3.3 的 `callback.py`）。
   - `CALLBACK_PORT`：`1455`。
3. 再新建一个 Function，粘贴 `vendor/chatgpt_responses_history.py` 全文，保存并启用，打开 **Global**（它只处理 `chatgpt-connect` 来源的 `ChatGPT/` 模型，不影响 `codex/`）。

取 `INTERNAL_API_KEY` 到剪贴板（不要打印）：

```powershell
wsl.exe -d OwuMobile -u root -- cat /opt/owu-mobile/secrets/siwc | Set-Clipboard
```

### 3.3 ChatGPT 官方授权 + Responses 连接——待机主本人

> 2026-12-25 状态：`/openai/config` 已按下方步骤 4 预置（URL `http://127.0.0.1:8080/siwc/v1`、`api_type=responses`、内部 key 64 位），**步骤 4 无需重复**；步骤 1–3（启动 `callback.py`、在 `/siwc/admin` 点 Continue with ChatGPT、核对额外积分关闭）与步骤 5（勾选模型）仍需机主本人在电脑上完成。授权前 `/siwc/v1/models`（内部 key）返回 503 `ChatGPT is not connected`、`/api/v1/models` 为空，属预期。

1. 先在一个 Windows 终端窗口启动一次性本机回调转发（只监听 `127.0.0.1:1455`，只转发一个合法回调到 `127.0.0.1:18080`，最长 600 秒，不记录请求，不重试；成功或超时后自行退出）：

   ```powershell
   cd $repo
   python scripts\callback.py
   ```

2. 保持该窗口运行，浏览器（已登录管理员）打开 `http://127.0.0.1:18080/siwc/admin`，点击 **Continue with ChatGPT**，完成 OpenAI 登录与同意。授权成功后页面显示已连接，`callback.py` 自动退出；如页面出现验证码/Host 不符，取消本次尝试后重新开始（不要改用 SSH 或公网转发）。
3. 机主本人到 ChatGPT 用量/设置页面核对：确认“额外积分消费（additional credits）”处于关闭状态；若与预期不符，先停止并报告，**不代改账号消费偏好**。`/siwc/admin` 页面提供用量入口。
4. 在 `/siwc/admin` 的 **Set Up Open WebUI connection** 复制 endpoint URL（本部署为 `http://127.0.0.1:8080/siwc/v1`）。回到 Open WebUI 管理员设置 → **Connections**，编辑已预置的该 URL 条目（没有则手动新增）：
   - API Key：粘贴 `secrets/siwc`（即 `INTERNAL_API_KEY`，不是 OpenAI 令牌）。
   - **API Type：Responses**（点击右上徽标/Configure 打开编辑；保存后条目徽标应为 `Responses` 而不是 `Chat Completions`）。
   - 启用连接并保存。连接器请求固定 `store=False`（无状态）；Open WebUI 0.14.3 无额外 stateful 开关。
   - 注意 URL 保持容器内地址 `http://127.0.0.1:8080/siwc/v1`，不要改成 `18080`。
5. 回到 `/siwc/admin` 勾选要暴露的模型并 **Save changes**；访问 `http://127.0.0.1:18080/api/models?refresh=true` 后刷新页面，模型选择器应出现 `ChatGPT/...`。

### 3.4 Open Terminal（Machine）连接——已完成（2026-12-25）

> `owu-terminal`（URL `http://terminal:8000`，`server_type=terminal`，`enabled=true`，Bearer）已通过 `/api/v1/configs/machines` 验证并保存。以下为原始步骤，保留作追溯，**无需重复**。

1. 取终端密钥到剪贴板：

   ```powershell
   wsl.exe -d OwuMobile -u root -- cat /opt/owu-mobile/secrets/terminal | Set-Clipboard
   ```

2. 管理员设置 → **Connections / Machines（机器、终端服务器）** → 添加自定义 Open Terminal 连接：
   - URL：`http://terminal:8000`
   - Path：`/openapi.json`（默认）
   - API Key：粘贴 `secrets/terminal`；Auth type：`Bearer`
   - 启用、保存并点验证（Verify）。
3. 验证通过后，模型选择器出现 `codex/`。新建保存会话时选择 `codex/`、该 Machine 与允许的工作目录（首次先用隔离样例 `/home/user/project`）。

### 3.5 Codex CLI 登录（ChatGPT 登录，不用 API Key）——待机主本人（当前 `Not logged in`）

在 Windows 终端运行，按提示在浏览器打开设备登录链接并输入一次性代码（由机主本人完成）：

```powershell
wsl.exe -d OwuMobile -u root -- bash -lc "cd /opt/owu-mobile && docker compose exec terminal codex login --device-auth"
```

登录后核对（应显示 ChatGPT 登录方式而非 API key）：

```powershell
wsl.exe -d OwuMobile -u root -- bash -lc "cd /opt/owu-mobile && docker compose exec terminal codex login status"
```

`/home/user/.codex/config.toml` 已固定 `forced_login_method = "chatgpt"`、`approval_policy = "on-request"`、`sandbox_mode = "workspace-write"`、`network_access = false`。登录凭证只保存在 `owu_mobile_codex` 卷，不复制到别处，也不复用官方 App 的 Cookie。

### 3.6 完成首次初始化后的自检

```powershell
pwsh -NoProfile -File scripts\service.ps1 status
wsl.exe -d OwuMobile -u root -- bash -lc "cd /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui && bash scripts/probe.sh"
```

`probe.sh` 末尾应看到 `/health 200`、`{"status":true}` 与全部 sandbox/boundaries 检查通过（`Not logged in` 变为 ChatGPT 登录信息）。

## 4. 启动、停止与日常运行

Windows PowerShell 7（`pwsh`）：

| 命令 | 行为 |
|---|---|
| `pwsh -NoProfile -File scripts\service.ps1 status` | 显示 compose 状态、`health.status`、`active-marker=present`、`keepalive=running` |
| `pwsh -NoProfile -File scripts\service.ps1 start` | 若 Docker 未运行先 `service docker start`；`docker compose up -d --pull never webui terminal`；写 `/run/owu-mobile-active`；后台拉起 keepalive；最多等 180 秒 `/health` 成功并确认 terminal 运行 |
| `pwsh -NoProfile -File scripts\service.ps1 stop` | 停止 `webui` 与 `terminal`，删除 `/run/owu-mobile-active`（keepalive 随之退出），**不删除数据卷** |

- keepalive（`/usr/local/sbin/owu-mobile-keepalive`，由 `scripts/owu-mobile-keepalive.sh` 安装）：仅当 `/run/owu-mobile-active` 存在时驻留（每 5 秒检查标记，标记删除后 5 秒内退出），`flock` 防止重复；它的作用是阻止 WSL 空闲关闭，**不检查也不重启容器**。容器自愈依赖 compose 的 `restart: unless-stopped`，`service.ps1 start` 负责一次性拉起 webui + terminal。
- 日志：`wsl.exe -d OwuMobile -u root -- bash -lc "cd /opt/owu-mobile && docker compose logs --tail=100 webui"`（terminal 同理）；容器 `logging: driver: none`，应用为 `WARNING` 级别，避免日志泄漏/膨胀。
- Windows 重启后恢复：WSL 不会自动启动 Docker/容器，需登录 Windows 后运行 `scripts\service.ps1 start`（是否配置登录自启、登录前是否可用等 T11 项未测，见 `ACCEPTANCE.md`）。
- 电源策略未改动；电脑睡眠/关机/断网时服务不可用。

### 从零复现（新主机）

前置：Windows 11 已启用 WSL2、有 PowerShell 7、D 盘有空间（镜像 + 模型缓存约数 GB），`18080` 空闲。

```powershell
pwsh -NoProfile -File scripts\Install-Host.ps1      # 导入 Ubuntu 24.04.5 到 D:\WSL\OwuMobile，安装 Docker（校验 SHA256）
wsl.exe -d OwuMobile -u root -- bash -lc "cd /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui && set -a && . ./images.lock && set +a && bash scripts/pull.sh && bash scripts/bootstrap.sh && cd /opt/owu-mobile && docker compose up -d"
pwsh -NoProfile -File scripts\service.ps1 start
```

`bootstrap.sh` 会拒绝覆盖已有 `/opt/owu-mobile`、同名卷或 compose 容器，并生成随机密钥、样例项目值与 Codex `config.toml`。

## 5. 使用方式

- **GPT 普通聊天**：模型选择器选 `ChatGPT/...`（具体型号以授权后在 `/siwc/admin` 勾选的结果为准）。支持流式输出、图片（PNG/JPEG/WEBP/非动图 GIF）与文档（Filter 直传原件，PDF 保留版式）。本部署 Open WebUI 限制 `FILE_MAX_SIZE=10`（MB）、`FILE_MAX_COUNT=2`，服务端与连接器（50 MB）取最小值，以界面提示为准；附件失败/超限时不会悄悄变成纯文本发送。
- **Codex 编程**：新建保存会话 → 选择 `codex/` 模型与 Machine、工作目录（先 `/home/user/project`，以后按需接入真实项目）→ 描述任务。Codex 只在该工作区与 `workspace-write` 沙箱内操作，危险操作按 `on-request` 弹出审批；变更可查可回退。
- **切回 GPT**：有草稿或任务运行时先保存/等待；切回普通 `ChatGPT/` 会话后不要保留工作区关联，避免把终端能力带进日常聊天。
- **记忆**：使用 Open WebUI 自有记忆（`ENABLE_MEMORIES=true`，后台自动复盘关闭），在设置中增删改查/关闭；与官方 ChatGPT 记忆相互独立。
- **历史导入**：在电脑侧备份后用 Open WebUI 的聊天导入功能导入官方导出包 `conversations.json` 的副本（`samples/conversations.json` 可用于预演）；保留中文正文、可转换的分支与当前分支，纯图片条目跳过并记入报告；重复导入可能产生副本，不修改原账号，不覆盖已有会话。服务内导入与跨端同步（T04）待登录后实测。
- **会话归属**：新会话保存在本机 `owu_mobile_data` 卷的 Open WebUI 数据库中，不出现在官方 ChatGPT App 历史里。
- **手机/浏览器入口（现网，2026-12-27 核对）**：链路为 `Tailscale Funnel (HTTPS 443) → 127.0.0.1:18443 邀请码网关（remote/gateway/owu_remote/）→ 127.0.0.1:18089 localgpt-ui 边缘（work/fork/edge/serve.py）→ 静态 build 与反向代理 → 127.0.0.1:18080 Open WebUI → 容器网 terminal:8000 Codex CLI`。管理后台 `/__owu_remote/manage`（管理员 Passkey，绑定 credential prefix）；建号由 root `owu-remote-provision.service`（Unix socket）完成。网关代码/部署脚本/测试/文档在 [`remote/`](remote/README.md)；完整链路、源码证据与回滚办法见 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md) 第 1、3、4 节。
  - （**历史/已过时**）本段旧记录曾写：18443 为 WebAuthn/Passkey 网关、`public_origin` 未配置、fail-closed 除 `healthz` 外一律 503、尚未对外可用，需先 `remote.ps1 setup/enroll` 注册 Passkey，启用前只能用本机 `http://127.0.0.1:18080`。该描述对应旧薄壳阶段；现网已为邀请码模式且 Funnel 已对外，`shell/` 与 18081 不再是入口。真机验收旧卡见 [`docs/mobile.md`](docs/mobile.md)，流量测量见 [`docs/traffic.csv`](docs/traffic.csv) 与 `scripts/traffic.py`。

## 6. 安全边界、隔离与补丁

### 6.1 不可降低的隔离约束

- terminal 容器：`user: 1000:1000`、`read_only: true`、`cap_drop: [ALL]`、`no-new-privileges:true`、`pids_limit: 384`、`mem_limit: 2g`、`cpus: 2`、`/tmp` 与 `/home/user` 为 tmpfs、只挂 `project`/`codex` 两卷与只读 `guard.txt:/opt/outside.txt:ro`；**不挂 Docker socket、不挂宿主机目录（无 `/mnt/c`）、不加 capability、不 privileged**。密钥为只读 secret 文件，与项目卷分离。
- webui 仅绑定 `127.0.0.1:18080`（后端回环）；terminal 不发布端口；`gateway/nginx.conf.example` 仍只是未启用示例。远程入口由独立 `remote/` 模块提供：Tailscale Funnel + 本机 `127.0.0.1:18443` 邀请码网关（现网；旧记录中的 WebAuthn/Passkey、fail-closed、未对外暴露为**历史/已过时**），不直接公网暴露 18080。不修改账号消费偏好、不购买积分、不切换 API Key 计费。
- 实测（`scripts/probe.sh`）：terminal 内 `uid=1000`、`open-terminal 0.19.4`、`codex-cli 0.179.0`；`guard.txt`/`~/.codex`/`/etc` 只读；Codex 在 `workspace-write` 沙箱内可写工作区，访问工作区外 `/opt/outside.txt`、`~/.codex` 被拒，沙箱内断网；`webui` 无法列终端文件（`/api/files/list 404`），但可访问 terminal `/health 200`。

### 6.2 补丁 1：自定义 seccomp 修复 Codex `bwrap`（已部署）

- **问题**：Codex CLI 通过自带 `bwrap` 建 user/mount namespace；Docker 默认 seccomp 只在拥有 `CAP_SYS_ADMIN` 时放行 `clone/unshare/mount`，而 terminal 已 `cap_drop: [ALL]`，导致 `bwrap` 报 namespace/权限失败。WSL 主机本身允许非 root user namespace（已验证），所以问题只在容器 seccomp。
- **修改**：`seccomp/terminal.json` 基于 `moby/profiles` 上游 `seccomp/default.json`（上游 SHA256 `3320527d4568265ac97a077609b1bfd4cfd0d789eeb9239b7e094b1526675406`），仅在 `syscalls` 最前面加入两条无条件 `SCMP_ACT_ALLOW`：`clone, unshare` 与 `mount, umount2, pivot_root`；`clone3` 仍按默认返回 `ENOSYS`。成品 SHA256 `ede37829ec93aebcdda0967064697161796409039156c5263aa9078c9889fecf`。
- **未放宽**：`privileged`、`cap_add`、`read_only`、`cap_drop`、`user`、资源限制、tmpfs、网络、卷挂载全部未动；`compose.yaml` 仅在 terminal `security_opt` 增加 `seccomp=./seccomp/terminal.json`。
- **复现/撤销**：详见 [`seccomp/README.md`](seccomp/README.md)。快速撤销：删除 `compose.yaml` 中该 `security_opt` 行后 `docker compose up -d --force-recreate terminal`（`bwrap` 将重新失败）。部署时旧 compose 备份在 WSL `/root/owu-mobile-compose.yaml.before-seccomp`。

### 6.3 补丁 2：脚本加固（已部署/入库）

- `scripts/service.ps1`：原版 `start` 只启 webui；现同时启动 `webui` + `terminal`、Docker 兜底、写保活标记、拉起 keepalive 并等待健康；`stop` 同时停两个服务并清标记；新增 `WSL_UTF8=1` 消除乱码。
- `scripts/backup.sh`：吸收 `docs/ops-review.md` 的审查修正——`age -o` 私有临时文件避免覆盖、`restore` 单次解密、内嵌 Python `tarfile` 白名单/类型/链接校验、目标禁止生产/Docker 目录、降权解包与原子落位；备份清单加入 `seccomp/terminal.json`。详见 `docs/restore.md`。
- `scripts/probe.sh`：适配 Codex 0.179（`codex sandbox -c sandbox_mode=workspace-write -- ...`，旧 `codex sandbox linux` 已不存在），新增 outside/home/network 阻断检查。
- 离线测试与回调测试：`python -X utf8 scripts/test_offline.py` → `Ran 17 tests ... OK`；`python -B -X utf8 scripts/test_callback.py` → `Ran 8 tests ... OK`（2026-12-25 复跑）。详见 `docs/offline.md`、`docs/callback-check.md`。
- **2026-12-25 收尾复审修正**（详见 [`docs/final-review-2026-12-25.md`](docs/final-review-2026-12-25.md)）：`scripts/probe.sh` 改为 heredoc 传参（旧写法内层引号被外层 bash 吞掉，`sandbox-network-blocked` 实为 Python `SyntaxError` 造成的假通过；现覆盖 3 个端点，任一沙箱/边界断言失败即非零退出）；`scripts/pull.sh` 在两次拉取后镜像仍不可用则非零退出；`scripts/service.ps1 start` 追加 keepalive 进程校验；`gateway/nginx.conf.example` 上传上限改为 `22m`（对齐 `FILE_MAX_SIZE(10MB) × FILE_MAX_COUNT(2)`）；修正若干与实测不符的文档表述。

### 6.4 第三方连接器风险提示

`vendor/openwebui_chatgpt_connect.py` 与 Filter 会以管理员权限在 Open WebUI 服务端执行 Python 代码，并保存 ChatGPT OAuth 凭证；因此固定 v0.5.0、以 `vendor/SHA256SUMS` 校验并用本地粘贴安装，不从外网链接自动更新。`AUDIT_LOG_LEVEL=NONE` 与 `ENABLE_AUDIT_LOGS_FILE=false` 已满足连接器对回调不写审计日志的要求。

**兼容性注意（2026-12-25 实测）**：Open WebUI 0.14.3 的函数启停事件名为 `function.enabling` / `function.disabling`，而连接器 v0.5.0 的 Event 监听旧名 `function.enable_started` / `function.disable_started`。因此**在管理员界面启用或停用 Functions 后，必须重启 webui**（`wsl.exe -d OwuMobile -u root -- bash -lc "cd /opt/owu-mobile && docker compose restart webui"`），由 `system.startup.completed` 完成 `/siwc` 路由的安装或清理。重启后实测：管理员会话下 `/siwc/admin/status` 返回 200 `{"connected":false,...}`、`/siwc/admin` 为 53241 B 的连接器页面；`/siwc/v1/models`（内部 key，未授权）返回 503 `{"detail":"ChatGPT is not connected. Open /siwc/admin to sign in."}`——在完成 ChatGPT 授权前这是预期状态，不代表故障。

## 7. 备份、恢复与回退

- 制作加密备份（会短暂停 `webui`、`terminal`，完成后自动恢复）：

  ```powershell
  wsl.exe -d OwuMobile -u root -- bash -lc "mkdir -p /srv/owu-backups && cd /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui && bash scripts/backup.sh backup /srv/owu-backups/owu-YYYYMMDD-HHMM.age"
  ```

  交互输入 `age -p` 口令（自行保管，遗忘不可恢复）；归档 `0600`，不覆盖已有文件。备份内容含配置、seccomp、密钥、样例守卫文件与三个卷。
- 校验性还原（解包到全新独立目录，不触碰生产）：

  ```powershell
  wsl.exe -d OwuMobile -u root -- bash -lc "cd /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui && bash scripts/backup.sh restore /srv/owu-backups/owu-YYYYMMDD-HHMM.age /srv/owu-restore-check"
  ```

  完成后立即删除明文目录（`rm -rf /srv/owu-restore-check`）。生产覆盖恢复与回退副本操作见 [`docs/restore.md`](docs/restore.md) 第 4 节（人工逐步，当前未实跑生产覆盖恢复）。
- 版本/配置回退：镜像按 `images.lock` 摘要锁定；改动 `compose.yaml` 或 `.env` 前先备份，回退时恢复文件后 `docker compose up -d --force-recreate`；**不要覆盖数据卷**（任何数据恢复前先按第 2 节备份当前状态）。

## 8. 故障排查

| 现象 | 检查 / 处理 |
|---|---|
| 本机回环打不开后端 `127.0.0.1:18080`（公网入口是 18443 网关，见顶部提示块） | `pwsh -File scripts\service.ps1 status`；WSL 是否在运行（`wsl.exe -l -v`）；Docker 未起可 `wsl -d OwuMobile -u root -- service docker start`；必要时 `scripts\service.ps1 start`；看 `docker compose logs --tail=100 webui` |
| terminal 处于 `Exited(143)` 或未运行 | 运行 `scripts\service.ps1 start`（或 `cd /opt/owu-mobile && docker compose up -d terminal`）；`status` 确认终端 `Up` |
| Codex 报 `bwrap` / namespace / 权限错误 | 确认 `/opt/owu-mobile/compose.yaml` 含 `seccomp=./seccomp/terminal.json` 且文件存在；`docker compose up -d --force-recreate terminal`；运行 `scripts/probe.sh`。**不要**用 `privileged`、加 cap 或放宽卷挂载绕过 |
| `codex login status` 显示 `Not logged in` | 按 3.5 重新 `codex login --device-auth`；不得改用 API key 登录或复制官方 App 凭据 |
| `/siwc/admin` 404 或连接器未加载 | 确认 Event 函数已保存且启用，然后 `docker compose restart webui`；看日志是否加载失败/端口冲突；检查 `AUDIT_LOG_LEVEL=NONE` |
| 授权回调卡住/失败 | 确认 `python scripts\callback.py` 正在运行、Windows `127.0.0.1:1455` 未被占用、访问的是 `http://127.0.0.1:18080/siwc/admin`（不要用非回环地址）；失败后在 `/siwc/admin` 取消尝试并重开；`python -B -X utf8 scripts/test_callback.py` 做本机自检 |
| 保存 Responses 连接后模型不出现/请求走错接口 | 连接条目应显示 `Responses` 徽标；URL 必须是 `http://127.0.0.1:8080/siwc/v1`；API Key 是 `secrets/siwc`；去 `/siwc/admin` 勾选模型并保存；访问 `/api/models?refresh=true` 后刷新页面 |
| 上传被拒绝或模型读不到 PDF | 检查 `FILE_MAX_SIZE=10`、`FILE_MAX_COUNT=2` 界面提示；确认 Filter 已启用且 Global 打开；工具/联网需开启流式并使用 Native function calling；检查模型本身是否支持该文件类型 |
| `wsl: 检测到 localhost 代理配置...` 警告 | WSL NAT 模式的提示，不影响服务；WebUI→连接器/terminal 使用容器本地 `127.0.0.1:8080` 与 Docker DNS，不依赖 WSL 代理镜像 |
| 端口 18080 被占用 | 不要直接改端口后继续沿用旧回调：端口出现在 `compose.yaml`、`.env` 的 `ORIGIN`、`scripts/callback.py` 常量与连接器 URL 中，需同步调整并重新验收（属配置变更，先备份） |
| 修改配置/升级镜像后异常 | 用备份还原或把 `images.lock`/`compose.yaml` 还原到上一版本后 `docker compose up -d --force-recreate`；验收证据见 `docs/ops-review.md` 与 `docs/restore.md` |

## 9. 文档索引与验收

- [`AGENTS.md`](AGENTS.md)：AI/新接手者入口（先读什么、硬约束、修改边界与验证要求）；架构地图见 [`docs/architecture/INDEX.md`](docs/architecture/INDEX.md)，当前状态与任务见 [`docs/collab/STATUS.md`](docs/collab/STATUS.md)、[`docs/collab/TODO.md`](docs/collab/TODO.md)。

- [`docs/final-review-2026-12-25.md`](docs/final-review-2026-12-25.md)：收尾独立复审（4 路并行只读审计）的发现、主控复核结论、已修项与复测记录。
- [`HANDOFF.md`](HANDOFF.md)：给机主的一次性交接清单（含“上线与体验”范围、本机入口、机主专属步骤与 GPT 最小连通性验证）。
- [`ACCEPTANCE.md`](ACCEPTANCE.md)：T01–T11 逐项结论、实测证据、差异清单与待机主补录区。
- [`docs/restore.md`](docs/restore.md)：备份/独立还原/生产恢复步骤、安全校验说明与实测记录。
- [`docs/mobile.md`](docs/mobile.md)：手机验收与使用卡；[`docs/traffic.csv`](docs/traffic.csv) + `scripts/traffic.py`：T10 流量测量模板与汇总。
- [`docs/offline.md`](docs/offline.md)、[`docs/callback-check.md`](docs/callback-check.md)：离线 17 项与回调 8 项测试覆盖。
- [`docs/ops-review.md`](docs/ops-review.md)：备份/恢复/服务启停的审查发现与修正依据。
- [`seccomp/README.md`](seccomp/README.md)：`bwrap` 修复的缘由、系统调用清单、复现与撤销。

**（历史快照，2026-12-25 口径）** 当时离“首版完成”仍缺：机主创建管理员与完成 GPT/Codex 授权（T01–T05、T03 部分）、真实会话后的 T06 复测、可用 HTTPS 网关与安卓真机验收（T07–T11）。现网入口、网关模式与模型授权状态以顶部提示块和 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md) 为准；未通过或未测项不得写成已支持。