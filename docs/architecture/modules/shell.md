# 模块：shell（薄前端壳）

- **状态**：active（T-002 离线测试通过 27 项，未与真实 Open WebUI 联调）
- **Owner**：设计/评审由负责人或主控 Agent；实现可由任一接手 Agent 维护
- **最近更新**：2026-12-25 / T-002 离线实现与独立审查加固（R-001～R-006）

## 职责与非目标

- **负责**：用户名 + 简单密码注册/登录；每设备一次、永不过期的会话 Cookie；把每个用户名映射为一个独立 Open WebUI 用户（`role=user`）；读取当前用户的 Open WebUI 会话列表与只读会话详情；提供移动端友好的极简静态页面。
- **不负责**：修改 Open WebUI 源码/数据库；发送消息与流式回复；模型选择与思考强度；思考折叠、文件卡片、额度条、Codex 页面、云/本地切换；公网暴露与 MFA（属 `remote-gateway`）。

## 文件与入口

- 入口：`python -m owu_shell`（读取 `owu_shell/config.py` 的环境变量）
- 核心文件：`shell/owu_shell/app.py`（aiohttp 路由与 cookie）、`store.py`（SQLite 用户/会话与 PBKDF2）、`upstream.py`（Open WebUI 客户端、上游密码派生、会话详情规范化）、`config.py`
- 静态页：`shell/static/index.html`、`app.js`、`style.css`
- 测试：`shell/tests/fake_openwebui.py`（假上游）、`test_auth_and_chats.py`、`test_chat_detail.py`
- 依赖：`shell/requirements.txt`（`aiohttp==3.14.5`）

## 对外接口（契约）

- `GET /`：登录/注册 + 会话列表页 + 只读会话视图（CSP 限制；无客户化问候语）
- `GET /assets/{app.js|style.css}`：静态资源
- `POST /api/register`：JSON `{username, password}`；用户名 `^[\w.-]{2,32}$`（Unicode）、密码 4–128 位；成功返回 `201 {"username": ...}` 并设置会话 Cookie；重复用户名 409，上游不可用/本地保存失败/会话创建失败 502（本地已保存但建会话失败时提示直接用密码登录，不伪装成 201）
- `POST /api/login`：JSON `{username, password}`；成功 `200 {"username": ...}` 并设 Cookie；失败 401；畸形或非对象 JSON 400
- `POST /api/logout`：删除服务端会话并清除 Cookie；返回 `200 {"ok": true}`
- `GET /api/me`：已登录返回 `200 {"username": ...}` 并续期 Cookie；未登录 401
- `GET /api/chats`：已登录返回 `200 {"chats": [...]}`（上游会话列表）；未登录 401；上游不可用或上游用户登录失效 502
- `GET /api/chats/{chat_id}`：已登录返回 `200 {"chat": {"id", "title", "messages": [{"id","role","content"}]}}`；未登录 401；不存在/不属于当前用户/非法 id/归属字段缺失统一 404；上游不可用或上游用户登录失效 502。始终用当前用户上游 token，不用管理员 token；归属只认顶层或 `chat` 内 `user_id`，缺失或不符 fail-closed。有 `history.currentId` 分支时按当前分支恢复顺序，仅当所有链外消息都能沿父链回到当前链才信任该链；断链/环/缺父/无 id 回退上游顺序，避免静默丢消息。
- 前端会话定位：`#chat=<chat_id>`；刷新后仍打开同一会话；切换或返回时用 `AbortController` + 请求序号忽略旧响应。
- 会话 Cookie：名 `owu_shell_session`；`HttpOnly`、`SameSite=Lax`、`Path=/`、`Max-Age=10 年`，每次已登录请求续期；服务端 `sessions` 表无过期时间，退出才失效。
- 配置项（不写值）：`OWU_SHELL_UPSTREAM`、`OWU_SHELL_LISTEN_HOST`、`OWU_SHELL_LISTEN_PORT`、`OWU_SHELL_DATA_DIR`、`OWU_SHELL_ADMIN_EMAIL`、`OWU_SHELL_ADMIN_PASSWORD_FILE`、`OWU_SHELL_ADMIN_PASSWORD`、`OWU_SHELL_COOKIE_SECURE`、`OWU_SHELL_UPSTREAM_TIMEOUT`。默认值见 `shell/owu_shell/config.py`。

