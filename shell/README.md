# shell/：OwuMobile 薄前端壳（第一阶段）

自用薄前端 + 小后端代理，给 OwuMobile 提供手机友好的入口。**不改 Open WebUI 源码、数据库结构或镜像**；只通过 Open WebUI HTTP API 创建映射用户、读取会话。

## 目标与首个里程碑

- **背景**：当前原版 Open WebUI 面向客户，按钮和装饰多；只有一个管理员账号，所有设备共享同一套会话。
- **首个里程碑**：用户在薄壳注册/登录后，只看到自己的对话列表。
  - 成功路径：用户名 + 密码注册；之后该设备永久保持登录；不同用户名映射到不同 Open WebUI 用户，彼此列表隔离。
  - 必须防住的失败：重复用户名、错误密码、未登录访问、退出后旧 Cookie 重放、跨用户串列表。
- **本阶段不做**：发送消息/流式回复、模型与思考强度、思考折叠、文件卡片、额度横条、独立 Codex 页面、云/本地切换、精简设置。对应后续 issue #2–#11。

## 已定方案（2026-12-25）

- **方案 A**：外层薄前端 + 小后端代理；每个用户名创建一个独立的 Open WebUI 用户（`role=user`），会话/记忆由 Open WebUI 原生 `user_id` 隔离。
- **登录**：用户名 + 密码（4–128 位）；不做邮箱、验证码、找回密码、二次验证。密码只存 PBKDF2 哈希。
- **永不掉线**：服务端 `sessions` 表没有过期时间；Cookie 为 `HttpOnly`、`SameSite=Lax`、`Max-Age=10 年`，每次已登录访问都会续期。只有主动退出或清 Cookie 才需再输密码。
- **密码不进浏览器**：Open WebUI 用户密码由本地 `secret.key` + 邮箱派生，不存明文；Open WebUI 的管理员 token 和用户 token 只留在服务端内存。
- **边界**：默认只监听 `127.0.0.1:18081`，不直接裸露公网；公网访问仍走现有 `remote/` 网关或其他前置认证。

## 文件

- `owu_shell/app.py`：aiohttp 路由于静态页服务（`/`、`/api/register`、`/api/login`、`/api/logout`、`/api/me`、`/api/chats`）
- `owu_shell/upstream.py`：Open WebUI 客户端（管理员登录、创建用户、按用户读取会话列表）
- `owu_shell/store.py`：SQLite 用户/会话存储、PBKDF2 密码哈希、`secret.key` 管理
- `owu_shell/config.py`：环境变量读取
- `static/`：极简移动端页面（登录/注册 + 我的对话列表）
- `tests/fake_openwebui.py`：测试用假 Open WebUI
- `tests/test_auth_and_chats.py`：离线集成测试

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

依赖：Python 3.10+，`aiohttp==3.14.5`（见 `requirements.txt`）。

```powershell
# 在仓库根目录
python -m venv .local\shell-venv
.\.local\shell-venv\Scripts\python.exe -m pip install -r shell\requirements.txt

# 运行离线测试（预期：Ran 5 tests ... OK）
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

## 当前验证状态

- **已验证（2026-12-25）**：`python -m unittest discover -s tests -v`，5 项通过。覆盖注册、永久 Cookie、重启后会话保持、不同用户列表隔离、重复注册、错误密码、未登录、退出后失效、静态页无反应用户偏好检查。
- **未验证**：真实 Open WebUI 0.14.3 的 `/api/v1/auths/signin`、`/api/v1/auths/add`、`/api/v1/chats/list` 联调；真实浏览器 Cookie 行为；WSL 内部署。

## 下一项可接手工作：T-002 薄壳只读会话页

任务卡见 [`docs/collab/tasks/T-002.md`](../docs/collab/tasks/T-002.md)（模块卡：[`docs/architecture/modules/shell.md`](../docs/architecture/modules/shell.md)）。

- **结果**：用户点击“我的对话”中的一项，进入该会话只读视图，显示历史消息；刷新后仍停留在该会话；只能读取当前用户名自己的会话。
- **起点**：`shell/owu_shell/app.py`（会话列表路由与静态页）、`shell/static/app.js`（列表渲染）、`shell/tests/fake_openwebui.py`（需要增加 `GET /api/v1/chats/{id}` 假响应）。
- **边界**：不改 Open WebUI 源码/数据库；不改 #12 的登录规则；不顺手实现消息发送、思考折叠或文件卡片；访问他人会话 id 必须被拒绝。
- **验收**：在 `shell/tests/` 增加用例，证明用户 A 能打开自己的会话、打开用户 B 的会话 id 返回 404/403 或被拒绝；运行 `python -m unittest discover -s tests -v` 全部通过。
- **交回**：报告改动文件、测试结果、真实 Open WebUI 尚未验证项；如发现上游返回结构或错误码与预期不符，先停下回报并附最小样例。