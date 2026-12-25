# TODO

| ID | 标题 | 优先级 | Owner | 模块 | 依赖 | 状态 | 任务卡 |
|---|---|---|---|---|---|---|---|
| T-001 | 薄壳最小路径：用户名注册登录与隔离会话列表 | P1 | codex | shell | - | done | [T-001](tasks/T-001.md) |
| T-002 | 薄壳只读会话页：打开单个会话并显示历史消息 | P1 | doubao | shell | T-001 | review | [T-002](tasks/T-002.md) |
| T-003 | 薄壳基础聊天：发送消息与持久化 | P1 | unassigned | shell | T-002 | todo | [T-003](tasks/T-003.md) |
| T-004 | 薄壳基础聊天：流式输出、停止与重连 | P1 | unassigned | shell | T-003 | todo | [T-004](tasks/T-004.md) |

说明：
- 需求来源与用户验收口径见 [`docs/ISSUES.md`](../ISSUES.md)（OWU-001～OWU-012）与 GitHub issue。
- 新任务开工前先补任务卡并登记本表；状态只用 `todo` / `doing` / `review` / `blocked` / `done` / `dropped`。
- T-003/T-004 为按 D-006 拆出的草案，待 T-002 真机联调通过并获用户确认后再分配 owner、冻结接口契约与 `files_owned`；T-002 关闭前共享的 `app.py` / `upstream.py` / `app.js` 保持单写入者。
- 2026-12-25 云端复核：D-006 对照无路线偏离；其余 OWU issue 均依赖真机上游、本地 Codex 登录、终端权限隔离或尚未到实施顺序，暂无可安全落地的 A/B 类任务（薄壳侧 #4/#5 已离线满足负面断言，#12 待真机验收），不硬做。