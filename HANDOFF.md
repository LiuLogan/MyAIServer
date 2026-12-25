# OwuMobile 机主一次性交接清单（2026-12-25）

**一句话**：本机服务、管理员、Functions、`/openai/config`、Machine 连接、Codex 沙箱、备份与探针全部就绪；**只剩两件必须你本人在电脑上点浏览器完成的事——ChatGPT 官方授权（随后在 `/siwc/admin` 勾选模型）和 Codex device-auth 登录**。外网/手机入口缺域名与获准网关，**当前阻塞**；目前只有这台 Windows 电脑的本机浏览器可用。

## 0. 一分钟状态自查（只读，不暴露任何密钥）

在 `C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui` 下打开 PowerShell 7：

```powershell
pwsh -NoProfile -File scripts\service.ps1 status
$env:WSL_UTF8='1'
wsl.exe -d OwuMobile -u root -- bash -lc "cd /opt/owu-mobile && docker compose ps --format '{{.Service}} {{.Status}} {{.Ports}}' && docker compose exec -T terminal codex login status"
wsl.exe -d OwuMobile -u root -- bash -lc "curl -s http://127.0.0.1:18080/api/config | python3 -c 'import sys,json;d=json.load(sys.stdin);f=d[\"features\"];print(\"onboarding=\",d.get(\"onboarding\"),\"signup=\",f.get(\"enable_signup\"),\"login_form=\",f.get(\"enable_login_form\"))'"
```

当前应看到：`terminal Up 8000/tcp`、`webui Up (healthy) 127.0.0.1:18080->8080/tcp`、`health.status=True`、`active-marker=present keepalive=running`；`codex login status` = `Not logged in`；`onboarding=None signup=False login_form=True`。

> 完整探针（只读 + 自清理）：`$env:WSL_UTF8='1'; wsl.exe -d OwuMobile -u root -- bash /mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/scripts/probe.sh`，应 exit 0 并看到 `boundaries-ok`、`sandbox-ok`、`sandbox-outside-blocked`、`sandbox-home-blocked`、`sandbox-network-blocked`、`/health 200`、`/api/files/list 404`、`{"status":true}`。

## 1. 上线与体验（现在能做什么、不能做什么）

| 项 | 现状 |
|---|---|
| **本机入口** | 这台 Windows 电脑的浏览器打开 **http://127.0.0.1:18080**（只监听本机回环；其他设备/手机当前不可达） |
| 管理员账号 | `admin@owu-mobile.local`；随机强密码**只在 WSL `/opt/owu-mobile/secrets/admin`（`0400`）**。需要时你在 WSL 终端里自己看：`wsl.exe -d OwuMobile -u root -- cat /opt/owu-mobile/secrets/admin`——**不要贴进聊天/截图/日志** |
| 现在就能体验 | 登录管理界面；`/siwc/admin` 可打开（显示未连接）；Codex 沙箱与工作区（隔离/断网探测通过）；`service.ps1 start/stop/status`；备份/恢复脚本；`probe.sh` |
| 还不能体验 | GPT 对话（ChatGPT OAuth 未授权，`/siwc/v1/models` 返回 503，属预期）；`codex/` 模型（Codex 未登录）；历史导入/附件/真机/流量（T02/T04/T07–T10 未测） |
| **外网/手机入口** | **阻塞**：没有可用域名与获准的 HTTPS+MFA 网关；`gateway/nginx.conf.example` 只是示例（`_mfa_verify` 默认 403），未启用。入口就绪前**只在本机用**，不要把 18080 做端口转发/暴露公网；本轮不做真机验收 |
| 当前验收结论 | T01–T11：**通过 0 / 失败 0 / 阻塞 11**（未授权、未登录前不判任何整项通过） |

## 2. 必须机主本人做（助手不得代做）

