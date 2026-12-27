# 旧路线维护档案（CLI + LocalGPT UI 本地服务器）

> 更新：2026-12-27（WSL 本地时间 JST）。本轮只读盘点 + 离线回归，落地文件仅本文件。
> 约束：未改业务代码/配置，未重启/部署/提交/清理；未读取密钥、环境文件、日志、聊天、数据库、浏览器资料；未访问外网或真实模型；未操作新路线 remote-browser-lab（18081/18082）。
> 本文件取代旧 AGENTS/README/TODO 中与当前部署不一致的描述。

## 1. 现网拓扑（实际部署，2026-12-27 只读核对）

```
手机/电脑浏览器
  └─ HTTPS https://owu-mobile.tail8a0432.ts.net（Tailscale Funnel，WSL tailscaled:443）
      └─ 127.0.0.1:18443 owu-remote-gateway.service（owu_remote，邀请码模式，PID 190）
          └─ 127.0.0.1:18089 localgpt-ui.service 边缘服务（work/fork/edge/serve.py，PID 189）
              ├─ 静态：/opt/localgpt-ui/current/build（LocalGPT UI / SvelteKit）
              └─ 反向代理 /api /ws /oauth /openai /ollama /cache /health
                  └─ 127.0.0.1:18080 owu_mobile-webui-1（Open WebUI 0.14.3，healthy）
                      └─ 容器网络 terminal:8000 owu_mobile-terminal-1（Codex CLI，无宿主端口）
owu-remote-provision.service（root）
  └─ Unix socket /run/owu-remote/provision.sock（root:owu-remote 0660）← 仅网关注册流程调用
```

- 18081（remote-browser-lab-gateway）与 18082（python3，remote-browser-lab relay）属**新路线**，与旧路线无监听冲突，本路线禁止操作。
- systemd：`localgpt-ui.service`（User=localgpt-ui，WorkingDirectory=/opt/localgpt-ui/current，ExecStart=`/opt/owu-remote/venv/bin/python serve.py --dist /opt/localgpt-ui/current/build --public-origin https://owu-mobile.tail8a0432.ts.net`，MainPID 189）；`owu-remote-gateway.service`（WorkingDirectory=/opt/owu-remote/app，MainPID 190）；`owu-remote-provision.service`。三者均 active/enabled、NRestarts=0，2026-12-27 12:43:51 JST 启动；内存约 32 MB / 49 MB。
- 容器：`owu_mobile-webui-1`（health=healthy，RestartCount=0，StartedAt=2026-12-27T03:43:54Z）、`owu_mobile-terminal-1`（running，RestartCount=0）；compose 中 `restart: unless-stopped`，terminal 保持 `read_only`、`cap_drop: [ALL]`、定向 seccomp。
- 监听：18080 docker-proxy、18089 python3(PID 189)、18443 python3(PID 190)、tailscaled 443。

## 2. 源码位置、部署副本与哈希证据

| 组件 | 真实源码（Windows 仓库） | 部署副本（WSL） | sha256 前缀（两侧一致） |
|---|---|---|---|
| 边缘服务 | `work/fork/edge/serve.py`（被 `.gitignore:29 work/` 忽略） | `/opt/localgpt-ui/current/serve.py` | `13f80729a74cdc70` |
| 网关 | `remote/gateway/owu_remote/{app,config,store,policy,device_gateway,device_signin,device_page,manage_page,admin,challenges,webauthn_flow}.py` | `/opt/owu-remote/app/owu_remote/`（`app.py` 同哈希） | app `e334528cd6df2036`；device_gateway `0ccd47d2b055a1e6`；device_signin `9c0bfe75a802a022`；config `b63e86144733bd6d`；store `05f55e140851b05f`；device_page `eb9d22f1db9cedef`；manage_page `03bd6e9cda5902a4`；admin `ee3e8d4f103b77f6` |
| 建号服务 | `remote/scripts/provision_server.py` | `/opt/owu-remote/provision/provision_server.py` | `d9c02f8a6ef5751f` |
| 建号 unit | `remote/scripts/owu-remote-provision.service` | `/etc/systemd/system/owu-remote-provision.service` | `a90e90be822616d3` |
| 编排/seccomp | `compose.yaml`、`seccomp/terminal.json` | `/opt/owu-mobile/compose.yaml`、`/opt/owu-mobile/seccomp/terminal.json` | `029189cbce05fbc7`、`ede37829ec93aebc` |
| 前端发布源 | `work/fork/source/spin-release/`（Local-GPT-UI git worktree，HEAD `665dfc5`） | `/opt/localgpt-ui/current/build/`（软链→`releases/v0.14.3-20261226T142307Z-97601b0a`） | index.html `d13175ce5f05c972`；含修复的 chunk `_app/immutable/chunks/Cblot3lL.js` `dbb9f53e86c1d661`（两侧一致；build 5091 文件，已剔除 1081 个 `.map`） |
| 主开发树 | `work/fork/source/Local-GPT-UI/`（单独 git，远端仅 upstream；分支 `localgpt`） | 未部署（仅前端 build 上线；容器仍为官方 0.14.3 镜像） | HEAD `665dfc5` |

发布历史：`/opt/localgpt-ui/releases/` 有 3 个版本（094136Z / 130348Z / 142307Z），`current` 指向 142307Z；上一版 130348Z 可作前端回滚点。Windows 侧 `spin-release/build` 有 6172 文件（含 1081 个 `.map`），发布时已排除 `.map`，重发时必须保持排除。

## 3. 八条链路如何走（源码证据）

