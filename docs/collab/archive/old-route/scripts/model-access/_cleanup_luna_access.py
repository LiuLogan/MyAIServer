#!/usr/bin/env python3
"""
Cleanup stale realm01 single-user read grant on gpt-5.6-luna; verify the 9
chatgpt-connect models. Only this one authorization cleanup is performed.

Security: admin password / token / cookie stay in process memory only; never
printed, logged, written to disk, or passed as a CLI argument. No real model
completion request is sent; no direct DB access; no service/container restart;
BY-PASS_MODEL_ACCESS_CONTROL not used; no real user credentials created or used;
no external network; ports 18081/18082 untouched.
"""
import json
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone, timedelta

BASE = "http://127.0.0.1:18080"
ADMIN_EMAIL = "admin@owu-mobile.local"
PW_FILE = "/opt/owu-mobile/secrets/admin"
TARGET_ID = "gpt-5.6-luna"
STALE_PRINCIPAL = "b6b687a8-0fe9-49ae-9fb8-b8d59d767dcb"
TARGET_SOURCE = "chatgpt-connect"
WILDCARD = {"principal_type": "user", "principal_id": "*", "permission": "read"}
REPORT_PATH = (
    "/mnt/c/Users/lxl/Documents/Codex/2026-12-25/new-chat/mobile-webui/"
    "work/fork/captain/model-access-cleanup-report.md"
)

SECRET_KEY_HINTS = ("secret", "password", "token", "cookie", "apikey", "api_key", "authorization")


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
    return out


def grant_key(g):
    return (g["principal_type"], g["principal_id"], g["permission"])


def grants_have_wildcard(grants):
    return any(grant_key(g) == grant_key(WILDCARD) for g in grants)


def any_write(grants):
    return any(g["permission"] == "write" for g in grants)


def list_models(token):
    st, resp = http("GET", "/api/v1/models", token=token)
    data = resp.get("data") if isinstance(resp, dict) else resp
    rows = [m for m in (data or []) if isinstance(m, dict) and m.get("source") == TARGET_SOURCE]
    return st, rows


def connector_row(m):
    return {
        "id": m.get("id"),
        "name": m.get("name"),
        "source": m.get("source"),
        "connection_type": m.get("connection_type"),
        "urlIdx": m.get("urlIdx"),
        "owned_by": m.get("owned_by"),
    }


