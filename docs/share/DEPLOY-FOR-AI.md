# 自部署施工图 + 验收标准

> 面向执行者（AI 智能体或运维人员）的通用安装手册。文中所有域名、用户名、邮箱、路径、口令均为占位符，必须由部署者按实际环境替换；本部署包**不含**任何真实凭据、密钥、数据库、环境文件或既有部署状态。
>
> 版本说明：本分支基于父提交 `0ab215b`；完整提交以 `git log 0ab215b..HEAD` 为准。本包只含部署文档与前端预构建产物说明。
>
> 阅读约定：`<your-public-origin>` 指对外完整地址，形如 `https://<your-host>.<tailnet>.ts.net`（无尾斜杠）；`<your-public-host>` 指其主机名部分。

---

## 部署总览

1. **这是一个什么系统**：一套可对外访问的自托管 AI 聊天服务。普通用户通过浏览器注册、登录、选择模型并对话；管理员在独立管理页绑定 Passkey 后生成一次性邀请码、查看用户和发码记录。
2. **它的实现机制**：Tailscale Funnel 提供 HTTPS 公网入口 → 邀请码网关（`owu-remote-gateway.service`，`127.0.0.1:18443`）→ 边缘服务（`localgpt-ui.service`，`127.0.0.1:18089`，提供静态前端并反向代理）→ Open WebUI 容器（`127.0.0.1:18080`）→ Docker 私网 Terminal 容器（Codex CLI）。网关负责邀请码注册/登录、设备信任、管理员 Passkey 与路径校验；状态保存在本机 SQLite；前端产物与容器镜像版本按本手册锁定。详细链路见第 4 节。
3. **部署需要的硬件和软件**：Windows 10/11 + WSL2（启用 systemd）、Docker Engine（在 WSL 内）、Python 3 + venv、Git、curl、Tailscale（WSL 内安装并使用 Funnel）。建议硬件至少 4 核 CPU、8 GB 内存、20 GB 可用磁盘，实际按模型连接与容器负载调整。完整清单见第 1 节。
4. **先安装所有第三方依赖，再开始实施**：进入第 6 节部署前，必须把全部硬性条件准备好并逐项验证：WSL2 与 systemd、Docker Engine、Python/venv、Git/curl、Tailscale 登录与 Funnel 权限、按锁定摘要拉取两个容器镜像，以及部署者本人的 Codex / ChatGPT 账号登录授权。**任何一项未通过都不要继续后续安装**，避免中途失败留下半成品；核对清单见 6.0。
5. **部署完成后，给用户两个网址**：以实际生成的公网域名为准，把下面两个地址和 `docs/share/USER-GUIDE.md` 一起交给使用者：
   - 普通用户入口：`<your-public-origin>/`
   - 管理员入口：`<your-public-origin>/__owu_remote/manage`

---

## 1. 硬件与软件要求（前提条件）

部署在一台 Windows 10/11 + WSL2 的机器上，全部服务运行在 WSL 发行版内（本手册以发行版名 `<your-wsl-distro>` 为例，可用 `wsl -l -v` 查询）。

| 项 | 要求 | 备注 |
|---|---|---|
| Windows | 10/11，WSL2 可用 | 部署前确认 `wsl -l -v` 中目标发行版 VERSION=2 |
| WSL systemd | `/etc/wsl.conf` 含 `systemd=true` | 改完需 `wsl --shutdown` 后重开；tailscaled、网关、边缘服务都由 systemd 管理 |
| 内核 | `/dev/net/tun` 可用（tun 模块） | Tailscale 依赖；缺失时参考发行版文档加载 |
| Docker | WSL 内 Docker Engine（dockerd 由 systemd 管理） | Open WebUI 与终端容器均由 compose 启动；不在 Windows 宿主跑 Docker |
| Tailscale | 免费 Personal 套餐账号；WSL 内安装 tailscaled | **Tailscale 只装在 WSL 内**，Windows 宿主不要同时安装/运行，避免双层封装导致流量不通；Funnel 能力是否开放以控制台实际提示为准 |
| 公网入口 | 自己的 Funnel 子域名（`<your-host>.<tailnet>.ts.net`）或自有域名 | Funnel 仅支持 443 / 8443 / 10000 且仅 TLS |
| 工具 | Git、Python 3（含 venv）、curl | 网关 venv 由安装脚本创建；仅「源码构建前端」备选路径才需要 Node（见 FRONTEND.md） |
| 账号侧 | 部署者本人在浏览器完成自己的 Codex / ChatGPT 登录授权 | 本包不代登录、不复制授权链接/验证码；连接器与模型登录在 Open WebUI 内由部署者自己配置 |
| 自行生成的材料 | 管理员 Passkey 凭据、Open WebUI 原生管理员账号、普通用户账号、邀请码、各 secret 文件 | 全部由部署者生成并保管，见第 5 节 |

**本部署包不包含**：现有环境的 `webui.db`、网关 `gateway.env`、任何 secret 文件、会话/Passkey 凭证、真实域名配置值、备份快照、聊天记录与附件。换机或重装时这些状态不会迁移，需按本手册重新初始化。

---

## 2. 版本与交付物清单

### 2.1 源码基线

| 项 | 值 | 说明 |
|---|---|---|
| 分支 | `share/manage-decouple` | 部署代码所在分支 |
| 父提交 | `0ab215b` | 基线提交 |
| 分支提交 | `93952692426251404cb3d8347608ae531626d807` | 网关行为提交 |

### 2.2 前端成果（主交付：预构建 dist 压缩包）

