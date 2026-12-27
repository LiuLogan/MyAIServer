> **⚠️ 历史薄壳路线记录（事实来源见 [CLI-MAINTENANCE.md](CLI-MAINTENANCE.md)）**
>
> 本文件属**历史薄壳路线记录**；现网已改为 LocalGPT UI + 网关路线：HTTPS `<your-host>.<your-tailnet>.ts.net` → 18443 邀请码网关 `owu-remote-gateway` → 18089 `localgpt-ui` 边缘 → 18080 Open WebUI；18081/18082 属新路线 remote-browser-lab，禁止动。
>
> 现网事实、发布/回滚与维护记录以 [`docs/collab/CLI-MAINTENANCE.md`](CLI-MAINTENANCE.md) 为准；本文件条目仅作历史存档，不作为当前开工依据，不按旧 TODO 开工。

# TODO

| ID | 标题 | 优先级 | Owner | 模块 | 依赖 | 状态 | 任务卡 |
|---|---|---|---|---|---|---|---|
| T-001 | 薄壳最小路径：用户名注册登录与隔离会话列表 | P1 | codex | shell | - | done | [T-001](tasks/T-001.md) |
| T-002 | 薄壳只读会话页：打开单个会话并显示历史消息 | P1 | doubao | shell | T-001 | review（真机认证/隔离已闭环） | [T-002](tasks/T-002.md) |
| T-003 | 薄壳基础聊天：发送消息与持久化 | P1 | unassigned | shell | T-002 | blocked（离线完成；真机待 completion 访问控制定案） | [T-003](tasks/T-003.md) |
| T-004 | 薄壳基础聊天：流式输出、停止与重连 | P1 | unassigned | shell | T-003 | blocked（离线完成；真机待 completion 访问控制定案） | [T-004](tasks/T-004.md) |
| T-005 | 薄壳聊天视图：模型与思考强度、无装饰、思考折叠、文件卡片、额度横条、精简设置 | P1 | doubao | shell | T-002 | review（离线+e2e 通过） | [T-005](tasks/T-005.md) |
| T-006 | 独立 Codex 页面与本地/云电脑目标选择 | P1 | doubao | shell | T-002 | blocked（页面与 targets 完成；会话执行待终端可达/云节点部署） | [T-006](tasks/T-006.md) |
| T-007 | 凭据保险箱：单一入口主密码 + 内部凭据加密托管 | P1 | doubao | shell | - | review（独立模块完成；登录合并方案待用户确认） | [T-007](tasks/T-007.md) |
| T-008 | 依赖状态自检、诊断日志与红绿灯面板 | P1 | doubao | shell | - | review（离线+真机接口+e2e 完成） | [T-008](tasks/T-008.md) |
| T-009 | 机主权限收口与单模型真实续聊验收 | P0 | doubao | shell | T-001、T-002 | blocked（权限修复 `cbe2fc8` 已提交；待机主批准单模型试点授权） | [T-009](tasks/T-009.md) |

说明：
- 需求来源与用户验收口径见 [`docs/ISSUES.md`](../ISSUES.md)（OWU-001～OWU-014）与 GitHub issue。
- 新任务开工前先补任务卡并登记本表；状态只用 `todo` / `doing` / `review` / `blocked` / `done` / `dropped`。
- 2026-12-26：T-002～T-008 与 OWU-001～OWU-014 的本轮实现/验收结果见 `docs/ISSUES.md` 末节与 `docs/collab/STATUS.md`；关键阻塞为 completion 访问控制（T-009 已只读核对并收窄为待批准的单模型试点）、终端仅私网、云节点未部署、OWU-001 补丁未入库、OWU-013 登录方案待确认。
