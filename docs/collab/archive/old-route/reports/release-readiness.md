# localgpt-ui spin-release 发布前只读审计报告（release-readiness）

- 审计时间：2026-12-27T05:59:13Z（UTC）／WSL 本地 2026-12-27 14:59:13 JST／Windows 本地 2026-12-27 14:59:13
- 审计范围：为后续“发布 spin-release 新构建到 WSL `/opt/localgpt-ui`”做只读准备；**未构建、未发布、未重启、未改任何系统文件**（本报告为唯一写入物）。
- 执行环境：Windows 主机 DESKTOP-J2QV207；WSL 发行版 `OwuMobile`（Running, WSL2，默认 root）；WSL 命令经 `wsl -d OwuMobile -- bash -lc "..."` 调用。
- 仓库根（Windows，经定位确认）：
  `C:\Users\lxl\Documents\Codex\2026-12-25\new-chat\mobile-webui\work\fork`
  - `edge/serve.py`、`edge/test_edge.py`
  - `captain/test-history-load-guard.mjs`、`captain/test-completion-recovery.mjs`
  - `source/spin-release/build`（待发布构建来源）、`source/Local-GPT-UI/build`（现有 stage.sh 脚本当前指向来源）
  - 报告输出：`work/fork/captain/release-readiness.md`

> 说明：本报告中的判断与建议仅供发布准备参考，不构成唯一行动准则；最终发布动作由真人判断后执行。

---

## 1. 只读证据：发布现状（WSL `/opt/localgpt-ui`）

### 1.1 current 软链与目录

命令：
```
readlink -f /opt/localgpt-ui/current
ls -la /opt/localgpt-ui/
ls -la /opt/localgpt-ui/releases/
```

结果摘要：
- `current -> releases/v0.14.3-20261226T142307Z-97601b0a`
- 应用根目录含管理标记文件 `.edgeops-managed`（51B，未读取内容）；`releases/` 下共 3 个 release。

| Release 目录 | 大小 | 文件数 | `*.map` 数 | 顶层结构 | serve.py |
|---|---|---|---|---|---|
| `v0.14.3-20261226T094136Z-9ddcc714`（最早） | 219M | 6173 | 1081 | `build/` + `excluded-maps/`（mode 700，未进入枚举） | 21417B，旧版 |
| `v0.14.3-20261226T130348Z-e2343d81`（上一版） | 130M | 5092 | 0 | `build/` + `serve.py` | 22534B |
| `v0.14.3-20261226T142307Z-97601b0a`（**当前 current**） | 130M | 5092 | 0 | `build/` + `serve.py` | 22534B |

补充：最早一版 `excluded-maps/` 为已剔除源码映射的私有备份目录；本轮未读取其内容。

### 1.2 当前 release 结构与基线（142307Z-97601b0a）

命令：
```
du -sh <release>
find <release> -type f | wc -l
find <release> -name '*.map' | wc -l
stat -c "%U:%G %a %n" <release> <release>/serve.py <release>/build <release>/build/index.html
```

结果：
- 大小 130M；release 总文件数 **5092**；其中 `build/` 内 **5091** 个文件；`*.map` = **0**。
- `build/_app/immutable/chunks/` 文件数 **1002**（`.js`）。
- 属主/权限：`root:root`，目录与文件均为 `755`（`serve.py` 755、`build` 755、`index.html` 755）。
- `build/` 顶层：目录 `_app assets licenses pyodide sql.js static visualizations wasm`；文件 `BRANDING.md README.md THIRD_PARTY_LICENSES.txt favicon.png image-placeholder.png index.html localgpt.svg manifest.json marker-icon-2x.png marker-icon.png marker-shadow.png opensearch.xml robots.txt user.png`。

### 1.3 当前 release 哈希（WSL 侧）

命令：
```
sha256sum <release>/serve.py <release>/build/index.html
```

| 文件 | sha256（前 16 位） | 完整 sha256 |
|---|---|---|
| `serve.py` | `13f80729a74cdc7` | `13f80729a74cdc707c7e89f6f2fb96c6ed6309bdaa94bd45e20374df2c173d6f` |
| `build/index.html` | `d13175ce5f05c97` | `d13175ce5f05c972eb4a3ee7d31153010b98d902087ddc28302419fdfc521df7` |

---

## 2. 两侧一致性基线（Windows ↔ WSL）

### 2.1 serve.py 两侧对照

