# 前端成果：获取、解包、校验与备选构建

> 面向执行者说明边缘服务（localgpt-ui）所使用的前端产物。优先使用仓库内提供的预构建 dist 压缩包；仅当压缩包缺失、损坏或需自行构建时，才走备选源码构建路径。

## 1. 交付方式一览

| 方式 | 产物 | 适用场景 |
|---|---|---|
| 主交付：预构建 dist 压缩包 | `docs/share/localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz`（仓库内） | 目标机器无需 Node 构建环境，直接解包就位 |
| 备选：源码构建 | 从上游 0.14.3 前端 + 归档覆盖文件自行 `vite build` | 压缩包不可用、需要调整前端或复现产物 |

前端发布版本号：`v0.14.3-20261227T071136Z-093d52a0`。压缩包大小、SHA256、包内文件数等校验值见仓库内 `docs/share/DELIVERABLES.md`；解包前先按该文件核对，不一致则不要使用。

## 2. 边缘服务运行约定

- 边缘服务 `localgpt-ui.service` 监听 `127.0.0.1:18089`，只回环。
- 启动命令（等价）：

```bash
/opt/owu-remote/venv/bin/python serve.py --dist /opt/localgpt-ui/current/build --public-origin <your-public-origin>
```

- `--dist` 指向含 `index.html` 的构建目录；路径在**服务启动时解析固定**，更换产物后必须重启边缘服务生效。
- `--public-origin` 必须与公网访问 origin 完全相等（https，含主机名，无尾斜杠）。
- Host 守卫：请求 `Host` 必须等于公网主机名；裸回环（`127.0.0.1:18089` 不带正确 Host 头）返回 403，这是预期行为，不是故障。
- 边缘服务静态目录为 `/opt/localgpt-ui/current/build`；`current` 是指向 `releases/<ver>` 的软链。

## 3. 主交付：解包预构建压缩包

### 3.1 校验

在 WSL 内执行（`docs/share/` 为仓库内压缩包所在目录）：

```bash
# 大小与 SHA256 以 DELIVERABLES.md 记录为准
sha256sum localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz
```

核对哈希与 `DELIVERABLES.md` 一致；`gzip -t` 测试压缩包完整：

```bash
gzip -t localgpt-ui-v0.14.3-20261227T071136Z-093d52a0.tar.gz && echo GZIP_OK
```

### 3.2 解包就位

```bash
REL=v0.14.3-20261227T071136Z-093d52a0
mkdir -p /opt/localgpt-ui/releases
tar -C /opt/localgpt-ui/releases -xzf localgpt-ui-${REL}.tar.gz
ls -l /opt/localgpt-ui/releases/${REL}
```

解包后目录结构应为：

```text
releases/<ver>/
├── build/
│   ├── index.html
│   ├── _app/ ...
│   └── 其余静态资源
└── serve.py
```

### 3.3 完整性检查

```bash
REL=v0.14.3-20261227T071136Z-093d52a0
# 必须存在 index.html
test -f /opt/localgpt-ui/releases/${REL}/build/index.html
# 不得出现 source map、node_modules、.git 或日志
find /opt/localgpt-ui/releases/${REL} \( -name '*.map' -o -name node_modules -o -name .git -o -name '*.log' \)
# 上面一条应无输出
# index.html 哈希与 DELIVERABLES.md 记录核对
sha256sum /opt/localgpt-ui/releases/${REL}/build/index.html
```

### 3.4 切换软链并重启

```bash
ln -sfn -- releases/${REL} /opt/localgpt-ui/.current.new
mv -Tf -- /opt/localgpt-ui/.current.new /opt/localgpt-ui/current
systemctl restart localgpt-ui.service
```

### 3.5 期望结果

```bash
# 带正确 Host 头：200
curl -H "Host: <your-public-host>" http://127.0.0.1:18089/health
# 裸回环：403（守卫预期）
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18089/health
```

静态首页 `/` 与 `/api/config` 经正确 Host 头访问应返回 200；`/opt/localgpt-ui/current` 软链指向刚解包的版本。

## 4. 备选：源码构建

仅当预构建压缩包不可用或需修改前端时使用。构建需要 Node 环境（基线记录 Node v20.20.2），目标机器若不具备，可在另一台具备 Node 的机器上构建后只拷贝 `build/` 产物。

### 4.1 上游基线

- 上游：Open WebUI 前端版本 `0.14.3` 对应前端工程（SvelteKit）。
- 在其基础上覆盖本包归档的 4 个前端文件，来源路径（仓库内）：

| 归档文件 | 覆盖到工程内相对路径 |
|---|---|
| `docs/collab/archive/old-route/frontend/spin-release/src/lib/components/chat/Chat.svelte` | `src/lib/components/chat/Chat.svelte` |
| `docs/collab/archive/old-route/frontend/spin-release/src/lib/components/chat/completionRecovery.js` | `src/lib/components/chat/completionRecovery.js` |
| `docs/collab/archive/old-route/frontend/spin-release/src/lib/components/chat/historyLoadGuard.js` | `src/lib/components/chat/historyLoadGuard.js` |
| `docs/collab/archive/old-route/frontend/spin-release/src/lib/components/chat/localModelOptions.ts` | `src/lib/components/chat/localModelOptions.ts` |

> 归档文件与上游工程同名文件一一对应；覆盖前确认目标工程分支与基线一致。归档文件的 SHA256 前缀见仓库 `docs/collab/archive/old-route/manifest.md`。

### 4.2 构建命令

在前端工程根目录：

```bash
# 安装锁定依赖
npm ci

# 构建产物到 build/（内存上限按机器内存调整，基线 12288 MB）
node --max-old-space-size=12288 node_modules/vite/bin/vite.js build
```

产物输出到工程 `build/` 目录；构建日志以 `Wrote site to "build"` / `✔ done` 且退出码 0 为准。

### 4.3 打包发布产物

- 发布目录顶层只保留 `build/` 与 `serve.py`（`serve.py` 与主交付包内一致，取自归档 `edge/serve.py`）。
- **必须剔除** `*.map`；不得打入 `node_modules/`、`.git/`、日志、构建缓存。

```bash
REL=<your-release-version>
tar -C /opt/localgpt-ui/releases --numeric-owner \
  --exclude='*.map' --exclude='node_modules' --exclude='.git' --exclude='*.log' \
  -czf localgpt-ui-${REL}.tar.gz ${REL}
```

### 4.4 构建后核对

- `build/index.html` 存在；`find` 无 `.map`、`node_modules`、`.git`、日志。
- 解包就位后按第 3.4、3.5 节切链重启并核对健康检查。
- 若构建产物与预构建包哈希不一致，属正常（构建环境/时间戳会影响产物）；以页面功能与健康检查为准，不要把构建中间产物发布到 `releases/`。

## 5. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 18089 不带 Host 头返回 403 | Host 守卫预期行为 | 经公网域名访问即带正确 Host；本机探测需 `-H "Host: <your-public-host>"` |
| 切链后页面仍是切换前版本 | 边缘服务未重启，`--dist` 在启动时解析固定 | `systemctl restart localgpt-ui.service` |
| 静态资源 404 | `build/` 解包不完整或软链指向错误 release | 核对 `current` 软链目标与 `build/index.html` 存在性 |
| 页面 JS 报错、白屏 | 产物混入 `.map` 缺失/构建不完整/上游版本不符 | 重新构建或换回预构建包；核对上游 0.14.3 基线 |
| 打包体积过大 | 误打入 `node_modules/`、`.git/` 或缓存 | 按第 4.3 节排除项重新打包 |
