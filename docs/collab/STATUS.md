# STATUS

- 更新时间：2026-12-25（UTC+8）
- 分支 / 代码基线：`main` / `a667365`（HEAD 文档提交；代码实现 `227ef13` T-002 离线实现、审查加固与协作文档；前一基线 `183e675` 含 D-006）
- 运行/部署状态：本地 Windows WSL2 Docker 的 Open WebUI 0.14.3（`127.0.0.1:18080`）此前健康；薄壳 `shell/` 尚未接入生产入口、未在 WSL 部署；`remote/` 网关已安装但 `public_origin` 未配置（fail-closed）。
- 测试基线：
  - `shell/`：云主机 `/home/user/MyAIServer/shell`，Python 3.12.11 + aiohttp 3.11.13，`python3 -B -m unittest discover -s tests -v` → **27 项通过**（2026-12-25，T-002 只读会话页 + #12 隔离/并发/重试 + 审查加固回归，离线 mock；登录/隔离 11 项 + 详情/规范化 16 项）。`node --check shell/static/app.js` 通过；独立对抗脚本 69/69、补充探针 14/14 PASS。
  - 本地 Windows `.local\shell-venv`（Python 3.13.16，aiohttp 3.14.5）此前 T-001 基线 5 项通过；本轮未在本地重跑新增测试（真机联调前需补跑，预期 27 项）。
  - 原有离线/回调测试：文档记录基线 `scripts/test_offline.py` 17 项、`scripts/test_callback.py` 8 项（见 `README.md`，本轮未重跑）。
  - 云主机：已配置 GitHub SSH 并 clone 仓库到 `/home/user/MyAIServer`，系统 Python 可直接运行薄壳测试（aiohttp 3.11.13，与 `requirements.txt` 锁定的 3.14.5 不同，未改锁定文件）。
- 当前任务：`T-002` 薄壳只读会话页（状态：`review`，离线实现、独立审查 R-001～R-006 修复与 27 项回归已完成，待真实 Open WebUI 联调与用户验收）
- 阻塞：`shell/` 真实 Open WebUI 联调需等本地 Open WebUI 可达（本机关机期间云主机只能离线 mock）；真机清单见 [`T-002-REAL-INTEGRATION.md`](T-002-REAL-INTEGRATION.md)。
- 下一步：
  1. 等本地 Open WebUI 可用后按 `T-002-REAL-INTEGRATION.md` 补验注册、登录、`/api/chats`、`/api/chats/{id}` 真实响应与浏览器行为；
  2. 真机通过后再将 T-003（发送与持久化）、T-004（流式、停止与重连）任务卡草案提交用户确认并转 `doing`；
  3. 再按 issue 排序推进 `OWU-002/006/007/010/011` 等（其中 #10/#11 需先解决终端隔离；#8 机主额度不得默认向所有用户展示）。
- 已知风险：真实 Open WebUI API 响应结构未实测；注册的“上游建用户 + 本地写库”仍非原子（已用确定性邮箱 + 重试恢复降低同名孤儿风险）；若手工删本地 `users` 行而上游用户仍在，同名重注册会恢复旧上游用户；注册锁仅单进程有效；上游 400/422 非法 id 暂归 502 待真机确认；`shell/` 未接入 remote 网关。

> 注：本文件记录已验证的代码基线与状态；新增文档提交不改变该代码基线，HEAD 以 `git log --oneline -1` 为准。