1. **设备认证/注册（邀请码模式）**：网关 `config.py:163-165` 读取 `OWU_REMOTE_AUTH_MODE=invite`。入口 `GET /__owu_remote/login`（`device_page.py`，含“新用户注册/已有账号登录”）。注册 `app.py:587` 校验 `{username,password,code}`（`device_gateway.py:94-119`，用户名 2–32 字符、不含 `@`/空白/控制符）→ 派生假邮箱 `owu-<ascii>@owu.local` 或 `owu-u-<sha256前16位>@owu.local`（`device_gateway.py:80-91`）→ 调 provisioner 建原生 `role=user` 账号 → `device_signin.sign_in`（`device_signin.py:167`）取原生 Cookie → 原子核销邀请码、写 `device_users` 映射、发网关会话与设备信任 Cookie（`store.py:752`）。登录 `app.py:399` 支持用户名/原生邮箱 + 密码，新设备或未信任浏览器需邀请码；同账号跨设备共享同一原生用户，不同账号由 Open WebUI 原生隔离历史。
2. **登录凭据边界**：网关不保存用户明文密码；`device_signin` 只在内存中转发登录并校验上游 `Set-Cookie`，仅对可信回环 HTTP 上游允许缺 `Secure`（`device_signin.py:123-165`），返回浏览器前统一补 `Secure`（HttpOnly/SameSite/Path 校验不变）。邀请码只存哈希、10 分钟有效、一次性、新码替代旧码（`store.py:629`）。邀请模式封禁直连原生认证前缀 `/api/v1/auths/signin|signup|add|oauth|mfa...`（`device_gateway.py:36-45`）。失败限流按全局 + 账号哈希双桶（`app.py:399` 起）。
3. **管理入口**：`/__owu_remote/manage`（`app.py:858`、`manage_page.py`）独立于普通登录，要求固定管理员 Passkey（`manage_sessions` 绑定 credential prefix，TTL 绝对、`store.py:287-345`）；普通会话访问只给提示不暴露管理页。建号由 root 的 `owu-remote-provision.service` 通过 0660 Unix socket 提供单一操作（`provision_server.py` 仅接受 `{email,name,password}`，校验 `owu-*@owu.local` 别名，管理员密码只从 root-only 文件读入内存，不落日志/不返回）。
4. **聊天请求与流式输出**：浏览器 → 网关 `proxy_handler`（`app.py:1552`：Host/Origin/CSRF、会话、路径策略）→ `_proxy_http`（`app.py:1592`，流式转发请求/响应，`OWU_REMOTE_MAX_BODY` 默认 22 MiB、`OWU_REMOTE_UPSTREAM_TIMEOUT` 默认 300s）→ 边缘 `serve.py`（`_proxy_http` 367、`_proxy_ws` 401，WS/SSE 透传）→ Open WebUI。网关 `_proxy_ws`（`app.py:1688`）会话失效时以 `1008` 断开。
5. **模型授权与思考选择**：前端 `LocalModelPicker.svelte`/`localModelOptions.ts`/`LocalStrength.js`（本地 `localgpt` 提交 `665dfc5`，另有未提交修订）只从当前用户可见的 `$models` 生成模型与思考档位；网关只做路径过滤，不做模型授权。服务端权限由 Open WebUI `model`/`access_grant` 决定。据 `docs/collab/CODEX-REVIEW-STATUS.md:12`，`gpt-5.6-luna` 已对 `realm01` 授 read 且试点尚未回退；`docs/ISSUES.md:512-527` 为批准前记录。本轮按约束未读 `webui.db`、未调真实模型、未改权限。
6. **历史恢复与会话打开/流式结束**：`Chat.svelte` 修复（与 `historyLoadGuard.js`、`completionRecovery.js` 一并已在 142307Z 发布）：
   - 打开会话 `loadChat` 的 `Promise.allSettled + loadWithTimeout` 限时；`/api/v1/functions` 等权限元数据 404 不再抛错卡死 `setDefaults`（该 404 来自网关 `policy.py:12-30` 对 `/api/v1/functions` 的封禁）；失败显示重试入口（`Chat.svelte:7172`），重试只重载当前会话。
   - 发送后 `sendMessageSocket` 返回无错/未排队时，对仍为 `done=false` 的助手消息启动 `completionRecovery.watch`（`Chat.svelte:6221-6233`），退避 `[3,5,8,12]s` 拉取会话对账（`completionRecovery.js:9`），成功后合并服务端消息；切换会话/编辑/停止会取消观察。
7. **附件**：走 `/api` 同一网关代理流式上传，受 22 MiB 请求上限约束，落 Open WebUI 数据卷，按登录用户的原生 Cookie 隔离；网关 `policy.py` 封禁分享/克隆共享等越权路径。
8. **终端**：`owu_mobile-terminal-1` 仅容器私网 `terminal:8000`，无宿主端口；网关 `policy.py:25-27` 封禁 `/api/v1/machines/**/(terminals|execute|browser|desktop)`，终端不对公网入口开放。

## 4. 未归档风险与恢复办法

**未归档（有证据）**：
- 主仓 HEAD `ad7a110`，`git status --short` 显示 14 个已修改 + 20 个未跟踪；已上线的 `remote/gateway/owu_remote/*`、`remote/scripts/provision_server.py`、`owu-remote-provision.service`、`device-invite.ps1`、`remote/tests/test_device_*|test_manage_*|test_provision_server.py` 均未提交（与部署哈希一致）。
- `.gitignore:29` 忽略 `work/`：`work/fork/edge/serve.py`、`work/fork/source/spin-release/` 的已发布修复（`Chat.svelte` + `completionRecovery.js` + `historyLoadGuard.js`，与 `Local-GPT-UI` 同名文件哈希一致：`772475DBD38D` / `92C1FE1F1F5A` / `5573080AA672`）、发布/回滚/验证脚本都在 `work/` 内。
- `work/fork/source/Local-GPT-UI` 工作树另有 6 改 + 2 新（模型选择器修订 + 未上线的后端 `builtin.py`/`artifacts.py` 画布工具提示词草稿）；`work/fork/captain/CHROME-RESULT.md` 记录测试过程。`spin-release/build` 含 `.map`（部署时已剔除）。
- 风险：任何 `git reset --hard/clean`、清理 `work/` 或换机都会丢失生产源码、发布脚本与验证依据；后手无法从仓库复现现网。

