# gpt-5.6-luna 旧单用户授权清理报告

- 执行时间：2026-12-27 16:30:56 +0800（Asia/Shanghai）
- 主机：DESKTOP-J2QV207；WSL 发行版 `OwuMobile`；服务：`http://127.0.0.1:18080`（容器 `owu_mobile-webui-1`，Open WebUI 0.14.3）
- 操作方式：管理员会话调用本地 Open WebUI 管理 API；密码/令牌/Cookie 仅在进程内存中使用，未打印、未落盘、未入命令行参数。
- 边界：未直改数据库、未重启服务或容器、未使用 BYPASS_MODEL_ACCESS_CONTROL、未创建/未使用真实用户凭据、未发送真实补全/模型请求、未操作 18081/18082、未访问外网、未做 git 操作。
- 本次仅执行一项授权清理：移除 `gpt-5.6-luna` 上旧 realm01 单用户 read 授权（principal_id `b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb`），保留 `user/*` read；其余模型未做任何写操作。

## 一、结论

- 状态：**OK**
- 分类：EXPECTED: stale single-user read + wildcard read present

## 二、gpt-5.6-luna 授权修改前 / 后

| 项目 | 值 |
|---|---|
| 模型 id | `gpt-5.6-luna` |
| 展示名（修改前） | ChatGPT/GPT-5.6-Luna |
| 展示名（修改后） | ChatGPT/GPT-5.6-Luna |
| 修改前授权 | `[{"principal_type": "user", "principal_id": "b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb", "permission": "read"}, {"principal_type": "user", "principal_id": "*", "permission": "read"}]` |
| 修改后授权 | `[{"principal_type": "user", "principal_id": "*", "permission": "read"}]` |

## 三、端点与实际请求体

- 登录：`POST /api/v1/auths/signin`，body `{"email": <admin邮箱>, "password": <内存读取>}`，响应 JSON 取 `token`（Bearer）。
- 盘点：`GET /api/v1/models`（管理员视角）；单模型 `GET /api/v1/models/model?id=<id>`。
- 授权更新：`POST /api/v1/models/model/access/update`
  - 实际请求体：
    ```json
    {"id": "gpt-5.6-luna", "name": "ChatGPT/GPT-5.6-Luna", "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]}
    ```
  - 更新响应状态：`200`
- 后端 schema（`routers/models.py` `ModelAccessGrantsForm`）：`id`、`name`(可空)、`access_grants: list[dict]`；该端点只写 access_grants，不重写 params/meta。

## 四、9 个 chatgpt-connect 模型复核表

| # | 模型 id | 展示名 | 授权摘要 | 含 user:* read | 含 write | source | connection_type | urlIdx | 连接器字段与修改前一致 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `gpt-6.3-astra` | ChatGPT/GPT-6.3-Astra | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 2 | `gpt-6.2-astra` | ChatGPT/GPT-6.2-Astra | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 3 | `gpt-6.2-sol` | ChatGPT/GPT-6.2-Sol | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 4 | `gpt-6.1-terra` | ChatGPT/GPT-6.1 Terra | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 5 | `gpt-6.1-sol` | ChatGPT/GPT-6.1-Sol | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 6 | `gpt-6-astra` | ChatGPT/GPT-6-Astra | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 7 | `gpt-6-sol` | ChatGPT/GPT-6-Sol | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 8 | `gpt-6-luna` | ChatGPT/GPT-6-Luna | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |
| 9 | `gpt-5.6-luna` | ChatGPT/GPT-5.6-Luna | user/*/read | 是 | 否 | chatgpt-connect | external | 0 | 是 |

### 复核指标

- `luna_after_is_single_wildcard`: True
- `luna_name_unchanged`: True
- `after_count_is_9`: True
- `count_before`: 9
- `count_after`: 9
- `all_wildcard_read`: True
- `no_write_anywhere`: True
- `fields_unchanged`: True
- `no_problems`: True

- 无异常：9 个模型均含 `user/*` read，无任何 write 授权；id / 展示名 / source / connection_type / urlIdx 与修改前一致。

## 五、回退办法

- 若需恢复清理前状态：管理员会话下再次调用 `POST /api/v1/models/model/access/update`，body：
  ```json
  {"id": "gpt-5.6-luna", "name": "ChatGPT/GPT-5.6-Luna", "access_grants": [{"principal_type": "user", "principal_id": "b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb", "permission": "read"}, {"principal_type": "user", "principal_id": "*", "permission": "read"}]}
  ```
- 上述回退值即本次记录的修改前授权精确列表（旧单用户 read + 公共 read）。
- 本次未删除任何本地模型行，亦未新建本地行；无需执行模型删除回退。

## 六、未完成项 / 风险

- 未做真实普通账号端到端实测：现场不创建/不使用真实用户凭据，以上为管理员视角读库复核；普通用户在 UI 选中模型能否正常对话需机主实测。
- 模型列表缓存 TTL 默认约 1 分钟；已登录老会话若下拉未刷新，重登或刷新页面即可，无需重启容器。
- 旧单用户 `b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb` 对应的账号/会话未在本次范围内核查；移除其 read 授权后，该账号若仍在本机存在，将不再能单独看到此模型（公共 read 不影响其以普通身份访问）。

> 注：上一轮记录 `model-access-report.md` 保持原样未改动；本报告为本次清理的独立记录。