| 项 | 值 |
|---|---|
| 前端发布版本 | `v0.14.3-20261227T071136Z-093d52a0` |
| 压缩包 | `docs/share/localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz`（仓库内） |
| 压缩包大小 | 37,051,286 字节（约 35.3 MiB） |
| 压缩包 SHA256 | `1faec36848fd0930953490a909353aae16a53b4c5662e692e369ae56a7436faf` |
| 包内文件数 | 5092（不含目录条目） |
| `.map` 文件 | 0（发布产物必须剔除 source map） |
| 包内顶层 | `build/`（SvelteKit 产物）、`serve.py`（边缘服务脚本） |
| `build/index.html` SHA256 | `1b3e50d3511206c162cefb6d9ddf5cbadb86cfdafd6183939b03259510e7a812` |

备选：若压缩包不可用或需自行构建，见同目录 `FRONTEND.md` 的源码构建路径。

### 2.3 上游容器镜像（按锁定摘要拉取，不要改标签漂移）

| 容器 | 镜像 | 摘要（digest 前缀） |
|---|---|---|
| Open WebUI | `ghcr.io/open-webui/open-webui`，版本 `0.14.3` | `49abb55aed2a250949a39c37078a997b8ab3df6a4dee1affc3e52f706349d076` |
| Open Terminal / Codex CLI | `ghcr.io/open-webui/open-terminal` | `d64b8ad16d09e272d1d4b206eb7c82f6f2b028d3da10416fd542caa5a1ca9a25` |

### 2.4 文件映射（仓库内路径）

| 文件 | 仓库内路径 | 用途 |
|---|---|---|
| `docs/share/USER-GUIDE.md` | `docs/share/USER-GUIDE.md` | 给人看的使用说明（普通入口 / 管理员入口 / 邀请码 / 常见问题） |
| `docs/share/DELIVERABLES.md` | `docs/share/DELIVERABLES.md` | 交付清单、大小、SHA256、路径映射 |
| `docs/share/DEPLOY-FOR-AI.md` | `docs/share/DEPLOY-FOR-AI.md` | 本施工图 |
| `docs/share/gateway.env.example` | `docs/share/gateway.env.example` | 网关环境文件模板（仅键名 + 占位值） |
| `docs/share/FRONTEND.md` | `docs/share/FRONTEND.md` | 前端成果获取 / 解包 / 校验 / 备选构建 |
| `docs/share/verify-share.sh` | `docs/share/verify-share.sh` | 验收脚本（输出 PASS/FAIL） |
| `docs/share/localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz` | `docs/share/localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz` | 前端预构建产物（随仓库分发，解压部署用） |

---

## 3. 目录映射（WSL 内）

| 部件 | WSL 路径 | 属主 / 权限 | 说明 |
|---|---|---|---|
| 网关代码 | `/opt/owu-remote/app` | root:root，代码 0644 | 由仓库 `remote/gateway/owu_remote/` 拷贝 |
| 网关 venv | `/opt/owu-remote/venv` | root:root | Python 3.12 虚拟环境，锁定依赖见 `remote/gateway/requirements.txt` |
| 建号服务代码 | `/opt/owu-remote/provision` | root:root，0644 | `provision_server.py` |
| 网关配置 | `/etc/owu-remote/gateway.env` | `0640 root:owu-remote` | **不含密钥**；模板见 `gateway.env.example` |
| 网关状态库 | `/var/lib/owu-remote/`（`state.db`） | `0700 owu-remote:owu-remote`；库文件 `0600` | 会话、邀请码、Passkey 凭证哈希；不进仓库、不打包分发 |
| 管理命令 wrapper | `/usr/local/sbin/owu-remote-admin` | `0750 root:root` | root 调用，内部降权到 `owu-remote` |
| 前端发布根 | `/opt/localgpt-ui/` | root:root | `releases/<ver>/` 与 `current` 软链 |
| 当前前端 | `/opt/localgpt-ui/current` → `releases/<ver>` | root:root 软链 | 切换版本即改软链并重启边缘服务 |
| compose 编排目录 | `/opt/owu-mobile/` | `0700 root:root` | `compose.yaml`、`seccomp/`、`guard.txt`、`secrets/`（secret 0400 root:root） |
| provisioner socket | `/run/owu-remote/provision.sock` | `0660 root:owu-remote` | 目录 `/run/owu-remote` `0750 root:owu-remote` |

---

## 4. 固定架构 / 不可变契约

以下链路、端口、校验规则、用户与权限属于部署契约，不要在未评估影响的情况下改动。

### 4.1 请求链路（自上而下，全部回环转发）

```text
浏览器（手机 / 电脑，纯浏览器，无 App）
  └─ HTTPS 443  Tailscale Funnel（tailscaled 监听 tailscale0:443）
      └─ 127.0.0.1:18443  owu-remote-gateway.service（邀请码模式网关）
          └─ 127.0.0.1:18089  localgpt-ui.service（边缘服务：静态站 + 路径反代）
              ├─ 静态：/opt/localgpt-ui/current/build
              └─ 反代 /api /ws /oauth /openai /ollama /cache /health
                  └─ 127.0.0.1:18080  owu_mobile-webui-1（Open WebUI 0.14.3 容器）
                      └─ Docker 私网 terminal:8000  owu_mobile-terminal-1（Codex CLI，无宿主端口）
```

- 18080 是后端回环端口，**不是**公网入口；18089、18443 也只监听回环。
- 终端容器只在 compose 私有网桥内可达，不发布宿主端口；网关封禁终端/执行类路径。
- 部署前确认 18080/18089/18443/443 未被已有服务占用，避免与已有服务端口冲突。