**恢复/回滚办法（本轮均未执行）**：
- 前端/边缘：`/opt/localgpt-ui/current` 为软链，切回 `releases/v0.14.3-20261226T130348Z-e2343d81` 后 `systemctl restart localgpt-ui.service`。
- 网关存在多组备份：`/opt/owu-remote/app.captain-backup-<ts>`（8 组，最新 `20261226-213817`）、`provision.captain-backup-*`、`/etc/owu-remote/gateway.env.captain-backup-*`；回滚脚本 `work/fork/captain/deploy_gateway.sh rollback <ts>`。
- 边缘↔原 18080 直连切换：`work/fork/edgecheck/switch.sh rollback|to-localgpt`（改 `/etc/owu-remote/gateway.env` 的 `OWU_REMOTE_UPSTREAM` 并重启网关）。
- 容器：`/opt/owu-mobile/compose.yaml`（与仓库哈希一致），`restart: unless-stopped`；依赖本机 Codex 登录/ChatGPT Connect，账号问题不由旧路线兜底。
- 本轮新路线（remote-browser-lab）未触碰。

## 5. 本轮离线回归（核心路径：会话打开 + 流式结束卡住）

对象：`work/fork/source/spin-release`（与上线 build 对应的源码；该目录两个 helper 与 `Local-GPT-UI` 哈希一致，`Chat.svelte` 哈希也一致）。
环境：Windows PowerShell，node v20.20.2，本机离线，未连网/未起浏览器。

命令与实际结果：

```
cd work/fork/captain
$env:CHAT_SOURCE_ROOT = "C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui\work\fork\source\spin-release"
node --test test-history-load-guard.mjs
  -> tests 11 / pass 11 / fail 0（约 449ms）
node --test test-completion-recovery.mjs
  -> tests 9 / pass 9 / fail 0（约 431ms）
```

覆盖点：打开会话限时与重试、函数元数据 404 不抛错、`setDefaults` 限时且保留恢复接线、流式完成事件丢失后的有限对账、失败不污染本地状态、切换/停止取消观察、仅取消非当前观察者等。结论：本路径离线回归通过，未发现上述修复的回归；部署 chunk 哈希与 `spin-release/build` 一致，修复确已上线。测试为主机侧 Node 单测 + 源码断言，不等同于真机/Funnel/WS 验收。

## 6. 维护项（最多三项，均有证据；本轮不改代码）

1. **[P1] 归档已上线源码与发布资产（不改行为）**
   - 证据：见第 4 节；部署网关/建号/边缘/前端修复与仓库工作树哈希一致，但主仓未提交且 `work/` 被忽略。
   - 最小范围：经机主/Codex 同意后，仅 `git add/commit` 现有已上线文件与测试到主仓；把 `work/fork/edge/serve.py`、`spin-release` 三个前端文件（或补丁/归档）纳入可恢复位置；`Local-GPT-UI` 未上线后端草稿单独标注，不混入上线基线。不改任何运行行为。
   - 回归：提交后复跑 `sha256sum` 核对部署副本与库内一致；WSL venv 跑 `remote/gateway/tests` 与 `remote/tests` 全量；`node --test` 两项保持 11/9 通过；`git status` 对上列文件清空。
2. **[P1] 同步旧文档与现网入口（纯文档）**
   - 证据：`AGENTS.md`/`docs/architecture/INDEX.md`/`README.md`/`remote/README.md` 仍写 18080 为入口、shell 18081、网关 fail-closed/Passkey；实际 18089 边缘 + 18080 后端，18443 为邀请码模式网关且 provisioner active，18081 已是新路线 remote-browser-lab。
   - 最小范围：仅改文档：更新 `docs/architecture/INDEX.md`、`docs/collab/STATUS.md`、`remote/README.md` 第 9 节，并置顶链接本文件；不动代码/配置/服务。
   - 回归：逐条用 `systemctl show`、`ss -ltnp`、`sha256sum` 对照本文第 1–2 节；仅文档审阅，无需重启。
3. **[P2] 复核“流式结束对账”28 秒上限（先复现再决定是否修）**
   - 证据：`completionRecovery.js:9` 延迟固定 `[3000,5000,8000,12000]`，`:123` 共 4 次尝试后停止；`:190-195` 服务端未完成（无 `done`）只重新排程；`Chat.svelte:6221-6233` 仅在 POST 成功返回且 `done=false` 时 watch。若新会话事件丢失、模型超过约 28 秒才完成，对账可能提前放弃，界面仍可能停留生成中。属静态证据，未真机复现。
   - 最小范围：先只在 `work/fork/captain/test-completion-recovery.mjs` 加一条 fake-timer 合成用例（服务端 30s+ 才 done）复现；确认后再最小调整 `completionRecovery.js` 的退避/停止条件（可对齐网关 `OWU_REMOTE_UPSTREAM_TIMEOUT=300`），不碰后端与网关；须先获批。
   - 回归：该测试先红后绿，原 9 项保持通过；重新构建后核对 `Cblot3lL.js` 等 chunk 哈希一致再发布（本轮不执行）。

## 7. 本轮边界与待决

- 仅写本文件；未运行任何修改/重启/部署/提交/清理命令；未读 WSL 密钥、环境文件、日志、数据库、聊天记录或浏览器资料；未访问外网或真实模型；未触碰 remote-browser-lab（18081/18082）。
- 待机主决定：① 维护项 1 的归档提交；② 维护项 2 的文档同步；③ 维护项 3 是否先补合成用例；④ 文档记录的 `gpt-5.6-luna`/`realm01` 试点授权是否回退（属模型权限调整，本轮禁止；是否回退给机主）。
- 失败备份目录（`/opt/owu-remote` 下 8 组 app 备份 + 5 组 provision 备份）本轮未清理，是否保留由机主决定。

---

## 8. 2026-12-27 第二轮：completionRecovery 修复、模型公共读开放、前端发布记录

> 机主明确授权（覆盖旧“仅维护/禁止模型权限调整”限制）；未 git commit/push。发布时间 2026-12-27 16:13 JST（UTC 07:11:36Z）。

