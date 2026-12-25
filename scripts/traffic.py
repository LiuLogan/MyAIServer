import csv
import sys
import statistics

SCENES = ["cold", "warm", "idle", "text", "scroll", "history", "textfile", "image", "followup"]
COLS = ["scene", "run", "start", "end", "layer", "compression", "up_bytes", "down_bytes", "chars", "note"]
KIB = 256 * 1024


def main():
    argv = sys.argv[1:]
    if len(argv) == 1 and argv[0] == "--template":
        emit_template()
    elif len(argv) == 1:
        analyze(argv[0])
    else:
        sys.exit("用法: python traffic.py --template\n       python traffic.py 文件.csv")


def emit_template():
    w = csv.writer(sys.stdout, lineterminator="\n")
    w.writerow(COLS)
    for scene in SCENES:
        for run in (1, 2, 3):
            w.writerow([scene, run, "", "", "", "", "", "", "", ""])


def parse_int(v):
    if v is None:
        return None
    text = str(v).strip()
    if not text:
        return None
    digits = text[1:] if text[:1] in "+-" else text
    if not digits or any(ch not in "0123456789" for ch in digits):
        return None
    try:
        return int(text)
    except ValueError:
        return None


def load(path):
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != COLS:
                sys.exit("表头应为: " + ",".join(COLS))
            out = []
            for n, row in enumerate(reader, start=2):
                out.append((n, row))
            return out
    except OSError as e:
        sys.exit("无法读取文件: %s" % e)


def validate(rows):
    data = {}
    errs = []
    for n, row in rows:
        scene = (row.get("scene") or "").strip()
        run_s = (row.get("run") or "").strip()
        start = (row.get("start") or "").strip()
        end = (row.get("end") or "").strip()
        layer = (row.get("layer") or "").strip()
        compression = (row.get("compression") or "").strip()
        up = parse_int(row.get("up_bytes"))
        down = parse_int(row.get("down_bytes"))
        chars_raw = (row.get("chars") or "").strip()
        chars = parse_int(chars_raw)

        problems = []
        if row.get(None):
            problems.append("列数超过表头")
        run = parse_int(run_s)
        if scene not in SCENES:
            problems.append("未知场景")
        if run_s == "":
            problems.append("run 缺失")
        elif run not in (1, 2, 3):
            problems.append("run 应为 1-3")
        if start == "" or end == "":
            problems.append("start/end 缺失")
        if layer == "":
            problems.append("layer 缺失")
        if compression == "":
            problems.append("compression 缺失")
        if up is None or up < 0:
            problems.append("up_bytes 应为非负整数")
        if down is None or down < 0:
            problems.append("down_bytes 应为非负整数")
        if scene == "text":
            if chars is None or chars <= 0:
                problems.append("text 的 chars 必须为正整数")
        elif chars_raw != "" and (chars is None or chars < 0):
            problems.append("chars 应为非负整数")

        if problems:
            errs.append("第%d行: %s" % (n, "、".join(problems)))
            continue
        data.setdefault(scene, []).append({
            "run": run, "up": up, "down": down, "chars": chars, "layer": layer, "compression": compression,
        })
    return data, errs


def structure_errors(data):
    errs = []
    layers = {r["layer"] for rs in data.values() for r in rs}
    comps = {r["compression"] for rs in data.values() for r in rs}
    if len(layers) != 1:
        errs.append("layer 应全场一致")
    if len(comps) != 1:
        errs.append("compression 应全场一致")
    for scene in SCENES:
        runs = [r["run"] for r in data.get(scene, [])]
        missing = [run for run in (1, 2, 3) if run not in runs]
        duplicates = sorted({run for run in runs if runs.count(run) > 1})
        unexpected = sorted({run for run in runs if run not in (1, 2, 3)})
        if missing:
            errs.append("场景 %s 缺少 run=%s" % (scene, ",".join(str(r) for r in missing)))
        if duplicates:
            errs.append("场景 %s 存在重复 run=%s" % (scene, ",".join(str(r) for r in duplicates)))
        if unexpected:
            errs.append("场景 %s 存在非法 run=%s" % (scene, ",".join(str(r) for r in unexpected)))
    return errs


def check_structure(data):
    errs = structure_errors(data)
    if errs:
        for e in errs:
            print(e, file=sys.stderr)
        sys.exit("结构校验失败")


def text_over_budget(up, down):
    return up + down > KIB


def analyze(path):
    data, errs = validate(load(path))
    if errs:
        for e in errs:
            print(e, file=sys.stderr)
        sys.exit("数据校验失败")
    check_structure(data)
    report(data)


def summarize_scene(rows):
    ups = [r["up"] for r in rows]
    downs = [r["down"] for r in rows]
    totals = [u + d for u, d in zip(ups, downs)]
    return [v for series in (ups, downs, totals)
            for v in (statistics.median(series), max(series))]


def report(data):
    print("# 流量统计（字节）")
    print("|场景|上行中位数|上行最大值|下行中位数|下行最大值|总量中位数|总量最大值|")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for scene in SCENES:
        metrics = [str(v) for v in summarize_scene(data[scene])]
        print("|" + "|".join([scene] + metrics) + "|")
    print()
    for row in sorted(data["text"], key=lambda x: x["run"]):
        total = row["up"] + row["down"]
        reason = "，超过 256 KiB，请检查历史重发、整段刷新和事件密度" if text_over_budget(row["up"], row["down"]) else ""
        print(f"- 第{row['run']}次文字测试生成 {row['chars']} 字，合计 {total} 字节{reason}。")


if __name__ == "__main__":
    main()
