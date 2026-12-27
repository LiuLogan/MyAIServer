# LocalGPT 主区域转圈排查结果

## 结论
- **已定位实际阻塞点**：普通用户会话加载/新会话进入主区时，前端 `Chat.svelte` 的 `setDefaults()` 无保护地 `await getFunctions()`；该接口返回 404 “not found” 时 Promise 拒绝未被捕获，`loadChat()`/`navigateHandler()` 的 `loading` 永远停留在 `true`，模板只渲染 Spinner。
- **不是上一轮我们的改动导致的**：线上版本仍是 `665dfc5`；在 `source/spin-release` 的基线 `HEAD=665dfc5` 中，`Chat.svelte` 已有无 catch 的 `if (!$functions) functions.set(await getFunctions(getAccessToken()))`。`git blame` 显示该行属于基线根提交 `dd63cdd`（Tim Baek），不是选择器提交或我们上一轮新增的 `completionRecovery`/历史加载 guard 改动（那些尚未上线）。
- **已在 `source/spin-release` 具备并验证最小修复**：`setDefaults()` 对 tools/functions/skills 的请求全部改用 `loadWithTimeout()` 捕获异常/超时，不向 `loadChat` 抛出；命中普通用户 `/api/v1/functions/` 404 后主区继续渲染并结束 loading，不再只靠超时兜底。

## Chrome 现场证据（已脱敏）
- 已通过 `omni_device_use` 绑定用户当前 Chrome 并仅检查目标故障标签页（`<your-host>.<your-tailnet>.ts.net/c/<redacted>`）；未查看其他标签、凭据、Cookie、令牌或消息正文；未刷新、未点击历史、未重发消息、未调用模型。
- 页面现象：主聊天区域只有 Spinner，AX 主面板为空；statusbar 为“正在加载……”，无草稿输入框。
- DevTools Console 关键记录：
  1. `Failed to load resource: ... 404` → `/api/v1/functions/`（两次）
  2. `Failed to load functions: not found`（`2.h3kMMO33.js:8`，布局初始化调用被 catch，仅记录日志，非致命）
  3. `Uncaught (in promise) not found`（`xiKkpK03.js:203`）
- 非致命干扰项：
  - `/api/v1/configs/banners` 404，`Failed to load banners: not found`（被 `+layout.svelte` catch）
  - `/manifest.json` enctype warning、Svelte `derived_inert` warning
- 因果链：
  1. 布局初始化调用 `getFunctions()` 命中 404，被 catch，`functions` store 保持 `null`。
  2. 进入会话后 `loadChat()` 已完成聊天数据加载（侧栏悬停可见真实回答与后端已落库一致），随后 `setDefaults()` 因 `$functions` 为 `null` 再次调用 `getFunctions()`。
  3. `getFunctions()` 先 `console.error(err)` 再 `throw error`（`src/lib/apis/functions/index.ts:34-61`）；原 `setDefaults()` 没有 catch，拒绝冒泡。
  4. `loadChat()` 内 `await setDefaults(...)` 位于 `loading=false` 之前；异常使 `navigateHandler()` 流程中断，`loading` 卡在 `true`，主区持续 Spinner。点击历史会话复用同一 `loadChat`/`setDefaults` 路径，所以同样转圈；新会话发送后进入同一默认值初始化路径，也会复现。

## histqa 合成测试复核
- `histqa/result.txt` 显示 A（18083 官方原版）与 B（18087 Fork）均通过：真实隔离 API 创建了包含 user、assistant 正文、`done:true`、完整父子关系与 `models` 的会话；侧栏点击和直接刷新后主区均出现回答，Spinner=0、无 pageerror、无失败 API；原版首轮失败是侧栏/主区文本分类过宽导致，收紧后第二轮通过，假数据与主区选择器本身有效。
- **测试缺口**：合成账号的请求中没有出现 `/api/v1/functions/` 404（report 中 `apiFailures` 为空），因此该 A/B 测试没有覆盖普通用户被拒绝 `/functions/` 的真实权限分支；这也是为什么原版 18083 在合成测试中看起来正常、而真实用户 Chrome 必现。建议后续把 `/api/v1/functions/`（必要时含 tools/skills）404 加入 Playwright 拦截，或使用真正无权限的隔离账号复测。

