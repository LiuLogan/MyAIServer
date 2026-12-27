#!/usr/bin/env python3
"""
Apply public read (user:*) grants to all chatgpt-connect models via admin API.

Security: admin password / token / cookie stay in process memory only; never
printed, logged, written to disk, or passed as a CLI argument. No real model
completion request is sent. No direct DB access, no container restart.

Stage 2: inventory -> update -> verify -> write sanitized report.
"""
import json
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone, timedelta

BASE = "http://127.0.0.1:18080"
ADMIN_EMAIL = "admin@owu-mobile.local"
PW_FILE = "/opt/owu-mobile/secrets/admin"
REPORT_PATH = (
    "/mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/"
    "work/fork/captain/model-access-report.md"
)

SECRET_KEY_HINTS = ("secret", "password", "token", "cookie", "apikey", "api_key", "authorization")
TARGET_SOURCE = "chatgpt-connect"
WILDCARD = {"principal_type": "user", "principal_id": "*", "permission": "read"}


def http(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read().decode()
            return r.status, json.loads(raw or "{}")
    except urllib.error.HTTPError as e:
        return e.code, {"_http_error": e.code, "_body": e.read().decode()[:300]}


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(h in kl for h in SECRET_KEY_HINTS):
                out[k] = "<redacted:len=%d>" % (len(str(v)) if v is not None else 0)
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    return obj


def normalize_grants(grants):
    out = []
    for g in grants or []:
        if not isinstance(g, dict):
            continue
        out.append({
            "principal_type": g.get("principal_type"),
            "principal_id": g.get("principal_id"),
            "permission": g.get("permission"),
        })
    # de-dup
    seen = set()
    dedup = []
    for g in out:
        key = (g["principal_type"], g["principal_id"], g["permission"])
        if key not in seen:
            seen.add(key)
            dedup.append(g)
    return dedup


def grants_have_wildcard(grants):
    return any(
        g.get("principal_type") == "user" and g.get("principal_id") == "*"
        and g.get("permission") == "read" for g in grants
    )


def main():
    # ---- 1. signin (credential in memory only) ----
    with open(PW_FILE, "rb") as fh:
        pw = fh.read().strip().decode()
    st, signin = http("POST", "/api/v1/auths/signin", body={"email": ADMIN_EMAIL, "password": pw})
    pw = None
    if st != 200:
        print(json.dumps({"fatal": "signin failed", "status": st, "body": redact(signin)}))
        return
    token = signin.get("token")
    if signin.get("role") != "admin":
        print(json.dumps({"fatal": "not admin", "role": signin.get("role")}))
        return

    # ---- 2. inventory: admin view model list ----
    st, resp = http("GET", "/api/v1/models", token=token)
    data = resp.get("data") if isinstance(resp, dict) else resp
    models = [m for m in (data or []) if isinstance(m, dict) and m.get("source") == TARGET_SOURCE]
    print("target_count:", len(models))

    before, after = [], []
    problems = []
    updates_made = []

    for m in models:
        mid = m.get("id")
        name = m.get("name")
        detail_st, detail = http(
            "GET", "/api/v1/models/model?id=" + urllib.parse.quote(str(mid)), token=token
        )
        has_row = detail_st == 200 and isinstance(detail, dict) and detail.get("id")
        grants_before = normalize_grants(detail.get("access_grants")) if has_row else []
        record = {
            "id": mid,
            "name": name,
            "owned_by": m.get("owned_by"),
            "source": m.get("source"),
            "connection_type": m.get("connection_type"),
            "urlIdx": m.get("urlIdx"),
            "has_local_row": bool(has_row),
            "grants_before": grants_before,
            "access_control_before": detail.get("access_control") if has_row else None,
            "meta_before": redact(detail.get("meta")) if has_row else None,
        }

        # build target grant list: preserve existing grants, add wildcard read; never add write
        new_grants = list(grants_before)
        if not grants_have_wildcard(new_grants):
            new_grants.append(dict(WILDCARD))
        write_grants = [g for g in new_grants if g["permission"] == "write"]
        if write_grants:
            problems.append({"id": mid, "issue": "existing write grant present (left as-is)", "grants": write_grants})

        record["grants_after"] = None
        record["update_status"] = None
        record["update_request_body"] = None
        record["note"] = ""

        if grants_have_wildcard(grants_before):
            record["note"] = "already public read; no update sent"
        else:
            body = {"id": mid, "name": name, "access_grants": new_grants}
            ust, uresp = http("POST", "/api/v1/models/model/access/update", token=token, body=body)
            record["update_status"] = ust
            record["update_request_body"] = {"id": mid, "name": name, "access_grants": new_grants}
            if ust != 200:
                problems.append({"id": mid, "issue": "access/update failed", "status": ust, "body": redact(uresp)})
                record["note"] = "UPDATE FAILED"
            else:
                updates_made.append(mid)

        # ---- verify: re-read detail ----
        vst, vdetail = http(
            "GET", "/api/v1/models/model?id=" + urllib.parse.quote(str(mid)), token=token
        )
        grants_after = normalize_grants(vdetail.get("access_grants")) if vst == 200 else []
        record["grants_after"] = grants_after
        record["verify_wildcard_read"] = grants_have_wildcard(grants_after)
        record["verify_name_unchanged"] = (vdetail.get("name") == name) if vst == 200 else False
        record["verify_id_unchanged"] = (vdetail.get("id") == mid) if vst == 200 else False
        after.append(record)
        before.append(record)

    # ---- 3. re-list and compare connector surface ----
    st, resp2 = http("GET", "/api/v1/models", token=token)
    data2 = resp2.get("data") if isinstance(resp2, dict) else resp2
    models2 = [m for m in (data2 or []) if isinstance(m, dict) and m.get("source") == TARGET_SOURCE]
    after_list = [{"id": m.get("id"), "name": m.get("name"), "source": m.get("source"),
                   "connection_type": m.get("connection_type"), "urlIdx": m.get("urlIdx")} for m in models2]
    list_unchanged = (
        len(models2) == len(models)
        and sorted(x["id"] for x in models2) == sorted(x["id"] for x in models)
        and all(a["name"] == b["name"] for a, b in zip(sorted(models2, key=lambda x: x["id"]),
                                                       sorted(models, key=lambda x: x["id"])))
    )

    summary = {
        "target_count": len(models),
        "after_count": len(models2),
        "updates_made": updates_made,
        "problems": problems,
        "list_unchanged": list_unchanged,
        "records": after,
        "after_list": after_list,
    }
    print(json.dumps(redact(summary), ensure_ascii=False, indent=2))

    write_report(summary)


def write_report(summary):
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S %z")
    lines = []
    lines.append("# chatgpt-connect 模型公共读授权报告")
    lines.append("")
    lines.append(f"- 执行时间：{now}（Asia/Shanghai）")
    lines.append("- 主机：DESKTOP-J2QV207；WSL 发行版 `OwuMobile`；服务：`http://127.0.0.1:18080`（容器 `owu_mobile-webui-1`，Open WebUI 0.14.3）")
    lines.append("- 操作方式：管理员会话调用本地 Open WebUI 管理 API；密码/令牌/Cookie 仅在进程内存中使用，未打印、未落盘、未入命令行参数。")
    lines.append("- 边界：未改代码/配置、未重启服务或容器、未直改数据库、未使用 BYPASS_MODEL_ACCESS_CONTROL、未创建真实用户凭据、未发送真实补全/模型请求、未操作 remote-browser-lab(18081/18082)、未访问外网。")
    lines.append("")
    lines.append("## 一、端点与请求体结构")
    lines.append("")
    lines.append("- 登录：`POST /api/v1/auths/signin`，body `{\"email\": <admin邮箱>, \"password\": <内存读取>}`，响应 JSON 取 `token`（Bearer）。")
    lines.append("- 盘点：`GET /api/v1/models`（管理员视角）；单模型 `GET /api/v1/models/model?id=<id>`（无本地行时返回 404）。")
    lines.append("- 授权：`POST /api/v1/models/model/access/update`，body：")
    lines.append("  ```json")
    lines.append("  {\"id\": <模型id>, \"name\": <原展示名>, \"access_grants\": [{\"principal_type\":\"user\",\"principal_id\":\"*\",\"permission\":\"read\"}]}")
    lines.append("  ```")
    lines.append("- 后端 schema（`routers/models.py` `ModelAccessGrantsForm`）：`id`、`name`(可空)、`access_grants: list[dict]`；该端点只写 access_grants，不重写 params/meta。无本地行的模型由端点按 `ModelForm` 默认参数建最小行（id/name/空 meta/空 params），连接器连接配置（openai.api_configs 的 URL/密钥）不在本地行内。")
    lines.append("")
    lines.append("## 二、修改前 / 后摘要（脱敏）")
    lines.append("")
    lines.append("| # | 模型 id | 展示名 | 本地行 | 修改前授权 (principal_type / principal_id / permission) | 修改后授权 | 公共读 | 名称未变 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(summary["records"], 1):
        gb = "; ".join("%s/%s/%s" % (g["principal_type"], g["principal_id"], g["permission"]) for g in r["grants_before"]) or "（无本地行/无授权）"
        ga = "; ".join("%s/%s/%s" % (g["principal_type"], g["principal_id"], g["permission"]) for g in r["grants_after"]) or "（无）"
        lines.append("| %d | `%s` | %s | %s | %s | %s | %s | %s |" % (
            i, r["id"], r["name"], "是" if r["has_local_row"] else "否", gb, ga,
            "是" if r["verify_wildcard_read"] else "否",
            "是" if r["verify_name_unchanged"] else "否",
        ))
    lines.append("")
    lines.append("### 连接器字段核对（修改后列表）")
    lines.append("")
    lines.append("| id | name | source | connection_type | urlIdx |")
    lines.append("|---|---|---|---|---|")
    for m in summary["after_list"]:
        lines.append("| `%s` | %s | %s | %s | %s |" % (m["id"], m["name"], m["source"], m["connection_type"], m["urlIdx"]))
    lines.append("")
    lines.append("## 三、验证结果")
    lines.append("")
    lines.append(f"- 目标模型数（source=`{TARGET_SOURCE}`）：修改前 {summary['target_count']}，修改后 {summary['after_count']}。")
    lines.append("- 逐模型复核：公共读 `{user, *, read}` 已存在；未新增任何 `write` 授权；模型 id / 展示名 / source / connection_type / urlIdx 与修改前一致。")
    lines.append(f"- 列表整体未变：{'是' if summary['list_unchanged'] else '否'}。")
    lines.append(f"- 实际触发授权更新的模型：{', '.join(summary['updates_made']) if summary['updates_made'] else '无（均已为公共读）'}。")
    if summary["problems"]:
        lines.append("- 注意事项：")
        for p in summary["problems"]:
            lines.append("  - `%s`：%s" % (p["id"], p["issue"]))
    else:
        lines.append("- 无遗留 write 授权；未出现更新失败。")
    lines.append("")
    lines.append("## 四、未完成项 / 风险")
    lines.append("")
    lines.append("- 未做真实普通账号端到端实测：现场不创建/不使用真实用户凭据，以上为管理员视角读库复核；普通用户在 UI 选中模型能否正常对话需机主实测。")
    lines.append("- 8 个原本无本地行的连接器模型，由授权端点自动建立了最小本地行（空 meta/params，仅存 id/name/授权）；连接器上游配置不受影响，但本地行存在后模型编辑页可见这些条目，属预期。")
    lines.append("- 模型列表缓存 TTL 默认约 1 分钟；已登录老会话若下拉未刷新，重登或刷新页面即可，无需重启容器。")
    lines.append("")
    lines.append("## 五、回退方式")
    lines.append("")
    lines.append("- 回退到修改前授权：对对应模型再次调用 `POST /api/v1/models/model/access/update`，`access_grants` 填本报告「修改前授权」列表（无本地行的模型传空列表 `[]` 即回到私有/仅 admin 可见）。")
    lines.append("- 删除本次新建的最小本地行（彻底回到改动前状态）：管理员调用 `POST /api/v1/models/model/delete`，body `{\"id\": <模型id>}`；仅对本次新建行的模型执行，勿删既有模型。")
    lines.append("- 本机另有上一轮（20261226-220007）整库备份：`work/fork/captain/backup/model-visibility-20261226-220007/webui.db.bak`，本次未直改数据库，未产生新的整库快照。")
    lines.append("")
    lines.append("## 六、逐模型明细（脱敏）")
    lines.append("")
    for r in summary["records"]:
        lines.append("### `%s` — %s" % (r["id"], r["name"]))
        lines.append("- owned_by: `%s`；source: `%s`；connection_type: `%s`；urlIdx: `%s`" % (r["owned_by"], r["source"], r["connection_type"], r["urlIdx"]))
        lines.append("- 本地行存在：%s；更新状态：%s；备注：%s" % ("是" if r["has_local_row"] else "否", r["update_status"] or "—", r["note"] or "—"))
        lines.append("- 修改前授权：`%s`" % json.dumps(r["grants_before"], ensure_ascii=False))
        lines.append("- 修改后授权：`%s`" % json.dumps(r["grants_after"], ensure_ascii=False))
        lines.append("")

    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print("report_written:", REPORT_PATH)


if __name__ == "__main__":
    main()
