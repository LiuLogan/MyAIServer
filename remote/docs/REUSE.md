# remote/ 复用指南：换机器 / 换上游

> 本文说明如何把 `remote/` 模块复用到另一台 Windows + WSL2 电脑，或把上游换成其他同构服务；以及卸载、回滚与备份注意事项。模块设计见 [`DESIGN.md`](DESIGN.md)，日常运维见 [`../README.md`](../README.md)。

## 1. 适用范围

- **场景 A**：另一台 Windows 11 电脑 + WSL2 发行版，复用同一套网关 + Funnel 入口。
- **场景 B**：同一台机器，上游从 Open WebUI 换成其他监听回环的同构 Web 服务（自己评估路由清单是否匹配）。
- 复用前提：本模块只做“回环反向代理 + Passkey MFA”，不绑定 Open WebUI 业务代码；但封禁路由清单是按 Open WebUI 0.14.3 路由写的，换上游时必须复核。

## 2. 前置条件（新机器）

| 项 | 要求 |
|---|---|
| 操作系统 | Windows 11，WSL2 可用，PowerShell 7（`pwsh`） |
| WSL 发行版 | Ubuntu 24.04.5（noble）；`/etc/wsl.conf` 启用 `systemd=true` |
| 内核 | `/dev/net/tun` 可用（`tun` 模块） |
| Python | 3.12；`python3.12-venv` 缺失时安装脚本会 apt 安装 |
| 网络 | WSL 内可访问 apt 源与 `pkgs.tailscale.com` |
| Tailscale | 免费 Personal 套餐账号；浏览器可完成一次授权 |
| Tailscale 位置 | **只在 WSL 内运行 Tailscale**；Windows 宿主不要同时安装/运行 |
| 上游 | 目标服务已监听 `127.0.0.1:<port>` 且本机可访问 |

## 3. 新机器复用步骤

### 3.1 拷贝仓库

把本仓库（含 `remote/` 目录）拷到新机器任意路径，例如 Windows 侧：

```
C:\Users\<user>\Documents\Codex\<project>\mobile-webui
```

WSL 内对应路径为 `/mnt/c/Users/<user>/Documents/Codex/<project>/mobile-webui`。仓库内不含任何密钥、令牌或状态库。

### 3.2 安装网关与入口

在仓库根目录（PowerShell 7）执行，按目标环境调整参数：

```powershell
pwsh -NoProfile -File remote\scripts\remote.ps1 setup `
  -Distro OwuMobile `
  -Upstream http://127.0.0.1:18080 `
  -Port 18443 `
  -Hostname owu-mobile
```

### 3.3 完成一次性授权

1. 退出码 **10**：按输出打开 Tailscale 登录链接，机主本人浏览器同意；完成后重跑 `setup`。
2. 退出码 **11**：按提示在 Tailscale 控制台批准 Funnel；完成后重跑 `setup`。
3. 运行 `remote.ps1 enroll` 生成一次性链接，在手机/电脑浏览器创建首个 Passkey。

### 3.4 核对状态

```powershell
pwsh -NoProfile -File remote\scripts\remote.ps1 status
```

确认 `active=active`、`healthz` 返回 `configured=true`、`funnel` 已启用、`REMOTE_URL` 为 `https://<hostname>.<tailnet>.ts.net/`。

## 4. 参数清单

### 4.1 Windows 脚本参数（`remote.ps1`）

| 参数 | 默认值 | 说明 |
|---|---|---|
| `-Distro` | `OwuMobile` | WSL 发行版名；`wsl -l -v` 可查 |
| `-Upstream` | `http://127.0.0.1:18080` | 上游地址；只允许回环 http/https |
| `-Port` | `18443` | 网关监听端口（回环） |
| `-Hostname` | `owu-mobile` | Tailscale 主机名；合法字符 `[a-z0-9-]`，需符合主机名规范 |
| `-PublicOrigin` | 空 | 公网 Origin；`configure` 动作必填，形如 `https://<host>.<tailnet>.ts.net` |
| `-Purge` | 关 | `reset`/`uninstall` 时是否清空状态库与凭证 |

### 4.2 WSL 脚本参数（`remote-ctl.sh`）

| 动作 | 参数 |
|---|---|
| `install` | `--upstream U`、`--listen L`、`--public-origin O`（`""` 清空） |
| `configure` | `--public-origin URL`（必填） |
| `tailscale-up` | `--hostname N`、`--auth-key-file F` |
| `enroll` | `--ttl N`（秒） |
| `reset` | `--purge-credentials` |
| `uninstall` | `--purge` |