### 8.1 completionRecovery 修复摘要（源码）
- 范围：`work/fork/source/spin-release` 与 `work/fork/source/Local-GPT-UI` 同名文件（`src/lib/components/chat/completionRecovery.js`、`Chat.svelte`；`historyLoadGuard.js` 未改），两份逐字节同步。
- SHA256（两侧一致）：`completionRecovery.js` `E8BB5E7B13514F6336A5EAF51240A87FE0EFC30A977C0E7967593D27DA619DD8`；`Chat.svelte` `F4503FE3BAE1869B81B915163A7CAE839A312121F5C7B9F07DCAEA4C62DDB628`；`historyLoadGuard.js` `5573080AA672AEEA7991A06E71C796F7A50C5E7C48CB2FE5711D813FF4A45AD0`。
- 7 项修复（行号见 spin-release 与 fix 报告）：
  1. 对账预算由“从发送起 28s/4 次”改为 300s 有界窗口 + 降频序列 `[2000,5000,10000,20000,30000,45000]ms`，窗口到期有限停止（`completionRecovery.js:9-13,141-147`）；live revision 变化、`queueBusy` 走 `schedule(..., false)` 不消耗有效尝试、不降频（`:172-176,206-216`）。
  2. `onRecovered` 返回 false（含异步拒绝/抛错）不 stop，留待下次重试；true 才收尾（`:238-259`）。
  3. 服务端 `done:true+error` 终态可写回本地 `done=true+error` 结束等待（`:60-69,91-92`；`Chat.svelte:2192-2196`）。
  4. `stream.queue` 非空改为延后重试，不立即 stop（`:40,44,172-176,206-210`）。
  5. 多模型兄弟列可恢复：去掉 `currentId===messageId` 硬相等，改按 `collectVisibleBranchIds` 可见分支过滤（`:32-38`；`Chat.svelte:2113-2128,2151,2176-2180`）。
  6. 恢复成功后补齐正常 done 收尾：`meta.response_ended_at`、`chat:finish`、`chatCompletedHandler`（fire-and-forget）、`await processNextInQueue`（`Chat.svelte:2198-2227`）。
  7. 正常 done / `chat:message:error` / `chat:runs:cancel` 后主动 `cancelMessage` 清理 watcher（`Chat.svelte:4891-4894,2526-2534,2482-2489`）。
- 报告：`work/fork/captain/completion-recovery-fix-report.md`（含旧断言调整理由与风险）。

### 8.2 模型授权（Open WebUI 管理 API，WSL 127.0.0.1:18080）
- 调用链：管理员 `POST /api/v1/auths/signin` → `GET /api/v1/models` → 逐模型 `POST /api/v1/models/model/access/update`（body：`{"id","name","access_grants":[{"principal_type":"user","principal_id":"*","permission":"read"}]}`）→ 复核。仅授 `user:*` public read，不授 write、不用 BYPASS_MODEL_ACCESS_CONTROL、不直改 DB、不发真实补全；密码/令牌仅进程内存使用、未落盘。
- 修改前 → 修改后（9 个 `source=chatgpt-connect` 模型）：
  - 8 个原无本地行/无授权：`gpt-6.3-astra`、`gpt-6.2-astra`、`gpt-6.2-sol`、`gpt-6.1-terra`、`gpt-6.1-sol`、`gpt-6-astra`、`gpt-6-sol`、`gpt-6-luna` → 新增 `user/*/read`（端点自动建最小本地行：`base_model_id=null`、`params={}`、默认空 `meta`；连接器字段未变：source=chatgpt-connect、connection_type=external、urlIdx=0）。
  - `gpt-5.6-luna`（ChatGPT/GPT-5.6-Luna）原已有 `user/b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb/read` + `user/*/read`，未重发。
- 验证：仍 9 个 chatgpt-connect 模型，id/展示名/连接器字段与修改前一致；9 个均含 `{user,*,read}`；无任何 write 授权；未创建/使用真实用户凭据。
- 回退：POST `access/update` 填报告“修改前授权”（8 个新行传 `[]`）；或 `POST /api/v1/models/model/delete` body `{"id":<id>}` 仅删本次新建 8 行。逐模型摘要与可复跑脚本见 `work/fork/captain/model-access-report.md`、`apply_model_access.py`。

### 8.3 构建与发布
- 构建：spin-release 先 `npm run crypto:verify`（通过），再 `node --max-old-space-size=12288 node_modules/vite/bin/vite.js build`；日志 `work/fork/source/spin-build-20261227.log`（`built in 45m 41s`、`Wrote site to "build"`、`✔ done`，exit 0）。未跑 `pyodide:fetch`（避免外网）。新 build：`index.html` sha256 `1b3e50d3511206c162cefb6d9ddf5cbadb86cfdafd6183939b03259510e7a812`，6172 文件（含 1081 `.map`）。
- 发布脚本：`work/fork/captain/release_spin_20261227.sh`（`tar --exclude='*.map'` → staging → 校验 map=0 → 沿用 `current/serve.py`（两侧 sha256 `13f80729a74cdc70…` 一致）→ `chmod a+rX,go-w` → 原子切 `current` → `systemctl restart localgpt-ui.service`）；部署后验证脚本 `work/fork/captain/_postdeploy_verify_20261227.sh`。未使用 `edgeops/stage.sh`（其 BUILD_SRC 指向 `Local-GPT-UI/build`，与现网来源不符）。
- **新版本**：`/opt/localgpt-ui/releases/v0.14.3-20261227T071136Z-093d52a0`（短 hash `093d52a0` = `sha256(sha256sum index.html; sha256sum serve.py)` 前 8 位）。
- **回滚点**：上一版 `../v0.14.3-20261226T142307Z-97601b0a`（保留未删）；备用 `../v0.14.3-20261226T130348Z-e2343d81`。回滚命令：
  ```
  ln -sfn -- releases/v0.14.3-20261226T142307Z-97601b0a /opt/localgpt-ui/.current.new
  mv -Tf -- /opt/localgpt-ui/.current.new /opt/localgpt-ui/current
  systemctl restart localgpt-ui.service
  ```
