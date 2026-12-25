# remote/ 网关设计说明

> 本文档面向需要理解、审计或修改 `remote/gateway` 实现的读者。运行与运维说明见 [`../README.md`](../README.md)，换机器复用见 [`REUSE.md`](REUSE.md)。文中所有路径、变量名、端点与默认值均与当前代码一致；未实测结论已标注。

## 1. 模块划分

| 层 | 路径 | 职责 |
|---|---|---|
| 入口 | `owu_remote/__main__.py` | 加载配置、建 Store 与 App，启动 `TCPSite` 监听回环 |
| HTTP 应用 | `owu_remote/app.py` | 路由注册、端点处理、会话校验、反向代理（HTTP + WebSocket）、响应加固 |
| 配置 | `owu_remote/config.py` | 从环境变量加载并前置校验；非法配置直接 `ValueError`（fail-closed） |
| 持久化 | `owu_remote/store.py` | SQLite：凭证、会话、录入令牌；令牌只存 SHA-256 哈希；单锁 + 参数化 SQL |
| 挑战存储 | `owu_remote/challenges.py` | 内存一次性 WebAuthn challenge（按流程类型区分，惰性清理） |
| WebAuthn 封装 | `owu_remote/webauthn_flow.py` | 基于 `py_webauthn` 的选项生成与校验，异常归一为 `FlowError` |
| 路径策略 | `owu_remote/policy.py` | 路径规范化、绕过检测、封禁路由匹配、`next` 重定向目标校验 |
| 失败限流 | `owu_remote/ratelimit.py` | 按 IP 滑动窗口的失败次数限制（内存） |
| 管理 CLI | `owu_remote/admin.py` | `python -m owu_remote.admin`：凭证/会话/令牌管理与状态输出 |
| 页面 | `owu_remote/pages.py` | 服务端渲染的登录/录入/账户页；内联脚本与样式，无外部资源 |
| 部署 | `deploy/install.sh`、`deploy/uninstall.sh`、`deploy/owu-remote-gateway.service`、`deploy/owu-remote-admin.sh` | 系统用户、venv、代码落位、env、systemd 单元、wrapper |
| 脚本 | `scripts/remote.ps1`、`scripts/remote-ctl.sh` | Windows 入口与 WSL 控制脚本；退出码约定 0/10/11 |
| 自检 | `scripts/selftest.sh`、`scripts/selftest.py` | 部署自检；隔离 mock 上游 + 临时网关子进程的集成断言 |
| 测试 | `gateway/tests/` | 单元测试：config、flow、policy、proxy、websocket、admin；虚拟认证器 |

## 2. 端点清单

前缀 `/__owu_remote`。“会话”指有效的 `owu_remote_session` Cookie；“CSRF”要求 `Origin` 头等于 `OWU_REMOTE_PUBLIC_ORIGIN`。

| 方法 | 路径 | 会话 | CSRF | 用途 | 关键状态码 |
|---|---|---|---|---|---|
| GET | `/__owu_remote/healthz` | 否 | 否 | 健康检查；返回 `configured` 标志 | 200 `{"ok":true,"service":"owu-remote-gateway","configured":...}` |
| GET | `/__owu_remote/login` | 否（已会话则跳转） | Host/Origin 校验 | 登录页 HTML；`next` 经 `safe_next` 校验 | 200 / 302 到 `next`；403 Host/Origin 不符；未配置 503 |
| POST | `/__owu_remote/auth/options` | 否 | 是 | 生成登录挑战与 allow-credentials，下发 flow Cookie | 200；403 CSRF；409 无已录入凭证；503 未配置 |
| POST | `/__owu_remote/auth/verify` | 否 | 是 | 校验 WebAuthn 断言，校验 sign_count 单调，建会话 | 200 下发会话 Cookie；401 验证失败；403 CSRF；429 限流；503 |
| POST | `/__owu_remote/logout` | 否（有 Cookie 即撤销） | 是 | 撤销当前会话并清除会话 Cookie | 200；403 CSRF；503 |
| POST | `/__owu_remote/logout-all` | 是 | 是 | 撤销全部会话 | 200；401 无会话；403 CSRF；503 |
| GET | `/__owu_remote/enroll` | 否 | Host/Origin 校验 | 录入页 HTML（令牌在 URL fragment） | 200 / 403 / 503 |
| POST | `/__owu_remote/enroll/options` | 否 | 是 | 校验录入令牌（peek，不消费），生成注册挑战 | 200；403 令牌无效；503 |
| POST | `/__owu_remote/enroll/verify` | 否 | 是 | 校验注册响应，消费令牌，落凭证并建会话 | 200；401 失败；403 令牌无效；409 凭证已存在（`credential already exists`，不消费令牌）；429；503 |
| GET | `/__owu_remote/account` | 是 | 否 | 账户页（凭证列表 + 追加 Passkey + 登出） | 200；无会话 302 到登录页；503 |
| POST | `/__owu_remote/account/passkey/options` | 是 | 是 | 已登录状态下追加凭证的注册挑战 | 200；401 无会话；403 CSRF；503 |
| POST | `/__owu_remote/account/passkey/verify` | 是 | 是 | 校验追加凭证响应并落库（不新建会话） | 200；401 无会话/失败；403 CSRF；409 凭证已存在；503 |
| ANY | `/{tail:.*}` | 代理前校验 | 代理前校验 | 反向代理到上游（HTTP / WebSocket） | 见 §7、§9 |

