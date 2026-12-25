# remote/ 模块：外网 HTTPS + Passkey MFA 入口

> 本文件是 `remote/` 子模块的交付说明；主项目整体说明见仓库根目录 [`README.md`](../README.md)，机主交接见 [`HANDOFF.md`](../HANDOFF.md)，逐项验收见 [`ACCEPTANCE.md`](../ACCEPTANCE.md)。模块设计细节见 [`docs/DESIGN.md`](docs/DESIGN.md)，换机器复用见 [`docs/REUSE.md`](docs/REUSE.md)。

## 1. 模块定位与目标

`remote/` 为自托管 Open WebUI（及同构上游服务）提供一条**纯浏览器**的公网入口：

- **零自有域名**：使用 Tailscale 免费个人套餐的 Funnel 能力，公网 URL 形态为 `https://<hostname>.<tailnet>.ts.net/`，无需自行购买域名，实际开通条件以账号和服务所在地区为准。
- **外部手机 / 电脑不装任何 App**：访问方只用浏览器打开 URL，Passkey 依托浏览器/系统内置能力（Windows Hello、手机锁屏指纹/面容、浏览器或密码管理器内置 Passkey），不安装 Tailscale 客户端、不安装其他专用应用。
- **网关自建**：WSL 内运行一个 Python（aiohttp）反向代理网关，前置 WebAuthn/Passkey 多因素认证与路由封禁，通过后才转发到本机 Open WebUI。
- **免费边界不变**：本模块只接入 Tailscale 免费 Personal 套餐；**不购买服务、不切换 API 计费、不买积分、不改账号消费偏好、不代机主登录**。
- 本模块不修改主项目的 `compose.yaml`、seccomp、数据卷与现有隔离；上游 `127.0.0.1:18080` 不直接暴露公网。

> 第三方通道说明：新增公网入口通道已经机主确认。链路经过 **Tailscale 第三方协调服务与中继（Funnel）**。浏览器到公网边缘为 TLS 加密；本地 `tailscaled` 终止 TLS 后，回环内明文转发给本地网关。Tailscale 作为第三方可观测流量元数据（来源/目标、域名、端口、时序等）与转发内容；可见范围以 Tailscale 官方文档为准。机主使用前应知悉这一第三方依赖。

## 2. 架构与数据流

### 2.1 链路总览

```
公网浏览器（手机 / 电脑，纯浏览器，无 App）
        │  HTTPS（443，TLS）
        ▼
Tailscale Funnel（第三方协调 / 中继服务，免费 Personal 套餐）
        │  中继转发（--bg 后台持久化）
        ▼
WSL2 发行版 OwuMobile 内 tailscaled
        │  回环 http://127.0.0.1:18443
        ▼
owu-remote-gateway（自建 Passkey MFA 网关，仅监听回环）
        │  WebAuthn 校验通过后，回环 http://127.0.0.1:18080
        ▼
Open WebUI（主项目 compose 服务，webui:8080 映射到 18080）
```

### 2.2 组件位置（WSL 内）

| 部件 | 位置 / 值 |
|---|---|
| 网关服务单元 | `owu-remote-gateway.service`（systemd，用户 `owu-remote`，`nologin`） |
| 网关代码安装目录 | `/opt/owu-remote/app`（由仓库 `remote/gateway/owu_remote` 拷贝） |
| Python 虚拟环境 | `/opt/owu-remote/venv`（Python 3.12；aiohttp 3.14.5、webauthn 3.0.1、cryptography、cbor2 等） |
| 运行配置文件 | `/etc/owu-remote/gateway.env`（`0640` root:owu-remote；不含密钥/令牌） |
| 状态库目录 | `/var/lib/owu-remote`（`0700` owu-remote；`state.db`，`0600`；**不进仓库、不进备份仓库目录**） |
| 管理命令 wrapper | `/usr/local/sbin/owu-remote-admin`（root 调用，内部降权到 `owu-remote`） |
| 网关监听 | `127.0.0.1:18443`（仅回环；不允许绑定非回环地址） |
| 上游默认 | `http://127.0.0.1:18080`（Open WebUI） |
| Tailscale 软件包 | WSL 内 apt 安装（noble 仓库）；`tailscaled` 由 systemd 管理 |

