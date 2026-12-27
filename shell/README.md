# shell/：OwuMobile 薄前端壳

自用薄前端 + 小后端代理，给 OwuMobile 提供手机友好的入口。**不改 Open WebUI 源码、数据库结构或镜像**；只通过 Open WebUI HTTP API 工作（方案 A）。

## 当前能力（2026-12-26）

- 用户名 + 密码注册/登录（每设备一次、永不过期）；每个用户名映射独立 Open WebUI 用户，会话列表/详情/文件/流式聊天按用户隔离（归属 fail-closed 404）。
- 聊天视图：新建对话、发送消息（SSE 流式）、停止、状态/重连（不自动重发）、消息复制/编辑/删除；思考折叠（仅展示模型实际返回的 summary）；文件卡片（上传附件 / 生成文件区分）；顶部 5h/7d 额度双横条（仅机主可见，失败显示 `--`）；精简设置；独立 Codex 页面（本地/云电脑目标、工作目录、任务、状态/输出/变更/停止）；状态红绿灯页（18 项自检、修复指引、日志、重新检测、导出脱敏报告）。
- 模型选择器只保留「模型单选 + 思考强度」；无问候语/建议卡、无点赞点踩、无升级提示。
- 凭据保险箱（OWU-013）：`owu_shell/vault.py` + `scripts/owu-vault.py` 独立模块（scrypt + HMAC-CTR + encrypt-then-MAC）；**未替换现有登录**，登录合并方案待用户确认。
- 诊断（OWU-014）：`owu_shell/diagnostics.py` + `logutil.py` + `scripts/doctor.py`（一键体检、脱敏日志、导出报告）。

> ⚠️ **真机阻塞**：Open WebUI 0.14.3 对未登记连接器基础模型仅 admin 可调用（`check_model_access` → `Model not found`），映射普通用户 token 调 `/api/chat/completions` 被上游 400/403 拒绝（薄壳已快速 fail-closed）。发送/流式/保存/停止的真机回环待用户拍板访问控制路径（见 `docs/ISSUES.md` 末节与 `work/api-contract.md` §3.2）。离线假上游与前端 mock e2e 已覆盖。

## 方案与边界

- **方案 A**：外层薄前端 + 小后端代理；每个用户名创建一个独立 Open WebUI 用户（`role=user`），会话/记忆由 Open WebUI 原生 `user_id` 隔离。
- **登录**：用户名 + 密码（4–128 位）；不做邮箱、验证码、找回密码、二次验证。密码只存 PBKDF2 哈希。
- **永不掉线**：`sessions` 表无过期时间；Cookie `HttpOnly`、`SameSite=Lax`、`Max-Age=10 年`，每次已登录访问续期。
- **密码不进浏览器**：上游用户密码由 `secret.key` + 邮箱派生，不存明文；上游 token 只留服务端内存；`/api/quota` 只读 `~/.codex/auth.json`（`OWU_SHELL_CODEX_AUTH_PATH` 可覆盖），不刷新不改写不返回 token。
- **受众**：`/api/quota`、`/api/status/check|report|logs/*`、`/api/codex/*` 仅机主可用；机主只认显式配置 `OWU_SHELL_OWNER_USERNAME` 且已存在的账号，未配置/无效时拒绝专属操作，不回退最早注册用户；预设但尚未创建的机主名拒绝新注册（403），需先创建机主账号再配置。普通登录用户 `GET /api/status` 仅见脱敏基础可用性摘要。
- **边界**：默认只监听 `127.0.0.1:18081`，不直接裸露公网；公网访问走 `remote/` 网关或前置认证。

## 文件

- `owu_shell/app.py`：aiohttp 路由于静态页服务（`/`、`/assets/{app.js|style.css}`、`/api/register|login|logout|me`、`/api/chats`、`/api/chats/{id}`、`/api/models`、`/api/chats`[POST]、`/api/chats/{id}/messages`、`/api/chats/{id}/messages/{message_id}`[POST 编辑 / DELETE]、`/api/chats/{id}/stop`、`/api/chats/{id}/status`、`/api/files`、`/api/files/{id}`、`/api/quota`、`/api/codex/*`、`/api/status*`）
- `owu_shell/upstream.py`：Open WebUI 客户端（管理员登录/创建用户/模型目录/机器登记/文件/建会话/流式完成/保存/取消/归一化）
- `owu_shell/store.py`：SQLite 用户/会话存储、PBKDF2、`secret.key`、机主判定
- `owu_shell/config.py`：环境变量读取
- `owu_shell/quota.py`：只读 Codex 额度
- `owu_shell/codex.py`：Codex 目标探测与会话（终端不可达时诚实 503）
- `owu_shell/diagnostics.py` + `logutil.py` + `status_adapter.py`：18 项状态自检、脱敏日志、状态路由适配（`work/diagnostics-schema.md`）
- `owu_shell/vault.py`：凭据保险箱模块（`work/vault-design.md`）
- `owu_shell/redact.py`：统一脱敏
- `static/`：`index.html` / `app.js` / `style.css`（单页 hash：`#chat=<id>`、`#codex`、`#status`、`#settings`）
- `tests/`：`fake_openwebui.py`、既有 `test_auth_and_chats.py` / `test_chat_detail.py`，新增 `test_models.py`、`test_messages.py`、`test_files.py`、`test_quota.py`、`test_codex.py`、`test_status.py`、`test_vault.py`、`test_diagnostics.py`、`test_static_ui.py`、`e2e/`（Playwright headless + mock server）
- 脚本：`scripts/doctor.py`（+`doctor.ps1`）一键体检；`scripts/owu-vault.py` 凭据保险箱 CLI

