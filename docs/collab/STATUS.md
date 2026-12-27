# STATUS

> **现网事实来源（2026-12-27）**：现网拓扑、端口、服务状态、模型授权与发布记录一律以 [`CLI-MAINTENANCE.md`](CLI-MAINTENANCE.md) 为准（第 1–8 节）。本文件保留协作流程与历史进度快照；与该文件冲突时以该文件为准。

## 2026-12-27 现网状态

- 更新时间：2026-12-27（UTC+8）
- 分支 / 代码基线：主仓 HEAD `ad7a110`，14 个已修改 + 20 个未跟踪；已上线的网关/建号/边缘/前端修复与 `work/` 内发布资产均未提交（CLI-MAINTENANCE.md §4；`work/` 被 `.gitignore` 忽略）。
- 运行/部署状态（CLI-MAINTENANCE.md §1、§8.3）：
  - 链路：浏览器 HTTPS `https://owu-mobile.tail8a0432.ts.net`（Tailscale Funnel 443）→ `127.0.0.1:18443` owu-remote-gateway.service（邀请码模式，`remote/gateway/owu_remote/`）→ `127.0.0.1:18089` localgpt-ui.service（边缘 `work/fork/edge/serve.py`）→ `127.0.0.1:18080` 容器 `owu_mobile-webui-1`（Open WebUI 0.14.3，healthy）→ 私网 `terminal:8000` `owu_mobile-terminal-1`（running，无宿主端口）。
  - 前端发布：`/opt/localgpt-ui/current/build`，最新 `v0.14.3-20261227T071136Z-093d52a0`；回滚点 `v0.14.3-20261226T142307Z-97601b0a`（备用 `130348Z-e2343d81`）。
  - 建号与管理：`owu-remote-provision.service` active；管理入口 `/__owu_remote/manage`（管理员 Passkey）。
  - `18081`/`18082` 属新路线 remote-browser-lab，**禁止操作**，不在本路线状态内。
  - `shell/` 薄壳路线为历史，未接入生产入口（见下方“历史快照”）。
- 测试基线（2026-12-27 第二轮，CLI-MAINTENANCE.md §8.4）：
  - `node --test test-completion-recovery.mjs` → 18/18 PASS；`node --test test-history-load-guard.mjs` → 11/11 PASS；`localModelOptions.test.cjs` → 8 checks ALL_PASS；边缘 `test_edge.py` → pass=85 / fail=0。
  - completionRecovery 已按 300s 有界窗口 + 降频序列修复并上线（CLI-MAINTENANCE.md §8.1）。
- 模型授权（2026-12-27，CLI-MAINTENANCE.md §8.2）：9 个 `source=chatgpt-connect` 模型已开放 `user:*` read（8 个新增最小覆盖行 + `gpt-5.6-luna` 原有授权）；无 write 授权，未直改 DB、未发真实补全；回退办法见 §8.2。
- 当前待决（CLI-MAINTENANCE.md §6、§7、§8.5）：
  1. 已上线源码与发布资产归档提交（P1-1，需机主同意后再 `git add/commit`，不改运行行为）；
  2. 旧文档与现网入口同步（P1-2，本文件与 [`../architecture/INDEX.md`](../architecture/INDEX.md) 即该项落地）；
  3. 超过 300s 仍未完成的回复：窗口到期后 watcher 有限停止（有界设计取舍）；
  4. 普通用户真实账号端到端对话/附件/停止/编辑删除尚未真机验收；模型列表缓存约 1 分钟，刷新/重登生效；
  5. 终端/云电脑节点可达性仍是 Codex 会话执行的前置条件（见历史快照阻塞 2，对现网仍成立）。

## 历史快照（shell 薄壳路线，2026-12-26 及之前；端口/模式与现网冲突，仅存档）

> 以下条目对应已废弃的 `shell/` 薄壳路线：18081 壳、旧 Passkey/直连 18080、fail-closed 网关等描述均不代表现网；现网以本文件顶部与 CLI-MAINTENANCE.md 为准。

