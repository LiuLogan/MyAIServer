# STATUS

- 更新时间：2026-12-26（UTC+8）
- 分支 / 代码基线：`main`（本轮：薄壳全量 issue 实现 + 文档回填，提交见 `git log`）
- 运行/部署状态：WSL2 Docker Open WebUI 0.14.3（`127.0.0.1:18080`）healthy、`owu_mobile-terminal-1` running；薄壳 `shell/` 本地 venv 测试通过，尚未接入生产入口（默认仅 `127.0.0.1:18081`）；`remote/` 网关 `public_origin` 未配置（fail-closed）。
- 测试基线：
  - `shell/`（Windows venv Python 3.13.16 + aiohttp 3.14.5）：`cd shell; ..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests` → **128 项通过**（2026-12-26；含 T-009 权限用例，`test_quota` 9、`test_status` 6、`test_codex` 6）。
  - Playwright e2e（node v22 + playwright-core 1.66 + 本机 Chrome，mock 后端，无真人点击）：`node shell/tests/e2e/run.mjs` → **39/39 PASS**（2026-12-26）。
  - `node --check shell/static/app.js` 通过。
  - 原有离线/回调测试：`scripts/test_offline.py`（17 项）、`scripts/test_callback.py`（8 项）本轮未重跑。
  - 真机（生产 Open WebUI + 薄壳临时 data/端口）：认证/会话隔离/401/403/404、模型目录 9 条含档位、额度机主 200/非机主 403、Codex targets、状态自检 18 项（overall=warn）通过；证据 `work/probe-real/`。
  - 独立验收阶段 B（`work/acceptance.md`、`work/acceptance/b-*.log`）：离线全量 OK、e2e PASS、隔离薄壳 + 生产上游只读复核；发现并已修复两项缺陷——**D1** 跨用户会话详情上游返回 401 未归一化（曾落 502，已改 `upstream.py:get_chat` 401/403/404 统一 404 不重试，`test_chat_detail` 新增用例）；**D2** Codex 在线口径不一致（`diagnostics.py:probe_codex_targets` 改为与 `codex.py` 同一 terminal `/health` 实测口径，容器 Up 仅前置条件，`test_diagnostics` 28 项）；`codex_cli` 抖动加单次重试与失败分类（O1 缓解，多探针并发 `docker compose exec` 瞬时失败仍可能）。修复后全量 116 项 OK。
- 当前任务：
  - T-002 薄壳只读会话页：真机认证/隔离已闭环（review/done 由用户确认）
  - T-003 发送持久化 / T-004 流式停止重连：离线实现与契约 v0.1 完成，真机 **blocked**（Open WebUI 模型访问控制，见下）
  - T-005 薄壳聊天/模型/思考/文件/额度（OWU-002/003/004/005/006/007/008/009）：离线+e2e 完成
  - T-006 Codex 页面（OWU-010/011）：页面+targets 完成；会话执行 blocked
  - T-007 凭据保险箱（OWU-013）：vault 模块+CLI+28 测试+设计文档完成；登录合并待用户确认
  - T-008 诊断与红绿灯（OWU-014）：18 项自检+doctor+状态 API+前端面板完成
  - T-009 机主权限收口与单模型真实续聊验收：阶段 1 权限修复已提交 `cbe2fc8`（不回退最早用户、禁止抢注预设机主名、额度/诊断/日志/报告/Codex 服务端机主校验、普通用户脱敏状态摘要），三组指定单测与全量 128 项通过；阶段 2 只读核对完成，**blocked 等待机主批准单模型试点授权**（方案见 T-009 进展节）
- 阻塞：
  1. **completion 访问控制（T-009 单模型试点待批准）**：管理员目录可见 9 个 `chatgpt-connect` 模型，但 `webui.db` 的 `model`/`access_grant`/`group` 均为 0，普通测试用户 `realm01` 目录可见 0 条；上游对普通用户未登记模型返回 400 `Model not found`（`model_unregistered`）。已确认可经管理端 `/api/v1/models/model/access/update` 为单个模型建立同 ID 最小覆盖行并只授 `realm01` read（不遮蔽现有配置、保留连接器路由、删行可回退）；**等待机主明确批准候选模型 `gpt-5.6-luna`、测试用户 `realm01`、最小 read、回退与预算后执行**；获批准前不发真实模型请求。
  2. Open Terminal API 仅在 compose 私网（宿主机 `127.0.0.1:8000` 不通）→ OWU-010/011 会话执行 blocked；云电脑节点未部署 → 云端目标 `disabled`（不误报红、不回退）。
  3. OWU-001 原版补丁在 `frontend-patch/` 未跟踪、未提交、仅 `docker cp` 注入运行容器 → 运行态回归 19/19 PASS，但交付 blocked；报告 `C:\Users\lxl\Doubao\chats\2026-12-25\new-chat-67\openwebui-route-fix-report.md`。
  4. OWU-013 登录合并 A/B 方案待用户确认；本轮只落独立 vault 模块，未替换现有登录（方案确认前不改）。
- 下一步：
  1. 机主批准 T-009 单模型试点 → 仅对 `gpt-5.6-luna` 与 `realm01` 写入最小 read 授权，按阶段 3 顺序做真实续聊/停止/重连/思考档位/附件验收并记录回退；通过后再更新 T-003/T-004 与契约；
  2. OWU-001 补丁入库并走持久化部署（compose 挂载或镜像内构建），重建后重跑回归；
  3. OWU-013 选定单一入口方案后接入登录；
  4. 终端/云电脑节点可达后接 Codex 会话执行；
  5. 将薄壳接入生产入口（127.0.0.1:18081 或 remote 网关）。
- 已知风险：真实流式/持久化字段未端到端真机复核；消息编辑/删除真机回环未测；重新生成暂缓；状态项真机部分为 warn/disabled（terminal_auth/vault）；`requirements.txt` 仍锁 `aiohttp==3.14.5`；`work/` 已加入 `.gitignore`（过程产物不入库）。