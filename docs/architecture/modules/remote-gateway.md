# 模块：remote-gateway

> **现网事实来源（2026-12-27）**：本卡已按现网同步；如有出入以 [CLI-MAINTENANCE.md](../../collab/CLI-MAINTENANCE.md) 为准。现网链路：Tailscale Funnel(443) → `127.0.0.1:18443` 本网关（邀请码模式）→ `127.0.0.1:18089` localgpt-ui 边缘服务 → `127.0.0.1:18080` Open WebUI → `terminal:8000`（Docker 私网）。`18081`/`18082` 属新路线 remote-browser-lab，**禁止操作**。原文中 Passkey MFA 前置、`public_origin` 未配置即 fail-closed 属历史方案口径；现网管理入口 `/__owu_remote/manage` 独立要求管理员 Passkey。

- **状态**：active（邀请码模式，2026-12-27 已对外服务；上游 `OWU_REMOTE_UPSTREAM` 指向 18089 边缘服务；建号服务 `owu-remote-provision.service` active；原文“`public_origin` 未配置时 fail-closed，未对外暴露”为 2026-12-25 历史口径）
- **Owner**：沿用原模块负责人
- **最近更新**：2026-12-27（同步现网入口与邀请码模式；原 2026-12-25 版见 git 历史）

## 职责与非目标

- **负责**：用 Tailscale Funnel + 自建 aiohttp 反向代理，为 Open WebUI 提供纯浏览器公网入口；现网为邀请码模式设备注册/登录（一次性邀请码 + 设备会话）、会话校验、Host/Origin 校验、路由封禁与 HTTP/WebSocket 转发；管理入口 `/__owu_remote/manage` 独立要求管理员 Passkey。历史方案中的 WebAuthn/Passkey MFA 前置已被邀请码模式取代。
- **不负责**：修改 Open WebUI 本体；替代 Open WebUI 自身的用户会话；修改主项目 compose/seccomp/数据卷。

## 文件与入口

- 运行位置：WSL 内 systemd 服务 `owu-remote-gateway.service`（用户 `owu-remote`），代码安装目录 `/opt/owu-remote/app`，监听 `127.0.0.1:18443`；脚本默认上游 `http://127.0.0.1:18080`，**现网** `/etc/owu-remote/gateway.env` 的 `OWU_REMOTE_UPSTREAM` 指向 `http://127.0.0.1:18089`（localgpt-ui 边缘服务）。
- 仓库文件：`remote/gateway/owu_remote/`（网关实现）、`remote/scripts/`（安装/管理/建号脚本 `provision_server.py`、`owu-remote-provision.service`、`device-invite.ps1`）、`remote/tests/`、`remote/tests_ops/`、`remote/docs/`（设计、复用、验收）。
- 配置文件：`/etc/owu-remote/gateway.env`（`0640` root:owu-remote，内容不进仓库）；状态库 `/var/lib/owu-remote/state.db`（`0600`，不进仓库/备份）。

## 对外接口（契约）

- 现网公网链路：浏览器 HTTPS → Tailscale Funnel → `127.0.0.1:18443` 网关 → 校验通过后转发到 `127.0.0.1:18089` localgpt-ui 边缘服务 → `127.0.0.1:18080` Open WebUI（`terminal:8000` 仅 Docker 私网）。
- 现网 `OWU_REMOTE_AUTH_MODE=invite`：普通用户凭邀请码注册并按设备建立会话；管理入口 `/__owu_remote/manage` 要求管理员 Passkey。被封禁路径 404；无有效会话时 HTML 导航 302 到登录页、非导航 401、WebSocket 握手 401；上游不可达 502、超时 504。
- 历史设计（已过时）：未配置 `public_origin` 等必要配置时返回 503（fail-closed）；初始认证走 Passkey MFA 前置。
- 管理入口：WSL root 调用 `/usr/local/sbin/owu-remote-admin`；具体命令与退出码见 `remote/README.md` 第 6 节（凭证为管理员 Passkey）。

## 内部结构

- 网关为独立 Python 环境（`/opt/owu-remote/venv`，aiohttp/webauthn/cryptography 等），通过回环经 18089 边缘服务访问 Open WebUI，不 import `shell/`。
- 建号：`owu-remote-provision.service`（root）经 Unix socket `/run/owu-remote/provision.sock` 供注册流程调用。
- 现网请求顺序与邀请码流程见 [`remote/README.md`](../../../remote/README.md) 第 9 节；Passkey 前置流程（历史）及安全模型、未配置模式见该文件第 1–8 节（已标注历史）与 `remote/docs/DESIGN.md`。

## 约束与安全边界

- 不修改主项目 `compose.yaml`、`seccomp/`、数据卷与现有隔离；不直接把 18080 暴露公网；不触碰新路线 `18081`/`18082`（remote-browser-lab）。
- 第三方依赖：Tailscale 协调/中继服务（免费 Personal 套餐）；使用前需知悉其流量元数据可见范围。
- 不购买服务、不切换 API 计费、不代机主登录；密钥/状态库不进仓库。

## 测试与验证

- 离线测试与验收状态见 [`remote/README.md`](../../../remote/README.md#9-现网实际入口与部署关系2026-12-27-只读核对) 第 9 节 与 CLI-MAINTENANCE.md；测试范围与已知限制以该文件为准。
- 仅真机/外部可验：Tailscale 登录/Funnel 批准、真实公网访问、邀请码注册与设备登录全链路。

## 已知风险与未决问题

- 2026-12-27 已对外服务（邀请码模式）；原文“当前未配置 `public_origin`，处于 fail-closed，尚未对外提供访问”为历史口径，已过时。
- 真实公网链路依赖 Tailscale 服务可用性；修改本模块前须确认不破坏现有隔离与回环绑定。