def main():
    result = {
        "started_at": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S %z"),
        "status": "RUNNING",
        "luna_before": None,
        "luna_after": None,
        "update_status": None,
        "update_request_body": None,
        "classification": None,
        "abort_reason": None,
        "baseline_rows": [],
        "after_rows": [],
        "after_details": [],
        "checks": {},
        "problems": [],
    }

    # ---- 1. signin (credential in memory only) ----
    with open(PW_FILE, "rb") as fh:
        pw = fh.read().strip().decode()
    st, signin = http("POST", "/api/v1/auths/signin", body={"email": ADMIN_EMAIL, "password": pw})
    pw = None
    if st != 200 or signin.get("role") != "admin":
        result["status"] = "ABORTED"
        result["abort_reason"] = "signin failed or not admin: status=%s role=%s" % (st, signin.get("role"))
        write_report(result)
        return
    token = signin.get("token")

    # ---- 2. baseline inventory ----
    lst, baseline = list_models(token)
    result["baseline_rows"] = [connector_row(m) for m in baseline]

    # luna detail (before)
    dst, detail = http("GET", "/api/v1/models/model?id=" + urllib.parse.quote(TARGET_ID), token=token)
    if dst != 200 or not isinstance(detail, dict) or not detail.get("id"):
        result["status"] = "ABORTED"
        result["abort_reason"] = "luna detail read failed: status=%s" % dst
        write_report(result)
        return
    name_before = detail.get("name")
    grants_before = normalize_grants(detail.get("access_grants"))
    result["luna_before"] = grants_before
    result["luna_name_before"] = name_before

    before_keys = {grant_key(g) for g in grants_before}
    expected_keys = {
        ("user", STALE_PRINCIPAL, "read"),
        grant_key(WILDCARD),
    }
    wildcard_key = grant_key(WILDCARD)

    if before_keys == expected_keys:
        result["classification"] = "EXPECTED: stale single-user read + wildcard read present"
    elif before_keys == {wildcard_key}:
        result["classification"] = "ALREADY_CLEAN: only wildcard read present; no update sent"
    else:
        result["classification"] = "UNEXPECTED grant shape"
        result["status"] = "ABORTED"
        result["abort_reason"] = (
            "luna grants do not match expected [b6b6…/read, user/*/read] and are not "
            "already-clean; no change made. observed=%s" % json.dumps(grants_before, ensure_ascii=False)
        )
        write_report(result)
        return

    # ---- 3. update (only if expected) ----
    if result["classification"].startswith("EXPECTED"):
        body = {"id": TARGET_ID, "name": name_before, "access_grants": [dict(WILDCARD)]}
        ust, uresp = http("POST", "/api/v1/models/model/access/update", token=token, body=body)
        result["update_status"] = ust
        result["update_request_body"] = body
        if ust != 200:
            result["status"] = "ABORTED"
            result["abort_reason"] = "access/update failed: status=%s body=%s" % (ust, json.dumps(redact(uresp), ensure_ascii=False))
            write_report(result)
            return

    # ---- 4. verify luna after ----
    dst2, detail2 = http("GET", "/api/v1/models/model?id=" + urllib.parse.quote(TARGET_ID), token=token)
    grants_after = normalize_grants(detail2.get("access_grants")) if dst2 == 200 else []
    result["luna_after"] = grants_after
    result["luna_name_after"] = detail2.get("name") if dst2 == 200 else None
    result["checks"]["luna_after_is_single_wildcard"] = (
        grants_after == [dict(WILDCARD)]
    )
    result["checks"]["luna_name_unchanged"] = result["luna_name_after"] == name_before

    # ---- 5. re-list and verify all 9 chatgpt-connect models ----
    lst2, after = list_models(token)
    result["after_rows"] = [connector_row(m) for m in after]
    result["checks"]["after_count_is_9"] = len(after) == 9
    result["checks"]["count_before"] = len(baseline)
    result["checks"]["count_after"] = len(after)

    base_by_id = {m["id"]: m for m in result["baseline_rows"]}
    after_by_id = {m["id"]: m for m in result["after_rows"]}

    for m in after:
        mid = m.get("id")
        d2, one = http("GET", "/api/v1/models/model?id=" + urllib.parse.quote(str(mid)), token=token)
        grants = normalize_grants(one.get("access_grants")) if d2 == 200 else []
        row = connector_row(m)
        row.update({
            "detail_status": d2,
            "grants": grants,
            "wildcard_read": grants_have_wildcard(grants),
            "any_write": any_write(grants),
        })
        result["after_details"].append(row)

        if mid not in base_by_id:
            result["problems"].append({"id": mid, "issue": "new model id absent from baseline"})
            continue
        b = base_by_id[mid]
        for f in ("name", "source", "connection_type", "urlIdx"):
            if row[f] != b[f]:
                result["problems"].append({"id": mid, "issue": "field changed: %s %s -> %s" % (f, b[f], row[f])})
        if not row["wildcard_read"]:
            result["problems"].append({"id": mid, "issue": "missing wildcard read"})
        if row["any_write"]:
            result["problems"].append({"id": mid, "issue": "write grant present"})

    # ids removed?
    for mid in base_by_id:
        if mid not in after_by_id:
            result["problems"].append({"id": mid, "issue": "model missing after update"})

    result["checks"]["all_wildcard_read"] = all(r["wildcard_read"] for r in result["after_details"])
    result["checks"]["no_write_anywhere"] = not any(r["any_write"] for r in result["after_details"])
    result["checks"]["fields_unchanged"] = not any("field changed" in p["issue"] for p in result["problems"])
    result["checks"]["no_problems"] = len(result["problems"]) == 0

    result["status"] = "OK" if (
        result["checks"]["luna_after_is_single_wildcard"]
        and result["checks"]["after_count_is_9"]
        and result["checks"]["all_wildcard_read"]
        and result["checks"]["no_write_anywhere"]
        and result["checks"]["fields_unchanged"]
    ) else "PROBLEMS"

    write_report(result)
    print(json.dumps(redact({
        "status": result["status"],
        "classification": result["classification"],
        "checks": result["checks"],
        "problems": result["problems"],
        "luna_before": result["luna_before"],
        "luna_after": result["luna_after"],
    }), ensure_ascii=False, indent=2))


def fmt_grants(grants):
    if not grants:
        return "（无本地行/无授权）"
    return "; ".join("%s/%s/%s" % (g["principal_type"], g["principal_id"], g["permission"]) for g in grants)