数据目录默认 `.local/shell/`（gitignore），含 `shell.db`、`secret.key`、可选 `vault.enc`、`logs/`，不要提交。

## 环境变量

| 变量 | 默认 | 含义 |
|---|---|---|
| `OWU_SHELL_UPSTREAM` | `http://127.0.0.1:18080` | Open WebUI 地址 |
| `OWU_SHELL_LISTEN_HOST` | `127.0.0.1` | 薄壳监听地址 |
| `OWU_SHELL_LISTEN_PORT` | `18081` | 薄壳监听端口 |
| `OWU_SHELL_DATA_DIR` | 仓库 `.local/shell` | SQLite / secret.key / logs / vault 目录 |
| `OWU_SHELL_ADMIN_EMAIL` | `<your-native-admin-email>` | Open WebUI 管理员邮箱 |
| `OWU_SHELL_ADMIN_PASSWORD_FILE` | 无 | 读取 Open WebUI 管理员密码的文件（推荐） |
| `OWU_SHELL_ADMIN_PASSWORD` | 无 | 仅测试用管理员密码（生产请用文件） |
| `OWU_SHELL_UPSTREAM_TIMEOUT` | `20` | 上游超时秒数 |
| `OWU_SHELL_COOKIE_SECURE` | `false` | 经 HTTPS 入口访问时设为 `true` |
| `OWU_SHELL_OWNER_USERNAME` | 无（必须显式配置） | 机主用户名；未配置/不存在时所有机主专属操作 403，不回退最早用户；账号需先创建再配置 |
| `OWU_SHELL_CODEX_AUTH_PATH` | `~/.codex/auth.json` | 只读 Codex 登录文件路径（额度） |
| `OWU_SHELL_QUOTA_URL` | `https://chatgpt.com/backend-api/wham/usage` | 额度接口（非公开，失败降级） |

## 运行与检查

依赖：Python 3.10+，`aiohttp==3.14.5`（`requirements.txt`）。

```powershell
# 在仓库根目录
python -m venv .local\shell-venv
.\.local\shell-venv\Scripts\python.exe -m pip install -r shell\requirements.txt

# 离线全量测试（预期：Ran 116 tests ... OK）
cd shell
..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v

# 前端 e2e（mock 后端，Playwright headless，30 秒级）
node shell\tests\e2e\run.mjs

# 一键体检（只读）
..\.local\shell-venv\Scripts\python.exe scripts\doctor.py
```

启动薄壳（管理员密码只从文件读取，不打印）：

```powershell
cd shell
$env:OWU_SHELL_ADMIN_PASSWORD_FILE = "<本机/WSL 管理员密码文件路径>"
..\.local\shell-venv\Scripts\python.exe -m owu_shell
# 浏览器打开 http://127.0.0.1:18081
```

## 验收状态（2026-12-26）

- 离线：`shell/` 全量 **116 项 OK**；`node --check shell/static/app.js` 通过；Playwright e2e **39/39 PASS**（`shell/tests/e2e/run.mjs`，mock 后端，无真人点击；截图在 `work/e2e/`）。
- 真机（生产 Open WebUI 0.14.3，临时 data/端口）：认证/隔离/401/403/404、模型目录 9 条含档位、额度机主 200/非机主 403、Codex targets、状态自检 18 项通过；证据 `work/probe-real/`。
- 真机 blocked：`POST /api/chats/{id}/messages` 因上游模型访问控制（普通用户无权使用未登记连接器模型）被拒；流后保存/停止/附件/编辑删除真机回环待用户定案后补测。契约 `work/api-contract.md` 仍为 v0.1 草案。
- 云电脑节点未部署（`disabled`）；Open Terminal API 仅 compose 私网，宿主机不可直连，Codex 会话执行 503 blocked。

## 任务卡

- [`docs/collab/tasks/T-001.md`](../docs/collab/tasks/T-001.md)（最小路径，done）
- [`docs/collab/tasks/T-002.md`](../docs/collab/tasks/T-002.md)（只读会话页，真机认证/隔离闭环）
- [`docs/collab/tasks/T-003.md`](../docs/collab/tasks/T-003.md)（发送与持久化，离线完成 / 真机 blocked）
- [`docs/collab/tasks/T-004.md`](../docs/collab/tasks/T-004.md)（流式、停止与重连，离线完成 / 真机 blocked）
- [`docs/collab/tasks/T-005.md`](../docs/collab/tasks/T-005.md)（聊天视图 + 自用 UI，review）
- [`docs/collab/tasks/T-006.md`](../docs/collab/tasks/T-006.md)（Codex 页面，blocked：终端仅私网/云节点未部署）
- [`docs/collab/tasks/T-007.md`](../docs/collab/tasks/T-007.md)（凭据保险箱，review：登录合并待用户确认）
- [`docs/collab/tasks/T-008.md`](../docs/collab/tasks/T-008.md)（状态自检与红绿灯，review）
- 模块卡：[`docs/architecture/modules/shell.md`](../docs/architecture/modules/shell.md)；过程证据在 `work/`（已 gitignore）。