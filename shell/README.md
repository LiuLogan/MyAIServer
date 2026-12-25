# shell/：OwuMobile 薄前端壳（第一阶段）

自用薄前端 + 小后端代理，给 OwuMobile 提供手机友好的入口。**不改 Open WebUI 源码、数据库结构或镜像**；只通过 Open WebUI HTTP API 创建映射用户、读取当前用户的会话列表与只读会话详情。

## 目标与首个里程碑

- **背景**：当前原版 Open WebUI 面向客户，按钮和装饰多；只有一个管理员账号，所有设备共享同一套会话。
- **首个里程碑**：用户在薄壳注册/登录后，只看到自己的对话列表，并可点开只读查看历史消息。
  - 成功路径：用户名 + 密码注册；之后该设备永久保持登录；不同用户名映射到不同 Open WebUI 用户，彼此列表和会话详情隔离。
  - 必须防住的失败：重复用户名、错误密码、未登录访问、退出后旧 Cookie 重放、跨用户串列表、拿到他人会话 id 读取详情、上游用户登录失败后误用管理员 token。
  - 已做的稳定性加固：同名并发注册只创建一个上游用户；上游建用户成功但本地写库失败时返回 502，重试同名注册会复用确定性邮箱对应的上游用户；注册锁仅保护本进程内流程。
- **本阶段不做**：发送消息/流式回复、模型与思考强度、思考折叠、文件卡片、额度横条、独立 Codex 页面、云/本地切换、精简设置。对应后续 issue #2–#11。

## 已定方案（2026-12-25）

- **方案 A**：外层薄前端 + 小后端代理；每个用户名创建一个独立的 Open WebUI 用户（`role=user`），会话/记忆由 Open WebUI 原生 `user_id` 隔离。
- **登录**：用户名 + 密码（4–128 位）；不做邮箱、验证码、找回密码、二次验证。密码只存 PBKDF2 哈希。
- **永不掉线**：服务端 `sessions` 表没有过期时间；Cookie 为 `HttpOnly`、`SameSite=Lax`、`Max-Age=10 年`，每次已登录访问都会续期。只有主动退出或清 Cookie 才需再输密码。
- **密码不进浏览器**：Open WebUI 用户密码由本地 `secret.key` + 邮箱派生，不存明文；Open WebUI 的管理员 token 和用户 token 只留在服务端内存。
- **边界**：默认只监听 `127.0.0.1:18081`，不直接裸露公网；公网访问仍走现有 `remote/` 网关或其他前置认证。

## 文件

- `owu_shell/app.py`：aiohttp 路由于静态页服务（`/`、`/api/register`、`/api/login`、`/api/logout`、`/api/me`、`/api/chats`、`/api/chats/{chat_id}`）
- `owu_shell/upstream.py`：Open WebUI 客户端（管理员登录、创建用户、按用户读取会话列表/详情、消息顺序规范化）
- `owu_shell/store.py`：SQLite 用户/会话存储、PBKDF2 密码哈希、`secret.key` 管理
- `owu_shell/config.py`：环境变量读取
- `static/`：极简移动端页面（登录/注册 + 我的对话列表 + 只读会话详情；`#chat=<chat_id>` 记录当前会话）
- `tests/fake_openwebui.py`：测试用假 Open WebUI（含按用户校验归属的详情接口）
- `tests/test_auth_and_chats.py`：登录、注册、列表隔离与并发/重试回归测试
- `tests/test_chat_detail.py`：只读会话详情、归属 fail-closed、分支/断链/环/畸形载荷容错与静态页测试

数据目录默认是仓库下 `.local/shell/`（已被 `.gitignore` 忽略），包含 `shell.db` 与 `secret.key`，不要提交。

## 环境变量

| 变量 | 默认 | 含义 |
|---|---|---|
| `OWU_SHELL_UPSTREAM` | `http://127.0.0.1:18080` | Open WebUI 地址 |
| `OWU_SHELL_LISTEN_HOST` | `127.0.0.1` | 薄壳监听地址 |
| `OWU_SHELL_LISTEN_PORT` | `18081` | 薄壳监听端口 |
| `OWU_SHELL_DATA_DIR` | 仓库 `.local/shell` | SQLite 与 `secret.key` 目录 |
| `OWU_SHELL_ADMIN_EMAIL` | `admin@owu-mobile.local` | Open WebUI 管理员邮箱 |
| `OWU_SHELL_ADMIN_PASSWORD_FILE` | 无 | 读取 Open WebUI 管理员密码的文件（推荐） |
| `OWU_SHELL_ADMIN_PASSWORD` | 无 | 仅测试用管理员密码（生产请用文件） |
| `OWU_SHELL_COOKIE_SECURE` | `false` | 经 HTTPS 入口访问时设为 `true` |

## 运行与检查

依赖：Python 3.10+，`aiohttp==3.14.5`（见 `requirements.txt`）。云主机系统 Python 实测为 aiohttp 3.11.13，未改锁定文件；本地 Windows venv 使用锁定的 3.14.5。

