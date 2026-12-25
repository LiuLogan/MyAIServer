# 回调转发脚本检查记录

- 日期：2026-12-25
- 环境：当前 Windows 工作副本，Python 3.13.16（`python`）
- 检查对象：`scripts/callback.py`、`scripts/test_callback.py`
- 约束：仅本地合成数据、Python 标准库、随机回环端口；未连接真实服务或外网

## 与固定连接器的一致性

已阅读 `vendor/openwebui_chatgpt_connect.py` 的回调相关逻辑：

- 回调路径为 `/api/v1/siwc/oauth/callback`，本机回调地址为 `http://127.0.0.1:1455/api/v1/siwc/oauth/callback`。
- 回调处理要求请求 `Host` 精确等于 `127.0.0.1:1455`，且 scheme 为 `http`；因此桥接请求转发到 `127.0.0.1:18080` 时仍保留 `Host: 127.0.0.1:1455`，不添加 `X-Forwarded-*` 头。
- 连接器响应包含 `Cache-Control: no-store`、`Referrer-Policy: no-referrer`、`Content-Security-Policy`、`X-Content-Type-Options: nosniff` 与 HTML 内容类型。脚本保留上游端到端响应头，去除逐跳头和旧长度后重算 `Content-Length`。
- 连接器自身负责 `state` 一次性校验、重复参数检查、授权码交换与错误页面；本脚本不解析、不记录、不改写查询串。

## 实现边界

- 仅 `main()` 在 `os.name == "nt"` 时启动，固定监听 `127.0.0.1:1455`，固定转发到 `127.0.0.1:18080`；不使用命令行参数或环境变量选择目标端口。
- Windows 绑定设置 `SO_EXCLUSIVEADDRUSE`，且不启用地址复用。
- 只接受 `GET` 精确路径；`Host` 必须唯一且严格等于 `127.0.0.1:1455`。
- 目标查询串按原始请求目标字节透传，不重新编码、不排序、不合并重复参数。
- 输入上限：请求行 8192 字节、目标 4096 字节、单头 2048 字节、头总量 16384 字节、32 个头；拒绝 `Transfer-Encoding`、非零 `Content-Length` 和 `Expect`。
- 超时：连接读写 5 秒、等待有效回调总计 600 秒；有效回调到达后以一次性 claim 标记，只尝试转发一次。
- 上游使用直接连接的原始 IPv4 socket，不读取代理环境变量；只解析一个 HTTP 响应，不跟随重定向、不重试。
- 上游响应体最多 1 MiB、响应头最多 64 个且总量 16384 字节；超限或上游失败返回通用 `502 Bad Gateway`，响应体不包含查询串或上游错误细节。
- 代码中没有日志调用，覆盖了默认请求日志与异常输出；不打印请求、查询串、授权码或 Cookie。

## 第一步短检查

执行了不写字节码缓存的语法与常量检查：

```text
syntax=ok 127.0.0.1 1455 127.0.0.1 18080 /api/v1/siwc/oauth/callback 127.0.0.1:1455 600
```

## 第二步实测

运行命令：

```powershell
python -B -X utf8 scripts/test_callback.py
```

实际结果：`Ran 8 tests in 2.465s`，`OK`（2026-12-25 复审复跑；此前记录 2.474s / 2.454s，耗时随机器负载浮动）。

| 测试 | 实际覆盖 |
|---|---|
| `test_valid_callback_forwarded_once_and_response_headers_preserved` | 在不可达代理环境下，单次转发保留原始查询串（含百分号编码、重复参数、`+`、空值）；上游收到精确 `Host: 127.0.0.1:1455` 与最小请求头；Cookie/Authorization 不转发；响应状态、正文、内容类型、安全头、重复 `Set-Cookie`、`Content-Length` 正确；处理后监听关闭，第二次连接失败。 |
| `test_invalid_inputs_are_rejected_without_consuming_callback` | 错误端口 Host、`localhost` Host、缺失 Host、重复 Host、错误路径、绝对 URL 目标、`POST`、非零请求体、chunked 请求体、超长目标和超长头均返回 4xx，上游零请求，监听继续等待，随后合法回调仍可成功。 |
| `test_redirect_is_relayed_not_followed` | 上游返回 `302` 与 `Location` 时原样回传状态、头和正文；重定向目标哨兵零连接。 |
| `test_upstream_failure_returns_502_once_without_retry` | 上游断开后返回通用 502，正文不含查询串或错误细节；上游连接计数为 1，未重试；监听结束。 |
| `test_chunked_upstream_response_headers_and_body_are_normalized` | 上游 chunked 响应被正确解码为完整正文；保留端到端头，移除 `Transfer-Encoding`、`Connection` 指定头与逐跳头，重新生成 `Content-Length` 和 `Connection: close`。 |
| `test_overall_timeout_closes_silently` | 以 0.25 秒缩放时长验证总等待超时会退出并关闭监听；未转发任何请求。 |
| `test_stalled_request_read_timeout_does_not_consume_callback` | 客户端发送不完整请求行后停顿，0.15 秒读超时返回 408；未消耗一次性回调，随后合法回调仍成功。 |
| `test_keyboard_interrupt_is_caught_and_server_closes` | 通过注入 `KeyboardInterrupt` 验证中断路径被捕获且监听关闭。 |

所有测试服务器均绑定 `127.0.0.1:0` 获取随机端口，上游为进程内 mock；测试没有绑定固定端口 1455 或 18080。

## 局限与未测项

- 未连接真实 Open WebUI、ChatGPT/OpenAI 或 Docker；不能证明真实授权、回调 `state` 校验、令牌交换及错误页面行为。
- 为避免干扰现有服务，未实测 Windows 上固定监听 `127.0.0.1:1455` 和真实连接 `127.0.0.1:18080`，也未验证 `main()` 的完整进程生命周期与固定端口冲突处理。
- 600 秒总超时通过常量检查和 0.25 秒缩放运行验证，未实际等待 10 分钟。
- Ctrl+C 为异常注入测试，未在真实终端发送控制台中断信号。
- 未做 IPv6、并发客户端、慢速连接压力、浏览器端到端、Windows 防火墙或端口保留策略测试。
- 未用抓包或审计日志验证“无记录”，仅通过代码检查（无日志调用、静默异常处理）与测试输出检查；请求内容不会写入文件。
- 测试覆盖了主要拒绝分支，但未穷举畸形 HTTP、响应头数量/总量超限、响应体超 1 MiB 与模糊测试。
- 本检查仅代表回调桥接模块的局部合成验证，不计入整机验收 T01 通过。