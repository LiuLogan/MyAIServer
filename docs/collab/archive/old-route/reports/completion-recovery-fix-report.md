# completionRecovery 流式结束补拉对账缺陷修复报告

日期：2026-12-27
范围：`work/fork/source/spin-release` 与 `work/fork/source/Local-GPT-UI` 两份同源前端；控制器单测 `work/fork/captain/test-completion-recovery.mjs`。
未做：后端/网关/无关模块改动、git commit/push、部署、外网/真实模型访问、全量 build。

## 1. 改动摘要（按文件）

### `src/lib/components/chat/completionRecovery.js`（两份逐字节一致）
- 新增 `COMPLETION_RECOVERY_WINDOW_MS = 300_000`（对齐网关上游超时 `OWU_REMOTE_UPSTREAM_TIMEOUT` 默认 300s）；`COMPLETION_RECOVERY_DELAYS_MS` 调整为逐级降频序列 `[2000, 5000, 10000, 20000, 30000, 45000]`，总轮询受 300s 硬窗口约束，达到窗口有限停止。
- `makeRecoveryTarget`：去掉 `currentId === messageId` 的硬相等；新增可选 `branchIds` 可见分支集合参数（未传时回退旧判定，保持兼容）；`stream.queue` 非空不再返回 `null`，改为返回目标并标 `queueBusy: true`；revision 快照增加 `queueLength`。
- `extractRecoverableServerMessage`：不再拒绝 `done:true + error` 的服务端终态。
- `buildRecoveredMessage`：接受带 error 的服务端终态，把 `serverMessage.error` 合并进 recovered；本地已有 `done/error` 仍拒绝写回。
- 控制器 `createCompletionRecoveryController`：
  - 注入 `windowMs`、`now` 时钟；`schedule` 在排程前检查窗口超时，超时即 `stop`。
  - `queueBusy`（GET 前/后）与 revision 变化都走 `schedule(..., false)`：不递增轮次槽位、不降频；网络错误/未完成才 `schedule(..., true)` 降频重试。
  - `onRecovered` 结果为 `false`（含异步被拒/抛错）时不 stop，留待下次重试；返回 `true` 才收尾；支持异步 `onRecovered`（await 其 Promise）。
  - 原有导出 API（`COMPLETION_RECOVERY_DELAYS_MS`、`makeRecoveryTarget`、`extractRecoverableServerMessage`、`buildRecoveredMessage`、`createCompletionRecoveryController` 及 `watch/cancelMessage/cancelChat/cancelExceptChat/cancelAll/activeKeys`）保持兼容；未删改既有签名。

### `src/lib/components/chat/Chat.svelte`（两份逐字节一致）
- 新增 `collectVisibleBranchIds(hist)`：从 `history.currentId` 沿 `parentId` 向上走链，收集链上消息及其 `childrenIds`（多模型并列兄弟列）；被 regenerate/编辑断开的旧分支不在集合内。
- `getTarget` 传入 `branchIds: collectVisibleBranchIds(history)`。
- `onRecovered` 改为 `async`：守卫去掉 `history.currentId !== targetMessageId` 严格相等，改为校验目标仍在 `collectVisibleBranchIds` 可见分支内；应用后补齐正常 done 路径的最小收尾副作用。
- 正常 done 分支（`chatCompletionEventHandler`）与 `chat:message:error` 事件分支、`chat:runs:cancel` 取消分支，在消息收尾后调用 `completionRecovery.cancelMessage(...)` 取消对应 watcher；按 `chatId + messageId` 双条件，不误取消同 chat 其它仍在等待的消息列。

## 2. 七项机主要求的实现位置（spin-release 行号；Local-GPT-UI 同文同号）

| # | 要求 | 实现位置（completionRecovery.js / Chat.svelte） |
|---|------|------------------------------------------------|
| 1 | 对账预算覆盖长回复、有限窗口、降频退避；live revision 变化不消耗尝试/预算 | 窗口常量 `completionRecovery.js:13`；退避序列 `:10`；`schedule` 窗口超时停止 `:141-147`；revision 变化 `schedule(..., false)` 不降频不计数 `:212-216`；`queueBusy` 同样不计数 `:172-176`、`:206-210`；注入时钟/窗口 `:114-118` |
| 2 | `onRecovered` 返回 false 不 stop，下次重试；true 才 stop | `:238-259`（false/抛错/异步拒绝 → `schedule(..., true)`；true → `stop`） |
| 3 | 服务端 `done:true + error` 写回本地 `done=true + error` 并结束等待 | 读取放行 `:60-69`；error 合并 `:91-92`；Chat.svelte 错误尾部分支 `2192-2196` |
| 4 | `stream.queue` 非空延后重试，不立即 stop | `queueBusy` 标记 `:40,44`；GET 前检查 `:172-176`；GET 后检查 `:206-210` |
| 5 | 多模型兄弟列可恢复；切会话/断分支旧消息不写回 | 目标分支过滤 `:32-38`；Chat.svelte 分支收集 `2113-2128`；`getTarget` 传 `branchIds` `2151`；`onRecovered` 分支二次校验 `2176-2180` |
| 6 | 恢复成功后补齐正常 done 收尾副作用 | Chat.svelte `2198-2227`：`meta.response_ended_at` `2199-2202`；派发 `chat:finish` `2206-2215`；`chatCompletedHandler(chatId, model, messageId, createMessagesList(...))` fire-and-forget `2217-2223`；`await processNextInQueue(chatId)` `2225-2226`；可见内容取法与正常路径一致 `2206-2207`（`getOutputText(output) || removeAllDetails(content)`） |
| 7 | 正常 done 到达后主动取消 watcher | 正常 done 分支 `Chat.svelte:4891-4894`；`chat:message:error` `2526-2534`；`chat:runs:cancel` 兄弟列逐条 `2482`、单消息 `2485/2489` |