- 部署后证据（实测）：`current -> releases/v0.14.3-20261227T071136Z-093d52a0`；线上 `build/index.html` sha256 `1b3e50d3511206c162cefb6d9ddf5cbadb86cfdafd6183939b03259510e7a812`（=本地 build）；新 chunk `_app/immutable/chunks/DUU4ykdd.js` sha256 `864f80c7f1077ee4347854a3e38a6e67fd24429b1b4148af9441030064954ba0`（本地=线上，含 `queueBusy` 新代码，替换旧 `Cblot3lL.js` `dbb9f53e…`）；线上 build 5091 文件、0 个 `.map`、1002 个 js chunk（与本地剔除 map 后 5091 一致）；release 权限 root:root 755；`localgpt-ui.service` active/running，MainPID 461665，NRestarts=0，User=localgpt-ui，仅监听 `127.0.0.1:18089`；带 `Host: owu-mobile.tail8a0432.ts.net` 的 `/health`、`/`、`/api/config` 均 200（裸回环 403 为 Host 守卫预期）。

### 8.4 验证命令与实际结果（2026-12-27）
```
cd work/fork/captain
$env:CHAT_SOURCE_ROOT = "C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui\work\fork\source\spin-release"
node --test test-completion-recovery.mjs   -> # tests 18 / # pass 18 / # fail 0
node --test test-history-load-guard.mjs    -> # tests 11 / # pass 11 / # fail 0
node work/fork/options/localModelOptions.test.cjs -> ALL_PASS (8 checks)
wsl -d OwuMobile -- bash -lc "cd /mnt/c/.../work/fork/edge && /opt/owu-remote/venv/bin/python test_edge.py" -> SUMMARY pass=85 fail=0
```
- 新增用例：>28s（120s）才 done 恢复、GET 期间 live revision 变化不耗预算、onRecovered=false 重试、done+error 写回、queue 非空延后、兄弟列恢复/断分支拒绝、超窗口有界停止、done 后 `cancelMessage` 静态断言 + 双份源码哈希一致断言。
- Chat.svelte 单文件 svelte 编译：0 error / 3 条既有 warning；未做真机/真实模型请求。

### 8.5 未完成项 / 风险
- 未 git commit/push（按指示）；改动、测试、发布脚本均在 `work/` 下（被 `.gitignore` 忽略）。
- 超过 300s 仍未完成的回复：窗口到期后 watcher 有限停止（有界设计取舍）。
- 普通用户实际选模型对话未用真实账号实测（按约束不建/不用真实用户凭据）；模型列表缓存约 1 分钟，刷新/重登生效。
- 前端新构建仅验证 chunk/哈希/服务健康，未做浏览器真机验收。
- 关联报告：`work/fork/captain/completion-recovery-fix-report.md`、`model-access-report.md`、`release-readiness.md`。

## 9. 2026-12-27 第三轮维护（文档同步 / 归档 / 授权清理 / 本地提交）

### 9.1 范围与边界
- 机主指示「把能做的都做了」：只执行上轮列出的可安全完成项。未 push、未发真实模型/补全、未做真机验收、未改 300s 有界窗口、未触碰 remote-browser-lab（18081/18082）、未改容器/网关/服务配置、未删除任何 `/opt` 回滚版本、备份目录或 DB 备份。
- 低风险清理含：`gpt-5.6-luna` 旧单用户 read 授权清理；子智能体临时脚本清理（均在 `work/` 或工作区内清除，主仓未留临时文件）。

### 9.2 文档同步（P1）
- 事实来源置顶：`AGENTS.md`（L3–22）、`README.md`（L3–24）、`docs/collab/TODO.md`、`docs/collab/CODEX-REVIEW-STATUS.md`、`docs/ISSUES.md` 顶部加「现网入口与事实来源」提示块（Funnel 443 → 18443 邀请码网关 → 18089 localgpt-ui 边缘 → 18080 Open WebUI → terminal:8000；18081/18082 属 remote-browser-lab 禁动；链接本文档），历史条目原意未改。
- `remote/README.md`：标题改标「旧薄壳 / Passkey 前置方案；现网见第 9 节」；第 1–8、10 节过时段落逐一改写为现网口径或标注「历史/已过时」；第 9 节为现网入口。
- `docs/architecture/INDEX.md`、`docs/collab/STATUS.md`：重写拓扑图、端口表（18080/18089/18443/443；18081/18082 禁动）、模块总表并新增 2026-12-27 现网状态与测试基线；旧薄壳快照归入存档区。
- 模块文档同步与残留措辞见 9.8；`AGENTS.md` 登录规则口径（用户名+简单密码）按约束未改。

### 9.3 归档（P1）
- 主仓 `docs/collab/archive/old-route/`：28 个资产 + `README.md`、`manifest.md`、`MANIFEST.sha256`（28 条 sha256sum 格式，逐条复核 bad=0，源/归档双侧哈希一致）。
  - 含 `edge/serve.py`（sha256 `13f80729…`）、`edge/test_edge.py`、上线前端三文件 + `localModelOptions.ts`、发布/回滚/验证/网关/模型授权脚本、6 份报告、3 份离线测试。
  - 排除：日志、env/secrets、数据库/聊天/浏览器资料、备份、`node_modules/`、`build/`、`*.map`、过程笔记、shell/、devapp、remote-browser-lab 相关。
- `work/fork/source/Local-GPT-UI`（分支 `localgpt`，仅本地 commit，未 push；工作树干净）：
  - `7967928` 已上线基线 3 文件：`Chat.svelte`、`completionRecovery.js`、`historyLoadGuard.js`（sha256 仍为 `f4503fe3…`/`e8bb5e7b…`/`5573080a…`，与 8.1 一致）。
  - `c797952` 未上线草稿 5 文件（`LocalModelPicker.svelte`、`MessageInput.svelte`、`localModelOptions.ts`、`builtin.py`、`artifacts.py`；+70/-24）。
  - 草稿补丁归档：`docs/collab/archive/old-route/local-gpt-ui/drafts-unlaunched.patch`（9607 字节，无 BOM）；同目录 `README.md` 写明勿部署警示与恢复方法。