### 4.2 systemd 服务与运行用户

| 服务单元 | 运行用户 | WorkingDirectory | ExecStart（等价） | 重启策略 |
|---|---|---|---|---|
| `owu-remote-gateway.service` | `owu-remote`（系统用户，nologin） | `/opt/owu-remote/app` | `/opt/owu-remote/venv/bin/python -m owu_remote` | `on-failure`，3s |
| `owu-remote-provision.service` | `root` | — | `/opt/owu-remote/venv/bin/python /opt/owu-remote/provision/provision_server.py --listen /run/owu-remote/provision.sock --upstream http://127.0.0.1:18080 --admin-email <your-native-admin-email> --admin-password-file <your-admin-password-file>` | `on-failure`，2s |
| `localgpt-ui.service` | `User=localgpt-ui` 且 `DynamicUser=yes`（隔离动态用户） | `/opt/localgpt-ui/current` | `/opt/owu-remote/venv/bin/python serve.py --dist /opt/localgpt-ui/current/build --public-origin <your-public-origin>` | `on-failure`，2s |
| `tailscaled.service` | 系统服务 | — | Tailscale 自带 | — |

网关单元加固项：`NoNewPrivileges=true`、`ProtectSystem=strict`、`ProtectHome=true`、`PrivateTmp=true`、`LockPersonality=true`、能力边界清空、`RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`，`ReadWritePaths=/var/lib/owu-remote`。

### 4.3 监听端口契约

| 端口 | 绑定 | 进程 | 说明 |
|---|---|---|---|
| 443 | tailscale0（Tailscale 接口） | tailscaled | Funnel 终止 TLS |
| 18443 | `127.0.0.1` | 网关 | 只回环；Host/Origin/CSRF 校验入口 |
| 18089 | `127.0.0.1` | 边缘服务 | 只回环；Host/Origin 守卫 |
| 18080 | `127.0.0.1:18080 -> 容器 8080` | docker-proxy / Open WebUI | 只回环 |
| 8000 | 容器私网 | terminal | 不发布宿主端口 |

### 4.4 Host / Origin / CSRF 校验

- **网关（18443）**：请求 `Host` 必须等于公网主机名或回环监听主机；`/__owu_remote/` 下所有 POST 必须携带 `Origin` 且等于 `OWU_REMOTE_PUBLIC_ORIGIN`，否则 403。
- **边缘服务（18089）**：`Host` 必须等于公网主机名；`Origin` 必须为公网 origin 或本机回环 origin；WebSocket 握手必须携带合法 Origin；`Sec-Fetch-Site: cross-site` 的非导航请求拒绝。
- **路径封禁**：网关按 Open WebUI 0.14.3 路由清单封禁连接器回调、管理界面、函数、公开分享/克隆、终端/执行、模型配置、直连注册/改密/MFA 等路径；路径只做有限次解码，拒绝编码斜杠/反斜杠与控制字符。
- **Origin 一致性**：`OWU_REMOTE_PUBLIC_ORIGIN` 必须与对外实际访问 origin **完全相等**（scheme + host + 端口），改域名后必须同步该值并重启网关。

### 4.5 Cookie 与 Secure 要求

- 公网链路必须是 HTTPS；公网 origin 下 `OWU_REMOTE_COOKIE_SECURE=1`、`OWU_REMOTE_REQUIRE_UV=1`、`OWU_REMOTE_FORCE_COOKIE_SECURE=1`（HTTPS 模式下配置校验强制开启）。
- 网关自身会话 Cookie：`owu_remote_session`（`Path=/`，HttpOnly，SameSite=Lax，Secure）；设备信任 Cookie `owu_device`；流程 Cookie `owu_remote_flow`（`Path=/__owu_remote`）。
- 转发给上游前剥离网关自身 Cookie；上游回写的 `Set-Cookie` 在 HTTPS 模式下补齐 `Secure` 与 `SameSite=Lax`。
- Open WebUI 侧 compose 变量 `COOKIE_SECURE` 与 `ORIGIN` 必须与公网 HTTPS 一致；本机纯回环调试才可放宽。

### 4.6 provisioner Unix socket 契约

- 路径固定 `/run/owu-remote/provision.sock`；目录 `/run/owu-remote` 属主 `root:owu-remote`，模式 `0750`；socket 属主 `root:owu-remote`，模式 `0660`。
- 只有网关组（`owu-remote`）能连接；provisioner 仅暴露 `POST /internal/create-user`，请求体 `{email,name,password}`，邮箱必须匹配 provisioner 约定的本地别名格式，密码 8–1024 字符。
- provisioner 以 root 启动，从 root-only 文件读取原生管理员密码，仅在内存中使用，不落日志、不回传。

### 4.7 网关环境变量键与含义（值全部占位，模板见 `gateway.env.example`）