| # | 做什么 | 为什么必须你本人 | 成功标志 |
|---|---|---|---|
| 1 | **ChatGPT 官方授权**：先在 PowerShell 开一个窗口运行 `cd C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui` → `python scripts\callback.py`（只监听 `127.0.0.1:1455`，600 秒超时，成功/超时自动退出）；保持窗口开着，浏览器用管理员登录 http://127.0.0.1:18080 后打开 http://127.0.0.1:18080/siwc/admin → 点 **Continue with ChatGPT** → 完成 OpenAI 登录与同意 | 涉及你的 OpenAI 账号登录、同意与可能出现的验证码 | 页面显示已连接；`callback.py` 自动退出；`/siwc/admin/status` 的 `connected` 变 true |
| 1b | 授权时/授权后到 ChatGPT 用量或设置页确认 **“额外积分消费（additional credits）”处于关闭**（`/siwc/admin` 有用量入口） | 账号消费偏好只能你本人决定；助手不代改、不购买积分 | 确认为关闭；若与预期不符先停下并记录 |
| 2 | 授权成功后回到 `/siwc/admin` **勾选要暴露的模型** → Save changes；刷新 http://127.0.0.1:18080 ，模型选择器应出现 `ChatGPT/...`（必要时访问 `/api/models?refresh=true` 后再刷新） | 暴露哪些模型由你决定 | `/siwc/v1/models` 不再 503；`/api/v1/models` 出现模型 |
| 3 | **Codex device-auth 登录**：`wsl.exe -d OwuMobile -u root -- bash -lc "cd /opt/owu-mobile && docker compose exec terminal codex login --device-auth"`，在浏览器打开它给的链接并输入一次性设备码（由你本人操作；不要把设备码/授权码发到聊天） | 账号登录和设备码必须你本人 | `codex login status` 显示 ChatGPT 登录（而不是 API key） |

> **已由主智能体完成、你无需重复**：创建管理员；通过 `/api/v1/functions` 安装并启用 `chatgpt_connect_owu`（event）与 `chatgpt_responses_history`（filter，global）；`/openai/config` 设为 `http://127.0.0.1:8080/siwc/v1` + `api_type=responses`（内部 key 64 位）；Machine `owu-terminal`（`http://terminal:8000`）验证并保存；重启 webui 后 `/siwc` 路由就绪。
>
> **兼容性注意**：Open WebUI 0.14.3 的函数启停事件名是 `function.enabling` / `function.disabling`，connector v0.5.0 监听旧名 `function.enable_started` / `function.disable_started`。今后在界面**启用/停用 Functions 后必须重启 webui** 才会安装或清理 `/siwc` 路由：`wsl.exe -d OwuMobile -u root -- bash -lc "cd /opt/owu-mobile && docker compose restart webui"`，等 `/siwc/admin` 能打开再继续。

## 3. 授权后做一次“最小 GPT 连通性验证”（省 token）

1. 打开 http://127.0.0.1:18080 ，登录管理员，新建一个对话。
2. 模型**只选一个较老/轻量的 `ChatGPT/...` 模型**（以你勾选后在模型选择器里可见的最轻/最旧款为准，不同时试多个、不做全量对比）。
3. **只发一条极短消息**：`回复 OK 即可`。
4. 看到回复就停：记录模型名、是否流式、回复内容与耗时，补到 `ACCEPTANCE.md` §5.3。**不做**多轮追问、附件、长输出、多模型对比。
5. 若失败：先停，记录 `/siwc/admin/status` 与 `cd /opt/owu-mobile && docker compose logs --tail=50 webui` 的输出再排查；不要连续重试消耗额度，也不要把授权码/密钥贴进聊天。

**Codex 最小验证（登录后再做，可选）**：新建会话 → 选 `codex/` 模型、Machine `OwuMobile Terminal`、工作目录 `/home/user/project` → 发一条极短任务（如“列出当前目录”）→ 确认返回即停；T03 其余项按 `ACCEPTANCE.md` §5.3 补录。

