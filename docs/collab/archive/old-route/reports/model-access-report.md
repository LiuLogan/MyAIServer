# chatgpt-connect 模型公共读授权报告

- 执行时间：2026-12-27 13:48:15 +0800（Asia/Shanghai）
- 主机：DESKTOP-J2QV207；WSL 发行版 `OwuMobile`；服务：`http://127.0.0.1:18080`（容器 `owu_mobile-webui-1`，Open WebUI 0.14.3）
- 操作方式：管理员会话调用本地 Open WebUI 管理 API；密码/令牌/Cookie 仅在进程内存中使用，未打印、未落盘、未入命令行参数。
- 边界：未改代码/配置、未重启服务或容器、未直改数据库、未使用 BYPASS_MODEL_ACCESS_CONTROL、未创建真实用户凭据、未发送真实补全/模型请求、未操作 remote-browser-lab(18081/18082)、未访问外网。

## 一、端点与请求体结构

- 登录：`POST /api/v1/auths/signin`，body `{"email": <admin邮箱>, "password": <内存读取>}`，响应 JSON 取 `token`（Bearer）。
- 盘点：`GET /api/v1/models`（管理员视角）；单模型 `GET /api/v1/models/model?id=<id>`（无本地行时返回 404）。
- 授权：`POST /api/v1/models/model/access/update`，body：
  ```json
  {"id": <模型id>, "name": <原展示名>, "access_grants": [{"principal_type":"user","principal_id":"*","permission":"read"}]}
  ```
- 后端 schema（`routers/models.py` `ModelAccessGrantsForm`）：`id`、`name`(可空)、`access_grants: list[dict]`；该端点只写 access_grants，不重写 params/meta。无本地行的模型由端点按 `ModelForm` 默认参数建最小行（id/name/空 meta/空 params），连接器连接配置（openai.api_configs 的 URL/密钥）不在本地行内。

## 二、修改前 / 后摘要（脱敏）

| # | 模型 id | 展示名 | 本地行 | 修改前授权 (principal_type / principal_id / permission) | 修改后授权 | 公共读 | 名称未变 |
|---|---|---|---|---|---|---|---|
| 1 | `gpt-6.3-astra` | ChatGPT/GPT-6.3-Astra | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 2 | `gpt-6.2-astra` | ChatGPT/GPT-6.2-Astra | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 3 | `gpt-6.2-sol` | ChatGPT/GPT-6.2-Sol | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 4 | `gpt-6.1-terra` | ChatGPT/GPT-6.1 Terra | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 5 | `gpt-6.1-sol` | ChatGPT/GPT-6.1-Sol | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 6 | `gpt-6-astra` | ChatGPT/GPT-6-Astra | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 7 | `gpt-6-sol` | ChatGPT/GPT-6-Sol | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 8 | `gpt-6-luna` | ChatGPT/GPT-6-Luna | 否 | （无本地行/无授权） | user/*/read | 是 | 是 |
| 9 | `gpt-5.6-luna` | ChatGPT/GPT-5.6-Luna | 是 | user/b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb/read; user/*/read | user/b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb/read; user/*/read | 是 | 是 |

### 连接器字段核对（修改后列表）

| id | name | source | connection_type | urlIdx |
|---|---|---|---|---|
| `gpt-6.3-astra` | ChatGPT/GPT-6.3-Astra | chatgpt-connect | external | 0 |
| `gpt-6.2-astra` | ChatGPT/GPT-6.2-Astra | chatgpt-connect | external | 0 |
| `gpt-6.2-sol` | ChatGPT/GPT-6.2-Sol | chatgpt-connect | external | 0 |
| `gpt-6.1-terra` | ChatGPT/GPT-6.1 Terra | chatgpt-connect | external | 0 |
| `gpt-6.1-sol` | ChatGPT/GPT-6.1-Sol | chatgpt-connect | external | 0 |
| `gpt-6-astra` | ChatGPT/GPT-6-Astra | chatgpt-connect | external | 0 |
| `gpt-6-sol` | ChatGPT/GPT-6-Sol | chatgpt-connect | external | 0 |
| `gpt-6-luna` | ChatGPT/GPT-6-Luna | chatgpt-connect | external | 0 |
| `gpt-5.6-luna` | ChatGPT/GPT-5.6-Luna | chatgpt-connect | external | 0 |

## 三、验证结果

- 目标模型数（source=`chatgpt-connect`）：修改前 9，修改后 9。
- 逐模型复核：公共读 `{user, *, read}` 已存在；未新增任何 `write` 授权；模型 id / 展示名 / source / connection_type / urlIdx 与修改前一致。
- 列表整体未变：是。
- 实际触发授权更新的模型：gpt-6.3-astra, gpt-6.2-astra, gpt-6.2-sol, gpt-6.1-terra, gpt-6.1-sol, gpt-6-astra, gpt-6-sol, gpt-6-luna。
- 无遗留 write 授权；未出现更新失败。

## 四、未完成项 / 风险

- 未做真实普通账号端到端实测：现场不创建/不使用真实用户凭据，以上为管理员视角读库复核；普通用户在 UI 选中模型能否正常对话需机主实测。
- 8 个原本无本地行的连接器模型，由授权端点自动建立了最小本地行（`base_model_id=null`、`params={}`、`meta` 为默认空键，仅存 id/name/授权）；连接器上游配置（openai.api_configs 的 URL/密钥）不在本地行内，不受影响，但本地行存在后模型编辑页可见这些条目，属预期。
- 模型列表缓存 TTL 默认约 1 分钟；已登录老会话若下拉未刷新，重登或刷新页面即可，无需重启容器。

## 五、回退方式

- 回退到修改前授权：对对应模型再次调用 `POST /api/v1/models/model/access/update`，`access_grants` 填本报告「修改前授权」列表（无本地行的模型传空列表 `[]` 即回到私有/仅 admin 可见）。
- 删除本次新建的最小本地行（彻底回到改动前状态）：管理员调用 `POST /api/v1/models/model/delete`，body `{"id": <模型id>}`；仅对本次新建行的模型执行，勿删既有模型。
- 本机另有上一轮（20261226-220007）整库备份：`work/fork/captain/backup/model-visibility-20261226-220007/webui.db.bak`，本次未直改数据库，未产生新的整库快照。

## 六、逐模型明细（脱敏）

### `gpt-6.3-astra` — ChatGPT/GPT-6.3-Astra
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-6.2-astra` — ChatGPT/GPT-6.2-Astra
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-6.2-sol` — ChatGPT/GPT-6.2-Sol
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-6.1-terra` — ChatGPT/GPT-6.1 Terra
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-6.1-sol` — ChatGPT/GPT-6.1-Sol
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-6-astra` — ChatGPT/GPT-6-Astra
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-6-sol` — ChatGPT/GPT-6-Sol
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-6-luna` — ChatGPT/GPT-6-Luna
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：否；更新状态：200；备注：—
- 修改前授权：`[]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "*", "permission": "read"}]`

### `gpt-5.6-luna` — ChatGPT/GPT-5.6-Luna
- owned_by: `openai`；source: `chatgpt-connect`；connection_type: `external`；urlIdx: `0`
- 本地行存在：是；更新状态：—；备注：already public read; no update sent
- 修改前授权：`[{"principal_type": "user", "principal_id": "b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb", "permission": "read"}, {"principal_type": "user", "principal_id": "*", "permission": "read"}]`
- 修改后授权：`[{"principal_type": "user", "principal_id": "b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb", "permission": "read"}, {"principal_type": "user", "principal_id": "*", "permission": "read"}]`
