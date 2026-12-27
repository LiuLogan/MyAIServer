# 架构索引（INDEX）

> **现网事实来源（2026-12-27）**：本索引与现网部署如有出入，一律以 [`../collab/CLI-MAINTENANCE.md`](../collab/CLI-MAINTENANCE.md) 为准（拓扑、端口、服务、模型授权、发布/回滚记录见该文件第 1–8 节）。本文件只保留定位、数据流、模块总表和全局约束；模块细节放模块卡。

## 系统定位与关键约束

OwuMobile 是个人自托管的手机/电脑访问 GPT 与 Codex 的服务：Open WebUI（ChatGPT 官方授权）+ Open Terminal（Codex CLI），在 Windows 11 的 WSL2 发行版 `OwuMobile` + Docker Compose 中运行。

**现网生产路线（2026-12-27）**：浏览器 → Tailscale Funnel（443）→ 邀请码模式网关（18443）→ LocalGPT UI 边缘服务（18089）→ Open WebUI 容器（18080）→ terminal 容器（私网 8000）。

- 不改 Open WebUI 源码/镜像/数据库结构；网关与边缘只经 HTTP/WebSocket API 访问 Open WebUI。
- 不切换独立计费 API、不购买积分、不开启超额付费、不代机主登录。
- 公网入口走 `remote/` 网关（邀请码模式；管理入口 `/__owu_remote/manage` 独立要求管理员 Passkey）；上游 Open WebUI 只监听回环。
- 所有秘密只存在运行环境或 secret 文件，不进仓库、日志、聊天。

> **历史路线（存档，未接入生产）**：`shell/` 薄壳（旧默认 `127.0.0.1:18081`）、旧 Passkey/直连 18080 入口均为历史方案。现网 `18081`/`18082` 属新路线 `remote-browser-lab`，**禁止操作**，不是旧路线组件。详见 CLI-MAINTENANCE.md 第 1、6 节。

## 数据流 / 调用链

### 现网生产链路（2026-12-27，事实来源 CLI-MAINTENANCE.md §1）

```text
手机/电脑浏览器
  └─ HTTPS https://<your-host>.<your-tailnet>.ts.net（Tailscale Funnel，tailscaled:443）
      └─ 127.0.0.1:18443 owu-remote-gateway.service（邀请码模式，remote/gateway/owu_remote/）
          └─ 127.0.0.1:18089 localgpt-ui.service 边缘服务（work/fork/edge/serve.py）
              ├─ 静态：/opt/localgpt-ui/current/build（LocalGPT UI / SvelteKit）
              └─ 反向代理 /api /ws /oauth /openai /ollama /cache /health
                  └─ 127.0.0.1:18080 owu_mobile-webui-1（Open WebUI 0.14.3）
                      └─ Docker 私网 terminal:8000 owu_mobile-terminal-1（Codex CLI，无宿主端口）
```

- 建号：`owu-remote-provision.service`（root）经 Unix socket `/run/owu-remote/provision.sock` 供网关注册流程调用；普通用户注册/登录走邀请码模式，管理入口 `/__owu_remote/manage` 要求管理员 Passkey。
- `18081`（remote-browser-lab-gateway）/ `18082`（remote-browser-lab relay）属**新路线**，本路线禁止操作。

### 历史链路（存档，未在生产）

```text
[历史] 手机/电脑浏览器 → shell 薄壳（旧默认 127.0.0.1:18081）→ Open WebUI HTTP API (18080)
[历史] 公网直连：remote gateway (18443，旧 Passkey MFA / 未配置时 fail-closed) → Open WebUI (18080)
```

## 模块总表