## 修复与改动范围
- 当前有效改动保留在 `source/spin-release`（仅前端与本地测试，不含其他选择器文件）：
  - `source/spin-release/src/lib/components/chat/Chat.svelte`
    - `setDefaults()`：tools/functions/skills 改为并行 `loadWithTimeout()`；失败或超时不设置 store、不抛异常；`$functions === null` 时提前返回，后续 `loadChat` 正常执行 `loading=false`。
    - `loadChat` 外层异常兜底与超时错误态、手动 Retry（仅重新加载当前会话，不发送消息、不调用 `refreshChat`、不自动轮询）。
  - `source/spin-release/src/lib/components/chat/historyLoadGuard.js`：有限超时与 AbortSignal/定时器清理。
  - `source/spin-release/src/lib/components/chat/completionRecovery.js`：保留上一轮实时完成事件漏失恢复逻辑（未被本次改动破坏）。
- `source/spin-release` 工作树核对：`git status --short` 只有 `Chat.svelte` + 两个新 helper；没有带入 `LocalModelPicker.svelte`、`MessageInput.svelte`、`localModelOptions.ts` 等其他人的选择器改动。
- 本次未改权限、后端、网关、数据库、生产服务、授权关系；未部署；未发送消息或修改用户数据。

## 验证
1. 本地 Svelte 编译器（项目 `svelte/src/compiler/index.js` + `vitePreprocess`）编译 `source/spin-release/src/lib/components/chat/Chat.svelte`：**0 error**；3 条既有无关 warning（7116 `a11y_no_noninteractive_tabindex`、7146 `element_invalid_self_closing_tag`、7271 `a11y_no_static_element_interactions`）。
2. 本地合成测试（`CHAT_SOURCE_ROOT=source/spin-release`）：
   - `node --test captain/test-history-load-guard.mjs`：**11/11 pass**。新增覆盖 `functions` 返回 `not found` 拒绝时被 `loadWithTimeout` 转为非抛出 error outcome，并静态断言 `setDefaults` 无裸 `await getFunctions(`、走 `loadWithTimeout(() => getFunctions(...))`。
   - `node --test captain/test-completion-recovery.mjs`：**9/9 pass**，原有完成恢复逻辑无回归。
3. `source/spin-build.log` 已完成并输出 `Wrote site to "build"` / `✔ done`（23:04:02），晚于 `Chat.svelte` 最后修改时间（22:48:43）；隔离副本构建产物已包含本轮源码。未在线上验证，因为尚未发布。

## 待发布步骤（由你执行）
1. 只发布 `work/fork/source/spin-release/build` 这份隔离构建；不要从 `source/Local-GPT-UI` 重新打包或带入上述其他选择器改动。
2. 发布前可选做一次隔离冒烟：在无权限用户或 Playwright 拦截 `/api/v1/functions/` 返回 404 的条件下打开合成历史会话，确认主区离开 Spinner 并显示回答、console 仅剩被捕获的 404 日志。
3. 按现有发布流程替换前端静态产物并刷新/重启对应前端服务（本任务未执行生产变更）；保持现有授权、后端、网关和数据库不变。
4. 发布后让 test1 刷新页面或重新打开历史会话验证；不需要重发消息。若出现异常，可回滚到上一份静态构建产物。
5. 残余噪声：布局初始化仍会对 `/api/v1/functions/` 记录一次被 catch 的 404 日志，但不阻塞主区；如后续想清理噪声，可另开权限/接口层最小改动，不属于本次主区转圈修复范围。
## 上线记录（2026-12-26 23:25 JST）
- 按机主“直接修复”已将 source/spin-release/build 发布到 WSL /opt/localgpt-ui/releases/v0.14.3-20261226T142307Z-97601b0a，仅替换前端静态产物，沿用原 serve.py；未改权限、后端、网关、数据库或其他人选择器改动。
- /opt/localgpt-ui/current 已原子切到新 release；localgpt-ui.service active，监听 127.0.0.1:18089；首页实际返回的 index.html SHA256 与构建产物一致（d13175ce...），/health 与 /api/config 返回 200。
- 回滚目标：上一版 eleases/v0.14.3-20261226T130348Z-e2343d81；切换 symlink 并重启 localgpt-ui.service 即可回滚。
- 待机主测试：直接刷新或重新打开原故障会话，无需重发消息。