- WSL 当前 release `serve.py`：`13f80729a74cdc7…`
- Windows `work/fork/edge/serve.py`（`Get-FileHash -Algorithm SHA256`）：`13F80729A74CDC70…`（大小写不敏感）

**结论：两侧一致 ✓**。按既定方案，新版本 `serve.py` 沿用现网 `current/serve.py`（即 `edge/serve.py`），不从 Windows 重新覆盖；本次哈希一致，无需差异处理。

### 2.2 待发布构建基线（Windows `source/spin-release/build`）

命令（PowerShell，只读统计）：
```
Get-ChildItem <spin-release/build> -Recurse -File
Get-FileHash <spin-release/build>/index.html -Algorithm SHA256
```

结果：
- `build` 文件数 **6172**；其中 `*.map` **1081**（chunks 目录 1002 个 `.js` + 1002 个 `.js.map` 旁车，其余 79 个 map 在 assets 等位置）；体积约 214,152,855 字节。
- `index.html` sha256 前 16 位：`d13175ce5f05c972` —— **与 WSL 当前线上 `index.html` 一致 ✓**。
- 对照：`source/Local-GPT-UI/build` 为 6172 文件、1081 个 map，`index.html` 前 16 位 `c85c4dc4d75d26e6`（与线上不一致）。

### 2.3 两份源码目录逐字节一致性（只读哈希对照）

| 文件（`src/lib/components/chat/`） | spin-release 前 12 位 | Local-GPT-UI 前 12 位 | 一致 |
|---|---|---|---|
| `completionRecovery.js` | `E8BB5E7B1351` | `E8BB5E7B1351` | ✓ |
| `Chat.svelte` | `F4503FE3BAE1` | `F4503FE3BAE1` | ✓ |
| `historyLoadGuard.js` | `5573080AA672` | `5573080AA672` | ✓ |

---

## 3. systemd 服务状态与只读探活（18089）

### 3.1 服务字段（只读）

命令：
```
systemctl show localgpt-ui.service -p ActiveState,SubState,MainPID,NRestarts,User,WorkingDirectory,ExecStart,FragmentPath,ExecMainStatus
systemctl is-active localgpt-ui.service
```

| 字段 | 值 |
|---|---|
| ActiveState / SubState | `active` / `running` |
| MainPID | `189` |
| NRestarts | `0` |
| ExecMainStatus | `0` |
| User（运行时） | `localgpt-ui`（unit 内 `DynamicUser=yes` 的动态用户） |
| WorkingDirectory | `/opt/localgpt-ui/current` |
| ExecStart | `/opt/owu-remote/venv/bin/python serve.py --dist /opt/localgpt-ui/current/build --public-origin https://owu-mobile.tail8a0432.ts.net` |
| FragmentPath | `/etc/systemd/system/localgpt-ui.service` |
| is-active | `active` |

unit 文件（只读查看，与 `edgeops/stage.sh` 模板一致）：`DynamicUser=yes`、`Restart=on-failure`、`NoNewPrivileges`、`ProtectSystem=strict`、`ProtectHome=yes`、`PrivateTmp`、`PrivateDevices`、`RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX` 等加固项；`UMask=0077`。

### 3.2 监听与探活

命令：
```
ss -ltnp | grep 18089
curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:18089/health
curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:18089/
```

- 监听：`127.0.0.1:18089`，`users:(("python",pid=189,fd=6))`，仅回环。
- 裸回环（不带 Host/Origin 头）探活：`/health` → **403**，`/` → **403**。
- 解读：`serve.py` 仅接受精确的公网 Host；回环地址 Host 被 Host/Origin 守卫以 403 拒绝，**不是进程崩溃**。既有 `stage.sh` 的健康检查是带 `Host: <公网主机名>` 请求 `/health`、`/`、`/api/config` 并期望 200；裸 curl 403 属预期守卫行为。

> 本轮未触碰 18081/18082（remote-browser-lab）、18080、18443、18083/18087/18088；未读 journal/数据库/密钥/环境文件。

---

## 4. 既有离线检查清单与本轮结果

