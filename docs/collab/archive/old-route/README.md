# 旧路线（CLI + LocalGPT UI 本地服务器）归档

- 归档时间：2026-12-27
- 仓库根：`C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui\`
- 源目录：`work/fork/`（被 `.gitignore` 忽略，不在版本控制内）
- 配套维护档案：`docs/collab/CLI-MAINTENANCE.md`（拓扑、哈希证据、恢复办法见其 §1/§2/§4/§8）

## 0. 边界与只读声明

- 本目录仅作**可恢复备份**：归档文件是从 `work/` 逐字节只读复制，未改动、未移动、未删除任何 `work/` 原文件，也未触碰 `/opt/localgpt-ui`、`/opt/owu-remote` 下部署文件。
- **现网真实运行路径仍是** WSL 内 `/opt/localgpt-ui`、`/opt/owu-remote` 与 `work/` 下原文件；归档副本不参与运行。
- 脚本内的绝对路径（`/mnt/c/...`、`/opt/...`、`127.0.0.1:18080/18089/18443`）**保持原样未改**；在归档目录内直接运行不会作用于现网，恢复使用前须由真人复核。
- 本次归档未执行 `git add / commit / push`，未重启/部署/清理，未读取密钥、环境文件、日志、数据库、聊天记录或浏览器资料。

## 1. 目录结构与原路径映射

| 归档目录 | 内容 | 源路径（相对仓库根） |
|---|---|---|
| `edge/` | 边缘服务与离线测试 | `work/fork/edge/serve.py`、`work/fork/edge/test_edge.py` |
| `frontend/spin-release/src/lib/components/chat/` | 已上线前端基线三文件 + 模型选项基线 TS | `work/fork/source/spin-release/src/lib/components/chat/{Chat.svelte,completionRecovery.js,historyLoadGuard.js,localModelOptions.ts}` |
| `scripts/release/` | 前端发布与部署后验证 | `work/fork/captain/release_spin_20261227.sh`、`work/fork/captain/_postdeploy_verify_20261227.sh` |
| `scripts/edgeops/` | 边缘站点 staging / 停服 / 剔除 map 脚本与说明 | `work/fork/edgeops/{stage.sh,stop.sh,exclude-maps.sh,README.md}` |
| `scripts/edgecheck/` | 边缘 ↔ 原 18080 上游受控切换 | `work/fork/edgecheck/switch.sh` |
| `scripts/gateway/` | 网关部署/回滚、只读预检、网关测试入口 | `work/fork/captain/{deploy_gateway.sh,precheck.sh,state_check.sh,run_tests.sh}` |
| `scripts/model-access/` | 模型公共读授权回放 / 清理脚本 | `work/fork/captain/{apply_model_access.py,_cleanup_luna_access.py}` |
| `reports/` | 修复/授权/发布就绪/测试结果/风险审查报告 | 见 `manifest.md` 第 20–25 行 |
| `tests/` | 离线 Node 单测与模型选项测试 | `work/fork/captain/{test-completion-recovery.mjs,test-history-load-guard.mjs}`、`work/fork/options/localModelOptions.test.cjs` |
| `local-gpt-ui/` | **另一子代理负责**的 Local-GPT-UI 未上线草稿归档；本目录不读取、不改动 | `work/fork/source/Local-GPT-UI/` |

逐文件原路径 → 归档路径 → SHA256 前 16 位 → 大小，见 [`manifest.md`](./manifest.md)；完整 SHA256 见 [`MANIFEST.sha256`](./MANIFEST.sha256)。

## 2. 上线 / 未上线状态

### 2.1 已上线（与现网部署副本哈希一致）

- **边缘服务** `edge/serve.py`：SHA256 前缀 `13f80729a74cdc70`，与 `/opt/localgpt-ui/current/serve.py` 两侧一致（CLI-MAINTENANCE §2）。
- **前端三文件**（已发布版本 `v0.14.3-20261227T071136Z-093d52a0`）：
  - `Chat.svelte` `f4503fe3bae1869b`
  - `completionRecovery.js` `e8bb5e7b13514f63`
  - `historyLoadGuard.js` `5573080aa672aeea`
  - 与 `Local-GPT-UI` 工作树同名文件逐字节一致；`Local-GPT-UI` 侧副本由另一子代理归档在 `local-gpt-ui/`。
- **发布/验证脚本与报告**：`scripts/release/` 两个脚本即本轮发布与部署后验证所用；`reports/` 对应本轮 completionRecovery 修复、模型公共读授权、发布就绪与 CHROME 测试记录。

### 2.2 未上线草稿（不在本目录）

- Local-GPT-UI 工作树的模型选择器修订、画布工具提示词后端草稿，**未经线上验证**，由另一子代理归档到 `local-gpt-ui/`，不得混入已上线基线。
- `frontend/.../localModelOptions.ts` 是 **spin-release 已发布基线副本**（5416B，前缀 `3234e06ead3504a2`）；`Local-GPT-UI` 工作树另有一份未提交的修订版 TS（6128B），属草稿范围，见 `local-gpt-ui/`。

### 2.3 脚本状态备注

- `scripts/edgeops/stage.sh`：其 `BUILD_SRC` 指向 `Local-GPT-UI/build`，与现网发布来源（`spin-release/build`）不符，**本轮发布未使用**，已被 `scripts/release/release_spin_20261227.sh` 取代；保留仅作早期边缘部署/回滚历史参考。
- `scripts/model-access/` 两个脚本仅在被显式运行时才调用 Open WebUI 管理 API；归档用于授权回放与回退，不代表现网当前授权状态。

## 3. 排除清单与理由

下列内容**未归档**（`work/` 内对应原件保留不动）：

| 排除项 | 理由 |
|---|---|
| `node_modules/`、前端 `build/` | 体积大、可由源码重建；现网部署 build 已在 `/opt/localgpt-ui/current/build` |
| `*.map`（source map） | 发布时已剔除；含 `sourcesContent`，会暴露前端完整源码 |
| 日志：`*.log`（含 `spin-build-20261227.log`、`build-*.log`）、`bridge/*.log`、`*.pid`、`answer/progress/status.txt` 等过程文本 | 运行/排障过程记录，恢复复现不需要；部分日志体积大 |
| 备份目录：`work/fork/captain/backup/`（含整库 `webui.db.bak`）、`/opt/owu-remote/*.captain-backup-*` | 备份与数据库快照，属敏感数据，不在源码归档范围 |
| 密钥/环境/数据库/聊天/浏览器资料：`*.env`、`secrets/`、`webui.db*`、聊天记录、浏览器 profile | 敏感凭据与用户数据，禁止入库 |
| 新路线 remote-browser-lab（18081/18082）相关一切 | 与旧路线无关，本路线禁止操作 |
| `work/` 顶层 `probe-*`、`shell/`、`remote/devapp`、`devcli/devqa/devui/...` 等开发/探针目录 | 一次性现场探针与开发树，非恢复旧路线所必需 |
| 一次性对比/检查脚本：`_cmp_stage.sh`、`_diff_store.sh`、`_inspect_merge.sh` | 引用 `work/admin-single-auth-stage` 临时树的标记对比，非发布/回滚/验证资产 |
| 一次性网关探针/e2e：`probe_*.py`、`register_*.py`、`verify_*.py`、`run_synth_e2e.py`、`test_provision_isolated.py` 等 | 现场一次性脚本；网关源码与测试已在仓库 `remote/` 工作树 |
| 过程笔记：`PROGRESS.md`、`HANDOFF.md`、`RESULT.md`、`spin.md`、`BLOCKED.md`、`PRIORITY.md`、`CHROME-HANDOFF.md`、`CHROME-PROGRESS.md` 等 | 进度/交接笔记，非恢复关键资产 |
| 临时/排障目录：`pkgtmp/`、`targetfix/`、`tmp_owu_db` 等 | 临时产物 |

## 4. 本地复现 / 离线回归说明

> 以下均为离线复核场景；真机、真实模型、Funnel/WS 验收不在本归档覆盖范围。恢复前必须由真人复核。

1. **放回前端三文件**：把 `frontend/spin-release/src/lib/components/chat/` 下 `Chat.svelte`、`completionRecovery.js`、`historyLoadGuard.js` 按同相对路径放回 `spin-release` 源码树对应目录。
2. **Node 离线单测**（Node v20；在 `work/fork/captain` 源码树内）：
   ```powershell
   $env:CHAT_SOURCE_ROOT = "<repo>/work/fork/source/spin-release"
   node --test test-completion-recovery.mjs   # 归档副本 tests/test-completion-recovery.mjs
   node --test test-history-load-guard.mjs   # 归档副本 tests/test-history-load-guard.mjs
   ```
3. **模型选项测试** `tests/localModelOptions.test.cjs`：依赖 Local-GPT-UI 工作树 `src/lib/components/chat/localModelOptions.ts`（未归档，属 `local-gpt-ui/` 范围）以及 `work/probe-real/models.json`、`work/acceptance/b-real-a-models.json` 两份快照（未归档）；依赖齐备后在源码树内运行 `node options/localModelOptions.test.cjs`。
4. **边缘服务离线测试**（WSL `OwuMobile`，使用现网 venv）：
   ```bash
   /opt/owu-remote/venv/bin/python edge/test_edge.py   # 归档副本 edge/test_edge.py
   ```
5. **回滚参考**（均未在归档时执行）：
   - 前端：`/opt/localgpt-ui/current` 软链切回上一版 `releases/v0.14.3-20261226T142307Z-97601b0a` 后 `systemctl restart localgpt-ui.service`（CLI-MAINTENANCE §8.3）。
   - 网关：`scripts/gateway/deploy_gateway.sh rollback <BACKUP_TS>`。
   - 上游切换：`scripts/edgecheck/switch.sh rollback|to-localgpt`。

## 5. 安全备注

- `scripts/gateway/deploy_gateway.sh` 内含管理会话凭据**前缀** `PIN=f6af73049ba81dd2`（公开 identifier，非密码/密钥）；脚本不保存明文密码。
- `scripts/model-access/*.py` 的管理员密码在运行时从 `/opt/owu-mobile/secrets/admin` 读入内存，不落盘、不入命令行参数；归档文件内**不含任何密码、令牌、Cookie 或私钥**。
- 报告中的用户 UUID（如 `b6b687a8-…`）为授权主体标识，用于回退对照，非凭据。