> 自有 POST 的 CSRF 规则：`Origin` 必须存在且等于 `public_origin`；`Origin` 缺失时 `_csrf_ok` 返回 False（不视为合法跨站豁免）。`login`/`enroll` 页面 GET 走 `_origin_ok`：`Origin` 缺失放行，存在则必须匹配。

## 3. 环境变量表

配置在 `config.py` 前置校验，任何非法值在启动时抛 `ValueError`，服务不起来（fail-closed）。

| 变量 | 默认值 | 说明 / 校验 |
|---|---|---|
| `OWU_REMOTE_UPSTREAM` | `http://127.0.0.1:18080` | 上游地址；仅 http/https，主机必须为回环（`127.0.0.1`/`::1`/`localhost`） |
| `OWU_REMOTE_LISTEN` | `127.0.0.1:18443` | 监听 `host:port`；主机必须回环；端口 1–65535；禁止绑定非回环地址 |
| `OWU_REMOTE_PUBLIC_ORIGIN` | 空 | 公网来源（如 `https://<host>.<tailnet>.ts.net`）；空 = 未配置 fail-closed。非回环时必须 https；禁止 userinfo/path/query/fragment |
| `OWU_REMOTE_RP_ID` | 空（取 `public_host`） | WebAuthn RP ID；必须等于 public host 或其可注册后缀 |
| `OWU_REMOTE_RP_NAME` | `OwuMobile` | WebAuthn 展示名 |
| `OWU_REMOTE_STATE_DIR` | `/var/lib/owu-remote` | 状态库目录（`0700`） |
| `OWU_REMOTE_SESSION_TTL` | `43200`（12h） | 会话总寿命（秒，正数） |
| `OWU_REMOTE_SESSION_IDLE` | `14400`（4h） | 会话空闲超时（秒，正数） |
| `OWU_REMOTE_CHALLENGE_TTL` | `300` | WebAuthn 挑战/流程 Cookie 有效期（秒） |
| `OWU_REMOTE_ENROLL_TTL` | `600` | 录入令牌默认有效期（秒） |
| `OWU_REMOTE_MAX_BODY` | `23068672`（22 MiB） | 请求体上限（字节）；超限 413 |
| `OWU_REMOTE_UPSTREAM_TIMEOUT` | `300` | 上游读取超时（秒）；连接超时固定 30s |
| `OWU_REMOTE_COOKIE_SECURE` | `1` | 会话/流程 Cookie 是否带 `Secure` |
| `OWU_REMOTE_REQUIRE_UV` | `1` | 是否要求用户验证（UV）；关闭后为 PREFERRED |
| `OWU_REMOTE_FORCE_COOKIE_SECURE` | `1` | HTTPS 下为上游回写 Cookie 补 `Secure`/`SameSite=Lax` |
| `OWU_REMOTE_LOG_LEVEL` | `INFO` | 日志级别 |
| `OWU_REMOTE_MAX_FAILURES` | `10` | 单 IP 窗口内失败上限，超限 429 |
| `OWU_REMOTE_FAILURE_WINDOW` | `300` | 失败限流滑动窗口（秒） |
| `OWU_REMOTE_TRUST_PROXY` | `false` | 是否信任入站 `X-Forwarded-For`。默认不信任，XFF/限流键取直连 `remote`；开启后取最右跳（可信代理追加的一跳），不使用可被客户端伪造的最左段。Funnel 链路下是否开启须先实测 tailscaled 对 XFF 的处理 |
| `OWU_REMOTE_CONFIG_FILE` | 空 | 管理 CLI 读取的 env 文件路径（`admin.py`；服务单元由 `EnvironmentFile` 注入） |

