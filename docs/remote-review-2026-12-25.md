# remote 模块审查整合报告（2026-12-25）

- 范围：`remote/gateway/owu_remote/*`、`remote/gateway/tests/*`、`remote/tests/*`、`remote/scripts/*`、`remote/deploy/*`、`remote/README.md`、`remote/docs/*`。
- 输入：外部只读审查编排者的两份静态报告（`.local/reviews/architecture.md`、`.local/reviews/security.md`，不入库），加上主控在 WSL `OwuMobile` 实机部署后的动态验证结果。
- 原则：只采纳低风险、可验证、不破坏既有契约的项；其余明确列为「保留（已知风险）」或「未验证」，不把静态判断或离线测试写成真机验收通过。
- 审查基线：架构报告针对 `601d594`；本报告按最终工作区（含 `2addd03`、`47f4428`、`8a22e7f`、`e41dcc2` 及文档提交）复核，过时条目已标注。

## 1. 结论

- 未发现 P0；外部报告 P1 共 5 项：3 项架构 P1 已消除（其中 2 项在审查过程中已自然完成），2 项安全 P1 均已处理（1 项修复、1 项代码加固但真实 Funnel 头未实测）。
- 主控部署实测又发现并修复 2 个集成缺陷：
  1. `create_app` 在事件循环外构造 `ClientSession()`，systemd 下启动即 `RuntimeError: no running event loop`（测试在运行中的 loop 内调用所以未暴露）→ 改为 `on_startup` 惰性创建（`8a22e7f`）。
  2. `owu-remote-admin` 经 `runuser` 降权后丢失 `PYTHONPATH`，`python -m owu_remote.admin` 报 `ModuleNotFoundError` → wrapper 显式设置 `PYTHONPATH=/opt/owu-remote/app`（`8a22e7f`）。

## 2. 安全审查条目处置

| 编号 | 问题 | 处置 | 结果/说明 |
|---|---|---|---|
| P1-1 | Funnel 下限流键与来源 IP 退化为 `127.0.0.1` 单桶 | 部分修复 | `trust_proxy=true` 时改取 XFF **最右跳**（可信代理追加的一跳；原来取可伪造的最左段），`X-Forwarded-For` 转发同理；默认仍 `false`。Funnel 实际是否写入/覆写 XFF 未实测，因此**未开启** `OWU_REMOTE_TRUST_PROXY`；`DESIGN.md` §3/§7 已注明前提 |
| P1-2 | 路径策略只解码一次，双重编码可能绕过封禁 | 已修复 | `classify_path` 改为最多 3 层迭代解码，每层都检查反斜杠/控制字符/`%2f`/`%5c`/`.`/`..` 段并匹配封禁规则；新增单测样例 `/%252e%252e/admin`、`/api/v1/configs%252fmachines`、`/api/v1/configs%25252fmachines`、`/%252e%252e/%252e%252e/admin` 与合法 `%2520` 空格不误杀样例；实机验证 `GET /%252e%252e/admin` → 400 |
| P2-1 | `logout`/`logout-all` 无 CSRF 校验 | 已修复 | 两者均要求 `Origin == public_origin`（缺/错 → 403）；`logout-all` 还要求有效会话（无会话 → 401）。单测与黑盒 `test_logout_missing_origin_403` 覆盖 |
| P2-2 | 代理层非安全方法缺 Origin 时放行 | 保留 | 不收紧：Open WebUI 自身请求可能不带 Origin，强行拦截有破坏登录后功能的风险；上游会话 Cookie 与 SameSite 仍兜底。作为已知残余风险记录 |
| P2-3 | WS 无单帧/连接数上限（`max_msg_size=0`） | 保留 | 单用户、已认证后才可建连；改上限可能影响 OWU 长消息，记为已知风险 |
| P2-4 | 限流空桶不清理；挑战/限流为进程内存态 | 已修复 + 文档 | `ratelimit.is_limited` 在窗口清空后删除 bucket key；`DESIGN.md` §11 写明单进程约束与重启清空语义 |
| P2-5 | `purge_expired` 无调用方 | 已修复 | 每次启动在 `on_startup` 调用一次 `store.purge_expired()`（失败只告警不影响启动） |
| P2-6 | requirements 无哈希锁定 | 保留 | 版本已全部固定；列为已知项 |
| P2-7 | systemd 可再加沙箱指令 | 保留 | 为 WSL2 兼容已刻意移除 6 项高风险指令，保留保守集；实机 `active`，未再追加 |
| P2-8 | 未认证 `healthz` 泄露 `configured` | 保留 | 单布尔值，`remote-ctl.sh status` 与部署健康检查依赖；已记录 |
| P2-9 | `auth/options` 409 可探测是否已录入 Passkey | 保留 | 单用户场景；`409` 已作为契约状态写入手册与测试 |
| P2-10 | 会话 Cookie 未用 `__Host-` 前缀 | 保留 | 改 Cookie 名会牵动前后端清理逻辑，收益有限 |
| P2-11 | signCount 双端为 0 时放行 | 保留 | WebAuthn 常见取舍，单用户风险有限 |
| P2-12 | 日志缺来源/路径追溯与轮转上限 | 保留 | 未新增字段；journald 沿用主机默认轮转 |
| P2-13 | `install.sh` 可能带入 `__pycache__` | 已修复 | 安装脚本拷贝后 `find … -name __pycache__ -prune -exec rm -rf` 清理 |
| P2-14 | 状态库/env 不在主备份归档 | 已文档化 | `remote/docs/REUSE.md` 说明需单独加密备份/换机重注册 |

