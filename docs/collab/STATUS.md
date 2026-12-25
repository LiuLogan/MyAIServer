# STATUS

- 更新时间：2026-12-25（UTC+8）
- 分支 / 代码基线：`main` / `062ed8a`（薄壳最小路径；AI 辅助文档随后增量提交）
- 运行/部署状态：本地 Windows WSL2 Docker 的 Open WebUI 0.14.3（`127.0.0.1:18080`）此前健康；薄壳 `shell/` 尚未接入生产入口、未在 WSL 部署；`remote/` 网关已安装但 `public_origin` 未配置（fail-closed）。
- 测试基线：
  - `shell/`：本地 Windows `.local\shell-venv`（Python 3.13.16，aiohttp 3.14.5）运行 `..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v` → **5 项通过**（2026-12-25，修改 `store.py` 连接关闭与 `app.py` AppKey 后）。
  - 原有离线/回调测试：文档记录基线 `scripts/test_offline.py` 17 项、`scripts/test_callback.py` 8 项（见 `README.md`，本轮未重跑）。
  - 云主机：已配置 GitHub SSH 并 clone 仓库到 `/home/user/MyAIServer`；尚未安装 shell 测试依赖。
- 当前任务：`T-002` 薄壳只读会话页（状态：`todo`，owner：待分配）
- 阻塞：`shell/` 真实 Open WebUI 联调需等本地 Open WebUI 可达（本机关机期间云主机只能离线 mock）。
- 下一步：
  1. 接手 `T-002`：实现会话只读视图与越权访问拒绝；
  2. 本地 Open WebUI 可用时补验注册、登录、`/api/chats` 真实响应；
  3. 再按 issue 排序推进 `OWU-002/006/007/010/011` 等。
- 已知风险：真实 Open WebUI API 响应结构未实测；注册的“上游建用户 + 本地写库”非原子（失败可能留孤儿上游用户）；`shell/` 未接入 remote 网关。

> 注：本文件记录已验证的代码基线与状态；新增文档提交不改变该代码基线，HEAD 以 `git log --oneline -1` 为准。