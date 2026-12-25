# 离线验收实测记录

- 日期：2026-12-25
- 环境：Windows，`python` 3.13.16
- 命令：`python -X utf8 scripts/test_offline.py`
- 结果：2026-12-25 复审复跑 `Ran 17 tests in 0.223s`，`OK`（0 失败、0 错误；初次记录 `0.269s`，合并后记录 `0.244s`）
- 范围：仅当前工程副本、仅 Python 标准库、离线合成数据；未联网、安装、部署、登录、购买额度或改架构。

## 覆盖范围

- `scripts/traffic.py`：模板与全部场景完整性；缺失/重复场景及 run；各字段（含缺失键与空白缺失值）与非负整数指标；`layer`/`compression` 全场一致；上行、下行、总量按单轮统计的中位数与最大值。
- 单轮阈值：只按单轮 `上行+下行` 合计判定（`text_over_budget(up, down) = up + down > 262144`）：合计 `262144` 字节不告警，`262145` 字节告警，没有单方向上限；用例中「上下行各 `131072` 字节不告警、任一方向多 1 字节即告警」是因为合计越过阈值；三轮各 `200000` 字节即使跨轮累加超过 256 KiB 也不误判，只按单轮计算。
- `samples/`：`card.png` 的 PNG 文件头与 480×480 尺寸；`sheet.pdf` 的 `%PDF-` 头与结尾；`one-mib.txt` 恰为 1 MiB 且内容为固定 64 字节行重复；`conversations.json` 的中文正文、双回答分支、当前分支及纯图片条目；`expected.json` 的合成编号、花名格式及编号未写入对话。
- `scripts/samples.py`：AST 校验 `ImageFont.load_default(size=76)`、无 `resize`/`NEAREST` 放大，且保留 `scaled_text_image(text, scale=8)` 参数与全部原输出文件名。
- 连接器摘要：核对 `vendor/SHA256SUMS` 与固定摘要清单一致，并校验 3 个 `vendor/` 文件的实际 SHA-256；未导入执行连接器。
- Filter 门控：AST 校验非 `chatgpt-connect` 模型在 `inlet` 直接返回原请求，`request`/`stream` 对非连接器模型直接原样返回；上传门控同时检查 `web_search` 与 `chat_upload`；仅用 AST 提取安全纯函数，验证 `ChatGPT/` 连接器模型放行、其他来源与 `codex/` 模型返回 `None`，以及上传项识别；校验错误状态映射、终端刷新错误集合及未知错误回退 502。

## 说明

本次以现有 `samples/` 文件为校验对象，未重新执行 `scripts/samples.py` 生成样本；未导入执行真实连接器。离线模块验证只用于核对脚本与连接器静态约束，不计入 T01–T11 通过；真实授权、模型请求、手机体验、外网与实际流量验收仍未进行（当前只完成 WSL/Docker 服务启动、沙箱与备份恢复等本机准备项，见 `ACCEPTANCE.md`）。