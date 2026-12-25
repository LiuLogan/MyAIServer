# REVIEW

当前没有未关闭的评审意见（2026-12-25）。以下 R-001～R-006 来自 T-002 独立审查，均已在工作树修复并补离线回归，最终接受仍待用户/Codex 复核。

评审条目格式与关闭规则见 [`docs/CODEX_DOUBAO_COLLAB_HANDBOOK.md`](../CODEX_DOUBAO_COLLAB_HANDBOOK.md) 第 6.5 节。新增意见使用 `R-xxx` 编号，写明关联任务、严重级、证据与可验证要求；未关闭 P0/P1 不得进入 `done`。

### R-001 · 详情归属校验 fail-open · resolved
- 提出人/时间：独立审查 / 2026-12-25
- 关联任务：T-002
- 严重级：P1
- 证据：`shell/owu_shell/upstream.py` 原实现只在 `user_id` 存在且不符时拒绝，缺失时放行。
- 问题：上游返回 200 但缺 `user_id` 时未做 shell 层归属校验。
- 要求修改：归属字段缺失或不符一律 404（fail-closed），兼容顶层与 `chat` 内 `user_id`，不得回退管理员 token。
- 负责人：doubao
- 解决记录：已加 `_chat_owner` 并在 `get_chat` 中 fail-closed；`test_missing_owner_in_upstream_payload_fails_closed` 与 `test_shell_rejects_other_owner_payload_even_if_upstream_returns_200` 覆盖；`python3 -B -m unittest discover -s tests -v` 27 项通过。

### R-002 · 跨用户详情测试假阳性 · resolved
- 提出人/时间：独立审查 / 2026-12-25
- 关联任务：T-002
- 严重级：P1
- 证据：`shell/tests/fake_openwebui.py` 原详情接口先按 `chat_owners` 返回 404，shell 层归属比较被删也能通过。
- 问题：无法证明“上游 200 返回他人载荷时 shell 仍拒绝”。
- 要求修改：提供测试开关模拟上游 200 返回他人 `user_id`；断言 404、不泄露正文、使用当前用户 token；补详情路径上游登录失效不回退管理员。
- 负责人：doubao
- 解决记录：fake 新增 `skip_detail_owner_check`；新增上述两条测试；对抗脚本中直接注入的 dict 消息用例补 `chat_owners` 夹具后 69/69 PASS。

### R-003 · `normalize_chat` 分支中途断链会静默丢消息 · resolved
- 提出人/时间：独立审查 / 2026-12-25
- 关联任务：T-002
- 严重级：P1
- 证据：`shell/owu_shell/upstream.py` 原 `_ordered_messages` 只要 `currentId` 能沿 `parentId` 走出长度 >1 的链就采用，不看链外消息能否回到链上。
- 问题：父链中途缺失时只保留末端链段，前置消息被丢弃。
- 要求修改：仅当所有链外消息都能沿父指针回溯到当前链时才信任该链；断链/环/缺 `parentId`/无 id 回退上游顺序；补单测。
- 负责人：doubao
- 解决记录：已实现完整分支有效性校验；新增 `NormalizeChatEdgeTests` 4 项覆盖断链、环、缺父、缺 id、重复 id、内容多形态与畸形载荷；全套 27 项通过。

### R-004 · 畸形/非对象 JSON 返回 500 · resolved
- 提出人/时间：独立对抗探针 / 2026-12-25
- 关联任务：T-002
- 严重级：P2
- 证据：`shell/owu_shell/app.py` 原 `register`/`login` 用 `if bad:` 判断 `web.Response`（`bool(Response)==False`），落到 `None.get()`。
- 问题：畸形 JSON 或非对象 JSON 返回 500，应为 400。
- 要求修改：改用 `bad is not None` 判断并补回归测试。
- 负责人：doubao
- 解决记录：已改为 `if bad is not None`；`test_malformed_or_non_object_json_returns_400` 通过；对抗补充探针 14/14 PASS。

### R-005 · `create_user` 对任意 400 都尝试 signin 恢复 · resolved
- 提出人/时间：独立审查 / 2026-12-25
- 关联任务：T-002
- 严重级：P2
- 证据：`shell/owu_shell/upstream.py` 原 `create_user` 对 400/409 一律用派生密码登录恢复。
- 问题：参数/格式校验类 400 会被掩盖成 502，且恢复时未校验角色。
- 要求修改：仅 409 或详情明确表示邮箱已存在的 400 才恢复；恢复用户必须 `role=user`。
- 负责人：doubao
- 解决记录：新增 `_is_email_taken_error`（识别 `EMAIL_TAKEN`、already exists/in use 等）并校验 `role == "user"`；未知 400 保留原失败。

### R-006 · 注册 `create_session` 写库失败返回未归类 500 · resolved
- 提出人/时间：独立审查 / 2026-12-25
- 关联任务：T-002
- 严重级：P2
- 证据：`shell/owu_shell/app.py` 原 `insert_user` 成功后直接 `create_session`，SQLite 异常未捕获。
- 问题：半成功状态返回默认 500，用户重试同名注册又撞 409。
- 要求修改：捕获 `sqlite3.Error` 返回明确 502 提示直接登录，并补回归。
- 负责人：doubao
- 解决记录：已捕获并返回 502“注册已保存，请直接登录”；`test_register_session_failure_reports_login_hint_and_login_works` 验证随后用密码登录成功且上游仅 1 个用户。