### 9.4 模型授权清理（低风险）
- 管理员 API 移除 `gpt-5.6-luna`（id `b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb`）的旧单用户授权 `user/b6b687a8-…/read`，仅保留 `user/*/read`。
- 复核 9 个 `chatgpt-connect` 模型：均含 `{user,*,read}`、无 write、id/展示名/source/connection_type/urlIdx 未变。回退 body 与逐模型表见 `work/fork/captain/model-access-cleanup-report.md`。

### 9.5 主仓本地提交（不 push，分支 main）
- 基线 `ad7a110`，本轮 4 个本地 commit：
  - `4a92848` `feat(remote): deployed invite-mode gateway and provisioning source with tests`（21 文件：网关/建号源码 13 + 配套测试 8；其中 12 项与 WSL 部署副本 sha256 一致，`device-invite.ps1` 为本机 Windows 侧配套脚本无部署副本）。
  - `37ac3e9` `docs: archive deployed old-route source, scripts, tests and reports`（31 文件）。
  - `a261887` `docs: archive unlaunched Local-GPT-UI draft patch separately from baseline`（2 文件，与上线基线分开）。
  - 本节所在 commit：文档同步（AGENTS.md、README.md、docs/ISSUES.md、docs/architecture/INDEX.md、docs/collab/{STATUS,TODO,CLI-MAINTENANCE,CODEX-REVIEW-STATUS}.md、docs/collab/tasks/CLI-FREEZE.md、remote/README.md）。
- 未纳入（留在工作树待机主定）：`shell/` 8 项（历史薄壳，无上线证据或部署副本）、`remote/devapp/` 2 项（开发草稿/进度笔记）。
- 提交前核对：逐条 `git add` 路径、`git diff --cached --name-only` 复核、敏感扫描（triage 报告：无密钥/env/db/日志/浏览器资料）。甄别与分组见 `work/fork/captain/git-triage-20261227.md`。

### 9.6 离线回归与健康检查（2026-12-27 复跑，实际结果）
```
node --test test-completion-recovery.mjs   -> tests 18 / pass 18 / fail 0
node --test test-history-load-guard.mjs    -> tests 11 / pass 11 / fail 0
node work/fork/options/localModelOptions.test.cjs -> ALL_PASS (8 checks, exit 0)
WSL work/fork/edge test_edge.py            -> SUMMARY pass=85 fail=0
```
- git：`git diff --cached --name-only` 为空（提交后工作树余 shell/devapp 未纳入项）。
- WSL（OwuMobile）：`localgpt-ui.service`、`owu-remote-gateway.service`、`owu-remote-provision.service` 均 active；监听 18089（python pid 461665）、18080（docker-proxy pid 790）、18443（python pid 190）；`/opt/localgpt-ui/current` → `releases/v0.14.3-20261227T071136Z-093d52a0`，MainPID 461665，User=localgpt-ui。
- 健康检查：18089 带 `Host: owu-mobile.tail8a0432.ts.net` 的 `/health` → HTTP 200 `{"status":true}`；裸回环 403 属 Host 守卫预期。未发真实补全、未走 Funnel 全链路。
- 报告：`work/fork/captain/regression-20261227.md`、`git-triage-20261227.md`。

### 9.7 待机主决定项
1. 旧备份/旧 release 是否清理（`/opt/localgpt-ui/releases` 回滚版本、`/opt/owu-remote` 备份目录、DB 备份）——本轮均保留未删。
2. `shell/` 8 项历史薄壳改动与 `remote/devapp/` 2 项的处置（归档提交 / 保留工作树 / 删除）。
3. `docs/architecture/modules/*.md` 是否另行同步；`remote/README.md` L53 措辞核实。
4. 真实账号验收、300s 以上回复是否为后续工作。
5. 是否将本轮本地 commit 推送到远端。

### 9.8 补充（机主指示「做的提交。没用的删掉」后落实，2026-12-27）
- **推送**：主仓 `git push origin main` → `ad7a110..67bec26 main -> main`（本轮 4 个 commit 已推至 `git@github.com:LiuLogan/MyAIServer.git`）；本补充所在文档 commit 随同 push。Local-GPT-UI 子仓（remote 为 upstream open-webui）**未推送**。
- **模块文档同步**：`docs/architecture/modules/{shell,remote-gateway,runtime-stack}.md` 按现网修订并保留历史口径标注：
  - `shell.md`：标题与状态标为「历史路线」；顶注未接入现网；18081 标注属新路线 remote-browser-lab **禁止操作**。
  - `remote-gateway.md`：状态改为邀请码模式 active（已对外服务，上游 18089 边缘服务，建号服务 active）；链路改为 18443 → 18089 → 18080（terminal 仅私网）；Passkey 前置 / `public_origin` 未配置 fail-closed 标历史，管理员 Passkey 仅限 `/__owu_remote/manage`；18081/18082 禁动写入边界。
  - `runtime-stack.md`：顶注现网链路与事实来源；18080 标为后端回环（非公网入口）；请求链补 18089 边缘服务；shell 标历史未接入。
- **措辞修订**：`remote/README.md` 第 2 节组件表 `gateway.env` 行改为可核实表述——实测 `0640 root:owu-remote`（仅 stat，未读内容），不据此断言是否含密钥/令牌。
- **工作树清理**（无上线证据、无部署副本、无密钥；依据 `git-triage-20261227.md` §1.3、§3）：
  - 丢弃 `shell/` 6 个已修改文件：`shell/owu_shell/app.py`、`shell/owu_shell/upstream.py`、`shell/static/app.js`、`shell/tests/e2e/run.mjs`、`shell/tests/fake_openwebui.py`、`shell/tests/test_messages.py`。
  - 删除 `shell/` 2 个未跟踪测试：`shell/tests/test_completion_json.py`、`shell/tests/test_ux_quickfix.py`。
  - 删除 `remote/devapp/`：`progress.txt`、`test_device_gateway_synth.py`（及 `__pycache__/`）。