| # | 检查项 | 运行方式 | 结果（本轮时间点） |
|---|---|---|---|
| 1 | `captain/test-history-load-guard.mjs` | `cd work/fork/captain`；`$env:CHAT_SOURCE_ROOT="<fork>\source\spin-release"`；`node --test test-history-load-guard.mjs` | **通过 11/11，exit 0**（node v22.23.2） |
| 2 | `captain/test-completion-recovery.mjs` | 同上；`node --test test-completion-recovery.mjs` | 首跑约 14:53：**解析失败**（`SyntaxError: missing ) after argument list`，文件 mtime 14:51:32，疑似另一子智能体正在改写中间态）；14:58 复查 `node --check` 通过并重跑：**通过 18/18，exit 0** |
| 3 | `edge/test_edge.py` | WSL venv `/opt/owu-remote/venv/bin/python`（aiohttp 3.14.5、yarl 1.25.1、multidict 齐全），经 `/mnt/c/...` 路径只读运行源码 | **通过 85/85，exit 0**；仅用临时回环端口 + 进程内 fake upstream，不接触固定端口与真实服务 |
| 4 | `options/localModelOptions.test.cjs` | 纯本地 node 离线测试（脚本头注明“不发请求、不跑 build”） | **未执行**（超出本轮指定范围；可离线运行，发布前可补跑 `node options/localModelOptions.test.cjs`） |
| 5 | `captain/test_provision_isolated.py` | 驱动固定端口 18083 的 provision server（subprocess、HTTP） | **未执行**（有副作用/依赖固定服务，不在本轮只读范围） |
| 6 | `bridge/smoke_test.py`、`slider/smoke_test.py` | 本地 bridge/slider 冒烟 | **未执行** |
| 7 | `remote/tests/`、`remote/tests_ops/`（pytest 风格后端套件，含 device/gateway/flow/proxy/ratelimit/ws/webauthn 等） | 属于 owu-remote 后端 | **未执行**，与本次前端 UI 发布分列 |
| 8 | 各 QA/检查脚本（`histqa/nativecaps/nativecaps-md/nativeqa/pickqa/edgeqa` 下的 `check.cjs`、`edgeqa/check.py` 等） | 既有 QA/检视脚本 | **未执行**，发布前按需人工甄别离线性 |

依赖可用性备注：
- Windows Python 3.13/3.14 **未装** aiohttp；edge 测试改由 WSL venv 运行。
- WSL venv：`/opt/owu-remote/venv/bin/python`，`aiohttp 3.14.5 / yarl 1.25.1 / multidict` 可导入。

---

## 5. 发布步骤草案（仅预案，本轮未执行）

> 沿用既有 `work/fork/edgeops/stage.sh` 的行为约定；版本号规则与脚本一致。

### 5.1 版本号与目录命名