### 4.3 安装路径约定（新机器 WSL 内）

| 部件 | 路径 |
|---|---|
| 代码 | `/opt/owu-remote/app` |
| venv | `/opt/owu-remote/venv` |
| 配置 env | `/etc/owu-remote/gateway.env`（`0640` root:owu-remote） |
| 状态库 | `/var/lib/owu-remote`（`0700` owu-remote） |
| 管理 wrapper | `/usr/local/sbin/owu-remote-admin` |
| systemd 单元 | `/etc/systemd/system/owu-remote-gateway.service` |
| 系统用户 | `owu-remote`（`nologin`） |

## 5. 更换上游服务

1. 上游必须监听回环（`127.0.0.1` / `::1` / `localhost`）；网关配置校验拒绝非回环上游。
2. 安装时用 `-Upstream`（或 `install --upstream`）指向新地址，例如 `http://127.0.0.1:3000`。
3. **复核封禁路由清单**：`DESIGN.md` §6.2 的三条规则面向 Open WebUI 路由；新上游若有自己的管理端点、回调、分享、终端入口，需在 `policy.py` 的 `FORBIDDEN_PATTERNS` 补充对应规则，并同步评估 nginx 示例。
4. 上游会话 Cookie、WebSocket 路径、上传上限需与新服务对齐；`OWU_REMOTE_MAX_BODY`、`OWU_REMOTE_UPSTREAM_TIMEOUT` 按需要调整。
5. 换上游后先跑 `remote.ps1 test` 与 `remote.ps1 selftest`，再用本机回环访问验证，最后再 `funnel-up` 开放公网。

## 6. 卸载与回滚

### 6.1 卸载网关（保留状态）

```powershell
pwsh -NoProfile -File remote\scripts\remote.ps1 uninstall
```

等价 WSL：`remote-ctl.sh uninstall`。行为：关闭并禁用服务、删除单元/wrapper、删除 `/opt/owu-remote` 与 `/etc/owu-remote`；**保留** `/var/lib/owu-remote` 状态库；不卸载 Tailscale 软件包；不动主项目 compose/卷/容器。

### 6.2 彻底清除（含状态）

```powershell
pwsh -NoProfile -File remote\scripts\remote.ps1 uninstall -Purge
```

同时删除 `/var/lib/owu-remote`、系统用户与组；Passkey 凭证、会话、录入令牌全部清除。

### 6.3 回滚到“仅本机”状态

1. `remote.ps1 funnel-down`（或 `funnel reset`）关闭公网入口；
2. 需要时再 `uninstall` 移除网关；
3. 主项目回滚另见仓库根目录 `README.md` §7 与 `docs/restore.md`（compose/镜像/数据卷）。

## 7. 备份注意事项

- **状态库不进仓库**：`/var/lib/owu-remote/state.db`（Passkey 凭证公钥、会话哈希、录入令牌哈希）不随 git 分发；`/etc/owu-remote/gateway.env` 也不在仓库内。
- **不在主项目备份归档内**：主项目 `scripts/backup.sh` 只覆盖 `/opt/owu-mobile` 与 Docker 数据卷；remote 状态库与 env **默认不包含**在该归档中。换机或灾备时需单独评估是否备份 `/var/lib/owu-remote` 与 `/etc/owu-remote/gateway.env`。
- **Passkey 不随迁移自动恢复**：换机器或清空状态后，原有 Passkey 无法在新环境直接使用；需要在新环境重新走 enroll 流程注册新凭证。
- 备份状态库前应先停止 `owu-remote-gateway` 服务，避免 SQLite 拷贝不一致；恢复后重启服务并核对 `owu-remote-admin status`。
- 任何备份介质上的状态文件都应按敏感数据对待（等同会话/认证材料）；不要贴进聊天、截图或日志。

## 8. 复用检查清单

- [ ] WSL2 + systemd + `/dev/net/tun` 就绪
- [ ] Tailscale 只在 WSL 内运行，宿主侧未同时运行
- [ ] 上游回环地址本机可访问
- [ ] `setup` 完成 10/11 退出码对应的机主授权
- [ ] 首个 Passkey 已通过 enroll 链接创建
- [ ] `status` 显示 `configured=true`、funnel 启用、URL 正确
- [ ] `test` 与 `selftest` 通过
- [ ] 换上游时已复核封禁路由清单
- [ ] 已知悉状态库需单独备份、换机需重新注册 Passkey
