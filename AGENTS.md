# AGENTS.md · OwuMobile AI 接手入口

> ## 现网入口与事实来源（2026-12-27 核对，先读）
>
> **现网真实拓扑（唯一事实来源：[`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md)，尤其第 1、2、3、4、8 节）**：
>
> ```
> 浏览器
>   └─ HTTPS https://<your-host>.<your-tailnet>.ts.net（Tailscale Funnel，WSL tailscaled:443）
>       └─ 127.0.0.1:18443 owu-remote-gateway.service（邀请码模式；代码 remote/gateway/owu_remote/）
>           └─ 127.0.0.1:18089 localgpt-ui.service 边缘服务（work/fork/edge/serve.py）
>               ├─ 静态 /opt/localgpt-ui/current/build（LocalGPT UI / SvelteKit；发布在 /opt/localgpt-ui/releases/，最新 v0.14.3-20261227T071136Z-093d52a0）
>               └─ 反向代理
>                   └─ 127.0.0.1:18080 Open WebUI 0.14.3 容器 owu_mobile-webui-1
>                       └─ 容器网 terminal:8000 Codex CLI 容器 owu_mobile-terminal-1
> ```
>
> - 浏览器/公网入口是 **18443 邀请码网关**，不是直连 18080；`18080` 只是 Open WebUI 后端容器的回环端口。
> - **18081 / 18082 属新路线 remote-browser-lab**，与旧路线无关：禁止操作，不要在旧路线文档/方案里写成其组件。
> - 现网管理入口：`/__owu_remote/manage`（管理员 Passkey，绑定 credential prefix）；建号由 root 的 `owu-remote-provision.service`（Unix socket）提供。
> - 模型授权：9 个 `chatgpt-connect` 模型已对 `user:*` 开放 read。
> - 下文凡涉及旧“薄壳路线”（`shell/`、shell 18081、WebAuthn/Passkey 注册、fail-closed 直连等）的描述均为**历史/已过时**，不是现网入口；完整历史档案、恢复/回滚办法与维护记录见 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md)。

**维护冻结中**。本地 Codex 登录与自托管 Open WebUI 路线保留现有服务，仅维护已有功能。先读 [维护交接](docs/collab/tasks/CLI-FREEZE.md)。固定维护会话为豆包 DeepSeek V4.1 Flash `38462213448464130`，后续用 `doubao --resume 38462213448464130` 接续。旧任务池暂停，网页转发实验独立进行。

OwuMobile 是自托管的 Open WebUI 0.14.3 + Open Terminal（Codex CLI）服务（现网链路见顶部提示块）。`shell/` 是**早期薄壳方案（历史/已过时）**，已不是现网入口。维护时先核实实际入口和运行版本，以 [`docs/collab/CLI-MAINTENANCE.md`](docs/collab/CLI-MAINTENANCE.md) 为准。

完整协作细则见 [`docs/CODEX_DOUBAO_COLLAB_HANDBOOK.md`](docs/CODEX_DOUBAO_COLLAB_HANDBOOK.md)。本文件只放接手入口和不可违反的约束。

## 先读什么

按顺序读，默认不全仓库通读：

1. 本文件
2. [`docs/architecture/INDEX.md`](docs/architecture/INDEX.md)（架构地图）
3. [`docs/collab/STATUS.md`](docs/collab/STATUS.md)（当前快照）
4. [`docs/collab/TODO.md`](docs/collab/TODO.md)（任务池）
5. [`docs/collab/REVIEW.md`](docs/collab/REVIEW.md)（只看 open 项）
6. 本次任务的 `docs/collab/tasks/T-xxx.md`
7. 任务涉及的模块卡 `docs/architecture/modules/<module>.md`
8. 必要时才看对应源码与 `git diff --stat` / `git log --oneline -5`

需求与用户验收口径以 [`docs/ISSUES.md`](docs/ISSUES.md) 和 GitHub issue #1～#12 为准；机主操作见 [`HANDOFF.md`](HANDOFF.md)；逐项验收见 [`ACCEPTANCE.md`](ACCEPTANCE.md)。

## 硬约束

- **不改 Open WebUI 底层**：不修改其源码、镜像或数据库结构；`shell/`（历史/已过时，旧薄壳）只通过 Open WebUI HTTP API 工作（方案 A）。
- **登录规则**：用户名 + 简单密码（4–128 位）；每台设备只输一次，登录状态永不过期；不做邮箱、验证码、找回密码、2FA。
- **会话隔离**：每个用户名对应一个独立 Open WebUI 用户；同名跨设备共享，不同名互不可见。
- **自用 UI**：务实，不放面向客户的问候语、建议卡、点赞/点踩；模型选择器只保留模型与思考强度；设置精简。
- **安全边界**：不得打印、提交或写入日志任何密码、token、Cookie、私钥；管理员密码只从运行环境的 secret 文件读取；不绕过现网 `remote/` 网关对外暴露，不直接对公网开放 18080；不切换计费方式、不买积分、不代机主登录。（历史/已过时：旧薄壳曾默认监听 `127.0.0.1:18081`；18081/18082 现属新路线 remote-browser-lab，禁止操作。）
- **不降低隔离**：`compose.yaml` 中 terminal 的 `read_only`、`cap_drop`、seccomp、资源限制、卷与网络边界不得放宽。
- **最小改动**：只改任务卡 `files_owned` 列出的文件；未经决定不改公共接口、路由、环境变量名或目录结构；维护 AI 辅助文档不应顺手修改业务代码。

## 修改与验证

- 每个任务必须配套测试或可复现检查；验收命令写在任务卡里，并在交回报告里写实际结果。
- 未运行的测试不得写成通过；离线测试与真实 Open WebUI/真机联调必须分开写。
- 常用基线命令：
  - `shell/`（历史/已过时，旧薄壳单测）：在 `shell/` 目录运行 `..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v`（Windows）或 `python -m unittest discover -s tests -v`（Linux/macOS，需先安装 `shell/requirements.txt`）。
  - 已有脚本文档基线见 [`README.md`](README.md) 与 [`ACCEPTANCE.md`](ACCEPTANCE.md)。
- 提交使用小步 `type(scope): summary`；涉及接口、命令、配置、测试基线变化时同步更新模块卡、`INDEX.md`、`STATUS.md`。

## 何时停下并交回

遇到以下情况不要自行拍板：公共接口或目录结构需要变更、文件所有权冲突、需要真实账号/授权/付费/对外暴露、需要改 Open WebUI 底层、任务卡契约与真实环境不符、重试后仍无新证据。把最小复现、已尝试方法和待决问题写进任务卡并更新 `STATUS.md` 的阻塞项。

## 文件地图

- 架构索引：`docs/architecture/INDEX.md`；模块卡：`docs/architecture/modules/`
- 协作状态：`docs/collab/STATUS.md`、`TODO.md`、`REVIEW.md`、`DECISIONS.md`、`tasks/`
- 薄壳（历史/已过时）：`shell/`（说明见 [`shell/README.md`](shell/README.md)）
- 远程入口：`remote/`（说明见 [`remote/README.md`](remote/README.md)）
- 运行与运维：`compose.yaml`、`scripts/`、`seccomp/`、`vendor/`
- 历史验收与交接：`README.md`、`ACCEPTANCE.md`、`HANDOFF.md`、`docs/ISSUES.md`