```powershell
# 在仓库根目录
python -m venv .local\shell-venv
.\.local\shell-venv\Scripts\python.exe -m pip install -r shell\requirements.txt

# 运行离线测试（预期：Ran 27 tests ... OK）
cd shell
..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v
```

连接真实 Open WebUI 启动（先设置管理员密码文件路径；不要把密码打印到终端或写进仓库）：

```powershell
cd shell
$env:OWU_SHELL_ADMIN_PASSWORD_FILE = "<wsl 或本机管理员密码文件路径>"
..\.local\shell-venv\Scripts\python.exe -m owu_shell
# 浏览器打开 http://127.0.0.1:18081
```

## 只读会话详情接口（T-002 已实现，待真实上游联调）

- `GET /api/chats/{chat_id}`：需要有效的 `owu_shell_session` Cookie；使用当前用户名对应的 Open WebUI 用户 token 调 `GET /api/v1/chats/{chat_id}`，不使用管理员 token。
  - `200`：`{"chat": {"id", "title", "messages": [{"id", "role", "content"}]}}`。若上游返回 `chat.history.currentId` 分支，按当前分支从根到叶排序；若父链断开、成环、缺 `parentId` 或存在无 id 消息，回退到上游原顺序，不丢消息。
  - `401`：未登录；`404`：会话不存在、不属于当前用户、顶层/`chat` 内 `user_id` 缺失或不符，或 id 格式非法（统一不区分）；`502`：上游不可用或上游用户登录失效。
- 前端：点击列表项进入只读视图并更新地址为 `#chat=<chat_id>`，刷新后仍停留在同一会话；提供“返回列表”。切换会话或返回时中止旧请求并用请求序号忽略过期响应；没有发送输入框。
- 上游用户邮箱由 `secret.key` + 规范化用户名 HMAC 派生（`u-<hmac16>@owu.local`），使“上游创建成功但本地保存失败”后的同名重试复用同一上游用户；已有 `shell.db` 中旧随机邮箱不受影响。仅当上游返回 409，或 400 且详情明确表示邮箱已存在时，才用派生密码登录恢复，并要求恢复用户 `role=user`；其余 400/校验错误直接失败。若手工删掉本地 `users` 行而上游用户仍在，同名新注册会沿派生密码恢复并继承旧上游会话——这是当前自用方案的已知风险，删本地库前须同时处理上游用户。
- 注册时上游用户已创建但本地 `create_session` 写库失败，返回 502“注册已保存，请直接登录”，不把半成功伪装成 201。

## 当前验证状态

- **已验证（2026-12-25，云主机离线 mock）**：Python 3.12.11 + aiohttp 3.11.13 在 `shell/` 运行 `python3 -m unittest discover -s tests -v` → **27 项通过**（登录/隔离 11 项 + 详情/规范化 16 项）。覆盖注册、永久 Cookie、重启后会话保持、跨用户列表隔离、双设备同名共享列表、并发同名注册、本地保存失败后重试、会话创建失败提示直接登录、上游登录失败不回退管理员、畸形/非对象 JSON、只读会话详情与当前分支排序、跨用户 404（含上游 200 返回他人 `user_id` 时 shell 层仍拒绝）、上游无 `user_id` fail-closed、空会话、上游 502/超时、非法 id、断链/环/缺父/缺 id 回退、畸形载荷不崩溃、静态页检查。另跑 `node --check shell/static/app.js` 与独立对抗脚本 69/69、补充探针 14/14。
- **未验证**：真实 Open WebUI 0.14.3 的 `/api/v1/auths/signin`、`/api/v1/auths/add`、`/api/v1/chats/list`、`/api/v1/chats/{id}` 响应结构与真实浏览器行为（尤其是 `chat.messages`/`chat.history` 实际字段与分支顺序、`user_id` 层级、`/auths/add` 冲突状态码与详情）；真实浏览器快速切换的前端竞态；WSL 内部署与网关接入。真机清单见 [`docs/collab/T-002-REAL-INTEGRATION.md`](../docs/collab/T-002-REAL-INTEGRATION.md)。

## 任务卡

- [`docs/collab/tasks/T-001.md`](../docs/collab/tasks/T-001.md)（最小路径基线）
- [`docs/collab/tasks/T-002.md`](../docs/collab/tasks/T-002.md)（只读会话页，当前状态 `review`：离线通过，待真实上游联调）
- [`docs/collab/tasks/T-003.md`](../docs/collab/tasks/T-003.md)（发送与持久化，`todo` 草案，待 T-002 真机验收后立项）
- [`docs/collab/tasks/T-004.md`](../docs/collab/tasks/T-004.md)（流式、停止与重连，`todo` 草案，依赖 T-003）
- 模块卡：[`docs/architecture/modules/shell.md`](../docs/architecture/modules/shell.md)