## 4. 边界与红线（请保持）

- **不降低隔离**：不改 `compose.yaml` 与 `seccomp/terminal.json`；不给 terminal 加 cap/privileged、不挂宿主机目录或 docker.sock；不把 18080 暴露公网；外网入口必须等获准的 HTTPS+MFA 网关。
- **不改计费**：不买积分、不切换 API key 计费、不复制官方 App 凭据；`vendor/` 固定 v0.5.0 并按 `vendor/SHA256SUMS` 校验（应输出 3 行 OK）。
- **不覆盖数据**：备份/恢复按 `docs/restore.md` 与 README §7；任何覆盖式恢复前先按第 2 节备份当前状态。
- 电脑睡眠/关机/断网时服务不可用；Windows 重启后手动 `pwsh -NoProfile -File scripts\service.ps1 start`（未配登录自启，T11 未测）。keepalive 只防 WSL 空闲关闭，不负责重启容器（容器自愈靠 compose `restart: unless-stopped`）。
- 任何聊天/截图/日志里不要出现：管理员密码、`secrets/*`、OpenAI 授权码/回调 URL 里的 code、Codex 设备码。

## 5. 完成后怎么回填/复跑

- 复跑验收探针：`scripts\probe.sh`（应 exit 0，`codex login status` 变为 ChatGPT 登录信息）。
- 状态：`pwsh -NoProfile -File scripts\service.ps1 status`。
- 把 §3 的最小连通性结果与各 T 项实测补到 `ACCEPTANCE.md` §5.3；结论只在实测后改，未测仍写阻塞。
- 出问题先看 README §8 故障排查 与 `docs/final-review-2026-12-25.md` §4 复测记录；原审计报告在 `.local/review/2026-12-25/reports/`。

## 6. 状态一览（2026-12-25 收尾时）

| 项目 | 状态 |
|---|---|
| WebUI 0.14.3 @ `127.0.0.1:18080`（healthy） | 已就绪 |
| terminal（open-terminal 0.19.4 / codex-cli 0.179.0）；seccomp 沙箱隔离 + 断网 | 已就绪（复测通过） |
| 管理员 `admin@owu-mobile.local`（密码仅 WSL `/opt/owu-mobile/secrets/admin`，0400） | 已就绪 |
| Functions `chatgpt_connect_owu`（event, active）+ `chatgpt_responses_history`（filter, active, global） | 已就绪 |
| `/openai/config` → `http://127.0.0.1:8080/siwc/v1`、`api_type=responses`（内部 key 64 位） | 已就绪 |
| Machine `owu-terminal` → `http://terminal:8000` | 已就绪（已验证保存） |
| `/siwc` 路由（重启后）：`/siwc/admin` 可开、`connected=false`、`/siwc/v1/models` 503 | 已就绪（未授权属预期） |
| ChatGPT OAuth + 勾选模型 | **待机主本人** |
| Codex device-auth（当前 `Not logged in`） | **待机主本人** |
| 外网 HTTPS+MFA、安卓真机、流量测量 | **阻塞**（缺域名/获准网关） |
| T01–T11 验收 | 通过 0 / 失败 0 / 阻塞 11 |

## 7. 相关文档

[`README.md`](README.md)（状态、启动、3.1–3.6 步骤、6.4 兼容性）、[`ACCEPTANCE.md`](ACCEPTANCE.md)（T01–T11 与 §八 复审）、[`docs/final-review-2026-12-25.md`](docs/final-review-2026-12-25.md)（审计/修复/复测）、[`docs/restore.md`](docs/restore.md)、[`docs/offline.md`](docs/offline.md)、[`docs/callback-check.md`](docs/callback-check.md)、[`docs/mobile.md`](docs/mobile.md)、[`docs/ops-review.md`](docs/ops-review.md)、[`docs/traffic.csv`](docs/traffic.csv)。