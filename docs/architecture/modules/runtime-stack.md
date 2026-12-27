# 模块：runtime-stack（Open WebUI + Open Terminal/Codex 运行时）

> **现网事实来源（2026-12-27）**：本卡已按现网同步；如有出入以 [CLI-MAINTENANCE.md](../../collab/CLI-MAINTENANCE.md) 为准。现网链路：Tailscale Funnel(443) → 18443 邀请码网关 → 18089 localgpt-ui 边缘服务 → `127.0.0.1:18080` Open WebUI → `terminal:8000`。`18080` 是后端回环、仅由 18089 边缘服务反代访问，不是公网入口；`18081`/`18082` 属新路线 remote-browser-lab，**禁止操作**。

- **状态**：active
- **Owner**：沿用原项目维护者
- **最近更新**：2026-12-27（同步现网入口；原 2026-12-25 版见 git 历史）

## 职责与非目标

- **负责**：用 Docker Compose 运行 Open WebUI 与 Open Terminal（Codex CLI）；提供镜像锁定、数据卷/secret、自定义 seccomp、启停/健康检查/备份恢复/探测脚本，以及 ChatGPT Connect 连接器补丁。
- **不负责**：薄前端壳（`shell/`）；公网入口网关（`remote/`）；Open WebUI 用户注册/会话隔离逻辑（`shell/` 通过 API 调用）。

## 文件与入口

- 容器编排：`compose.yaml`（服务 `webui`、`terminal`；网络 `private`；外部卷 `owu_mobile_data`、`owu_mobile_project`、`owu_mobile_codex`；secret 文件 `secrets/webui`、`secrets/terminal`）
- 镜像锁定：`images.lock`、`scripts/pull.sh`
- 初始化/启停/备份/探测：`scripts/bootstrap.sh`、`scripts/service.ps1`、`scripts/owu-mobile-keepalive.sh`、`scripts/backup.sh`、`scripts/probe.sh`、`scripts/Install-Host.ps1`、`scripts/install-docker.sh`
- 连接器与工具：`vendor/openwebui_chatgpt_connect.py`、`vendor/chatgpt_responses_history.py`、`vendor/SHA256SUMS`、`scripts/callback.py`、`scripts/samples.py`、`scripts/traffic.py`
- 沙箱：`seccomp/terminal.json`、`seccomp/README.md`、`guard.txt`
- 配置样例：`.env.example`；运行说明见根 [`README.md`](../../../README.md)，机主步骤见 [`HANDOFF.md`](../../../HANDOFF.md)。

## 对外接口（契约）

- `webui`：仅发布到宿主机回环 `127.0.0.1:18080`（后端回环，公网入口是 18443 网关 → 18089 边缘服务）；健康检查 `GET /health`；容器内 `8080`。
- `terminal`：不发布宿主机端口；Docker 私网内 `http://terminal:8000`（Open WebUI 中 Machine `owu-terminal`）；容器内用户 `1000:1000`，工作目录 `/home/user/project`。
- 启动/停止/健康检查脚本命令与参数以 `README.md` 第 4 节和 `HANDOFF.md` 为准。
- 关键配置名：`WEBUI_IMAGE`、`TERMINAL_IMAGE`、`ORIGIN`、`COOKIE_SECURE`（由 `.env.example` 定义，缺省即 compose 报错）；secret 只以文件挂载。

## 内部结构

- 请求链：浏览器 → Funnel →（`remote-gateway` 18443）→（localgpt-ui 边缘 18089，现网）→ Open WebUI `webui:8080`（回环 18080）→ ChatGPT Connect/Responses 与 Open Terminal Machine → terminal 内 Codex CLI。`shell/`（历史薄壳）未接入现网；`remote/` 现网只经 18089 访问 `webui`。
- Open WebUI 数据卷 `owu_mobile_data`；Codex/项目卷与 webui 分离；`guard.txt` 只读挂到 terminal `/opt/outside.txt:ro`。
- 依赖：Docker/WSL2 运行时；不依赖 `shell/`。`shell/` 与 `remote/` 都只经 18080 访问 `webui`。

## 约束与安全边界

- 不得放宽 `terminal`：`user: 1000:1000`、`read_only: true`、`cap_drop: [ALL]`、`no-new-privileges:true`、自定义 seccomp、资源限制、tmpfs、卷挂载、网络边界；不得挂 Docker socket 或宿主机目录。
- 不得直接公网暴露 18080；不得替换镜像/关闭鉴权/开启注册/开放 API Key；不得切换独立计费 API 或购买积分。
- `secrets/`、`.env`、运行数据、日志、备份文件不进仓库；管理员密码只在 WSL `/opt/owu-mobile/secrets/admin`（文档只写路径与用途）。

## 测试与验证

- 2026-12-25 文档记录基线（详见 `README.md` / `ACCEPTANCE.md` / `docs/offline.md` / `docs/callback-check.md`）：`python -X utf8 scripts/test_offline.py` → 17 项通过；`python -B -X utf8 scripts/test_callback.py` → 8 项通过；`scripts/probe.sh` 输出边界与沙箱断言（`boundaries-ok`、`sandbox-ok`、`sandbox-outside-blocked`、`sandbox-home-blocked`、`sandbox-network-blocked`）。
- 仅真机/外部可验：Docker/WSL 服务实际启动与健康检查、ChatGPT 官方授权、Codex CLI 登录、真实会话与手机访问；状态以 `ACCEPTANCE.md` 与 `HANDOFF.md` 为准。

## 已知风险与未决问题

- 机主专属步骤（ChatGPT 官方授权、Codex CLI 登录等）可能尚未完成，具体待办以 `HANDOFF.md` 为准。
- 修改 `compose.yaml`、`seccomp/terminal.json` 或 `vendor/` 补丁前须确认不破坏既有验收；任何变更都要同步本卡与架构索引。