- **保留（回滚资产，未删）**：`/opt/localgpt-ui/releases` 历史版本、`/opt/owu-remote` 备份、DB 备份、`docs/collab/archive/` 归档、`work/` 现存测试与报告。
- 未做真实模型/账号验收，未触碰 remote-browser-lab，未改服务配置。

## 10. 2026-12-27 第四轮：按用户前端模型可见性（阶段 1：仅前端不可选）+ 热升级约束

### 10.1 需求、范围与设计
- 需求：管理员页面 `/__owu_remote/manage` 增加「用户模型权限」页签，按用户勾选允许的模型（9 个 chatgpt-connect 模型），保存持久化；普通用户前端模型选择器只显示/可选其允许的模型。
- **本轮机主收窄范围**：只做「前端不可选」。**后端 completions 直调拦截未实现（下一步）**；不改 Open WebUI 原生 access_grants（`user:* read` 保持不动）；不直改 `webui.db`；不动容器配置。
- 策略：默认全开（未设置的用户/新用户可用全部模型）；管理员显式保存后该用户只看到允许列表；清空列表=该用户前端无模型；「恢复默认全开」删除限制。
- 存储：网关 `state.db` 新表 `user_model_permissions(username_key TEXT PRIMARY KEY, models TEXT(JSON), updated_at INTEGER)`；无行=默认全开，有行=白名单（`[]`=无模型）。`reset_all` 同步清空该表。
- 模型目录：`/etc/owu-remote/model-catalog.json`（`0640 root:owu-remote`，620 字节；9 个 chatgpt-connect 模型 id + 展示名，经管理员 API 只读取得后生成，只写 id/name，不含凭据）；可用 `OWU_REMOTE_MODEL_CATALOG` 覆盖路径（必须绝对路径）；文件缺失/非法时回退内置 9 个模型 id 列表。
- 管理接口：`POST /__owu_remote/manage/models`，body `{"username","mode":"all"|"restricted","models":[...]}`；沿用管理员会话 cookie、`_manage_guard` 限流、Host/Origin/CSRF（`_csrf_ok`）、JSON 读取（`_read_manage_json`）。未登录 401；携带普通登录会话 403；坏 Origin 403；非 JSON 415；未知用户 / 未知模型 id / 非法 mode / models 非列表 / 超目录长度 400；重复 id 去重；成功返回 `saved` + 最新 `models`/`model_permissions` 数据载荷。
- 数据载荷：`manage/verify|data|issue|models` 均新增 `models`（目录）与 `model_permissions`（每用户 `{mode, models}`；默认全开给出全部目录 id）。
- 前端过滤：网关代理层仅对已登录用户的 `GET /api/models`、`/api/models/base`、`/api/v1/models`、`/api/v1/models/base` 生效——按会话 `device_account_hash` 匹配 `device_users.native_email` 哈希 → 查限制 → 有则把上游 JSON（`{"data":[...]}` 等）过滤为允许 id（保留原字段与顺序）；无限制/未知账号原样放行。过滤时对上游去掉 `Accept-Encoding` 取未压缩 JSON，响应丢弃 `Content-Encoding`/`ETag` 并重算长度；过滤失败回退原始响应体（前端可见性兜底，不拦截）。
- 管理页 UI：新页签列出注册普通用户与 9 个模型复选框，支持 全选 / 清空 / 保存 / 恢复默认全开；保存空列表弹出确认提示；刷新后保持；页面文案注明「仅前端不可选，未授权模型的直接调用拦截属下一步」。

### 10.2 改动文件
- 新增 `remote/gateway/owu_remote/model_permissions.py`：目录加载/回退、`filter_models_payload`、`MODEL_LIST_PATHS`、`DEFAULT_MODEL_IDS`。
- `remote/gateway/owu_remote/store.py`：新表 + `get_user_model_permissions` / `list_user_model_permissions` / `set_user_model_permissions` / `clear_user_model_permissions` / `get_model_permission_by_account_hash` / `device_username_key`；`reset_all` 清理。
- `remote/gateway/owu_remote/config.py`：`model_catalog_path`（`OWU_REMOTE_MODEL_CATALOG`，默认 `/etc/owu-remote/model-catalog.json`）。
- `remote/gateway/owu_remote/app.py`：`manage_models` 路由与处理；`_manage_data_payload` 增 `models`/`model_permissions`；代理层 `_model_visibility_filter` / `_model_list_response` 过滤模型列表。
- `remote/gateway/owu_remote/manage_page.py`：新页签/面板/CSS/JS（`renderModels` / `saveUserModels` / `resetUserModels`）。
- `remote/gateway/owu_remote/__main__.py`：热升级就绪——`TCPSite(..., reuse_port=True)` + SIGTERM/SIGINT 优雅排空（先关监听 socket，已有连接继续，`OWU_REMOTE_DRAIN_TIMEOUT` 默认 300s）。
- `remote/tests/harness.py`：模拟上游新增 `GET /api/models`、`/api/models/base`（9 个 chatgpt-connect 模型）。
- 新增 `remote/tests/test_user_model_permissions.py`（7 个测试）。

### 10.3 离线测试（WSL，`/opt/owu-remote/venv/bin/python`）
- 新增 `test_user_model_permissions`：**7/7 OK** —— 覆盖管理页渲染新页签；未登录 401 / 普通会话 403（含带管理员会话同时带普通会话）；坏 Origin 403；非 JSON 415；默认全开（含新注册用户）；限制后 `/api/models` 与 `/api/models/base` 过滤且保留字段、其他用户不受影响、持久化与页面刷新保持、修改限制；空列表=无模型；`mode=all` 恢复全开；未知用户/未知模型/非法 mode/超长列表 400、重复 id 去重；目录文件覆盖内置目录。
- 回归：`remote/gateway` 单测 **70 tests OK (skipped=1)**；`remote/tests` 黑盒 **224 tests OK**。