| 键名 | 含义 / 默认 | 取值约束 |
|---|---|---|
| `OWU_REMOTE_UPSTREAM` | 网关上游 origin，默认 `http://127.0.0.1:18080`；本部署指向边缘 `http://127.0.0.1:18089` | 必须是回环 http/host:port，不含凭据/路径 |
| `OWU_REMOTE_LISTEN` | 监听 `host:port`，默认 `127.0.0.1:18443` | 只能绑定回环地址 |
| `OWU_REMOTE_PUBLIC_ORIGIN` | 公网完整 origin；为空时 fail-closed（只提供 healthz，代理与认证端点 503） | 公网必须 https；不含 path/query/userinfo |
| `OWU_REMOTE_STATE_DIR` | 状态库目录，默认 `/var/lib/owu-remote` | 网关用户可读写 |
| `OWU_REMOTE_RP_ID` | WebAuthn RP ID，默认取公网 host | 等于公网 host 或其可注册后缀 |
| `OWU_REMOTE_RP_NAME` | 展示名，默认 `OwuMobile` | 自由文本 |
| `OWU_REMOTE_AUTH_MODE` | 认证模式：`invite`（本部署）/ `passkey` | 仅这两种 |
| `OWU_REMOTE_PROVISION_SOCKET` | provisioner socket 绝对路径 | 绝对路径，无空白/控制字符 |
| `OWU_REMOTE_MANAGE_CREDENTIAL_ID` | 管理页允许的 Passkey 凭据标识（16 位十六进制） | 录入管理员 Passkey 后回填 |
| `OWU_REMOTE_COOKIE_SECURE` | 网关 Cookie 是否 Secure，默认 `1` | HTTPS 必须为 `1` |
| `OWU_REMOTE_REQUIRE_UV` | WebAuthn 用户验证要求，默认 `1` | HTTPS 必须为 `1` |
| `OWU_REMOTE_FORCE_COOKIE_SECURE` | 上游 Cookie 强制补 Secure，默认 `1` | HTTPS 必须为 `1` |
| `OWU_REMOTE_TRUST_PROXY` | 是否信任代理来源头，默认 `0` | 仅在核实 Funnel 转发代码与来源地址后再开 |
| `OWU_REMOTE_SESSION_TTL` | 会话总时长（秒），默认 43200 | 正数 |
| `OWU_REMOTE_SESSION_IDLE` | 会话空闲超时（秒），默认 14400 | 正数 |
| `OWU_REMOTE_INVITE_SESSION_TTL` | 邀请模式会话总时长（秒），默认 365 天 | 正数 |
| `OWU_REMOTE_INVITE_SESSION_IDLE` | 邀请模式空闲超时（秒），默认 90 天 | 正数 |
| `OWU_REMOTE_CHALLENGE_TTL` | 一次性挑战有效期（秒），默认 300 | 正数 |
| `OWU_REMOTE_ENROLL_TTL` | 录入令牌有效期（秒），默认 600 | 正数 |
| `OWU_REMOTE_MAX_BODY` | 请求体上限（字节），默认 23,068,672（22 MiB） | 正数 |
| `OWU_REMOTE_UPSTREAM_TIMEOUT` | 上游响应超时（秒），默认 300 | 正数 |
| `OWU_REMOTE_LOG_LEVEL` | 日志级别，默认 `INFO` | — |
| `OWU_REMOTE_MAX_FAILURES` | 限流失败次数，默认 10 | 正数 |
| `OWU_REMOTE_FAILURE_WINDOW` | 限流窗口（秒），默认 300 | 正数 |

### 4.8 管理页契约

- 管理页路径固定 `/__owu_remote/manage`，独立要求管理员 Passkey 验证一次；页内操作在会话有效期内不再重复验证。
- 管理端点：`GET /__owu_remote/manage`（页面）、`GET /manage/session`、`POST /manage/options`、`POST /manage/verify`、`POST /manage/data`、`POST /manage/issue`、`POST /manage/logout`。
- 管理页功能：生成通用一次性邀请码、查看未使用邀请码、查看普通用户与发码/使用记录。
- 普通用户不持有管理员 Passkey；管理凭据只存网关状态库，换机不随迁移恢复。

### 4.9 模型访问初始化（Open WebUI 管理 API，禁止直改 webui.db）

模型可见性由 Open WebUI 的模型授权决定。初始化方式（在 WSL 回环 18080 上，以原生管理员身份调用）：

1. `POST /api/v1/auths/signin`，body `{"email":"<your-native-admin-email>","password":"<...>"}`，取 `token`。
2. `GET /api/v1/models` 列出模型。
3. 逐模型 `POST /api/v1/models/model/access/update`，body：

```json
{
  "id": "<模型 id>",
  "name": "<模型名>",
  "access_grants": [
    {"principal_type": "user", "principal_id": "*", "permission": "read"}
  ]
}
```

- 只授 `user:*` 的 read；不授 write；不使用 `BYPASS_MODEL_ACCESS_CONTROL`；**不直接读写 `webui.db`**；不发真实补全请求做验收。
- 部署者也可按自己的模型连接器配置另行授权；模型清单以自己 Open WebUI 实例为准。

---

## 5. 可替换项清单（由部署者生成并同步到对应位置）

| 可替换项 | 生成位置 | 同步到哪里 |
|---|---|---|
| 公网域名 / Tailscale 主机名 | Tailscale 控制台 / 自有域名 | `OWU_REMOTE_PUBLIC_ORIGIN`、边缘服务 `--public-origin`、Funnel 映射 |
| 安装根路径 | 本机规划（本手册默认 `/opt/owu-remote`、`/opt/localgpt-ui`、`/opt/owu-mobile`） | 各 systemd 单元、安装脚本、env |
| 原生管理员账号（Open WebUI 首个管理员） | Open WebUI 首次启动注册 / 现有实例 | provisioner `--admin-email`、管理员密码文件、模型授权脚本 |
| 管理员密码文件 | 本机 root-only 文件（0400 root:root） | provisioner `--admin-password-file` |
| 管理员 Passkey 凭据 | 管理页录入流程生成 | `OWU_REMOTE_MANAGE_CREDENTIAL_ID` |
| 普通用户名 / 密码 | 普通用户在注册页自行指定（或部署者代设） | 落 Open WebUI 原生账号；不进仓库 |
| 邀请码 | 管理页 `POST /manage/issue` 生成，10 分钟有效、一次性、新码替代旧码 | 由机主手工转发给受邀人 |
| Codex / ChatGPT 登录态 | 部署者本人在浏览器与终端容器内完成 | 终端卷 `owu_mobile_codex`；不外发 |
| compose secret（`webui` / `terminal`；`siwc` 为脚本生成的预留项，compose 当前未引用） | 本机生成的随机强值（脚本 `scripts/bootstrap.sh` 可生成） | `/opt/owu-mobile/secrets/`，0400 root:root |

