# 模块：shell（薄前端壳，历史路线）

> **⚠️ 历史路线记录（2026-12-27）**：本模块未接入现网，属早期薄壳方案，仅作存档参考；下文「active」「116 项通过」等均为 2026-12-26 薄壳路线口径，不代表现网。现网链路：Tailscale Funnel(443) → 18443 邀请码网关 → 18089 localgpt-ui 边缘服务 → 18080 Open WebUI → terminal:8000；`18081`/`18082` 属新路线 remote-browser-lab，**禁止操作**。事实来源：[CLI-MAINTENANCE.md](../../collab/CLI-MAINTENANCE.md)、[INDEX.md](../INDEX.md)。

- **状态**：历史（未接入生产；原文“active（2026-12-26：离线 116 项 + Playwright e2e 39/39…）”为薄壳路线记录）
- **Owner**：设计/评审由负责人或主控 Agent；实现可由任一接手 Agent 维护
- **最近更新**：2026-12-26 / OWU-001～014 全量实现（T-003～T-008）

## 职责与非目标

- **负责**：用户名 + 简单密码注册/登录；每设备一次、永不过期的会话 Cookie；每个用户名映射独立 Open WebUI 用户（`role=user`）；会话列表/详情/流式聊天/文件/模型与思考强度/额度横条/独立 Codex 页面/状态红绿灯；凭据保险箱独立模块；依赖自检与脱敏日志。
- **不负责**：修改 Open WebUI 源码/数据库结构/镜像；公网暴露与 MFA（属 `remote-gateway`）；直连 Open Terminal（仅经 WebUI 机器抽象；终端仅 compose 私网）；自动修改第三方授权。

## 文件与入口

- 入口：`python -m owu_shell`（`owu_shell/config.py` 读环境变量）
- 核心：`app.py`（aiohttp 路由与 cookie）、`upstream.py`（Open WebUI 客户端与归一化）、`store.py`（SQLite 用户/会话/机主判定）、`config.py`
- 新模块：`quota.py`（只读 Codex 额度）、`codex.py`（Codex 目标探测与会话）、`diagnostics.py` + `logutil.py` + `status_adapter.py`（18 项自检/脱敏日志/状态适配）、`vault.py`（凭据保险箱）、`redact.py`（统一脱敏）
- 静态页：`shell/static/index.html`、`app.js`、`style.css`（单页 hash：`#chat=`、`#codex`、`#status`、`#settings`）
- 测试：`shell/tests/`（fake_openwebui、既有认证/详情、models/messages/files/quota/codex/status/vault/diagnostics/static-ui、e2e/）
- 脚本：`scripts/doctor.py`（+ps1）、`scripts/owu-vault.py`
- 依赖：`shell/requirements.txt`（`aiohttp==3.14.5`）；vault 纯标准库

## 对外接口（契约，详见 `work/api-contract.md` v0.1 草案）

- 既有：`GET /`、`GET /assets/{app.js|style.css}`、`POST /api/register|login|logout`、`GET /api/me`、`GET /api/chats`、`GET /api/chats/{chat_id}`
- 模型：`GET /api/models`（服务端管理员只读拉取目录 + `/siwc/admin/models` 合并档位；`display_name` 去 `ChatGPT/` 前缀）
- 聊天：`POST /api/chats`、`POST /api/chats/{id}/messages`（SSE：start/content/reasoning/tool/file/done/error；增量 + 快照约定）、`POST /api/chats/{id}/messages/{message_id}`（编辑）、`DELETE /api/chats/{id}/messages/{message_id}`（删除）、`POST /api/chats/{id}/stop`、`GET /api/chats/{id}/status`
- 文件：`POST /api/files`（multipart）、`GET /api/files/{file_id}`（归属下载）
- 额度：`GET /api/quota`（仅机主；只读 `~/.codex/auth.json`，不刷新不改写不返回 token；失败 `ok:false`，前端 `--`）
- Codex：`GET /api/codex/targets`、`GET/POST /api/codex/sessions`、`GET /api/codex/sessions/{id}`、`POST /api/codex/sessions/{id}/messages|stop`（target 创建时固定；不可用 409/503 不回退）
- 状态：`GET /api/status`、`POST /api/status/check`、`GET /api/status/report`、`GET /api/status/logs/{component}`（18 项；脱敏）
- 归属 fail-closed：所有按 id 取对象的路由非本人/不存在一律 404；`attachment_ids` 校验归属；Codex session 绑定 shell user_id。
- 配置：`OWU_SHELL_UPSTREAM`、`OWU_SHELL_LISTEN_HOST/PORT`、`OWU_SHELL_DATA_DIR`、`OWU_SHELL_ADMIN_EMAIL`、`OWU_SHELL_ADMIN_PASSWORD_FILE`/`_PASSWORD`、`OWU_SHELL_UPSTREAM_TIMEOUT`、`OWU_SHELL_COOKIE_SECURE`、`OWU_SHELL_OWNER_USERNAME`、`OWU_SHELL_CODEX_AUTH_PATH`、`OWU_SHELL_QUOTA_URL`。

