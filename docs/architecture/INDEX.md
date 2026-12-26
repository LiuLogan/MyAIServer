# 架构索引（INDEX）

> 唯一架构地图。模块细节放模块卡，本文件只保留定位、数据流、模块总表和全局约束。

## 系统定位与关键约束

OwuMobile 是个人自托管的手机/电脑访问 GPT 与 Codex 的服务：Open WebUI（ChatGPT 官方授权）+ Open Terminal（Codex CLI），在 Windows 11 的 WSL2 发行版 `OwuMobile` + Docker Compose 中运行。当前新增 `shell/` 作为自用薄前端壳，提供用户名注册登录与多用户会话隔离。

- 不改 Open WebUI 源码/镜像/数据库结构；薄壳只经 HTTP API 访问 Open WebUI。
- 不切换独立计费 API、不购买积分、不开启超额付费、不代机主登录。
- 公网入口必须走 `remote/` 的 Passkey MFA 网关；未配置时 fail-closed；上游 Open WebUI 只监听回环。
- 所有秘密只存在运行环境或 secret 文件，不进仓库、日志、聊天。

## 数据流 / 调用链

```text
公网浏览器（可选）
  → Tailscale Funnel → remote gateway (127.0.0.1:18443, Passkey MFA)
      → Open WebUI (127.0.0.1:18080)

手机/电脑浏览器 → shell 薄壳 (默认 127.0.0.1:18081)
  → Open WebUI HTTP API (127.0.0.1:18080)
      → 每个 shell 用户名对应一个独立 Open WebUI 用户（role=user）

Open WebUI → ChatGPT Connect / Responses → GPT
Open WebUI → Open Terminal（Machine，Docker 私网 http://terminal:8000）→ Codex CLI
```

## 模块总表

| 模块 | 职责（一句话） | 入口/关键路径 | 对外接口（稳定契约） | 主要文件（代表） | 测试入口/基线 | 状态 |
|---|---|---|---|---|---|---|
| [shell](modules/shell.md) | 自用薄前端壳：用户名+密码注册登录、映射 Open WebUI 用户、会话列表/流式聊天/模型与思考强度/文件卡片/额度横条/Codex 页面/状态红绿灯/凭据保险箱/诊断自检 | `shell/owu_shell/app.py` | HTTP：`/`、`/api/register`、`/api/login`、`/api/logout`、`/api/me`、`/api/chats`、`/api/chats/{chat_id}`、`/api/models`、`/api/chats/{id}/messages|stop|status`、`/api/files`、`/api/quota`、`/api/codex/*`、`/api/status*` | `shell/owu_shell/`、`shell/static/`、`shell/tests/`、`scripts/doctor.py`、`scripts/owu-vault.py` | `cd shell && ..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v`，116 项通过（2026-12-26 离线）；`node shell/tests/e2e/run.mjs` 39/39 | active（离线+e2e 通过；真机认证/隔离/模型目录/额度/状态通过；发送真机 blocked：Open WebUI 模型访问控制） |
| [remote-gateway](modules/remote-gateway.md) | 外网 HTTPS + Passkey MFA 入口，校验后反代到本机 Open WebUI | `remote/gateway/owu_remote` | `127.0.0.1:18443` HTTPS/WebSocket 反向代理 | `remote/` | 见 [`remote/README.md`](../../remote/README.md#9-测试与验收状态) | active（已安装，`public_origin` 未配置，fail-closed） |
| [runtime-stack](modules/runtime-stack.md) | Open WebUI + Open Terminal/Codex 的容器运行时、沙箱与运维脚本 | `compose.yaml` | webui `127.0.0.1:18080`；terminal 仅在 Docker 私网 `terminal:8000` | `compose.yaml`、`scripts/`、`seccomp/`、`vendor/` | `python -X utf8 scripts/test_offline.py`（17 项）、`scripts/test_callback.py`（8 项）、`scripts/probe.sh` | active（2026-12-25 文档记录基线） |

## 全局接口与边界

- **端口**：Open WebUI `127.0.0.1:18080`（仅回环）；shell `127.0.0.1:18081`（默认仅回环）；remote gateway `127.0.0.1:18443`（仅回环）；terminal 不发布宿主机端口。
- **环境变量**：薄壳变量表见 [`shell/README.md`](../../shell/README.md)；compose 变量见 `.env.example` 与 `images.lock`。只写名称与默认语义，不写秘密值。
- **数据位置**：shell 数据在仓库 `.local/shell/`（`shell.db`、`secret.key`，已忽略、不提交）；Open WebUI 数据在 Docker 卷 `owu_mobile_data`；terminal 使用卷 `owu_mobile_project`、`owu_mobile_codex`；remote 状态在 `/var/lib/owu-remote/state.db`；管理员密码在 WSL `/opt/owu-mobile/secrets/admin`（`0400`）。
- **依赖方向**：`shell/static` → `shell` 后端 → Open WebUI HTTP API；`remote/gateway` → Open WebUI HTTP/WebSocket API；`shell/` 不依赖 `remote/`，两者不互相 import。terminal 由 Open WebUI 通过 Docker 私网访问。
- **跨模块规则**：不得绕开 Open WebUI 直接读写其数据库；不得让 shell 直接连接 terminal 或执行 Codex；不得放宽 terminal 的 seccomp/只读/去 capability 边界。

## 文档链接

- 模块卡：[shell](modules/shell.md) · [remote-gateway](modules/remote-gateway.md) · [runtime-stack](modules/runtime-stack.md)
- 协作：[STATUS](../collab/STATUS.md) · [TODO](../collab/TODO.md) · [REVIEW](../collab/REVIEW.md) · [DECISIONS](../collab/DECISIONS.md)
- 需求与验收：[`docs/ISSUES.md`](../ISSUES.md) · [`ACCEPTANCE.md`](../../ACCEPTANCE.md) · [`HANDOFF.md`](../../HANDOFF.md)
- 手册：[`docs/CODEX_DOUBAO_COLLAB_HANDBOOK.md`](../CODEX_DOUBAO_COLLAB_HANDBOOK.md) · [`shell/README.md`](../../shell/README.md) · [`remote/README.md`](../../remote/README.md)

## 维护约定

接口、路由、环境变量、数据位置、目录结构或测试基线变化时，修改者在同一任务内更新本表与对应模块卡；状态快照由 `STATUS.md` 维护，本文件不记录每日进度。