---

## 6. 逐步部署命令与期望结果

> 以下命令在 WSL 内以 root 执行（`wsl -d <your-wsl-distro> -u root -- bash -lc "..."`）；Windows 侧 PowerShell 入口脚本 `remote/scripts/remote.ps1` 可串联等价动作。长脚本建议落成 `.sh` 文件再执行，避免引号转义问题。
> 路径中的 `<...>` 全部替换为实际值；未列出的 secret 值不要写进任何文档或聊天。

### 6.0 开工前硬性条件（全部通过再继续）

**先把所有第三方依赖安装并验证完，再开始 6.1 之后的实施。**

| 依赖 / 条件 | 准备动作 | 验证命令 / 通过标准 |
|---|---|---|
| Windows + WSL2 + systemd | 按第 1 节启用 WSL2 与 `/etc/wsl.conf` 的 `systemd=true`，重启 WSL | `wsl -l -v` 中发行版 `VERSION=2`；`systemctl is-system-running` 正常；`ls -l /dev/net/tun` 存在 |
| Docker Engine + Compose | 在 WSL 内安装 Docker Engine 并设为 systemd 服务 | `systemctl is-active docker` 为 `active`；`docker compose version` 正常 |
| 基础工具 | 安装 Git、Python 3（含 venv）、curl、tar | `git --version`、`python3 --version`、`python3 -m venv --help`、`curl --version` 均成功 |
| Tailscale + Funnel | 在 WSL 内安装 tailscaled 并登录 Tailscale，在控制台确认 Funnel 可用于你的账号/域名（步骤见 6.6；此阶段可先完成第三方安装和登录） | `tailscale version` 正常；`tailscale status` 显示已登录；`tailscale funnel status` 可读取 |
| 容器镜像 | 按 2.3 节锁定版本与摘要准备 `/opt/owu-mobile/compose.yaml`，先拉取镜像，不要直接启动业务 | `docker compose -f /opt/owu-mobile/compose.yaml pull` 成功；`docker image inspect` 的 digest 与 2.3 节一致 |
| 资源余量 | 确认磁盘与内存满足容器、镜像和日志空间 | `df -h /`、`free -h` 无明显不足（建议至少 4 核 / 8 GB / 20 GB 可用磁盘） |
| 账号与授权 | 部署者本人可登录自己的 Codex / ChatGPT 账号，并可在浏览器完成 Open WebUI 管理员注册与连接器授权 | 本人可正常打开授权页面；本包不代登录、不复制验证码或授权链接 |
| 端口 | 部署前确认 18080 / 18089 / 18443 / 443 未被已有服务占用 | `ss -ltnp` 中无冲突监听；如有占用先解决再继续 |

只要有一项未通过，先补齐该项，不要进入 6.1；否则会在部署中途失败并留下半成品。

### 6.1 准备与核对

```bash
# 确认 systemd 已启用、tun 可用、Docker 与 Tailscale 状态
systemctl is-system-running || true
ls -l /dev/net/tun
systemctl is-active docker
```

期望：systemd 正常运行；`/dev/net/tun` 存在；docker 可运行。

### 6.2 启动 Open WebUI 与终端容器

1. 按基线 `compose.yaml`、`images.lock`、`seccomp/terminal.json` 准备 `/opt/owu-mobile/`（compose 文件、seccomp、`guard.txt`；`guard.txt` 内容可为一句只读隔离说明，权限 0444，`scripts/bootstrap.sh` 会自动生成）。
2. 在 `/opt/owu-mobile/.env` 写本机变量（值占位）：

```dotenv
ORIGIN=<your-public-origin>
COOKIE_SECURE=true
```

3. 创建外部数据卷（compose 中声明为 external）：

```bash
docker volume create owu_mobile_data
docker volume create owu_mobile_project
docker volume create owu_mobile_codex
```

4. 准备 `secrets/webui`、`secrets/terminal`（compose 引用；可一并生成 `secrets/siwc` 作为预留），随机 64 位十六进制，`secrets/*` 0400 root:root，`secrets/terminal` 属主 1000:1000（也可用 `scripts/bootstrap.sh` 一次生成全部 secret 与 `guard.txt`）。
5. 拉起容器：

```bash
cd /opt/owu-mobile
docker compose up -d
docker ps --format '{{.Names}} | {{.Status}} | {{.Ports}}'
```

期望：`owu_mobile-webui-1` 最终 `healthy`，监听 `127.0.0.1:18080->8080`；`owu_mobile-terminal-1` running，无宿主端口。

6. 部署者本人在浏览器回环 `http://127.0.0.1:18080` 完成原生管理员注册与连接器（ChatGPT Connect / 模型源）配置；终端容器内完成 Codex 登录。这些是账号侧动作，本包不代做。