## 4. SQLite 表结构

数据库文件：`<state_dir>/state.db`（目录 `0700`，文件 `0600`）。令牌类字段只存 SHA-256 哈希；凭证公钥与 ID 存 BLOB。

### 4.1 `credentials`（Passkey 凭证）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id_prefix` | TEXT PK | 凭证 ID hex 前 16 位，供 CLI 标识/删除 |
| `credential_id` | BLOB UNIQUE NOT NULL | WebAuthn 凭证 ID |
| `public_key` | BLOB NOT NULL | 凭证公钥 |
| `sign_count` | INTEGER NOT NULL | 当前签名计数（用于单调性校验） |
| `label` | TEXT NOT NULL | 备注（≤64 字符） |
| `transports` | TEXT | 逗号分隔的 transports；空为 NULL |
| `device_type` | TEXT | 设备类型（platform / cross-platform） |
| `backed_up` | INTEGER NOT NULL DEFAULT 0 | 凭证是否可备份 |
| `created_at` | INTEGER NOT NULL | 入库时间戳 |
| `last_used_at` | INTEGER NOT NULL | 最近使用时间戳 |

### 4.2 `sessions`（会话）

| 字段 | 类型 | 说明 |
|---|---|---|
| `token_hash` | TEXT PK | 会话令牌 SHA-256 |
| `created_at` | INTEGER NOT NULL | 创建时间戳 |
| `last_seen_at` | INTEGER NOT NULL | 最近访问时间戳（每次访问刷新） |
| `expires_at` | INTEGER NOT NULL | 绝对过期时间戳（`created_at + session_ttl`） |

### 4.3 `enroll_tokens`（一次性录入令牌）

| 字段 | 类型 | 说明 |
|---|---|---|
| `token_hash` | TEXT PK | 令牌 SHA-256 |
| `created_at` | INTEGER NOT NULL | 创建时间戳 |
| `expires_at` | INTEGER NOT NULL | 过期时间戳 |
| `used_at` | INTEGER | 消费时间；NULL 表示未使用 |

维护操作：`purge_expired` 清理过期会话与令牌（服务每次启动时在 `on_startup` 自动调用一次）；`reset_all(purge_credentials)` 清空会话/令牌，可选清空凭证。

## 5. WebAuthn 注册 / 登录 / 会话状态机

### 5.1 登录流程（已录入凭证）

```
GET /login ──► 已会话? ──是──► 302 next
                │否
                ▼
POST /auth/options ──► CSRF 校验 ──► 无凭证? ──是──► 409
                │否                          │
                ▼                      生成 32B challenge
        内存 ChallengeStore(kind=auth)      下发 flow Cookie
                │
浏览器 navigator.credentials.get(publicKey)
                │
POST /auth/verify ──► 限流检查 ──► CSRF ──► flow Cookie == body.flow
                │                          │
                ▼                          ▼
        pop challenge(kind=auth)     按 credential_id 取凭证
        （一次性，类型不符/过期即失效）
                │
        verify_authentication_response
        （rp_id、origin、challenge、公钥、UV）
                │
        sign_count 单调性：旧值非 0 且新值 ≤ 旧值 → 失败
                │
        update_usage ──► 建会话（session_ttl）──► 下发会话 Cookie
```

### 5.2 首次注册流程（一次性录入令牌）