## 3. 架构审查条目处置

| 编号 | 问题 | 处置 | 结果/说明 |
|---|---|---|---|
| P1-1 | 待提交范围混入 `remote/gateway/.local/` 调试脚本 | 已消除 | 实现方已自行清理；`.gitignore` 由 `/.local/` 改为未锚定 `.local/`，并补 `secrets/`、`/.env.*`（保留 `!/.env.example`）、`*.pem`、`*.crt`、`*.p12` |
| P1-2 | 新增代码一次性大提交 | 已消除 | 分步提交：`601d594` 部署/运维脚本 → `2addd03` 网关包+单元测试 → `47f4428` 脚本加固+单元 → `8a22e7f` 启动修复+安全加固 → `e41dcc2` 独立黑盒测试+自检 → 文档提交 |
| P1-3 | `REUSE.md` 断链 | 已消除 | 文档子智能体已补齐 `remote/docs/REUSE.md` |
| P2-1 | `app.py` 重复段/死代码 | 部分修复 | 删除 `account_passkey_options` 未使用的 `_sanitize_label` 调用；未做大规模 handler 重构（避免交付前引入回归） |
| P2-2 | 默认值多处副本 | 保留 | 文档声明 `config.py` 为权威默认；`install.sh` 重装会把除 RP_ID 外的可调项写回默认（已知边界） |
| P2-3 | `.gitignore` 覆盖不足 | 已修复 | 见上 |
| P2-4 | 单进程假设未写明 | 已修复（文档） | `DESIGN.md` §11 |
| P2-5 | 测试非包内导入、泄露断言偏弱 | 部分处理 | 新增独立黑盒 `test_admin_cli.py` 以已知明文校验 DB 仅存 sha256、明文不入库、status 不泄密；原 gateway 测试保持 |
| P2-6 | 既有文档含个人路径 | 保留 | 属既有 HANDOFF/ACCEPTANCE 基线内容，未在本次改动 |
| P2-7 | nginx 示例状态未标注 | 保留 | 文件头已写「仅审阅，勿直接启用」；`DESIGN.md` §10 已说明被 Python 网关取代 |
| P2-8 | requirements 无哈希 | 保留 | 同安全 P2-6 |