### 6.3 安装网关（venv + 代码 + env + systemd 单元）

仓库 `remote/deploy/install.sh` 幂等安装的是**网关本身**：建系统用户 `owu-remote`、创建/复用 venv、安装 `remote/gateway/requirements.txt` 依赖、拷贝 `remote/gateway/owu_remote/*.py` 到 `/opt/owu-remote/app/owu_remote/`、生成 `/etc/owu-remote/gateway.env`、安装管理 wrapper `/usr/local/sbin/owu-remote-admin` 与网关 systemd 单元、重载并重启、执行 `/__owu_remote/healthz` 检查。
它**不安装** provisioner（见 6.4）、边缘服务与前端（见 6.5），也不写 `OWU_REMOTE_AUTH_MODE`、`OWU_REMOTE_PROVISION_SOCKET`、`OWU_REMOTE_MANAGE_CREDENTIAL_ID` 三个键（需在 6.4 / 6.7 后续步骤手工补写到 `/etc/owu-remote/gateway.env`）。

```bash
cd /mnt/c/<path-to-checkout>/mobile-webui   # 或把仓库拷贝到 WSL 可访问路径
bash remote/deploy/install.sh \
  --upstream http://127.0.0.1:18089 \
  --listen 127.0.0.1:18443 \
  --public-origin <your-public-origin>
```

等价手工步骤（脚本不可用时）：

1. `groupadd --system owu-remote`；`useradd --system --gid owu-remote --home-dir /var/lib/owu-remote --shell /usr/sbin/nologin --no-create-home owu-remote`。
2. 建目录：`/opt/owu-remote/app`、`/opt/owu-remote/provision`、`/etc/owu-remote`（0750 root:owu-remote）、`/var/lib/owu-remote`（0700 owu-remote:owu-remote）。
3. `python3 -m venv /opt/owu-remote/venv`；用 `remote/gateway/requirements.txt` 装依赖。
4. 拷贝 `remote/gateway/owu_remote/*.py` 到 `/opt/owu-remote/app/owu_remote/`（0644）。
5. 按 `gateway.env.example` 写 `/etc/owu-remote/gateway.env`（0640 root:owu-remote）。
6. 安装 `remote/deploy/owu-remote-admin.sh` 到 `/usr/local/sbin/owu-remote-admin`（0750 root:root）；安装 `remote/deploy/owu-remote-gateway.service` 到 `/etc/systemd/system/`，`systemctl daemon-reload`，`systemctl enable --now owu-remote-gateway`。

> 注意：`install.sh` 重跑时会重写 `gateway.env`，只保留上游/监听/公网 origin 及白名单调优键，**不会保留** `OWU_REMOTE_AUTH_MODE`、`OWU_REMOTE_PROVISION_SOCKET`、`OWU_REMOTE_MANAGE_CREDENTIAL_ID`；重跑脚本后需重新补写这三项并 `systemctl restart owu-remote-gateway`。

期望：`systemctl is-active owu-remote-gateway` = active；`curl -H "Host: <your-public-host>" http://127.0.0.1:18443/__owu_remote/healthz` 返回 200 且 `"configured": true`、`"ok": true`。

### 6.4 安装建号服务 provisioner

1. 拷贝 `remote/scripts/provision_server.py` 到 `/opt/owu-remote/provision/`（0644 root:root）。
2. 按 `remote/scripts/owu-remote-provision.service` 安装单元；`ExecStart` 中的 `--admin-email`、`--admin-password-file` 替换为第 5 节的原生管理员凭据位置。
3. `systemctl daemon-reload && systemctl enable --now owu-remote-provision`。

期望：服务 active；`ls -l /run/owu-remote/provision.sock` 为 `root:owu-remote 0660`。

### 6.5 解包前端产物并注册边缘服务

详见 `FRONTEND.md`。要点：

1. 校验压缩包 SHA256 与大小（第 2.2 节）。
2. 解包到 `/opt/localgpt-ui/releases/<ver>/`；确认 `build/index.html` 存在、无 `.map`、无 `node_modules`/`.git`/日志。
3. `serve.py` 放入 release 根目录（压缩包已带），可执行位保留。
4. 切软链：`ln -sfn -- releases/<ver> /opt/localgpt-ui/.current.new && mv -Tf -- /opt/localgpt-ui/.current.new /opt/localgpt-ui/current`。
5. 按第 4.2 节安装 `localgpt-ui.service`（`User=localgpt-ui`、`DynamicUser=yes`，`ExecStart` 用 `--dist /opt/localgpt-ui/current/build --public-origin <your-public-origin>`），`systemctl daemon-reload && systemctl enable --now localgpt-ui`。

期望：`curl -H "Host: <your-public-host>" http://127.0.0.1:18089/health` 返回 200 `{"status":true}`；裸回环 `curl http://127.0.0.1:18089/health` 返回 403。

### 6.6 Tailscale 安装、登录与 Funnel

```bash
bash remote/scripts/remote-ctl.sh tailscale-install
bash remote/scripts/remote-ctl.sh tailscale-up --hostname <your-host>
# 退出码 10：在本人浏览器打开打印的登录链接并授权；退出码 11：在控制台批准 Funnel
bash remote/scripts/remote-ctl.sh funnel-up
```

期望：`funnel-up` 输出 `REMOTE_URL=<your-public-origin>/`；`tailscale serve status` 显示 443 映射到 `http://127.0.0.1:18443`。

### 6.7 录入管理员 Passkey 并启用管理入口