```
管理 CLI enroll-token（或 enroll-token --ttl N）
        │ 生成 32B urlsafe token，落 enroll_tokens
        ▼
ENROLL_URL = <public_origin>/__owu_remote/enroll#token=<token>
（token 在 fragment，不进入服务端日志/代理访问日志）
        │
浏览器 GET /enroll ──► 页面从 location.hash 取 token
        ▼
POST /enroll/options ──► CSRF ──► peek_enroll_token（未过期/未使用）
        │                          │
        ▼                  生成 challenge(kind=enroll)
   浏览器 navigator.credentials.create(publicKey)
        ▼
POST /enroll/verify ──► 限流 ──► CSRF ──► flow 匹配 ──► pop challenge
        │
        verify_registration_response
        │
        consume_enroll_token（条件更新：未使用且未过期）
        │
        add_credential（ID/公钥/sign_count/label/transports/device_type/backed_up）
        │
        建会话 ──► 下发会话 Cookie ──► 跳转账户页
```

### 5.3 已登录追加凭证

`/account` 页 → `POST /account/passkey/options`（会话 + CSRF）→ `create` → `POST /account/passkey/verify`（会话 + CSRF）→ 追加落库；**不新建会话、不消费录入令牌**。

### 5.4 会话有效性判定

- 会话存在且 `expires_at >= now` 且 `last_seen_at + session_idle >= now`；
- 每次有效访问刷新 `last_seen_at`；
- 任意一项不满足：会话视为无效，代理路径按未登录处理；
- `logout` 删除当前令牌；`logout-all` 删除全部会话；`reset-all` 清空会话与令牌（可选清凭证）。

## 6. 路径规范化与封禁策略

实现见 `policy.py`；封禁清单与 [`../../gateway/nginx.conf.example`](../../gateway/nginx.conf.example) 对齐（大小写不敏感）。

### 6.1 规范化步骤（`classify_path`）

1. **原始路径先拒**：含反斜杠、`%2f`/`%2F`、`%5c`/`%5C`、控制字符（<0x20、0x7F）→ `bad`（400）。
2. **迭代解码（最多 3 层）**：反复 `unquote`，每一层都检查反斜杠/控制字符/`%2f`/`%5c` 与 `.`、`..` 段，任一命中 → `bad`。用于拦截 `%252e%252e`、`%252f` 等双重/三重编码绕过（上游若再解码一次，看到的将是封禁路径）。
3. **折叠重复斜杠**：对每一层解码结果（含原始路径）小写化、`/+` 折叠为 `/`。
4. **匹配封禁清单**：任一层折叠后命中任一规则 → `forbidden`（404）。

### 6.2 封禁规则

| 规则（正则，IGNORECASE） | 覆盖对象 |
|---|---|
| `^/(?:siwc\|api/(?:v1/)?siwc\|auth/callback\|admin\|api/v1/functions\|s\|api/v1/shares\|terminals?\|ws/terminals?\|openai/(?:config\|verify)\|ollama\|api/v1/auths/admin\|api/v1/terminals/config)(?:/\|$)` | 连接器/SIWC、OAuth 回调、管理界面、函数、分享、终端、终端 WS、模型配置、Ollama 等 |
| `^/api/v1/(?:configs\|auths/signup)(?:/\|$)` | 连接/机器配置、自助注册 |
| `^/api/v1/chats/(?:share(?:/\|$)\|[^/]+/share/?$)` | 公开聊天分享的创建与读取 |

绕过样例（未登录也拒）：`//admin`、`/./admin`、`/foo/../admin`、`/%61dmin`、`/admin%2f..`、`/api/v1/configs%2fmachines`、`/x/%2e%2e/admin`、双重编码 `/%252e%252e/admin`、`/api/v1/configs%252fmachines`、`/%252fadmin`。

### 6.3 `next` 重定向目标（`safe_next`）

仅允许同源相对路径：必须以 `/` 开头、不能 `//` 开头、不含反斜杠/控制字符、不以 `/__owu_remote` 开头；长度 ≤2048；不满足一律回退 `/`。

## 7. 代理头与 Cookie 处理

### 7.1 入站请求转上游