### 2.3 请求处理顺序（网关）

1. 路径规范化与封禁判定（恶意绕过样例先 400，封禁路由 404）。
2. Host / Origin 校验；未配置模式直接 503（fail-closed）。
3. 会话校验：无有效会话时，HTML 导航页 302 到登录页，其余返回 401；WebSocket 握手返回 401。
4. 校验通过后转发：HTTP 反向代理或 WebSocket 双向透传；上游不可达返回 502，超时返回 504。

## 3. 安全模型

### 3.1 认证与会话

- **Passkey / WebAuthn 平台认证器**：注册与登录均走 WebAuthn（`webauthn` 3.0.1）；默认要求用户验证（User Verification，`OWU_REMOTE_REQUIRE_UV=1`）。可使用 Windows Hello、手机锁屏指纹/面容、浏览器或密码管理器内置 Passkey；不要求外部 App。
- **会话 Cookie**：`owu_remote_session`，`Path=/`、`HttpOnly`、`SameSite=Lax`、`Secure`；会话令牌只存 SHA-256 哈希，不落明文。
- **流程 Cookie**：`owu_remote_flow`，`Path=/__owu_remote`、`HttpOnly`、`SameSite=Lax`、`Max-Age=challenge_ttl`；仅用于一次性 WebAuthn 流程，验证后清除。
- **会话有效期**：总 TTL 默认 43200 秒（12 小时），空闲超时默认 14400 秒（4 小时）；过期或空闲超时后需重新 Passkey 登录。
- **挑战（challenge）**：服务端内存保存，一次性消费，默认 300 秒过期；登录/注册流程分离类型。
- **失败限流**：按解析出的来源地址使用滑动窗口，默认 300 秒内失败 10 次返回 429（`OWU_REMOTE_MAX_FAILURES` / `OWU_REMOTE_FAILURE_WINDOW`）。