- 基线：`main`（薄壳全量 issue 实现 + 文档回填，提交见 `git log`）。
- 当时部署状态：WSL2 Docker Open WebUI 0.14.3（`127.0.0.1:18080`）healthy、`owu_mobile-terminal-1` running；薄壳 `shell/` 本地 venv 测试通过，尚未接入生产入口（默认仅 `127.0.0.1:18081`）；`remote/` 网关 `public_origin` 未配置（fail-closed）。
- 测试基线（shell 路线，存档）：
  - `shell/`（Windows venv Python 3.13.16 + aiohttp 3.14.5）：`cd shell; ..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests` → 128 项通过（2026-12-26；含 T-009 权限用例，`test_quota` 9、`test_status` 6、`test_codex` 6）。
  - Playwright e2e（node v22 + playwright-core 1.66 + 本机 Chrome，mock 后端，无真人点击）：`node shell/tests/e2e/run.mjs` → 39/39 PASS（2026-12-26）。
  - `node --check shell/static/app.js` 通过。
  - 原有离线/回调测试：`scripts/test_offline.py`（17 项）、`scripts/test_callback.py`（8 项）本轮未重跑。
  - 真机（生产 Open WebUI + 薄壳临时 data/端口）：认证/会话隔离/401/403/404、模型目录 9 条含档位、额度机主 200/非机主 403、Codex targets、状态自检 18 项（overall=warn）通过；证据 `work/probe-real/`。
  - 独立验收阶段 B（`work/acceptance.md`、`work/acceptance/b-*.log`）：离线全量 OK、e2e PASS、隔离薄壳 + 生产上游只读复核；D1（跨用户会话详情 401 归一化）、D2（Codex 在线口径不一致）已修复；`codex_cli` 抖动加单次重试与失败分类（O1 缓解）；修复后全量 116 项 OK。
- 历史任务（shell 路线，存档）：T-002 薄壳只读会话页；T-003 发送持久化 / T-004 流式停止重连；T-005 薄壳聊天/模型/思考/文件/额度；T-006 Codex 页面；T-007 凭据保险箱；T-008 诊断与红绿灯；T-009 机主权限收口与单模型真实续聊验收。细节见 `tasks/T-001.md`…`tasks/T-009.md`。
- 历史阻塞（存档）：
  1. ~~completion 访问控制（T-009 单模型试点待批准）~~：**已由 2026-12-27 模型授权落地解决**——9 个 chatgpt-connect 模型开放 `user:*` read（见上方“模型授权”与 CLI-MAINTENANCE.md §8.2）。
  2. Open Terminal API 仅在 compose 私网（宿主机 `127.0.0.1:8000` 不通）→ OWU-010/011 会话执行 blocked；云电脑节点未部署 → 云端目标 `disabled`（不误报红、不回退）。此条对现网仍成立。
  3. OWU-001 原版补丁在 `frontend-patch/` 未跟踪、未提交、仅 `docker cp` 注入运行容器 → 运行态回归 19/19 PASS，但交付 blocked；报告 `C:\Users\lxl\Doubao\chats\2026-12-25\new-chat-67\openwebui-route-fix-report.md`。（shell 路线遗留）
  4. OWU-013 登录合并 A/B 方案待用户确认；当时只落独立 vault 模块，未替换现有登录。（shell 路线遗留）
- 历史下一步（存档）：
  1. ~~机主批准 T-009 单模型试点~~：已转为 9 模型 `user:*` read 公开授权（见上）。
  2. OWU-001 补丁入库并走持久化部署（compose 挂载或镜像内构建），重建后重跑回归。（shell 路线遗留）
  3. OWU-013 选定单一入口方案后接入登录。（shell 路线遗留）
  4. 终端/云电脑节点可达后接 Codex 会话执行。（对现网仍成立）
  5. ~~将薄壳接入生产入口（127.0.0.1:18081 或 remote 网关）~~：路线已变更为网关(18443)→边缘(18089)→WebUI(18080)，薄壳接入不再推进。
- 已知风险（现网 + 存档）：
  - 现网：真实流式/持久化字段未端到端真机复核；消息编辑/删除真机回环未测；超过 300s 未完成的回复按有界窗口停止；模型列表缓存约 1 分钟；前端新构建仅验证 chunk/哈希/服务健康，未做浏览器真机验收；`work/` 被 `.gitignore` 忽略，已上线源码与发布脚本需归档（CLI-MAINTENANCE.md §4、§8.5）。
  - 存档（shell 路线）：状态项真机部分为 warn/disabled（terminal_auth/vault）；`requirements.txt` 仍锁 `aiohttp==3.14.5`；重新生成暂缓。
