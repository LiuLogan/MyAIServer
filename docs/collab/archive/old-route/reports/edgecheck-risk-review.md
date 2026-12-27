# Edge 接在 remote gateway 后面的关键风险审查

范围：`edge/serve.py`、`../../remote/gateway/owu_remote/app.py`（及 `policy.py`/`config.py`）、`source/Local-GPT-UI/build`、现有 `owu-remote-gateway.service`。只读审查，未改配置，未重启任何服务，未执行切换脚本，未做 QA/外网探测。

## 1. 链路与兼容性结论

切换后链路：`Tailscale Funnel -> owu-remote-gateway:18443（Passkey/session）-> edge:18089（Host/Origin 守门 + 静态/代理）-> LocalGPT 18080`。

- **公开 Host**：网关转发上游时把 `Host` 固定为 `OWU_REMOTE_PUBLIC_ORIGIN` 的 netloc（`app.py:638`）；edge 要求唯一 `Host` 精确等于 `--public-origin` 的 netloc（`serve.py:269-271`，`normalize_public_origin`）。两边来源相同即可兼容；若 edge 启动参数与 gateway.env 中 origin 不一致，所有请求会 403。切换脚本会从现有 `OWU_REMOTE_PUBLIC_ORIGIN` 取 host 做 18089 预检但不打印。
- **Origin / WebSocket**：网关先要求 `Origin == public_origin`；对 `/ws/socket.io`（含尾斜杠）会把 Origin 改成 `cfg.upstream`（`app.py:635-636`），即切换后的 `http://127.0.0.1:18089`，而 edge 的 `allowed_origins` 明确包含 `http://127.0.0.1:18089` / `localhost:18089`，能通过（`serve.py:502-506`）。其他路径的 Origin 以公网 Origin 透传，edge 也接受公网 Origin。edge 只允许 `/ws` 或 `/ws/...` 升级，再把 Origin/Referer 改写为 `http://127.0.0.1:18080` 发往上游（`serve.py:203-223,307-308,376`）。
- **WebSocket 细节**：edge 支持文本/二进制及双向关闭传播，但未像网关一样显式携带上游 CLOSE code/reason（`serve.py:413-462` 对比 `app.py:801-815`），Socket.IO 重连语义待实测。网关不转发 `Sec-WebSocket-Protocol`，所以 edge 的协议协商分支当前不会从公网收到多协议；无静态阻断证据。
- **Cookie / Set-Cookie**：网关转发前剔除 `owu_remote_session`/`owu_remote_flow`（`app.py:607-617`）；edge 不解析 Cookie、用 `DummyCookieJar` 且不保存上游 Cookie（`serve.py:329-334`），只透传剩余 Cookie。上游 `Set-Cookie` 经 edge 透传到网关后再由网关加 `Secure`/`SameSite=Lax` 并拦截同名网关 cookie（`app.py:655-664,755-758`）。**结论：未发现公网路径上网关会话 cookie 泄露给上游或上游覆盖网关 cookie 的证据**。但 edge 自身不加固 Set-Cookie，若 18089 被绕过网关直接访问，无 HTTPS/Secure 保护；需保持 18089 仅回环。
- **SPA**：根路径及非资源路径回退 `index.html`（`serve.py:465-483`）；不存在的路径若最后一段含 `.` 会被视为资源返回 404，因此带点号的 SPA 路由会 404（低风险）。静态文件响应带 `nosniff`、HTML no-cache、immutable 长缓存。

## 2. 主要风险

### R1（高，需保留边界）：18089 本身无认证，回环内可绕过 Passkey 网关
edge 只校验 Host/Origin，不做 session 校验。任何能访问 `127.0.0.1:18089` 的本机进程/用户，只要带公网 Host（以及写操作带允许的本地 Origin）就能直接使用 SPA/API/WS 并代理到 18080。**要求**：18089 必须始终只绑定 `127.0.0.1`，不得加入 Funnel/Serve/端口映射或改成 `0.0.0.0`。本次不改端口/防火墙，仅记录边界。

