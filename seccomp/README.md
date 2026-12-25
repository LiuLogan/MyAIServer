# terminal 容器的 seccomp 配置

`terminal.json` 用于替代 Docker 内建的默认 seccomp 配置。原因是内建配置只在进程拥有 `CAP_SYS_ADMIN` 时才放行 `clone`、`unshare`、`mount` 等系统调用，而 `compose.yaml` 按最小权限给 `terminal` 设置了 `cap_drop: [ALL]`，导致 Codex CLI 自带的 bubblewrap 无法创建 user/mount namespace（`bwrap: No permissions to create a new namespace`）。

## 变更内容

以 moby/profiles 仓库 `main` 分支的 `seccomp/default.json` 为基础（2026-12-25 获取，上游文件 SHA-256 `3320527d4568265ac97a077609b1bfd4cfd0d789eeb9239b7e094b1526675406`），仅在规则列表最前面增加两条无条件的 `SCMP_ACT_ALLOW`：

| 系统调用 | 用途 |
|---|---|
| `clone`、`unshare` | bubblewrap 创建 user/mount/pid 等命名空间 |
| `mount`、`umount2`、`pivot_root` | bubblewrap 在新命名空间内组装只读根、绑定工作区和临时文件系统 |

其余规则与默认配置完全一致，默认动作仍为 `SCMP_ACT_ERRNO`。`clone3` 仍按默认配置返回 `ENOSYS`。

## 没有放宽的部分

- 容器仍为 `user: "1000:1000"`、`read_only: true`、`cap_drop: [ALL]`、`no-new-privileges:true`，没有 `privileged`、没有新增 capability、没有挂载宿主目录或 Docker 套接字。
- 新增放行的系统调用在容器初始 user namespace 中仍受内核 capability 检查：没有 `CAP_SYS_ADMIN` 时 `mount` 等调用在宿主机命名空间里依旧失败；只有 bwrap 创建的新 user namespace 内部可用。
- Codex 自身的 `workspace-write` 沙箱仍生效，实测工作区可写、`/opt/outside.txt` 与 `CODEX_HOME` 只读、沙箱内网络被禁用。

## 复现与撤销

- 重新生成：从 moby/profiles 取 `seccomp/default.json`，在 `syscalls` 数组开头插入上述两条规则，`json.dump(..., indent=1)` 并追加换行。
- 撤销：删除 `compose.yaml` 中 `terminal.security_opt` 的 `seccomp=./seccomp/terminal.json`，删除 `/opt/owu-mobile/seccomp/terminal.json`，再执行 `docker compose up -d --force-recreate terminal`。撤销后 bwrap 恢复报错，Codex 沙箱不可用。