- **剥离逐跳头**：`connection`、`keep-alive`、`proxy-authenticate`、`proxy-authorization`、`te`、`trailer`、`transfer-encoding`、`upgrade`。
- **剥离入站 `X-Forwarded-*`**；`X-Forwarded-For` 仅在 `trust_proxy=true` 时取入站 XFF 最右跳（可信代理追加），否则取直连 `remote`。
- **Cookie 过滤**：剥离 `owu_remote_session`、`owu_remote_flow`，其余 Cookie 原样转发。
- 补充头：`Host = public_host`（缺省回退请求 Host）、`X-Forwarded-Proto = public_scheme`、`X-Forwarded-Host = public_host`、`X-Real-IP = remote`。

### 7.2 出站响应

- 上游响应的逐跳头与 `Set-Cookie` 不直接透传；`Location` 若以上游地址开头，改写为 `public_origin` 前缀。
- `Set-Cookie` 经 `_harden_cookie`：`force_cookie_secure=1` 且当前为 HTTPS 时，补 `Secure`；缺 `SameSite=` 时补 `SameSite=Lax`。
- HTTPS 模式下追加 `Strict-Transport-Security: max-age=31536000`；缺 `X-Content-Type-Options` 时补 `nosniff`。
- HTML 页面额外带 CSP（`default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`）与 `X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、`Cache-Control: no-store`。

### 7.3 请求体与超时

- `Content-Length` 超 `max_body` → 413；流式读取时逐块计数，超限中止（`_BodyTooLarge` → 413）。
- 上游连接错误 → 502 `upstream unavailable`；读超时 → 504 `upstream timeout`；连接超时 30s，读取超时 `upstream_timeout`。

### 7.4 WebSocket 透传

- 上游 scheme 由上游 URL 推导：`https` → `wss`，否则 `ws`；路径与查询串原样透传。
- 双向 relay：`TEXT`/`BINARY` 原样转发；`PING` 回 `PONG`；`CLOSE` 携带码与原因关闭对端；任一方向结束即取消剩余任务并关闭上游连接。
- `max_msg_size=0`（不限单帧）、`autoping=True`、`compress=0`。
- 未会话的 WS 握手直接 401。
- 待实测：真实 Funnel 链路上的 WSS 透传行为（本地单元/集成测试已覆盖 ws 中继逻辑）。

## 8. systemd 加固

单元 `deploy/owu-remote-gateway.service`：

| 项 | 值 | 目的 |
|---|---|---|
| `User` / `Group` | `owu-remote` / `owu-remote`（`nologin`） | 专用非特权系统用户 |
| `EnvironmentFile` | `/etc/owu-remote/gateway.env` | 运行配置（不含密钥） |
| `WorkingDirectory` | `/opt/owu-remote/app` | 代码落位目录 |
| `ExecStart` | `/opt/owu-remote/venv/bin/python -m owu_remote` | venv 解释器启动 |
| `Restart` | `on-failure`，`RestartSec=3` | 崩溃自动拉起 |
| `NoNewPrivileges` | true | 禁止提权 |
| `ProtectSystem=strict` / `ProtectHome=true` | — | 文件系统只读保护，家目录隔离 |
| `PrivateTmp` | true | 独立 tmpfs |
| `RestrictAddressFamilies` | `AF_INET AF_INET6 AF_UNIX` | 限定地址族 |
| `LockPersonality` | true | 执行人格限制 |
| `CapabilityBoundingSet` / `AmbientCapabilities` | 空 | 不带任何 capability |
| `ReadWritePaths` | `/var/lib/owu-remote` | 唯一可写路径（状态库） |
| `Environment` / `SyslogIdentifier` | `PYTHONUNBUFFERED=1` / `owu-remote-gateway` | 日志实时刷新与 journald 标识 |

> 加固集为**保守集**，适配 WSL2 内 systemd：`ProtectClock`、`RestrictNamespaces`、`PrivateDevices`、`ProtectKernelTunables`、`ProtectKernelModules`、`ProtectControlGroups` 已刻意省略（在 WSL2/容器化 systemd 内有启动即失败的风险），若未来部署到裸机 systemd 可在实测确认后逐项加回。WSL2 实机部署已实测 `active`。

## 9. 失败模式（fail-closed）

| 场景 | 行为 |
|---|---|
| 环境变量非法（非回环上游/监听、origin 非 https、端口越界等） | 启动即 `ValueError`，服务不起来；不暴露半配置状态 |
| `public_origin` 未配置 | 路径策略仍先执行（恶意路径 400 / 封禁路由 404）；其余认证端点与代理路径一律 503 |
| Host 不符 | 403 |
| Origin 不符 / 自有 POST 缺 Origin | 403 |
| 路径恶意绕过 | 400（bad） |
| 封禁路由 | 404（forbidden） |
| 无有效会话 | HTML GET/HEAD 302 到登录页；WS 401；其余 401 |
| 失败次数超限 | 429 |
| 上游连接失败 | 502 |
| 上游响应超时 | 504 |
| 请求体超限 | 413 |
| 挑战/令牌过期或已消费 | 流程失败（401/403），可重新发起 |

原则：任一校验不确定时拒绝请求；不在公网暴露未认证的上游内容。

## 10. 与 `gateway/nginx.conf.example` 的对应关系

nginx 示例是主项目早期的反向代理占位（`_mfa_verify` 默认 403，未启用）；本模块以 Python 网关实现了等价或更严格的策略。对应关系：

| nginx 示例 | 网关实现 | 差异说明 |
|---|---|---|
| `auth_request /_mfa_verify`（外部 MFA 子请求） | 网关节点内会话校验（§5.4） | 认证与代理同进程完成；无外部 MFA 服务依赖 |
| `location ~*` 三条封禁规则 | `policy.py` 三条 `FORBIDDEN_PATTERNS`（§6.2） | 规则同源；网关额外做解码/段规范化与绕过样例拦截 |
| `if ($origin_ok = 0) return 403` | `_origin_ok` / `_csrf_ok` | 网关对自有 POST 强制 Origin 存在且匹配 |
| `if ($host != ...) return 403` | `_host_ok` | 网关放行回环监听主机名用于本机自检 |
| `client_max_body_size 22m` | `OWU_REMOTE_MAX_BODY=23068672`（22 MiB） | 网关在代理层二次计数超限 |
| `proxy_connect_timeout 300s` / `proxy_read_timeout 300s` | 连接 30s / 读取 `upstream_timeout=300s` | 连接超时网关更短 |
| `proxy_cookie_flags ~ secure samesite=lax` | `_harden_cookie`（§7.2） | 仅 HTTPS 模式补标志 |
| `location /ws/socket.io/` 升级透传 | `_proxy_ws` 双向 relay（§7.4） | 网关覆盖任意 WS 路径，非仅 socket.io |
| `proxy_set_header X-Real-IP / X-Forwarded-For / X-Forwarded-Proto` | `_build_upstream_headers` | 网关默认不信任入站 XFF（`trust_proxy=false`）；开启后取 XFF 最右跳 |
| `proxy_buffering off` / `proxy_request_buffering off` | 流式转发（chunked body 迭代 + chunked 响应） | 网关不做缓冲聚合 |
| TLS 证书 / `ssl_certificate` | 无本地证书；TLS 由 Funnel 边缘与本地 tailscaled 终止 | 本模块不管理 TLS 证书 |

## 11. 测试覆盖与边界

- 单进程约束：WebAuthn 挑战（`challenges.py`）与失败限流（`ratelimit.py`）是进程内内存态，仅对单进程 `python -m owu_remote` 成立；服务重启后清空。不要用多 worker/多进程运行网关，除非把二者迁到共享存储。
- 单元测试：配置校验、WebAuthn 注册/登录（虚拟认证器）、路径策略、HTTP 代理、WS 中继、管理 CLI。
- 独立黑盒测试（`remote/tests/`）：从公开 `create_app` 构造应用、不导入实现内部助手；覆盖 fail-closed、未登录 302/401/WS 401、封禁与绕过、注册→登录→访问→登出、令牌一次性、Origin/CSRF、挑战重放、signCount 回退、Cookie 属性/过期、代理流式/头/Set-Cookie/Location/413/502、WS echo、限流 429、admin CLI 不泄密。
- 隔离集成自检：临时 mock 上游 + 临时网关，断言健康检查、未登录行为、封禁/绕过、Origin/Host/CSRF、fail-closed；不碰生产状态目录、不联网。
- **未覆盖（待实测）**：Funnel 真实公网转发头、WSS 透传、真机访问、断线重连、流量测量、主机锁屏/重启恢复。详见 [`../README.md`](../README.md) §9–§10。