| 模块 | 职责（一句话） | 入口/关键路径 | 对外接口（稳定契约） | 主要文件（代表） | 测试入口/基线 | 状态 |
|---|---|---|---|---|---|---|
| [remote-gateway](modules/remote-gateway.md) | 外网 HTTPS 入口：邀请码模式设备认证/注册、会话与 Host/Origin/路径校验、HTTP/WebSocket 反代到 18089 边缘服务；管理页独立 Passkey | `remote/gateway/owu_remote/` | `127.0.0.1:18443` HTTPS/WebSocket 反向代理；管理入口 `/__owu_remote/manage` | `remote/gateway/owu_remote/`、`remote/scripts/`、`remote/tests/` | 见 [`remote/README.md`](../../remote/README.md#9-测试与验收状态) 与 CLI-MAINTENANCE.md §3 | active（邀请码模式；上游为 18089 边缘服务；provisioner active） |
| 边缘服务（localgpt-ui） | LocalGPT UI 静态发布，并把 `/api /ws /oauth /openai /ollama /cache /health` 反代到 Open WebUI | `work/fork/edge/serve.py`（部署副本 `/opt/localgpt-ui/current/serve.py`） | `127.0.0.1:18089`；静态 `/opt/localgpt-ui/current/build` | `work/fork/edge/serve.py`；发布源 `work/fork/source/spin-release/` | 边缘 `test_edge.py`（85 pass / 0 fail，CLI-MAINTENANCE.md §8.4） | active（2026-12-27 发布 `v0.14.3-20261227T071136Z-093d52a0`；回滚点 `142307Z-97601b0a`） |
| [runtime-stack](modules/runtime-stack.md) | Open WebUI + Open Terminal/Codex 的容器运行时、沙箱与运维脚本 | `compose.yaml` | webui `127.0.0.1:18080`；terminal 仅在 Docker 私网 `terminal:8000` | `compose.yaml`、`scripts/`、`seccomp/`、`vendor/` | `python -X utf8 scripts/test_offline.py`（17 项）、`scripts/test_callback.py`（8 项）、`scripts/probe.sh` | active（2026-12-25 文档记录基线） |
| [shell](modules/shell.md)（历史） | 自用薄前端壳：用户名+密码注册登录、映射 Open WebUI 用户、会话/聊天/模型/文件/额度/Codex 页面/诊断等 | `shell/owu_shell/app.py` | 历史 HTTP 契约，见模块卡 | `shell/owu_shell/`、`shell/static/`、`shell/tests/` | 历史基线：离线 116 项、e2e 39/39（2026-12-26） | **历史路线**：未接入生产；旧 18081 已属新路线 remote-browser-lab，禁止操作 |

## 全局接口与边界

- **端口**：Open WebUI `127.0.0.1:18080`（仅回环）；边缘服务 `127.0.0.1:18089`（仅回环）；remote gateway `127.0.0.1:18443`（仅回环）；tailscaled `443`（Funnel）；terminal 不发布宿主机端口。`18081`/`18082` 属新路线 remote-browser-lab，本路线禁止操作。
- **环境变量**：compose 变量见 `.env.example` 与 `images.lock`；薄壳 `shell/` 变量表（[`shell/README.md`](../../shell/README.md)）属历史路线。只写名称与默认语义，不写秘密值。
- **数据位置**：Open WebUI 数据在 Docker 卷 `owu_mobile_data`；terminal 使用卷 `owu_mobile_project`、`owu_mobile_codex`；remote 状态在 `/var/lib/owu-remote/state.db`；管理员密码只从 root-only secret 文件读入内存（0400，不进仓库/日志）。`shell/` 的 `shell.db`、`secret.key` 属历史路线。
- **依赖方向**：`remote/gateway` → 边缘 `serve.py` → Open WebUI HTTP/WebSocket API；Open WebUI 通过 Docker 私网访问 terminal。`shell/` 为历史路线，不参与现网链路，与 `remote/` 不互相 import。
- **跨模块规则**：不得绕开 Open WebUI 直接读写其数据库；不得让壳/边缘直接连接 terminal 或执行 Codex；不得放宽 terminal 的 seccomp/只读/去 capability 边界。

## 文档链接

- 模块卡：[remote-gateway](modules/remote-gateway.md) · [runtime-stack](modules/runtime-stack.md) · [shell（历史）](modules/shell.md)
- 协作：[STATUS](../collab/STATUS.md) · [CLI-MAINTENANCE（现网事实来源）](../collab/CLI-MAINTENANCE.md) · [TODO](../collab/TODO.md) · [REVIEW](../collab/REVIEW.md) · [DECISIONS](../collab/DECISIONS.md)
- 需求与验收：[`docs/ISSUES.md`](../ISSUES.md) · [`ACCEPTANCE.md`](../../ACCEPTANCE.md) · [`HANDOFF.md`](../../HANDOFF.md)
- 手册：[`docs/CODEX_DOUBAO_COLLAB_HANDBOOK.md`](../CODEX_DOUBAO_COLLAB_HANDBOOK.md) · [`shell/README.md`](../../shell/README.md)（历史）· [`remote/README.md`](../../remote/README.md)

## 维护约定

接口、路由、环境变量、数据位置、目录结构或测试基线变化时，修改者在同一任务内更新本表与对应模块卡；状态快照由 `STATUS.md` 维护，本文件不记录每日进度。现网事实以 `CLI-MAINTENANCE.md` 为准。