### R2（中高，待实测）：发往上游 18080 的 Host/转发头发生变化
网关原先给上游带 `Host: 公网域`、`X-Forwarded-Proto: https`、`X-Forwarded-Host`、`X-Real-IP`/`X-Forwarded-For`。edge 会丢弃所有这些 `x-forwarded-*`/`x-real-ip` 且不重加，aiohttp 自动把上游 `Host` 写成 `127.0.0.1:18080`（`serve.py:44-54,203-223`）。Location 头里的 `http://127.0.0.1:18080` 会被 edge/gateway 改写（`serve.py:226-246`、`app.py:648-652`），但上游若用 Host/X-Forwarded-Proto 生成绝对 URL、OAuth 回调、Secure cookie 判断或限流键，可能受影响。**上线后待实测**：登录后首页/静态资源、OAuth/重定向、上传、Socket.IO。若异常，最小修法是 edge 在 `_upstream_headers` 中从自身已验证的 public_origin 补回 `X-Forwarded-Proto/Host`（不要透传客户端伪造值）。

### R3（中，信息暴露）：build 内含 1081 个 source map（约 86.6MB，含 sourcesContent），edge 会原样公开
`source/Local-GPT-UI/build/_app/immutable/chunks/*.js.map` 存在且 `sourcesContent=true`。`_serve_static` 只要文件在 `dist_root` 内就返回（`serve.py:180-200,475-479`），因此任何通过网关认证的访问者（以及本机带正确 Host 的请求）可直接下载前端完整源码映射，同时浪费流量。build 根下未发现 `.env`、私钥、数据库或备份文件；`_safe_static_file` 已阻止 `..`、编码分隔符、反斜杠、Windows 保留名及 symlink 越界，未发现任意文件读取。**最小修法**：发布前从 build 删除 `*.map`，或在 edge 对 `.map` 直接返回 404（本次未改源码）。

### R4（低-中）：edge 的本地 Origin 白名单与响应头裁剪
- `allowed_origins` 含 `http://127.0.0.1:18089`/`http://localhost:18089`，公网客户端不能伪造（网关先校验 Origin 精确匹配），但本机浏览器页面可借此对 18089 发同源请求；结合 R1 属于同一回环边界。
- edge 丢弃上游所有 `Access-Control-*` 响应头（`serve.py:241`）。同源 SPA 不需要 CORS；若未来有跨源嵌入/字体/API 调用会失效（低风险）。
- HTTP 流式：`_proxy_http` 用 `iter_chunked(64K)` 边读边写，但未显式 `enable_chunked_encoding`；SSE/长响应与上传流式表现待实测，无静态阻断证据。

## 3. 受控切换脚本

`edgecheck/switch.sh`（未执行，仅 `bash -n` 语法检查）：
- 参数：`to-localgpt`（仅把 `OWU_REMOTE_UPSTREAM` 行 `http://127.0.0.1:18080` → `http://127.0.0.1:18089`）；`rollback`（逆向）。要求 env 文件中该行恰好一行，否则不修改直接失败。
- 权限/原子性：`umask 077`；原文件同目录 mktemp 写新文件，`awk` 仅替换目标行、保留其余行；`chown/chmod --reference` 保留 owner/group/mode 后同目录 `mv -f` 原子替换；原文件首次备份为 `/etc/owu-remote/gateway.env.edge.bak`（保留权限，已存在则不覆盖）。
- 预检：`systemctl is-active` + 18443 `healthz` 的 `configured: true`；18080 `/health` 200；18089 `/health` 与 `/` 200（`Host` 精确取自现有 `OWU_REMOTE_PUBLIC_ORIGIN`，不打印 env 原文/密钥）。
- 切换后：只 `systemctl restart owu-remote-gateway.service`；等待 `healthz` configured true；无 Cookie 请求本地 18443 + 公开 Host 校验 HTML 首页 302、`/api/config` 401。
- 失败恢复：任一步失败/信号中断时 EXIT trap 用切换前同权限副本原子恢复 `gateway.env` 并重启同一服务、等待旧网关恢复；成功后清理临时副本。不重装、不改其他配置、不碰 Funnel/证书/DB/凭据/端口，不输出 env 原文或密钥。

## 4. 待实测（不做 QA/未连服务）

- 登录后经 Funnel 的首页资源加载、API 调用、Socket.IO 连接/断开、文件上传与流式回复。
- 上游生成的绝对 URL/OAuth/重定向、Cookie Secure/Path 行为（R2）。
- 18089 端口在 WSL 中的实际绑定地址是否始终为 loopback（R1），以及生产部署是否移除 source maps（R3）。