默认不信任代理头。经 Funnel 访问时，限流可能合并到同一回环地址。仅在确认本机是专用入口、核对 [Tailscale 1.106.6 转发代码](https://github.com/tailscale/tailscale/blob/v1.106.6/ipn/ipnlocal/serve.go#L1081-L1088) 与当前代理拓扑后，才考虑在 `setup` 或 `funnel-up` 显式加 `-TrustFunnelProxy`。只接受回环对端提供的有效来源地址，仍需真机复核。该开关不授予身份信任。

### 3.2 请求校验

- **Origin / CSRF**：`/__owu_remote/` 下所有 POST 必须携带 `Origin` 且等于 `OWU_REMOTE_PUBLIC_ORIGIN`，否则 403；缺失 Origin 的自有 POST 不通过 CSRF 校验。
- **Host 校验**：请求 Host 必须等于公网主机名或回环监听主机，否则 403。
- **路由封禁**：以 [policy.py](gateway/owu_remote/policy.py) 为准，旧 nginx 示例不参与部署（大小写不敏感），覆盖连接器/回调、管理界面、函数、公开分享、终端、模型配置、注册等入口；仅对路径做有限次迭代解码，排除查询串并拒绝超出上限的编码，重复斜杠折叠后再匹配。绕过样例（`//admin`、`/./admin`、`/foo/../admin`、`/%61dmin`、`/admin%2f..`、`/api/v1/configs%2fmachines`、`/x/%2e%2e/admin` 等）未登录也返回 400/404。
- **终端路由仍只在 Compose 私网**：本模块不打通 Open Terminal；`terminals?`、`ws/terminals?`、`api/v1/terminals/config` 等在封禁清单内。
- **响应加固**：HTML 页面带 CSP（`default-src 'none'`、`connect-src 'self'`、`frame-ancestors 'none'` 等）；普通响应带 `Cache-Control: no-store`、`Referrer-Policy: no-referrer`、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`；HTTPS 模式下发 HSTS。
- **Cookie 处理**：转发给上游前剥离网关自身的两个 Cookie；上游回写的 `Set-Cookie` 在 HTTPS 模式下补 `Secure` 与 `SameSite=Lax`（若上游未带）。

对已登录的 Socket.IO 请求，网关先校验公网来源，仅将两种标准 Socket.IO 路径的 Origin 映射至上游的本机值。WebUI 继续限制本机 CORS。网关和 WebUI 使用独立登录，不注入受信邮箱头。

### 3.3 进程与系统加固

- 网关以专用系统用户 `owu-remote`（`nologin`）运行；systemd 单元启用 `NoNewPrivileges`、`ProtectSystem=strict`、`ProtectHome`、`PrivateTmp`、`LockPersonality`、能力边界清空和地址族限制；仅允许读写 `/var/lib/owu-remote`。
- 网关只监听回环；不把 18080 或 18443 发布到局域网。
- 不改动主项目 compose、seccomp、卷隔离；不挂宿主机目录、不加 capability、不启用 privileged。

### 3.4 未配置（fail-closed）模式

未配置 `OWU_REMOTE_PUBLIC_ORIGIN` 时：

- `GET /__owu_remote/healthz` 返回 200 `{"ok":true,"configured":false}`；
- 其余认证端点与所有代理路径返回 503；网关不会以“裸奔”状态对外提供服务。

## 4. 前置条件

| 项 | 要求 | 备注 |
|---|---|---|
| WSL2 发行版 | `OwuMobile`（Ubuntu 24.04.5），主项目已就绪 | 复用其他机器时见 [`docs/REUSE.md`](docs/REUSE.md) |
| systemd | `/etc/wsl.conf` 已启用 `systemd=true` | tailscaled 与网关服务都由 systemd 管理 |
| 内核模块 | `/dev/net/tun` 可用（`tun` 模块） | 缺失时需 `modprobe tun`（待实测：当前环境默认加载） |
| Python | Python 3.12（venv 由安装脚本创建） | 安装脚本会在缺少 `python3.12-venv` 时 apt 安装 |
| apt 网络 | WSL 内可访问官方 apt 源与 `pkgs.tailscale.com` | 用于安装 Tailscale 软件包 |
| Tailscale 账号 | 免费 Personal 套餐账号，可在浏览器完成一次授权 | 不新建付费账号；首次启用 Funnel 若被套餐策略拦截，以控制台提示为准 |
| Tailscale 运行位置 | **Windows 宿主与 WSL 内不要同时运行 Tailscale** | 双层封装会导致包无法通行；本模块 Tailscale 装在 WSL 内 |
| 上游服务 | Open WebUI 已在 `127.0.0.1:18080` 正常运行 | 网关自检第 4 步仅做信息性上游健康检查 |

## 5. 一次性机主动作（setup 流程）

> 以下两步必须由机主本人在浏览器完成；助手不代登录、不复制授权链接/验证码。

### 5.1 安装网关与 Tailscale

在仓库根目录（Windows PowerShell 7）执行：

```powershell
pwsh -NoProfile -File remote\scripts\remote.ps1 setup
```

脚本按三步执行：安装/更新网关 → 安装 Tailscale 软件包（不登录）→ Tailscale 登录与 Funnel。安装脚本幂等，可反复执行。

### 5.2 Tailscale 登录授权（一次性）

1. 若脚本退出码为 **10**：输出中会打印 `TAILSCALE_LOGIN_REQUIRED` 与一次性 Tailscale 登录链接。机主在浏览器打开该链接并同意授权（链接不要分享、不要贴进聊天）。
2. 授权完成后回到终端重新运行 `pwsh -NoProfile -File remote\scripts\remote.ps1 setup`。

### 5.3 控制台批准 Funnel（按需，一次性）

若 Funnel 启用被策略拦截，脚本退出码为 **11**，提示 `FUNNEL_APPROVAL_REQUIRED`：

1. 若输出给出 Tailscale 控制台链接，在浏览器打开并批准启用 Funnel（仅此一次）。
2. 完成后重新运行 `pwsh -NoProfile -File remote\scripts\remote.ps1 setup`。

### 5.4 首次创建 Passkey（一次性）

1. 运行：

   ```powershell
   pwsh -NoProfile -File remote\scripts\remote.ps1 enroll
   ```

2. 输出 `ENROLL_URL`（一次性，默认 600 秒有效；token 位于 URL fragment，不进入服务端日志）。
3. 在手机或电脑浏览器打开该链接，按提示用浏览器/系统内置 Passkey 完成注册（Windows Hello、手机锁屏指纹/面容、Google 密码管理器等均可；**无需安装外部 App**）。
4. 注册成功后浏览器进入账户页；之后直接访问最终 URL，先过 Passkey 网关，再进入 Open WebUI 自己的登录页。

### 5.5 最终 URL 形态

```
https://<hostname>.<tailnet>.ts.net/
```

- hostname 默认 `owu-mobile`（可用 `-Hostname` 调整，见 [`docs/REUSE.md`](docs/REUSE.md)）；tailnet 由 Tailscale 账号决定。
- 443 端口省略；Funnel 仅支持 443 / 8443 / 10000 且仅 TLS。

## 6. 命令清单

### 6.1 Windows 侧入口（PowerShell 7，仓库根目录）

```powershell
pwsh -NoProfile -File remote\scripts\remote.ps1 <action> [参数]
```

| Action | 行为 |
|---|---|
| `install` | 仅安装或更新回环网关，不启动登录及 Funnel |
| `setup` | 安装/更新网关 + Tailscale 软件包 + 登录与 Funnel；串联 5.1–5.3，最后提示 enroll |
| `status` | 汇总服务/健康/配置/Tailscale/Funnel/最终 URL |
| `enroll` | 生成一次性 Passkey 注册链接（默认 10 分钟有效） |
| `funnel-up` | 确保 public origin 已配置并启用 Funnel（443 后台持久化） |
| `funnel-down` | 仅关闭已核对的本服务 443 映射，冲突时停止 |
| `reset` | 撤销全部会话与未用注册令牌；`-Purge` 同时清空全部 Passkey |
| `configure` | 更新 public origin 并重启网关（需 `-PublicOrigin https://<host>.<tailnet>.ts.net`） |
| `test` | 在 WSL 内运行网关单元测试 |
| `selftest` | 部署自检：单元测试 + 隔离集成自检 + 已部署服务健康 + 上游健康（信息性） |
| `uninstall` | 卸载网关（先检查本服务映射，不全局重置）；`-Purge` 一并删除状态库与系统用户；不动 Open WebUI 与 Tailscale 包 |

可选参数：`-Distro`（WSL 发行版名，默认 `OwuMobile`）、`-Upstream`（默认 `http://127.0.0.1:18080`）、`-Port`（网关监听端口，默认 `18443`）、`-Hostname`（Tailscale 主机名，默认 `owu-mobile`）、`-PublicOrigin`、`-Purge`。

### 6.2 WSL 内控制脚本（root 直接执行）

`remote/scripts/remote-ctl.sh` 可在 WSL 内直接运行，动作与 Windows 侧一一对应：

| 动作 | 说明 |
|---|---|
| `install [--upstream U] [--listen L] [--public-origin O]` | 安装/更新网关（幂等） |
| `configure --public-origin URL` | 更新 public origin 并重启网关 |
| `start` / `stop` / `restart` | 控制 `owu-remote-gateway` 服务 |
| `status` | 状态汇总（服务/健康/配置/Tailscale/Funnel/URL） |
| `tailscale-install` | 安装 Tailscale 包并启动 `tailscaled`（不登录） |
| `tailscale-up [--hostname N] [--auth-key-file F]` | 登录 Tailscale；未登录打印链接并返回 10 |
| `funnel-up` | 配置 origin 并启用 Funnel；未登录返回 10，需控制台批准返回 11 |
| `funnel-down` | 关闭 Funnel |
| `enroll [--ttl N]` | 生成一次性注册令牌链接 |
| `reset [--purge-credentials]` | 清空会话/令牌；可选清空 Passkey |
| `test` | 运行网关单元测试 |
| `selftest` | 部署自检（同 6.1 `selftest`） |
| `uninstall [--purge]` | 卸载网关 |

### 6.3 退出码约定

| 退出码 | 含义 | 处理 |
|---|---|---|
| `0` | 成功 | — |
| `10` | 需要机主本人打开 Tailscale 登录链接 | 浏览器授权后重跑 `setup` |
| `11` | 需要机主本人在 Tailscale 控制台批准 Funnel | 批准后重跑 `setup` |
| 其他非零 | 安装/配置/上游错误 | 看终端输出与 `journalctl -u owu-remote-gateway` |

### 6.4 管理 CLI（WSL 内 root 调用）

```bash
/usr/local/sbin/owu-remote-admin <command>
```

| 命令 | 说明 |
|---|---|
| `enroll-token [--ttl N] [--token-only]` | 生成一次性录入令牌；输出 `ENROLL_URL=`；`--token-only` 只打印原始令牌 |
| `list-credentials` | 列出已录入 Passkey（标识前缀、备注、是否可备份、时间） |
| `delete-credential <id_prefix>` | 删除指定 Passkey |
| `revoke-sessions` | 撤销全部会话 |
| `reset-all [--purge-credentials]` | 清空会话与注册令牌；可选删除全部 Passkey |
| `status` | 输出配置、Passkey 数、活跃会话数、待使用令牌数（不含密钥/令牌） |

## 7. 日常操作

| 场景 | 操作 |
|---|---|
| 新增一个 Passkey（已登录状态下） | 浏览器打开 `https://<hostname>.<tailnet>.ts.net/__owu_remote/account`，点“添加 Passkey”；或在 WSL 跑 `owu-remote-admin enroll-token` 生成一次性链接给新设备注册 |
| 登出当前会话 | 账户页点“登出当前会话”；或 POST `/__owu_remote/logout` |
| 撤销全部会话（所有设备下线） | 账户页点“登出全部会话”；或 `owu-remote-admin revoke-sessions` |
| 轮换 / 重置 Passkey | 先在账户页或 `list-credentials` 确认现有标识；`delete-credential <前缀>` 删除旧凭证，再用新 enroll 链接注册；全部丢失时 `reset-all --purge-credentials` 清空后重新 enroll |
| 临时关闭公网入口 | `remote.ps1 funnel-down`；需要恢复时 `funnel-up` |
| 查看当前状态 | `remote.ps1 status`（或 WSL `remote-ctl.sh status`） |
| 网关配置变更后 | `remote.ps1 configure -PublicOrigin ...`；代码更新后重跑 `setup` 或 `install` |

## 8. 故障排查

| 现象 | 可能原因 | 检查 / 处理 |
|---|---|---|
| `funnel-up` 返回 10 | Tailscale 未登录 | 按 5.2 打开打印的登录链接；授权后重跑 `setup` |
| `funnel-up` 返回 11 | 套餐/控制台策略要求批准 Funnel | 按 5.3 在控制台批准；完成后重跑 `setup` |
| Funnel 已开但公网打不开 | 上游未起 / 网关未起 / WSL 未运行 | `remote.ps1 status` 看 `active`、`healthz`、`funnel status`；WSL 内 `systemctl is-active owu-remote-gateway`；确认 18080 上游健康 |
| 登录页打开但 Passkey 验证失败 | 凭证不匹配、User Verification 被取消、origin/rp_id 不符 | 先看是否被限流（429 稍后重试）；确认访问 URL 与 `public_origin` 一致；手机与电脑浏览器需能调用系统认证器；`owu-remote-admin list-credentials` 确认凭证存在 |
| 注册失败 / 页面提示“录入链接无效或已过期” | 一次性令牌已用或过期（默认 600 秒）；令牌与浏览器会话不匹配 | 重新 `enroll` 生成新链接；在同一浏览器内完成注册；令牌只能使用一次 |
| 登录后立刻被打回登录页 | 会话 Cookie 未下发/被浏览器拦截；Cookie 域名不匹配 | 检查浏览器 Cookie 拦截设置；确认公网为 HTTPS、`Secure` Cookie 可用；清除旧站点 Cookie 后重试 |
| WebSocket 连接失败（页面不更新、流式中断） | WSS/WS 透传异常；上游 WS 未就绪 | 待实测项见第 10 节；先确认上游本机直连正常；`selftest` 中 `test_websocket` 覆盖本地透传逻辑，真实 Funnel 下的 WSS 尚未实测 |
| 上游 502 `upstream unavailable` | 上游 18080 不可达 | 检查 compose 服务状态；`curl http://127.0.0.1:18080/health`；看网关日志 `journalctl -u owu-remote-gateway -n 50` |
| 上游 504 `upstream timeout` | 上游响应超过 `OWU_REMOTE_UPSTREAM_TIMEOUT`（默认 300 秒） | 多为上游慢/卡死；检查上游日志与资源占用 |
| 需要整体重置 | 会话/令牌/Passkey 状态异常 | `remote.ps1 reset -Purge`（WSL `reset-all --purge-credentials`），再重新 enroll |
| 网关自检报 venv 缺失 | 未完成安装 | 先跑 `setup` 或 `install`；`/opt/owu-remote/venv` 存在后再 `selftest` |
| 改了端口/主机名后 URL 不一致 | `public_origin` 与实际公网域名不符 | 用 `configure -PublicOrigin` 同步；Host/Origin 校验不通过会返回 403 |

## 9. 测试与验收状态

**最新代码已重新部署并完成上线前修复。** 2026-12-25 晚通过 `remote-ctl.sh install` 幂等重装网关，部署目录与仓库 `diff -qr` 为空、`owu-remote-gateway` = `active`、`healthz` 200 且 `configured=false`（fail-closed 未变）；同期完成 terminal 连接密钥轮换（`/opt/owu-mobile/secrets/terminal` 与 WebUI DB 中 `owu-terminal` 配置同步，验证无 auth 401 / 旧 key 401 / 新 key 200，SIWC 密钥未改动）；并修复重复凭证登记返回 500 的问题（重复 `credential_id` 现在返回 409 `{"detail":"credential already exists"}`，`enroll/verify` 路径不消费录入令牌）。WSL 内从仓库根执行以下命令可分开验证。

```bash
bash remote/scripts/selftest.sh
python3 -m unittest discover -s remote/tests_ops
/opt/owu-remote/venv/bin/python remote/scripts/check-upstream.py --installed
# 离线（不依赖已部署服务）：
bash remote/scripts/selftest.sh --offline
```

2026-12-25 晚实测：gateway 单测 **70** 项（WSL `OK (skipped=1)`，缺少 Node 的页面脚本测试在 Windows 通过 6 项）、独立黑盒 **122** 项、隔离集成 **16** 项、运维脚本离线检查 **62** 项（`remote/tests_ops`，不在 `selftest.sh` 内，需手工跑）。WSL 没有 Node 时，在项目根目录用 PowerShell 运行 `$env:PYTHONPATH="remote/gateway"; python -m unittest discover -s remote/gateway/tests -p test_pages.py`。脚本测试使用合成浏览器环境。真实 Passkey、真实 Funnel 转发头/WSS、已安装版本的 Socket.IO 升级、公网和安卓仍待验证。

### 修复前基线（以下实测只对应原版本）

> 本节只描述本模块的验证层次；**模块工程完成不等于主项目验收通过**。

- **单元测试**：`remote/gateway/tests/`（`test_config`、`test_flow`、`test_policy`、`test_proxy`、`test_websocket`、`test_admin`，含虚拟认证器）；运行方式：`cd remote/gateway && /opt/owu-remote/venv/bin/python -m unittest discover -s tests -v`。2026-12-25 实跑：**55 tests，OK**。
- **独立黑盒测试**：`remote/tests/`，从公开 `create_app` 契约出发、使用独立编写的 ES256 虚拟认证器，不导入实现内部测试助手；运行方式：`cd remote/tests && PYTHONPATH=../gateway /opt/owu-remote/venv/bin/python -m unittest discover -s . -v`。2026-12-25 实跑：**57 tests，OK**（fail-closed、无会话、策略与绕过、注册→登录→登出全流程、Cookie/TTL、代理/SSE/413/502、WS、限流、admin CLI）。
- **隔离集成自检**：`remote/scripts/selftest.py` 启动临时 mock 上游与临时网关子进程，断言健康检查、未登录行为、路径封禁/绕过、Origin/Host/CSRF 校验、fail-closed 行为；不触碰生产状态目录、不联网。2026-12-25 实跑：**16 项 PASS**。
- **部署自检**：`remote/scripts/selftest.sh` 串联网关单元测试 → 独立黑盒测试 → 隔离集成自检 → 已部署网关服务健康 → 上游健康（信息性）。2026-12-25 实跑：**5 步全过，`SELFTEST_OK`**。
- **实机部署状态（2026-12-25，WSL `OwuMobile`）**：`install` 8 步通过；`owu-remote-gateway` = `active`/`enabled`；仅监听 `127.0.0.1:18443`；`healthz` 200 `configured=false`；未配置模式代理/认证 503、双重编码路径 400；`remote-ctl.sh status` 正常；WebUI 仍 `healthy` 于 `127.0.0.1:18080`。当前为**未配置 fail-closed**，尚未完成 Tailscale 登录与 Passkey 录入。

**仍未实测 / 未验证（不得写成已通过）：**

- Tailscale Funnel 真实公网转发下的请求头（`X-Forwarded-*`、Host、Origin）透传情况；
- 真实 Funnel 链路上的 WSS（WebSocket over TLS）透传；
- 安卓真机与移动数据网络访问体验（对应 T08）；
- 断线重连语义与重复执行检查（对应 T09）；
- 入口侧双向流量测量（对应 T10）；
- Windows 锁屏/重启前后可达性与恢复耗时（对应 T11）；
- 外网匿名访问控制、退出后重放等真机场景（对应 T07）。

以上模块内测试与自检**不计入** T07–T11 验收通过；主项目验收结论以 [`ACCEPTANCE.md`](../ACCEPTANCE.md) 为准。

## 10. 已知限制

| 限制 | 说明 |
|---|---|
| Funnel 端口 | 公网仅支持 `443` / `8443` / `10000`，且仅 TLS；其他端口不能通过 Funnel 暴露 |
| 可用性依赖主机 | 电脑睡眠、关机、断网时入口不可用；WSL 停止后入口不可用 |
| WSL 启动时机 | WSL 重启后 `tailscaled` 与网关靠 systemd 拉起，但 **Windows 登录前 WSL 不可用**；未配置 Windows 登录自启（对应 T11 未测项） |
| 带宽上限 | Funnel 流量受不可配置的带宽上限约束；大文件/长流式场景体验待实测 |
| 套餐与功能状态 | Funnel 当前为 beta；免费 Personal 套餐是否开放该能力、具体额度以 Tailscale 控制台实际提示为准；pricing 用词为 “nearly all features”，首次启用以控制台为准 |
| 第三方依赖 | 链路经过 Tailscale 协调/中继；若 Tailscale 服务故障、账号被封或套餐策略变更，入口随之不可用 |
| 上游耦合 | 网关默认面向 Open WebUI 路由清单；换成其他上游服务时，封禁路由清单需按对方版本复核（见 [`docs/REUSE.md`](docs/REUSE.md)） |
| 状态不进仓库 | Passkey 凭证、会话、录入令牌位于 `/var/lib/owu-remote`，不随仓库分发；换机不会迁移这些状态，需重新注册 Passkey |

## 11. 目录索引

| 路径 | 内容 |
|---|---|
| `remote/gateway/owu_remote/` | 网关 Python 包：`__main__` 入口、`app` 代理与端点、`config` 校验、`store` SQLite、`challenges` 内存挑战、`webauthn_flow` WebAuthn 封装、`policy` 路径策略、`ratelimit` 失败限流、`admin` 管理 CLI、`pages` 页面 |
| `remote/gateway/tests/` | 单元测试与虚拟认证器 |
| `remote/tests/` | 独立黑盒测试套件（独立虚拟认证器 + 真实 TestServer + mock 上游） |
| `remote/gateway/requirements.txt` | 锁定的 Python 依赖 |
| `remote/deploy/install.sh` | 安装/更新脚本（系统用户、venv、代码、env、systemd 单元） |
| `remote/deploy/uninstall.sh` | 卸载脚本 |
| `remote/deploy/owu-remote-gateway.service` | systemd 加固单元 |
| `remote/deploy/owu-remote-admin.sh` | 管理命令 wrapper |
| `remote/scripts/remote.ps1` | Windows 侧入口脚本 |
| `remote/scripts/remote-ctl.sh` | WSL 内控制脚本 |
| `remote/scripts/selftest.sh` / `selftest.py` | 部署自检与隔离集成自检 |
| `remote/docs/DESIGN.md` | 模块设计：端点、环境变量、表结构、状态机、加固与失败模式 |
| `remote/docs/REUSE.md` | 换机复用、卸载回滚与备份注意事项 |
