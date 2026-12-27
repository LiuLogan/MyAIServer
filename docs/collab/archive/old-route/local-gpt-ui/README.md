# Local-GPT-UI 草稿归档（未上线）

- 归档时间：2026-12-27
- 源仓库：`work/fork/source/Local-GPT-UI/`（独立 git，分支 `localgpt`，远端仅 `upstream`）
- 说明：本目录仅存放**未上线草稿**的补丁与说明；已上线基线代码已在本地单独提交，不在此归档范围内。
- 约束：以下草稿**绝不部署、不混入已上线基线**；本次归档过程只做本地 git 操作，**未 push、未 reset/clean、未部署、未修改文件内容**。

## 本地提交记录（仅本地，未推送）

### Commit 1 —— 已上线基线（已发布 v0.14.3-20261227T071136Z-093d52a0）

- 哈希：`7967928b5a877318d5344973926e69751a498345`
- 提交信息：`localgpt: published chat history/stream-completion fixes (deployed 2026-12-27)`
- 包含文件（3 个，与现网发布版本逐字节一致）：

| 文件 | SHA256（前缀） |
| --- | --- |
| `src/lib/components/chat/Chat.svelte` | `f4503fe3bae1869…` |
| `src/lib/components/chat/completionRecovery.js` | `e8bb5e7b13514f63…` |
| `src/lib/components/chat/historyLoadGuard.js` | `5573080aa672ae…` |

### Commit 2 —— 未上线草稿（WIP，未部署）

- 哈希：`c797952a10ec6b828fa70c4cece30407bd139e83`
- 提交信息：`wip(draft): model picker tweaks + canvas tool prompts (NOT deployed)`
- 包含文件（5 个，即本目录补丁对应的全部文件）：

| 文件 | 用途 |
| --- | --- |
| `src/lib/components/chat/LocalModelPicker.svelte` | 模型选择器修订草稿 |
| `src/lib/components/chat/MessageInput.svelte` | 输入区 / 模型选择器修订草稿 |
| `src/lib/components/chat/localModelOptions.ts` | 模型选项草稿 |
| `backend/open_webui/tools/builtin.py` | 画布工具提示词草稿 |
| `backend/open_webui/utils/artifacts.py` | 画布工具提示词草稿 |

## 归档补丁

- 文件：`drafts-unlaunched.patch`
- 生成方式：在源仓库根目录执行 `git diff -- <上述 5 个草稿文件>`，相对提交前基线 `665dfc5` 导出；补丁内新 blob 与 Commit 2 `c797952` 树对象逐一吻合（5 个 blob 前缀：`58658ca`、`5942cc2`、`85d7696`、`57e335b`、`0660e44`）。
- 补丁统计：5 文件，+70 / -24。

## 查看与恢复方法（仅供参考，归档时均未执行）

> 以下命令需要先在源仓库根目录下执行；恢复前必须由真人复核，草稿内容未经上线验证。

- 查看补丁概况：`git apply --stat drafts-unlaunched.patch`
- 仅检查能否套用、不改动工作树：`git apply --check drafts-unlaunched.patch`
- 确认无误后实际恢复（**仅限本地复核场景，禁止用于部署**）：`git apply drafts-unlaunched.patch`

## 风险提示

- 草稿（模型选择器修订、画布工具提示词）**尚未经过线上验证**，不得直接打包发布或推送到远端。
- 已上线三文件的哈希以上表为准；若后续草稿改动与上线基线混杂，需重新拆分提交。