## 4. 测试与部署实测（2026-12-25，WSL `OwuMobile`）

| 项 | 命令/方式 | 结果 |
|---|---|---|
| 网关单元测试 | `cd remote/gateway && /opt/owu-remote/venv/bin/python -m unittest discover -s tests` | `Ran 55 tests`，**OK** |
| 独立黑盒测试 | `cd remote/tests && PYTHONPATH=../gateway /opt/owu-remote/venv/bin/python -m unittest discover -s . -v` | `Ran 57 tests`，**OK**（0 失败/0 错误） |
| 隔离集成自检 | `python remote/scripts/selftest.py --app-dir gateway --python /opt/owu-remote/venv/bin/python` | 16 项全 PASS，`SELFTEST_PY_OK` |
| 统一自检 | `bash remote/scripts/selftest.sh` | 5 步全过，`SELFTEST_OK`，退出码 0 |
| 实机部署 | `bash remote/scripts/remote-ctl.sh install` | 8 步全过；`owu-remote-gateway` = `active` 且 `enabled` |
| 进程/监听 | `ps` / `ss -ltnp` | 以 `owu-remote` 用户运行 `/opt/owu-remote/venv/bin/python -m owu_remote`；仅监听 `127.0.0.1:18443`；WebUI 仍仅 `127.0.0.1:18080`（healthy） |
| 权限 | `stat` | `/etc/owu-remote` 750 root:owu-remote；`gateway.env` 640 root:owu-remote；`/var/lib/owu-remote` 700 owu-remote；`state.db` 600 owu-remote；`/usr/local/sbin/owu-remote-admin` 750 root:root |
| 健康检查 | `curl http://127.0.0.1:18443/__owu_remote/healthz` | 200 `{"ok": true, "service": "owu-remote-gateway", "configured": false}` |
| 未配置 fail-closed | `curl` 本地 | `GET /` → 503；`POST /__owu_remote/auth/options` → 503；`GET /%252e%252e/admin` → 400；封禁路由仍 404 |
| admin CLI | `owu-remote-admin status` / `list-credentials` / `enroll-token` | status 正常列出计数；未配置时 `enroll-token` 退出码 2；`remote-ctl.sh enroll` 先拦截退出 1 |
| 上游不受影响 | `curl 127.0.0.1:18080/health` + `docker compose ps` | `{"status":true}`；webui healthy、terminal Up |

## 5. 未验证项（不得视为通过）

1. Tailscale 登录（当前 `BackendState=NeedsLogin`）与 Funnel 控制台批准流程；`remote-ctl.sh` 退出码 10/11 的端到端路径。
2. Funnel 实际转发的 `X-Forwarded-*`/Host/Origin 头与 WSS 透传；因此 `OWU_REMOTE_TRUST_PROXY` 未开启，限流在 Funnel 下仍是回环单桶。
3. 真实浏览器 WebAuthn/Passkey 注册与登录（本机只有虚拟认证器测试）。
4. `auth-key-file` 登录路径（已改为读文件首行内容传参，未实测）。
5. `remote.ps1` 经 `wsl.exe` 的端到端执行（仅通过 PowerShell Parser 校验与 `remote-ctl.sh` 直接测试）。
6. 真机 T07–T11 全部未测（需机主完成 Tailscale 登录并注册 Passkey 后按 `ACCEPTANCE.md` 执行）。

## 6. 审查后合入的提交

- `8a22e7f` fix(remote): create ClientSession in startup hook and harden gateway
- `e41dcc2` test(remote): add independent black-box suite and selftest orchestrator
- 本次文档提交：`remote/README.md`、`remote/docs/DESIGN.md`、`remote/docs/REUSE.md`、`docs/remote-review-2026-12-25.md`、`README.md`/`HANDOFF.md`/`ACCEPTANCE.md` 状态更新