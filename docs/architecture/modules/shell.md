# 模块：shell（薄前端壳）

- **状态**：active（离线基线已通过，未与真实 Open WebUI 联调）
- **Owner**：设计/评审由负责人或主控 Agent；实现可由任一接手 Agent 维护
- **最近更新**：2026-12-25 / `062ed8a`

## 职责与非目标

- **负责**：用户名 + 简单密码注册/登录；每设备一次、永不过期的会话 Cookie；把每个用户名映射为一个独立 Open WebUI 用户（`role=user`）；读取当前用户的 Open WebUI 会话列表；提供移动端友好的极简静态页面。
- **不负责**：修改 Open WebUI 源码/数据库；发送消息与流式回复；模型选择与思考强度；思考折叠、文件卡片、额度条、Codex 页面、云/本地切换；公网暴露与 MFA（属 `remote-gateway`）。

## 文件与入口

- 入口：`python -m owu_shell`（读取 `owu_shell/config.py` 的环境变量）
- 核心文件：`shell/owu_shell/app.py`（aiohttp 路由与 cookie）、`store.py`（SQLite 用户/会话与 PBKDF2）、`upstream.py`（Open WebUI 客户端与上游密码派生）、`config.py`
- 静态页：`shell/static/index.html`、`app.js`、`style.css`
- 测试：`shell/tests/fake_openwebui.py`（假上游）、`test_auth_and_chats.py`
- 依赖：`shell/requirements.txt`（`aiohttp==3.14.5`）

## 对外接口（契约）

- `GET /`：登录/注册 + 会话列表页（CSP 限制；无客户化问候语）
- `GET /assets/{app.js|style.css}`：静态资源
- `POST /api/register`：JSON `{username, password}`；用户名 `^[\w.-]{2,32}$`（Unicode）、密码 4–128 位；成功返回 `201 {"username": ...}` 并设置会话 Cookie；重复用户名 409，上游不可用 502
- `POST /api/login`：JSON `{username, password}`；成功 `200 {"username": ...}` 并设 Cookie；失败 401
- `POST /api/logout`：删除服务端会话并清除 Cookie；返回 `200 {"ok": true}`
- `GET /api/me`：已登录返回 `200 {"username": ...}` 并续期 Cookie；未登录 401
- `GET /api/chats`：已登录返回 `200 {"chats": [...]}`（上游会话列表）；未登录 401；上游不可用 502
- 会话 Cookie：名 `owu_shell_session`；`HttpOnly`、`SameSite=Lax`、`Path=/`、`Max-Age=10 年`，每次已登录请求续期；服务端 `sessions` 表无过期时间，退出才失效。
- 配置项（不写值）：`OWU_SHELL_UPSTREAM`、`OWU_SHELL_LISTEN_HOST`、`OWU_SHELL_LISTEN_PORT`、`OWU_SHELL_DATA_DIR`、`OWU_SHELL_ADMIN_EMAIL`、`OWU_SHELL_ADMIN_PASSWORD_FILE`、`OWU_SHELL_ADMIN_PASSWORD`、`OWU_SHELL_COOKIE_SECURE`、`OWU_SHELL_UPSTREAM_TIMEOUT`。默认值见 `shell/owu_shell/config.py`。

## 内部结构

- 浏览器 → aiohttp 路由 → `Store`（本地 SQLite）校验 shell 会话 → `UpstreamClient` 以管理员凭据登录 Open WebUI 并创建用户/按用户取列表。
- 上游用户邮箱为 `u-<uuid16>@owu.local`，上游密码由本地 `secret.key` + 邮箱 HMAC 派生，不存明文；上游 token 只存于服务端内存。
- 依赖：`aiohttp`、标准库 `sqlite3`/`hashlib`；被依赖：无。

## 约束与安全边界

- 不修改 `compose.yaml`、Open WebUI 数据卷或其数据库；只走 Open WebUI HTTP API。
- 默认只监听 `127.0.0.1:18081`；公网访问须经 `remote/` 网关或前置认证。
- `secret.key`、`shell.db`、管理员密码、上游 token 不得提交或输出；日志不打印凭据。
- 用户名比较经 `normalize_username` 规范化；同一用户名跨设备复用同一 Open WebUI 用户，不同用户名互相隔离。

## 测试与验证

- 命令（Windows 本地，仓库内已建 venv）：在 `shell/` 下运行 `..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v`
- 当前基线：2026-12-25，5 项通过（注册、永久 Cookie 与重启后保持、重复用户名/错密码/登录、未登录与退出、静态页无反客户化装饰）。
- 仅真实环境可验：真实 Open WebUI 0.14.3 的 `/api/v1/auths/signin`、`/api/v1/auths/add`、`/api/v1/chats/list` 响应结构；真实浏览器 Cookie；WSL 内运行。

## 已知风险与未决问题

- 真实 Open WebUI 联调尚未完成（本机 Open WebUI 关机后云主机不可达；需在本地服务可用时补验）。
- 注册流程“先建上游用户，再写本地 SQLite”不是分布式事务；本地写失败会留下孤儿上游用户，当前自用规模接受，需在 README 风险中保留说明。
- 仅做会话列表只读展示；会话详情、发消息、流式等见 `docs/collab/tasks/T-002.md` 及后续 issue。