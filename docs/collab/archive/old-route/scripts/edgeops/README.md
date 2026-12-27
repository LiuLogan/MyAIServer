# LocalGPT UI WSL 回环站点脚本（仅脚本，尚未部署）

范围：只部署独立的 `/opt/localgpt-ui` 与 systemd 服务 `localgpt-ui`（`DynamicUser=yes`，仅监听 `127.0.0.1:18089`）。不安装依赖、不下载、不碰现有网关/认证/Funnel/防火墙/容器/数据/端口映射。

## 运行方式

在 WSL OwuMobile 中把当前目录切到 `work/fork` 的 WSL 路径后执行：

```bash
bash edgeops/stage.sh
```

停止本次独立服务（仅停止、禁用并移除带本脚本标记的 `localgpt-ui` unit，保留 `/opt/localgpt-ui` 发布文件）：

```bash
bash edgeops/stop.sh
```

## stage.sh 行为

1. 只读预检：`source/Local-GPT-UI/build/index.html` 与 `edge/serve.py` 必须存在；`/opt/localgpt-ui`、服务名与 18089 端口必须空闲或属于本脚本管理的部署。
2. 仅读取 `/etc/owu-remote/gateway.env` 中的 `OWU_REMOTE_PUBLIC_ORIGIN`，不 `source`，并严格校验为 `https://<主机名>`（无端口、路径、引号、空白、尾部斜杠）。
3. 复用 `/opt/owu-remote/venv/bin/python`：已只读确认其可被非特权用户执行并导入 aiohttp 3.14.5，不改任何现有目录权限。
4. 用 `tar --exclude='*.map'` 流管道复制 `build/`（同时排除源映射），复制后再次检查无 `*.map` 残留，再复制 `serve.py` 到 `/opt/localgpt-ui/releases/<版本号>/`，`chmod a+rX,go-w` 后原子切换 `/opt/localgpt-ui/current` 软链。
5. 写入带管理标记的 `localgpt-ui.service`、`daemon-reload`、持久化启用并重启；以 `Host: <公网主机名>` 检查 18089 的 `/health`、`/`、`/api/config`，并确认仅回环监听、非 root、非网关用户。
6. 任一步失败自动回滚本次修改：首次部署则停止并清理本次新建的 unit、软链、release 与目录；若已有受管旧部署则恢复旧 unit/软链及运行状态。

## 已发布副本移走 source map（不含部署）

只对已发布但未接入网关的独立副本，把 `build` 下的 `*.map` 移出到同级私有目录 `excluded-maps/`（保留相对层次，不删除、不覆盖、幂等，不跟随软链）：

```bash
bash edgeops/exclude-maps.sh
```

严格校验 `/opt/localgpt-ui/current` 真实解析到 `/opt/localgpt-ui/releases/<单独目录>/` 且 `build` 为真实目录；不触碰 Windows 原始构建产物。

## 当前状态

- 本代理未执行任何部署、停服或实际 `exclude-maps.sh` 操作；`stage.sh` 已由用户调度。
- `exclude-maps.sh` 与更新后的 `stage.sh` 已通过 WSL `bash -n` 语法检查（返回码 0）。