管理入口要求 `OWU_REMOTE_AUTH_MODE=invite` 且已配置 `OWU_REMOTE_MANAGE_CREDENTIAL_ID`；而 `/__owu_remote/enroll` 录入页只在 `passkey` 模式下开放。首次部署尚未配置凭据时，按下面两步完成：

1. 确认 `/etc/owu-remote/gateway.env` 为 `OWU_REMOTE_AUTH_MODE=passkey`（或该键未设置，默认即 passkey），执行 `systemctl restart owu-remote-gateway`。
2. 生成一次性录入链接并完成录入：

```bash
owu-remote-admin enroll-token --ttl 600
```

   在本人浏览器打开输出的 `https://<your-public-origin>/__owu_remote/enroll#token=...`（token 在 URL fragment，不进服务端日志），用浏览器/系统内置 Passkey 完成录入。
3. 列出已录入凭证，取 16 位凭据标识：

```bash
owu-remote-admin list-credentials
```

   输出形如 `<16位十六进制 id_prefix>  label=...`；`id_prefix` 即管理页要绑定的凭据标识。
4. 编辑 `/etc/owu-remote/gateway.env`，写入：
   - `OWU_REMOTE_AUTH_MODE=invite`
   - `OWU_REMOTE_PROVISION_SOCKET=/run/owu-remote/provision.sock`
   - `OWU_REMOTE_MANAGE_CREDENTIAL_ID=<上一步的 16 位 id_prefix>`

   然后执行 `systemctl restart owu-remote-gateway`。
5. 验证：`curl -H "Host: <your-public-host>" http://127.0.0.1:18443/__owu_remote/manage` 返回 200（管理页正文）。

> 以后补录 / 重绑 Passkey 同理：临时把 `OWU_REMOTE_AUTH_MODE` 改回 `passkey` 并重启网关 → `enroll-token` 录入 → 用 `list-credentials` 取新 `id_prefix` 写入 `OWU_REMOTE_MANAGE_CREDENTIAL_ID` → 改回 `invite` 并重启网关。

### 6.8 普通用户邀请码注册 / 登录 / 聊天

1. 浏览器打开 `<your-public-origin>/__owu_remote/manage`，完成管理员 Passkey 验证，在「生成邀请码」页生成一次性邀请码，手工转发给受邀人。
2. 受邀人打开 `<your-public-origin>/__owu_remote/login`，凭邀请码注册用户名 + 密码；已有账号可用账号密码 + 邀请码登录。
3. 登录后进入对话界面；模型列表来自第 4.9 节授权的模型；刷新或重登后模型列表生效（缓存约 1 分钟）。

### 6.9 模型授权开放

按第 4.9 节调用管理 API，把需要开放的模型设为 `user:* / read`；复核 `GET /api/v1/models` 中目标模型均含该授权，且无 write 授权。

### 6.10 运行验收脚本

```bash
bash docs/share/verify-share.sh
```

脚本逐项输出 PASS/FAIL，末行给汇总；脚本顶部变量按本机环境调整（origin、host、端口、期望 release 版本）。

### 6.11 交付给使用者

验收通过后，把下面两个实际可访问的网址连同 `docs/share/USER-GUIDE.md` 一起交给使用者（域名以本机实际生成的公网地址为准）：

- **普通用户入口**：`<your-public-origin>/`
- **管理员入口**：`<your-public-origin>/__owu_remote/manage`

其中管理员入口只用于 Passkey 验证、生成邀请码和查看用户，不提供聊天；普通用户日常只使用普通入口。

---

## 7. 验收清单（对应 `verify-share.sh`）

脚本自动检查项：

- [ ] `owu-remote-gateway`、`owu-remote-provision`、`localgpt-ui`、`tailscaled` 四个服务 active / enabled。
- [ ] 18443、18089、18080 均监听 `127.0.0.1`；443 由 tailscaled 监听。
- [ ] 带 `Host: <your-public-host>` 的 18443 `/__owu_remote/healthz` 返回 200，body 含 `"ok": true` 与 `"configured": true`。
- [ ] 带 Host 头的 18089 `/health` 返回 200 `{"status":true}`；裸回环访问 18089 返回 403。
- [ ] 管理页 `GET /__owu_remote/manage` 带 Host 头返回 200，含管理页关键文案；带正确 `Origin` 的未登录 `POST /manage/data` 返回 401；带错误 `Origin` 的 POST 返回 403。
- [ ] 18080 `/health` 返回 200 `{"status":true}`。
- [ ] provisioner socket 存在，属主 `root:owu-remote`，模式 0660；状态目录 `/var/lib/owu-remote` 为 0700 owu-remote。
- [ ] 容器：`owu_mobile-webui-1` healthy，`owu_mobile-terminal-1` running。

需人工 / 浏览器复核项（脚本不代做真实登录与补全）：

- [ ] 受邀人凭邀请码注册成功，重登后能进入对话界面。
- [ ] 普通用户可见预期模型列表；能发起一次对话并收到流式回复（真实模型请求由部署者在自己环境确认）。
- [ ] 管理页能看到用户记录与邀请码使用记录。

---

## 8. 常见失败对照表