- 格式：`v0.14.3-<UTC 时间戳 YYYYMMDDTHHMMSSZ>-<短 hash 8 位>`。
- 短 hash 取 `sha256(index.html + serve.py)` 联合摘要前 8 位（与 stage.sh `compute_release_version` 一致）；`REL_VERSION` 需匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`。
- 新 release 目录：`/opt/localgpt-ui/releases/<ver>/`，内含 `build/` 与 `serve.py`。

### 5.2 发布前只读预检（不改动系统）

1. 待发布 `source/spin-release/build/index.html` 存在；`edge/serve.py` 存在且非空。
2. `/opt/owu-remote/venv/bin/python` 可执行且可 `import aiohttp`；非特权用户（DynamicUser）亦可导入。
3. 18089 端口空闲，或已属 `localgpt-ui.service` 本服务管理；`.edgeops-managed` 标记在位；unit 文件为 edgeops 托管标记。
4. 确认本轮发布来源为 `source/spin-release/build`（见 §7 风险项 B2）。

### 5.3 暂存与打包（剔除 `*.map`）

1. 在 `releases/` 下 `mktemp -d .staging-<ver>.XXXXXX`，建 `build/`。
2. 复制 build（流式，剔除源码映射）：
   ```
   tar --exclude='*.map' -C <spin-release/build> -cf - . | tar -C <staging>/build -xf -
   ```
   （或 `rsync --exclude='*.map'`。）
3. 复制后校验：
   ```
   find -P <staging>/build -mindepth 1 -name '*.map' | wc -l     # 必须 == 0
   ```
4. `serve.py` 沿用现网 `current/serve.py`（哈希已与 `edge/serve.py` 一致）；如两侧 hash 不一致，先停下并报差异，不要用 Windows 侧覆盖。
5. 权限：`chmod -R a+rX,go-w <staging>`，staging 目录 0755；校验 `build/index.html` 与 `serve.py` 在位。
6. `mv -T <staging> /opt/localgpt-ui/releases/<ver>`。

### 5.4 原子切软链并重启

```
ln -s -- "releases/<ver>" /opt/localgpt-ui/.current.new.$$
mv -Tf -- /opt/localgpt-ui/.current.new.$$ /opt/localgpt-ui/current
# 校验 readlink 指向 releases/<ver>
systemctl restart localgpt-ui.service
```
- 本轮 unit 无改动，通常无需 `daemon-reload`；仅当 unit 文件变更时才 reload。

### 5.5 部署后验证（不发真实模型请求、不碰真机）

1. `systemctl is-active localgpt-ui.service` = active；`systemctl show -p ActiveState,SubState,MainPID,NRestarts,ExecMainStatus`。
2. `ss -ltnp | grep 18089`：仅 `127.0.0.1:18089`，PID 为本服务；运行时非 root、非网关用户。
3. 带 `Host: <公网主机名>` 探活：`/health`、`/`、`/api/config` 返回 200（裸回环 403 为守卫预期，不算失败）。
4. 一致性：线上 `index.html` 字节 sha256 == 本地 `spin-release/build/index.html`；新 chunk（`_app/immutable/chunks/`）`.js` 哈希两侧一致；`build` 内 `*.map` 数量 == 0。
5. 核对 `WorkingDirectory` 指向新 release、`--dist` 指向新 `build/`。

---

## 6. 回滚预案

### 6.1 回滚点（当前现网）

- **回滚目标（绝对路径）**：`/opt/localgpt-ui/releases/v0.14.3-20261226T142307Z-97601b0a`
- 备用良好版本：`/opt/localgpt-ui/releases/v0.14.3-20261226T130348Z-e2343d81`
- 最早版本 `v0.14.3-20261226T094136Z-9ddcc714` 仍含 1081 个 map，**不作为回滚/前滚目标**。

### 6.2 回滚命令（预案）

```
ln -sfn -- releases/v0.14.3-20261226T142307Z-97601b0a /opt/localgpt-ui/.current.new
mv -Tf -- /opt/localgpt-ui/.current.new /opt/localgpt-ui/current
systemctl restart localgpt-ui.service
```
随后按 §5.5 复验 active、监听、Host 头 200、index.html 哈希与 map 计数。

---

## 7. 风险项 / 待确认事项

- **B1（必须处理）**：`source/spin-release/build` 仍带 **1081 个 `*.map`**；打包必须 `--exclude='*.map'`（或 rsync exclude），复制后校验 map 计数为 0 再切链。
- **B2（来源确认）**：现有 `edgeops/stage.sh` 的 `BUILD_SRC` 指向 `source/Local-GPT-UI/build`（其 index.html `c85c…`，与线上不符）；本次任务意图发布 `source/spin-release/build`（index.html `d131…`，与线上一致）。执行前需确认发布来源，并相应调整 `BUILD_SRC` 或用 staging 目录喂入 spin-release 产物。
- **B3（并发改动）**：`test-completion-recovery.mjs` 审计期间正被另一子智能体改写，首跑解析失败、14:58 复跑 18/18 通过。**发布前需重跑两个 captain 测试 + edge 测试，确认稳定全绿**；若再次解析失败，先等改动落盘再跑。
- **B4（unit 模板一致性）**：现网 unit 已是 stage.sh 模板（DynamicUser 等）；下次发布若走 `install_unit` 会按模板重写同一 unit 文件，属既定设计，非意外覆盖。
- **B5（探活口径）**：裸 `127.0.0.1` 探活 403 是 Host 守卫；部署后健康检查必须带公网 Host（必要时带合法 Origin），勿把 403 误判为服务故障。
- **B6（边界遵守）**：未执行 git 操作、未访问外网、未读日志/数据库/密钥/环境文件；未重启/重建容器；未触碰 remote-browser-lab（18081/18082）及 18080/18443。

---

## 附：本轮执行的只读命令一览

- WSL：`readlink -f`、`ls -la`、`du -sh`、`find -type f/-name '*.map'`、`stat -c`、`sha256sum`、`systemctl show/is-active`、`ss -ltnp`、`curl -sS -o /dev/null -w '%{http_code}'`、`cat` unit 文件、venv `python -c "import aiohttp, yarl, multidict"`。
- Windows：`Get-ChildItem`（目录/文件统计）、`Get-FileHash`（SHA256）、`node --test`（两个 captain mjs）、`node --check`、`Get-Content`（只读源码头部/说明）。
- 未执行：`systemctl restart/daemon-reload`、`docker` 变更、写 `/opt`、git 命令、网络请求类探针。
