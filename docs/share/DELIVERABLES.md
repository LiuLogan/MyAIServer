# 自部署交付包清单（DELIVERABLES）

> 对应分支 `share/manage-decouple`，标签 `friend-share-20261227`。所有文档、代码与前端预构建压缩包均在仓库内；压缩包位于 `docs/share/`（校验值见第 3 节）。

## 1. 源码基线

| 项 | 值 |
|---|---|
| 分发分支 | `share/manage-decouple` |
| 基线提交 | `0ab215b` |
| 网关行为提交 | `93952692426251404cb3d8347608ae531626d807`（管理员页与普通登录共存） |
| 文档与脱敏提交 | 分支 `HEAD`（即标签 `friend-share-20261227` 指向的提交） |
| 上游镜像 | Open WebUI `0.14.3`；Open Terminal（摘要见 `docs/share/DEPLOY-FOR-AI.md` 第 2.3 节） |

本分支在基线 `0ab215b` 之上只包含：上述网关行为修复、真实环境标识脱敏，以及 `docs/share/` 下的部署文档与前端预构建产物。**不包含**按用户限制模型、前端默认模型改动、任何真实凭据/数据库/环境文件/域名/备份。

## 2. 文档与脚本（`docs/share/`）

| 文件 | 大小（字节） | SHA256 | 说明 |
|---|---:|---|---|
| `docs/share/DEPLOY-FOR-AI.md` | 36,622 | `b37ace44495b9f5a8e9d16e4734035c1dcb04ef7b2e879941dd37f748bd7c2ef` | 自部署施工图 + 验收标准（含部署总览、开工前硬性条件核对表、交付两个网址） |
| `docs/share/USER-GUIDE.md` | 932 | `61f505e063c9c123accf53cfba262cc29520f29ae28bf50272c00446ebfa3c62` | 给普通使用者的使用说明（精简版） |
| `docs/share/FRONTEND.md` | 6,848 | `997da3564d36c9a12f26ac2f3b8fe402dd6a0758310831b16163f6554067ad30` | 前端成果获取 / 解包 / 校验 / 备选源码构建 |
| `docs/share/gateway.env.example` | 3,555 | `3b2e978db97f6dd1ae334835dac67d26e93a24066adb0c15bf57483936a2f1c1` | 网关 env 模板（仅键名 + 占位值 + 注释） |
| `docs/share/verify-share.sh` | 6,360 | `6ea322302d70b849f603fb60aad2b2e79dc8b111b70cb4e88cd189d800cd8b14` | 验收脚本（只读探测，输出 PASS/FAIL，LF 行尾） |
| `docs/share/localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz` | 37,051,286 | `1faec36848fd0930953490a909353aae16a53b4c5662e692e369ae56a7436faf` | 前端预构建产物（不入镜像层，解压部署用） |
| `docs/share/DELIVERABLES.md` | 本文件 | — | 交付清单与校验值 |

## 3. 前端预构建产物（仓库内 `docs/share/`）

| 项 | 值 |
|---|---|
| 文件名 | `localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz` |
| 获取位置 | 仓库内 `docs/share/localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz` |
| 大小 | 37,051,286 字节（约 35.3 MiB） |
| SHA256 | `1faec36848fd0930953490a909353aae16a53b4c5662e692e369ae56a7436faf` |
| 包内文件数 | 5,092（不含目录条目）；`.map` 文件 0 个 |
| 包内顶层 | `v0.14.3-20261227T071136Z-093d52a0/`（含 `build/` 与 `serve.py`） |
| `build/index.html` SHA256 | `1b3e50d3511206c162cefb6d9ddf5cbadb86cfdafd6183939b03259510e7a812` |

部署时按 `docs/share/FRONTEND.md` 校验并解包即可；如需从源码构建，见同一文档的备选构建步骤。

## 4. 内容边界

- **不含**：`webui.db`、`gateway.env` 真实值、任何 secret/密钥/Passkey 凭证/邀请码、真实域名与 Tailnet 名称、真实管理员邮箱、历史备份、聊天记录与附件。
- 文档中所有域名、邮箱、路径、账号、口令均为占位符，由部署者替换并自行生成。
- 文件权限与目录属主、端口链路、Host/Origin/CSRF、Cookie Secure 等部署契约以 `docs/share/DEPLOY-FOR-AI.md` 为准。