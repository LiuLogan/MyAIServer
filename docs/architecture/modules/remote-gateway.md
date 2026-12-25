# 模块：remote-gateway

- **状态**：active（已安装；`public_origin` 未配置时 fail-closed，未对外暴露）
- **Owner**：沿用原模块负责人
- **最近更新**：2026-12-25（依据 `remote/README.md` 与仓库现状整理）

## 职责与非目标

- **负责**：用 Tailscale Funnel + 自建 aiohttp 反向代理，为 Open WebUI 提供纯浏览器公网入口；WebAuthn/Passkey MFA、会话校验、Host/Origin 校验、路由封禁与 HTTP/WebSocket 转发。
- **不负责**：修改 Open WebUI 本体；替代 Open WebUI 自身的用户会话；修改主项目 compose/seccomp/数据卷。

## 文件与入口

- 运行位置：WSL 内 systemd 服务 `owu-remote-gateway.service`（用户 `owu-remote`），代码安装目录 `/opt/owu-remote/app`，监听 `127.0.0.1:18443`，上游默认 `http://127.0.0.1:18080`。
- 仓库文件：`remote/gateway/owu_remote/`（网关实现）、`remote/scripts/`（安装/管理脚本）、`remote/tests/`、`remote/tests_ops/`、`remote/docs/`（设计、复用、验收）。
- 配置文件：`/etc/owu-remote/gateway.env`（`0640`，不含密钥）；状态库 `/var/lib/owu-remote/state.db`（`0600`，不进仓库/备份）。

## 对外接口（契约）

- 公网链路：浏览器 HTTPS → Tailscale Funnel → `127.0.0.1:18443` 网关 → 校验通过后转发到 `127.0.0.1:18080`。
- 未配置 `public_origin` 等必要配置时返回 503（fail-closed）；被封禁路径 404；无有效会话时 HTML 导航 302 到登录页、非导航 401、WebSocket 握手 401；上游不可达 502、超时 504。
- 管理入口：WSL root 调用 `/usr/local/sbin/owu-remote-admin`；具体命令与退出码见 `remote/README.md` 第 6 节。

## 内部结构

- 网关为独立 Python 环境（`/opt/owu-remote/venv`，aiohttp/webauthn/cryptography 等），通过回环访问 Open WebUI，不 import `shell/`。
- 详细请求顺序、Passkey 流程、安全模型与未配置模式见 [`remote/README.md`](../../../remote/README.md) 与 `remote/docs/DESIGN.md`。

## 约束与安全边界

- 不修改主项目 `compose.yaml`、`seccomp/`、数据卷与现有隔离；不直接把 18080 暴露公网。
- 第三方依赖：Tailscale 协调/中继服务（免费 Personal 套餐）；使用前需知悉其流量元数据可见范围。
- 不购买服务、不切换 API 计费、不代机主登录；密钥/状态库不进仓库。

## 测试与验证

- 离线测试与验收状态见 [`remote/README.md`](../../../remote/README.md#9-测试与验收状态)；测试范围与已知限制以该文件为准。
- 仅真机/外部可验：Tailscale 登录/Funnel 批准、首次 Passkey 创建、真实公网访问。

## 已知风险与未决问题

- 当前未配置 `public_origin`，处于 fail-closed，尚未对外提供访问。
- 真实公网链路依赖 Tailscale 服务可用性；修改本模块前须确认不破坏现有隔离与回环绑定。