| 现象 | 可能原因 | 检查 / 处理 |
|---|---|---|
| 带域名访问 18089 / 18443 返回 403 Forbidden | Host 守卫拒绝：请求 Host 与公网主机名不一致；或经错误代理 | 核对浏览器地址栏域名；`curl -H "Host: <your-public-host>" http://127.0.0.1:<port>/health` 对比裸回环结果；确认 `--public-origin` 与 Funnel 域名一致 |
| 登录后立刻被打回登录页 | Cookie 未下发/被浏览器拦截；公网不是 HTTPS 导致 Secure Cookie 不落；Cookie 域不匹配 | 确认公网链路为 HTTPS；检查浏览器 Cookie 拦截；清除旧站点 Cookie 重试；核对 `ORIGIN`/`COOKIE_SECURE` |
| POST 被 403（CSRF） | `Origin` 缺失或不等于 `OWU_REMOTE_PUBLIC_ORIGIN`；Origin 多值 | 核对公网 origin 配置；页面必须从同一 origin 打开；不要跨域嵌入 |
| 网关日志报 socket 权限 / 连接被拒 | provisioner socket 属主/组/模式不对，或目录权限过宽 | 核对 `/run/owu-remote` 0750 root:owu-remote、socket 0660 root:owu-remote；重启 provisioner 后等待 socket 重建 |
| `no such socket` / 503 admin_unavailable | provisioner 未启动或崩溃；socket 被清理 | `systemctl status owu-remote-provision`；`journalctl -u owu-remote-provision -n 50`；重启后重新探测 socket |
| 502 upstream unavailable | 上游不可达：先查 18089 边缘服务，再查 18080 容器 | 逐级 `curl` 18089 `/health`、18080 `/health`；`docker ps` 看容器状态；`journalctl -u localgpt-ui`、`journalctl -u owu-remote-gateway` |
| 504 upstream timeout | 上游响应超过 `OWU_REMOTE_UPSTREAM_TIMEOUT`（默认 300s） | 查上游慢/卡死与资源占用；必要时上调超时；区分是模型长回复还是上游挂死 |
| 端口占用 | 18080/18089/18443/443 被其他进程占用 | `ss -ltnp` 核对占用进程；释放端口或调整本部署上游/监听配置，避免与已有服务冲突 |
| Funnel 已开但公网打不开 | 上游未起 / 网关未起 / WSL 未运行 / Tailscale 未登录 | `remote-ctl.sh status`；逐级核对 18089、18080；确认 tailscaled Running、Funnel 映射 ours |
| 邀请码注册失败 | 邀请码错误/过期/已用；用户名不符规则；被限流 | 管理页重新生成邀请码（新码替代旧码）；用户名 2–32 字符、不含 `@`/空白/控制符；429 稍后重试 |
| 模型列表为空 | 模型未授权；连接器未配置；列表缓存未刷新 | 按第 4.9 节授权；回环检查连接器状态；刷新页面或重登 |
| 改了域名后 403 | `OWU_REMOTE_PUBLIC_ORIGIN` 与实际域名不符 | 用 `configure --public-origin <new-origin>` 同步并重启网关；边缘服务 `--public-origin` 一并更新后重启 |

---

## 9. 回滚

### 9.1 服务级回滚

- 网关代码：保留 `/opt/owu-remote/app.bak-<ts>` 与 `/etc/owu-remote/gateway.env.bak-<ts>`；回滚时把备份目录换回 `/opt/owu-remote/app`、env 换回 `/etc/owu-remote/gateway.env`（0640 root:owu-remote），`systemctl restart owu-remote-gateway`，再跑 healthz 核对。
- provisioner：备份 `/opt/owu-remote/provision.bak-<ts>`，换回后 `systemctl restart owu-remote-provision`，等待 socket 重建并核对属主权限。
- 失败自动回滚由安装脚本 trap 兜底；手工回滚后必须重跑第 7 节验收。

### 9.2 前端 release 回滚

保留上一版 `/opt/localgpt-ui/releases/<上一版本>/`，切软链：

```bash
ln -sfn -- releases/<上一版本> /opt/localgpt-ui/.current.new
mv -Tf -- /opt/localgpt-ui/.current.new /opt/localgpt-ui/current
systemctl restart localgpt-ui.service
```

核对 18089 `/health` 与静态 `index.html` 哈希。

### 9.3 备份恢复

- 状态库 `/var/lib/owu-remote/state.db` 备份前先停 `owu-remote-gateway`，避免 SQLite 拷贝不一致；恢复后重启并核对 `owu-remote-admin status`。
- Open WebUI 数据在外部卷 `owu_mobile_data`；项目卷 `owu_mobile_project`；Codex 登录态卷 `owu_mobile_codex`。`docker compose down` 不删除外部卷；恢复卷后重建容器。
- secret 文件、env、状态库等同凭据材料按敏感数据保管，不进仓库、不贴聊天/截图/日志。

### 9.4 清理顺序（彻底下线）

1. `remote-ctl.sh funnel-down` 关闭公网映射；
2. 停 `localgpt-ui`、`owu-remote-gateway`、`owu-remote-provision`；
3. `docker compose down`（保留外部卷，按需另行备份/删除卷）；
4. 卸载网关单元与 wrapper（`remote-ctl.sh uninstall`，`--purge` 才删除状态库与系统用户）；
5. 删除前端 release 目录与 compose 目录（确认无需回滚后）。

---

## 10. 边界与注意事项

- 本手册不包含真实模型对话的可用性保证；长回复、大文件、流式体验受 Funnel 带宽与上游容量约束。
- 电脑睡眠、关机、断网或 WSL 停止后入口不可用；Windows 登录前 WSL 不自动可用。
- 换机器时 Passkey 凭证、会话、邀请码与状态库不会迁移，需重新录入与注册。
- 部署前确认本部署使用的端口未被本机其他服务占用；如已有服务占用，先调整或停用冲突服务再部署。
