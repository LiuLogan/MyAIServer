# T-002 真机联调与验收清单（本机 WSL）

> 离线通过 ≠ 真机通过（D-006）。本清单在本地电脑 Open WebUI 0.14.3 可达时执行；云主机不执行真实联调、不读取/输出任何密码或 token。所有“样例”须脱敏，不带密码、Cookie、Bearer token、完整个人正文。

## 0. 前置

- 本地仓库：`C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui`，已拉取包含 T-002 的 `main`。
- WSL 内 Open WebUI 运行于 `http://127.0.0.1:18080`（管理员 `admin@owu-mobile.local`），管理员密码文件在 WSL `/opt/owu-mobile/secrets/admin`（0400，禁止 `cat`/回显/入库）。
- 薄壳默认只监听 `127.0.0.1:18081`；本清单不涉及公网入口。
- Python venv 使用 `shell/requirements.txt`（aiohttp 3.14.5）；若实际版本不同，记录在回报里，不改锁定文件除非另行决定。

## 1. 本地离线复跑

```powershell
cd C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui\shell
..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v
```

预期：`Ran 27 tests ... OK`（登录/隔离 11 + 详情/规范化 16）。若有差异先停下查环境，不要改测试凑通过。

## 2. 启动薄壳（不打印秘密）

- 通过环境变量指向 WSL 内管理员密码文件（路径按本机实际挂载方式设置 `OWU_SHELL_ADMIN_PASSWORD_FILE`）；不要设置明文 `OWU_SHELL_ADMIN_PASSWORD`，不要把密码贴到终端历史或回复。
- `python -m owu_shell` 后浏览器打开 `http://127.0.0.1:18081`。

## 3. 真实上游结构与权限核对

逐项用 curl/浏览器开发者工具或薄壳日志（脱敏）确认，并回填 `shell/tests/fake_openwebui.py` 与任务卡：

1. `POST /api/v1/auths/signin`：普通用户登录返回字段（`token`、`id`、`role`）。
2. `POST /api/v1/auths/add`：注册 `alice`/`bob` 是否 200；用相同邮箱再建时真实状态码是 400 还是 409、详情字符串是什么。若与 `_is_email_taken_error` 不匹配，记录脱敏样例，**不要**把归属或注册恢复改回 fail-open。
3. 上游用户邮箱：应为 `u-<hmac16>@owu.local`；已有旧库用户的随机邮箱保持不变。
4. `GET /api/v1/chats/list`：列表为数组、字段含 `id`/`title`。
5. `GET /api/v1/chats/{id}`：确认真实响应中 `user_id` 在顶层还是 `chat` 内；`chat.messages` 是 list 还是 dict；`history.currentId` 是否存在、字段名与 `parentId` 形态、是否可能出现断链/多分支/空消息。若顶层和 `chat` 内都没有 `user_id`，记录样例并暂停，不要退回放行。

## 4. 功能与安全验收

| 用例 | 预期 |
|---|---|
| alice 注册/登录并点开自己的会话 | 200，消息按当前分支顺序展示，中文正常 |
| bob 拿到 alice 的 chat id 请求详情 | 404，响应与页面都不含 alice 正文 |
| 上游直接返回 200 但载荷 `user_id` 为 alice、请求者为 bob（可用 fake 或临时抓包验证 shell 层拒绝） | shell 层仍 404；不要只看上游 404 |
| 上游载荷缺 `user_id` | 404（fail-closed） |
| 退出后旧 Cookie 访问列表/详情 | 401 |
| alice 两台设备/两个浏览器同名登录 | 共享同一会话列表与详情 |
| alice 与 bob 的列表 | 完全隔离，互不出现对方标题 |
| 空会话打开 | 200 空消息列表，不报错 |
| 上游停止/返回 500 或超时 | 页面显示失败态，不白屏 |
| 打开会话后刷新 | 仍停留在 `#chat=<chat_id>` 对应会话 |
| 快速点 A→B（A 响应故意慢） | B 内容不被 A 覆盖 |
| 点“返回列表” | 回到列表，hash 清理 |
| 页面检查 | 无发送输入框、无点赞点踩、无客户化问候语/建议卡 |

## 5. 浏览器与界面记录

- 手机尺寸视口检查列表项点击、只读消息排版、加载/空/失败三态与返回入口。
- 记录是否出现横向滚动、长消息/代码块溢出、中文断行问题；只记录，不在 T-002 顺手扩展新功能。

## 6. 结果回填与停手

- 通过：在 `docs/collab/tasks/T-002.md` 增加“真机联调记录”，分开写离线/真机通过数量与日期，状态仍由用户/评审决定是否 `done`；再评估 T-003/T-004 转 `doing`。
- 任一真实响应与契约不符：把 `T-002` 置 `blocked`，附最小脱敏样例与影响范围；不要静默修改错误码或契约，不要为了通过而关闭归属校验。
- `remote/` 网关接入、公网暴露、WSL 常驻部署不在本清单内，另开联调卡。