### 10.4 网关部署（已上线：机主先后指示「全程热升级」「现在开始允许宕机升级了」）
- 热升级阶段核查（供记录）：旧进程 MainPID 190 启动时未启用 SO_REUSEPORT、无优雅排空信号处理；从外部以 SO_REUSEPORT 再绑 `127.0.0.1:18443` 实测 `EADDRINUSE`，因此旧进程在线的零中断接管不可行；当时按机主约束暂停、未重启。
- 机主放开宕机升级后：2026-12-27 18:29 (JST) 执行 `bash work/fork/captain/deploy_gateway.sh deploy`，按「预检→暂存→候选 env 校验→备份→切换→重启→健康检查」完成。
  - 备份：`/opt/owu-remote/app.captain-backup-20261227-182935`、`/etc/owu-remote/gateway.env.captain-backup-20261227-182935`、`/opt/owu-remote/provision.captain-backup-20261227-182935`；回滚：`bash work/fork/captain/deploy_gateway.sh rollback 20261227-182935`。
  - 重启服务：`owu-remote-provision.service`、`owu-remote-gateway.service`（`localgpt-ui` 未因网关部署重启）。`owu-remote-gateway` MainPID `190 → 854187`，active，`127.0.0.1:18443`；provision socket 存在。
  - 部署脚本尾部输出一次 `ConnectionRefusedError`（重启后 2s 等待与新版 `__main__` 建表后约 3s 才绑定 18443 的竞态）；复核确认未触发回滚，线上即新版本且备份为旧代码。
- 上线核验（WSL 回环）：线上文件 sha256 与主仓一致（`app.py 7f980bcb…`、`store.py 747d5550…`、`manage_page.py cc13aa96…`、`model_permissions.py d0f05f35…`、`__main__.py be38f910…`、`config.py 44c2957b…`）；`/__owu_remote/healthz` 200 `{"ok":true,"configured":true}`；管理页 200 且含「用户模型权限」「普通用户列表」；`POST /__owu_remote/manage/models` 无管理员会话 401、坏 Origin 403；未登录 `GET /api/models` 401；未登录 `/` 302→登录页 200；下游 `18089 /health`、`/`、`/api/config` 200，`18080 /healthz` 200；`owu-remote` 用户可读 `/etc/owu-remote/model-catalog.json`；三服务 active，provision socket 存在。未做真实账号登录/补全，未做带 Passkey 的管理操作实测（由离线测试覆盖）。
- 已部署的新版本内置热升级能力：`TCPSite(..., reuse_port=True)`（下次升级可另起候选进程共享 18443）+ SIGTERM/SIGINT 优雅排空（先关监听，已有连接继续，`OWU_REMOTE_DRAIN_TIMEOUT` 默认 300s）。注意现 unit `TimeoutStopSec=10`，若要让排空 >10s 生效需另行批准调大（如 300s），本轮未改 unit。

### 10.5 前端新会话默认模型 `gpt-5.6-luna`（已上线）
- 改动（`work/fork/source/spin-release` 与 `work/fork/source/Local-GPT-UI` 双副本逐字节一致；子仓 Local-GPT-UI 本地提交 `c99d3dd`，分支 localgpt，未 push）：
  - 新增 `src/lib/components/chat/defaultModel.ts`：限制用户（无 luna）回退首个可见模型，空列表返回 `''`。
  - 修改 `src/lib/components/chat/Chat.svelte`：新会话默认按上述规则选择；已有会话不覆盖；URL 参数/文件夹限定/嵌入临时会话分支未动。
  - 双副本 sha256：`Chat.svelte 04fecbca…`、`defaultModel.ts 21d6f508…`。
- 离线测试：`test-default-model.mjs` **13/13**；回归 completion-recovery 18/18、history-load-guard 11/11、localModelOptions 8/8。
- 构建：首次 vite build 在 rendering chunks 停滞约 18 分钟（CPU 近零增长），终止后同命令重试成功（EXIT 0，约 49m31s；日志 `work/fork/source/spin-build-default-model-2.log`）。
- 发布：新 release `/opt/localgpt-ui/releases/v0.14.3-20261227T105524Z-423826e2`（短 hash `423826e2`）；`current` 指向新版本；`localgpt-ui.service` 重启一次（serve.py 启动时固定 dist_root，切软链后需重启）：MainPID `461665 → 1093394`，User localgpt-ui，active。
- 线上核验：带 Host `18089 /health`、`/`、`/api/config` 均 200；线上 `/` 返回 index.html sha256 `1a5d9c1e…` 与新 release 一致；chunk `D3-Fxua4.js` sha256 `d34d0ee9…` 本地=线上；新 release 0 个 `.map`、5091 个 build 文件。基线分享版 release `v0.14.3-20261227T071136Z-093d52a0` 未被改写（index mtime 16:07、sha256 `1b3e50d3…`），历次回滚点（094136Z / 130348Z / 142307Z / 071136Z）均保留；回滚 = 切 current 软链后重启 localgpt-ui。
- 剩余：未做真机/真实模型目击验收；账户保存默认模型 `$settings.models` 不参与新会话初始选择（当前会话手动切换仍尊重）；旧标签页需刷新加载新 chunk；首次构建挂起根因未定位。

### 10.6 剩余风险与未做项
- **仅前端不可选**：受限用户仍可通过直接调用 `/api/chat/completions` 等接口使用未允许模型（服务端强制拦截属下一步，未做）。
- 已打开的旧页面若在本地状态里选中了已被禁的模型，前端可能仍保留该选择（后端未拦截）。
- 受限用户默认模型回退：前端在 `/api/models` 过滤后的可见列表中按「luna→首个可见→空」选择，空列表不自动选模型；未做真实受限账号目击验收。
- 模型目录为部署时静态快照：Open WebUI 增删模型后需刷新 `/etc/owu-remote/model-catalog.json`；不在目录中的 id 会被 400 拒绝、不参与勾选。
- 只有 `device_users` 中的普通用户可在管理页配置；非邀请流程创建的原生账号不在列表、默认全开不受限。