def write_report(r):
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S %z")
    L = []
    L.append("# gpt-5.6-luna 旧单用户授权清理报告")
    L.append("")
    L.append("- 执行时间：%s（Asia/Shanghai）" % now)
    L.append("- 主机：DESKTOP-J2QV207；WSL 发行版 `OwuMobile`；服务：`http://127.0.0.1:18080`（容器 `owu_mobile-webui-1`，Open WebUI 0.14.3）")
    L.append("- 操作方式：管理员会话调用本地 Open WebUI 管理 API；密码/令牌/Cookie 仅在进程内存中使用，未打印、未落盘、未入命令行参数。")
    L.append("- 边界：未直改数据库、未重启服务或容器、未使用 BYPASS_MODEL_ACCESS_CONTROL、未创建/未使用真实用户凭据、未发送真实补全/模型请求、未操作 18081/18082、未访问外网、未做 git 操作。")
    L.append("- 本次仅执行一项授权清理：移除 `gpt-5.6-luna` 上旧 realm01 单用户 read 授权（principal_id `%s`），保留 `user/*` read；其余模型未做任何写操作。" % STALE_PRINCIPAL)
    L.append("")
    L.append("## 一、结论")
    L.append("")
    L.append("- 状态：**%s**" % r["status"])
    L.append("- 分类：%s" % r["classification"])
    if r["abort_reason"]:
        L.append("- 中止原因：%s" % r["abort_reason"])
    L.append("")
    L.append("## 二、gpt-5.6-luna 授权修改前 / 后")
    L.append("")
    L.append("| 项目 | 值 |")
    L.append("|---|---|")
    L.append("| 模型 id | `%s` |" % TARGET_ID)
    L.append("| 展示名（修改前） | %s |" % r.get("luna_name_before"))
    L.append("| 展示名（修改后） | %s |" % r.get("luna_name_after"))
    L.append("| 修改前授权 | `%s` |" % json.dumps(r["luna_before"], ensure_ascii=False))
    L.append("| 修改后授权 | `%s` |" % json.dumps(r["luna_after"], ensure_ascii=False))
    L.append("")
    L.append("## 三、端点与实际请求体")
    L.append("")
    L.append("- 登录：`POST /api/v1/auths/signin`，body `{\"email\": <admin邮箱>, \"password\": <内存读取>}`，响应 JSON 取 `token`（Bearer）。")
    L.append("- 盘点：`GET /api/v1/models`（管理员视角）；单模型 `GET /api/v1/models/model?id=<id>`。")
    L.append("- 授权更新：`POST /api/v1/models/model/access/update`")
    if r["update_request_body"] is not None:
        L.append("  - 实际请求体：")
        L.append("    ```json")
        L.append("    " + json.dumps(r["update_request_body"], ensure_ascii=False))
        L.append("    ```")
        L.append("  - 更新响应状态：`%s`" % r["update_status"])
    else:
        L.append("  - 本次未发送授权更新请求（分类：%s）。" % r["classification"])
    L.append("- 后端 schema（`routers/models.py` `ModelAccessGrantsForm`）：`id`、`name`(可空)、`access_grants: list[dict]`；该端点只写 access_grants，不重写 params/meta。")
    L.append("")
    L.append("## 四、9 个 chatgpt-connect 模型复核表")
    L.append("")
    L.append("| # | 模型 id | 展示名 | 授权摘要 | 含 user:* read | 含 write | source | connection_type | urlIdx | 连接器字段与修改前一致 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    base_by_id = {m["id"]: m for m in r["baseline_rows"]}
    for i, row in enumerate(r["after_details"], 1):
        same = "是"
        b = base_by_id.get(row["id"])
        if b is None:
            same = "否（基线缺失）"
        else:
            for f in ("name", "source", "connection_type", "urlIdx"):
                if row[f] != b[f]:
                    same = "否"
        L.append("| %d | `%s` | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            i, row["id"], row["name"], fmt_grants(row["grants"]),
            "是" if row["wildcard_read"] else "否",
            "是" if row["any_write"] else "否",
            row["source"], row["connection_type"], row["urlIdx"], same,
        ))
    L.append("")
    L.append("### 复核指标")
    L.append("")
    for k, v in r["checks"].items():
        L.append("- `%s`: %s" % (k, v))
    if r["problems"]:
        L.append("")
        L.append("### 异常清单")
        for p in r["problems"]:
            L.append("- `%s`：%s" % (p["id"], p["issue"]))
    else:
        L.append("")
        L.append("- 无异常：9 个模型均含 `user/*` read，无任何 write 授权；id / 展示名 / source / connection_type / urlIdx 与修改前一致。")
    L.append("")
    L.append("## 五、回退办法")
    L.append("")
    L.append("- 若需恢复清理前状态：管理员会话下再次调用 `POST /api/v1/models/model/access/update`，body：")
    L.append("  ```json")
    L.append("  " + json.dumps({
        "id": TARGET_ID,
        "name": r.get("luna_name_before"),
        "access_grants": [
            {"principal_type": "user", "principal_id": STALE_PRINCIPAL, "permission": "read"},
            {"principal_type": "user", "principal_id": "*", "permission": "read"},
        ],
    }, ensure_ascii=False))
    L.append("  ```")
    L.append("- 上述回退值即本次记录的修改前授权精确列表（旧单用户 read + 公共 read）。")
    L.append("- 本次未删除任何本地模型行，亦未新建本地行；无需执行模型删除回退。")
    L.append("")
    L.append("## 六、未完成项 / 风险")
    L.append("")
    L.append("- 未做真实普通账号端到端实测：现场不创建/不使用真实用户凭据，以上为管理员视角读库复核；普通用户在 UI 选中模型能否正常对话需机主实测。")
    L.append("- 模型列表缓存 TTL 默认约 1 分钟；已登录老会话若下拉未刷新，重登或刷新页面即可，无需重启容器。")
    L.append("- 旧单用户 `%s` 对应的账号/会话未在本次范围内核查；移除其 read 授权后，该账号若仍在本机存在，将不再能单独看到此模型（公共 read 不影响其以普通身份访问）。" % STALE_PRINCIPAL)
    L.append("")
    L.append("> 注：上一轮记录 `model-access-report.md` 保持原样未改动；本报告为本次清理的独立记录。")

    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    print("report_written:", REPORT_PATH)


if __name__ == "__main__":
    main()
