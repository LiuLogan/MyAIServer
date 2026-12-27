# 朋友分享包交付清单（DELIVERABLES）

> 对应分支 `share/manage-decouple`，标签 `friend-share-20261227`。所有文档与代码均在仓库内；前端预构建压缩包体积较大，不进 Git，随分享包单独提供（校验值见第 3 节）。

## 1. 源码基线

| 项 | 值 |
|---|---|
| 分享分支 | `share/manage-decouple` |
| 基线提交 | `0ab215b` |
| 网关行为提交 | `93952692426251404cb3d8347608ae531626d807`（管理员页与普通登录共存） |
| 文档与脱敏提交 | 分支 `HEAD`（即标签 `friend-share-20261227` 指向的提交） |
| 上游镜像 | Open WebUI `0.14.3`；Open Terminal（摘要见 `docs/share/DEPLOY-FOR-AI.md` 第 2.3 节） |

本分支在基线 `0ab215b` 之上只包含：上述网关行为修复、真实环境标识脱敏，以及 `docs/share/` 下的分享文档。**不包含**按用户限制模型、前端默认模型改动、任何真实凭据/数据库/环境文件/域名/备份。

## 2. 文档与脚本（`docs/share/`）

| 文件 | 大小（字节） | SHA256 | 说明 |
|---|---:|---|---|
| `docs/share/DEPLOY-FOR-AI.md` | 32,241 | `d8a23c3f8ffbb9b3605c8e5dc5d2c1a4c6139846b746b959549885e09a117c89` | 给朋友 AI 的部署施工图 + 验收标准 |
| `docs/share/USER-GUIDE.md` | 932 | `61f505e063c9c123accf53cfba262cc29520f29ae28bf50272c00446ebfa3c62` | 给普通使用者的使用说明（精简版） |
| `docs/share/FRONTEND.md` | 6,828 | `6589b2d7316a1f717731aff0cf496f38d7bf2f90d2b066f1a686e9e8d55f231c` | 前端成果获取 / 解包 / 校验 / 备选源码构建 |
| `docs/share/gateway.env.example` | 3,555 | `3b2e978db97f6dd1ae334835dac67d26e93a24066adb0c15bf57483936a2f1c1` | 网关 env 模板（仅键名 + 占位值 + 注释） |
| `docs/share/verify-share.sh` | 6,369 | `74d0ba5d4b3de883afd27410dc24e114a10c81acdd09b3f2c373e2dea47269d6` | 验收脚本（只读探测，输出 PASS/FAIL，LF 行尾） |
| `docs/share/DELIVERABLES.md` | 本文件 | — | 交付清单与校验值 |

## 3. 前端预构建产物（单独提供，不在 Git 内）

| 项 | 值 |
|---|---|
| 文件名 | `localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz` |
| 获取位置 | 随分享包另行交付：`work/friend-share/staging/` 目录下（与分享仓库同级的交付目录） |
| 大小 | 37,051,286 字节（约 35.3 MiB） |
| SHA256 | `1faec36848fd0930953490a909353aae16a53b4c5662e692e369ae56a7436faf` |
| 包内文件数 | 5,092（不含目录条目）；`.map` 文件 0 个 |
| 包内顶层 | `v0.14.3-20261227T071136Z-093d52a0/`（含 `build/` 与 `serve.py`） |
| `build/index.html` SHA256 | `1b3e50d3511206c162cefb6d9ddf5cbadb86cfdafd6183939b03259510e7a812` |

朋友部署时按 `docs/share/FRONTEND.md` 校验并解包即可；如需从源码构建，见同一文档的备选构建步骤。

## 4. 内容边界

- **不含**：`webui.db`、`gateway.env` 真实值、任何 secret/密钥/Passkey 凭证/邀请码、真实域名与 Tailnet 名称、真实管理员邮箱、历史备份、聊天记录与附件。
- 文档中所有域名、邮箱、路径、账号、口令均为占位符，由部署者替换并自行生成。
- 文件权限与目录属主、端口链路、Host/Origin/CSRF、Cookie Secure 等部署契约以 `docs/share/DEPLOY-FOR-AI.md` 为准。