## 内部结构

- 浏览器 → aiohttp 路由 → `Store`（本地 SQLite）校验 shell 会话 → `UpstreamClient` 以管理员凭据仅做上游用户创建；列表与详情均按当前用户登录上游读取。
- 新注册上游邮箱由 `secret.key` + 规范化用户名 HMAC 派生（`u-<hmac16>@owu.local`）；已有 `shell.db` 中的旧随机邮箱保持不变。上游密码由 `secret.key` + 邮箱 HMAC 派生，不存明文；上游 token 只存于服务端内存。
- 注册时上游邮箱冲突仅对 409 或明确表示邮箱已存在的 400 尝试用派生密码登录恢复，且要求恢复出的角色为 `user`；其余 400/校验错误直接失败。`insert_user` 成功但 `create_session` 失败时返回 502 提示直接登录。
- 详情归属校验：`_chat_owner` 读取顶层 `user_id`，缺失时读取 `chat.user_id`；二者皆缺失或不等于当前上游用户 id 一律 404。
- 依赖：`aiohttp`、标准库 `sqlite3`/`hashlib`；被依赖：无。

## 约束与安全边界

- 不修改 `compose.yaml`、Open WebUI 数据卷或其数据库；只走 Open WebUI HTTP API。
- 默认只监听 `127.0.0.1:18081`；公网访问须经 `remote/` 网关或前置认证。
- `secret.key`、`shell.db`、管理员密码、上游 token 不得提交或输出；日志不打印凭据。
- 用户名比较经 `normalize_username` 规范化；同一用户名跨设备复用同一 Open WebUI 用户，不同用户名互相隔离。
- 注册锁只覆盖单进程；多进程/多实例部署前需重新评估并发注册。上游建用户与本地 SQLite 写入仍非分布式事务，通过确定性邮箱 + 冲突时登录恢复来避免同名重试产生重复上游用户。**已知风险**：若手工删除本地 `users` 行而上游用户仍在，同名新注册会沿确定性邮箱恢复并继承旧上游会话；删本地库前须同时处理上游用户。
- 环境差异：`requirements.txt` 锁定 `aiohttp==3.14.5`，云主机系统 Python 实测为 3.11.13；未改锁定文件，本地真机跑测试前需确认 venv 版本。

## 测试与验证

- 命令（云主机，无真实上游）：在 `shell/` 下 `python3 -B -m unittest discover -s tests -v`
- 当前基线：2026-12-25，**27 项通过**（Python 3.12.11，aiohttp 3.11.13；离线 mock；登录/隔离 11 项 + 详情/规范化 16 项）。覆盖注册/登录/永久 Cookie/双设备共享/并发同名/本地失败重试/会话创建失败提示/上游登录失败不回退管理员/畸形 JSON/只读会话详情/当前分支排序/归属 fail-closed/跨用户 404/断链成环回退/畸形载荷容错/上游 502/静态页。另 `node --check shell/static/app.js` 通过；独立对抗脚本 69/69、补充探针 14/14 PASS。
- 仅真实环境可验：真实 Open WebUI 0.14.3 的 `/api/v1/auths/signin`、`/api/v1/auths/add`、`/api/v1/chats/list`、`/api/v1/chats/{id}` 响应结构与权限行为；真实浏览器 Cookie、Hash 刷新和快速切换竞态；WSL 内部署与网关接入。清单见 `docs/collab/T-002-REAL-INTEGRATION.md`。

## 已知风险与未决问题

- 真实 Open WebUI 联调尚未完成（本机 Open WebUI 关机后云主机不可达；需在本地服务可用时补验）。若 `chat.messages`/`chat.history` 实际结构与预期不符，按 D-006 留脱敏样例并暂停相关部分。
- 真实 `auths/add` 冲突响应下能否用派生密码登录恢复已有上游用户，尚未在真实 Open WebUI 验证；若真实返回 400 但详情不含已存在语义，恢复不会触发，需真机后更新映射。
- 上游对非法 chat id 返回 400/422 时当前归 502，待真机确认是否改归 404。
- 发送消息/流式、文件卡片、思考折叠、额度条、Codex 页面见 `docs/collab/tasks/` 与后续 issue。