## 内部结构

- 浏览器 → aiohttp → `Store` 校验会话 → `UpstreamClient`：业务读写（chats/messages/files/completion）用当前用户映射 token；模型目录/机器登记/档位等只读元数据用服务端 admin 凭据（仅在内存，不下发）。
- 聊天正文只存 Open WebUI；薄壳 SQLite 仅存登录态；不存上游 token / Codex 凭据。
- 统一脱敏（`redact.py`/`logutil.py`）：key/token/secret/password/authorization/cookie/api_key/bearer/access_token/refresh_token 等；不记录 Authorization/Cookie 头。
- 状态适配 `status_adapter.py`：动态加载 `diagnostics.collect_status/export_report/get_component_logs`，异常降级不 500；5s 缓存、总时限 10s。

## 约束与安全边界

- 不修改 `compose.yaml`、Open WebUI 数据卷/数据库结构；只走 Open WebUI HTTP API。
- （历史）默认仅 `127.0.0.1:18081`；`18081` 现属新路线 remote-browser-lab，**禁止操作**；现网公网入口见 `docs/architecture/INDEX.md` 与 CLI-MAINTENANCE.md。
- `secret.key`、`shell.db`、`vault.enc`、管理员密码、上游 token、Codex auth 不得提交或输出。
- 同用户名跨设备共享同一上游用户；不同用户名隔离；普通用户名不可执行管理操作。
- 注册锁仅单进程；上游建用户与本地写库非分布式事务（确定性邮箱 + 冲突恢复缓解）。删本地库前须同时处理上游用户。
- 已知风险：删本地库须同步处理上游用户；多进程部署前需重估注册锁；quota usage 为非公开接口，字段变化/失效时降级 `--`。

## 测试与验证

- 离线：`cd shell; ..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v` → **116 项通过**（2026-12-26，Python 3.13.16，aiohttp 3.14.5；含 fake 上游、故障注入 mock）。
- 前端：`node --check shell/static/app.js`；`node shell/tests/e2e/run.mjs` → 39/39 PASS（Playwright headless + mock server，本机 Chrome）。
- 真机（生产 Open WebUI 0.14.3 + 薄壳临时 data/端口）：认证/隔离/401/403/404、模型目录 9 条含档位、额度机主 200/非机主 403、Codex targets、状态 18 项通过；证据 `work/probe-real/`。
- 真机 blocked：completion 被 Open WebUI 模型访问控制拒绝（普通用户 token → 400/403 `Model not found`）；流后保存/停止/附件/编辑删除真机回环待定案；终端仅私网 → Codex 会话 503；云电脑未部署 → disabled。
- 仅真实环境可验：`work/api-contract.md` 标 ⚠️ 的 SSE 分片/保存/停止/附件回环；真机浏览器 Cookie/Hash 竞态；WSL 部署与网关接入。

## 已知风险与未决问题

- completion 访问控制路径待用户拍板（覆盖模型+访问授权 / `BYPASS_MODEL_ACCESS_CONTROL=true` 重建容器 / admin token 生成）。
- OWU-001 原版补丁在 `frontend-patch/` 未跟踪未持久化（交付 blocked）。
- OWU-013 登录合并方案待确认；重新生成未实现；OWU-010/011 会话执行 blocked；状态项 terminal_auth=warn、vault=disabled。
- 发送/流式/停止的契约仍为 v0.1 草案，真机闭环后才冻结。