### 目标可见分支判定条件（要求 5 说明）
- 必须同时满足：`activeChatId === chatId`；消息存在且 `role === 'assistant'`；`done !== true`；无 `error`；消息 id 属于 `collectVisibleBranchIds(history)` 集合。
- 集合构造：从 `history.currentId` 开始，沿 `parentId` 向上遍历（`seen` 防环），链上每条消息的 `childrenIds` 全部入集合。
- 切会话（`activeChatId !== chatId`）由 `:30` 拒绝；regenerate/编辑后旧回复若不在当前链的 `childrenIds` 中，分支校验拒绝；`onRecovered` 内还要求 `history.messages[id] === localMessage` 引用一致（`2172-2175`），防止快照漂移后写回。

## 3. 测试

### 命令（PowerShell，`node v22.23.2`）
```
cd C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui\work\fork\captain
$env:CHAT_SOURCE_ROOT = "C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui\work\fork\source\spin-release"
node --test test-completion-recovery.mjs
node --test test-history-load-guard.mjs
```

### 实际输出（spin-release 根；Local-GPT-UI 根同样跑过，结果一致）
- `test-completion-recovery.mjs`：**18 tests / 18 pass / 0 fail**（基线 9 项全部保留并更新断言；新增 a–h 8 项 + 1 项哈希一致性断言）。
- `test-history-load-guard.mjs`：**11 tests / 11 pass / 0 fail**（无回归）。

### 新增用例覆盖（对应要求 a–h）
- a) 120s 才 done：窗口内降频探测恢复，28s 前未停止（`test-completion-recovery.mjs` 用例 11）。
- b) 多次 GET 期间 live revision 变化不消耗有效尝试，最终 done 恢复（用例 12，deferred Promise 模拟飞行中 delta）。
- c) `onRecovered` 首次 false、二次 true，重试后收尾（用例 13）。
- d) `done:true + error` 写回 `done=true + error` 并结束（用例 14）。
- e) queue 非空延后重试，清空后下次成功，不立即 stop（用例 15）。
- f) 兄弟列（`currentId` 指向另一列）可恢复；断开分支拒绝（用例 16）。
- g) 超窗口仍未 done：有界停止，不无限轮询（用例 17）。
- h) 静态断言 Chat.svelte done 分支与 error 分支调用 `cancelMessage`（用例 18）。
- 哈希一致性：用例 1 比对两份 `completionRecovery.js` / `Chat.svelte` / `historyLoadGuard.js` 的 SHA256。

### 旧断言调整说明（基线 9 项的语义变更）
- 用例 1：`stream.queue` 非空不再判 `null`，改为断言返回目标且 `queueBusy === true`（要求 4）。
- 用例 2：`extractRecoverableServerMessage` 不再因 `error` 拒绝（要求 3）。
- 用例 3：`buildRecoveredMessage` 接受带 error 的服务端消息并合并 `error`（要求 3）。
- 用例 5：退避常量断言改为新序列（名称/导出不变）；首轮探测延迟取 `delays[0]`。
- 用例 6：改为注入 fake 时钟与短 `windowMs`，验证按窗口有限停止（原“按尝试次数封顶”语义被“窗口封顶”取代）。
- 其余旧用例（切换会话/编辑/停止/网络错误/`cancelExceptChat`/取消清理）断言未变，继续通过。

## 4. Chat.svelte 单文件编译结果
- 工具：spin-release `node_modules/svelte/src/compiler/index.js` 配合 `@sveltejs/vite-plugin-svelte` 的 `vitePreprocess`（script: true, style: false）整文件 `compile`，未跑全量 `npm run build`。
- 结果：**errors: 0**；**warnings: 3**（与基线一致，均为既有 a11y/自闭合标签告警）：
  1. `a11y_no_noninteractive_tabindex`
  2. `element_invalid_self_closing_tag`
  3. `a11y_no_static_element_interactions`

## 5. 三对文件 SHA256（两份同源一致）

| 文件 | SHA256 |
|------|--------|
| `completionRecovery.js`（spin-release = Local-GPT-UI） | `E8BB5E7B13514F6336A5EAF51240A87FE0EFC30A977C0E7967593D27DA619DD8` |
| `Chat.svelte`（spin-release = Local-GPT-UI） | `F4503FE3BAE1869B81B915163A7CAE839A312121F5C7B9F07DCAEA4C62DDB628` |
| `historyLoadGuard.js`（spin-release = Local-GPT-UI，未改动） | `5573080AA672AEEA7991A06E71C796F7A50C5E7C48CB2FE5711D813FF4A45AD0` |

## 6. 未完成项 / 风险
- 未跑全量前端构建与浏览器真机验证；单文件编译仅保证语法/模板层无 error。
- 300s 窗口与上游默认超时对齐；若上游实际回复超过 300s，watcher 会在窗口到期后停止（有界设计取舍，不做无限轮询）。
- 可见分支判定依赖 `parentId/childrenIds` 树结构一致性；极端历史树残缺时，兄弟列判定可能偏窄（偏安全，不会误写回旧分支）。
- 恢复成功后的 `chatCompletedHandler` 仍为 fire-and-forget，与正常 done 路径一致；其内部失败不影响控制器收尾。
- `work/fork` 路径在仓库 `.gitignore` 内；本次未执行任何 commit/push，也未触碰 Local-GPT-UI 其它未提交改动与后端草稿。
