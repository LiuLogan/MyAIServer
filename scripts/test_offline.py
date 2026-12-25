import ast
import contextlib
import copy
import hashlib
import io
import json
import re
import sys
import unittest
from pathlib import Path

import traffic

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
SCRIPTS = ROOT / "scripts"
VENDOR = ROOT / "vendor"

VENDOR_SHA256 = {
    "vendor/openwebui_chatgpt_connect.py": "d95316acd1c0e2fe50ad4ab28b8b06979e91bd82b233b552423e28bb4783cc02",
    "vendor/chatgpt_responses_history.py": "e3299bf4a89281a2801969caaaaaa11c82927eb8533818a722cf996ab23be457",
    "vendor/LICENSE": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
}

EXPECTED_ERROR_STATUS = {
    "subscription_sharing_usage_limit_exceeded": 429,
    "subscription_sharing_usage_unavailable": 503,
    "subscription_sharing_user_unavailable": 503,
    "subscription_sharing_user_not_eligible": 403,
    "subscription_sharing_route_not_supported": 403,
    "subscription_sharing_invalid_user": 401,
    "subscription_sharing_unsupported_capability": 400,
    "chatpass_v2_scope_not_authorized": 403,
    "chatpass_v2_invalid_authorization_context": 403,
}

EXPECTED_TERMINAL_REFRESH_ERRORS = {
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
}


def make_row(scene, run, **overrides):
    row = {col: "" for col in traffic.COLS}
    row.update({
        "scene": scene,
        "run": str(run),
        "start": "2026-12-25T10:00:00+08:00",
        "end": "2026-12-25T10:00:05+08:00",
        "layer": "gateway",
        "compression": "zstd",
        "up_bytes": "1000",
        "down_bytes": "2000",
        "chars": "1000" if scene == "text" else "",
        "note": "",
    })
    for key, value in overrides.items():
        row[key] = "" if value is None else str(value)
    return row


def make_rows():
    rows = []
    lineno = 2
    for scene in traffic.SCENES:
        for run in (1, 2, 3):
            rows.append((lineno, make_row(scene, run)))
            lineno += 1
    return rows


def returns_named(body, name):
    return any(
        isinstance(stmt, ast.Return)
        and isinstance(stmt.value, ast.Name)
        and stmt.value.id == name
        for stmt in body
    )


def parse_python(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def extract_constants(tree, names):
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in names:
                    found[target.id] = ast.literal_eval(node.value)
    missing = set(names) - set(found)
    if missing:
        raise AssertionError("缺少常量: " + ", ".join(sorted(missing)))
    return found


def validate_pure_function(node):
    allowed = (
        ast.FunctionDef,
        ast.arguments,
        ast.arg,
        ast.Assign,
        ast.Name,
        ast.Store,
        ast.Load,
        ast.Return,
        ast.If,
        ast.Compare,
        ast.BoolOp,
        ast.And,
        ast.Or,
        ast.UnaryOp,
        ast.Not,
        ast.Call,
        ast.Attribute,
        ast.Constant,
        ast.Dict,
        ast.Eq,
        ast.Is,
        ast.IsNot,
    )
    for item in ast.walk(node):
        if not isinstance(item, allowed):
            raise AssertionError("纯函数包含未允许节点: %s" % type(item).__name__)
        if isinstance(item, ast.Name) and item.id.startswith("__"):
            raise AssertionError("纯函数包含未允许名称: " + item.id)
        if isinstance(item, ast.Attribute):
            if item.attr != "get" or not isinstance(item.value, ast.Name):
                raise AssertionError("纯函数包含未允许属性访问: " + item.attr)
        if isinstance(item, ast.Call):
            if isinstance(item.func, ast.Attribute):
                if item.func.attr != "get" or not isinstance(item.func.value, ast.Name):
                    raise AssertionError("纯函数包含未允许方法调用")
            elif isinstance(item.func, ast.Name):
                if item.func.id != "isinstance":
                    raise AssertionError("纯函数包含未允许函数调用: " + item.func.id)
            else:
                raise AssertionError("纯函数包含未允许调用目标")
            if item.keywords:
                raise AssertionError("纯函数包含未允许关键字参数")


def extract_safe_pure(tree, const_names, func_names):
    constants = extract_constants(tree, const_names)
    body = []
    seen_constants = set()
    seen_functions = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in const_names:
                    body.append(node)
                    seen_constants.add(target.id)
        elif isinstance(node, ast.FunctionDef) and node.name in func_names:
            clean = copy.deepcopy(node)
            clean.returns = None
            all_args = [
                *clean.args.posonlyargs,
                *clean.args.args,
                *clean.args.kwonlyargs,
            ]
            for arg in all_args:
                arg.annotation = None
            validate_pure_function(clean)
            body.append(clean)
            seen_functions.add(node.name)
    if seen_constants != set(const_names) or seen_functions != set(func_names):
        raise AssertionError("安全纯函数或常量提取不完整")
    module = ast.Module(body=body, type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {"__builtins__": {"isinstance": isinstance, "dict": dict}}
    exec(compile(module, "<safe-pure-ast>", "exec"), namespace)
    return constants, namespace


def find_filter_method(tree, name):
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Filter":
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name:
                    return item
    raise AssertionError("未找到 Filter.%s" % name)


class TrafficTests(unittest.TestCase):
    def test_all_scenes_and_template(self):
        data, errs = traffic.validate(make_rows())
        self.assertEqual(errs, [])
        self.assertEqual(traffic.structure_errors(data), [])
        for scene in traffic.SCENES:
            self.assertEqual([r["run"] for r in data[scene]], [1, 2, 3])

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            traffic.emit_template()
        lines = output.getvalue().splitlines()
        self.assertEqual(lines[0], ",".join(traffic.COLS))
        self.assertEqual(len(lines), 1 + len(traffic.SCENES) * 3)

    def test_missing_run_and_scene(self):
        rows = [
            (n, row) for n, row in make_rows()
            if not (row["scene"] == "cold" and row["run"] == "2")
        ]
        data, errs = traffic.validate(rows)
        self.assertEqual(errs, [])
        structure = traffic.structure_errors(data)
        self.assertIn("场景 cold 缺少 run=2", structure)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx:
            traffic.check_structure(data)
        self.assertEqual(ctx.exception.code, "结构校验失败")
        self.assertIn("缺少 run=2", stderr.getvalue())

        rows = [(n, row) for n, row in make_rows() if row["scene"] != "history"]
        data, errs = traffic.validate(rows)
        self.assertEqual(errs, [])
        self.assertIn("场景 history 缺少 run=1,2,3", traffic.structure_errors(data))

    def test_duplicate_run(self):
        rows = make_rows() + [(100, make_row("cold", 2))]
        data, errs = traffic.validate(rows)
        self.assertEqual(errs, [])
        self.assertEqual(len(data["cold"]), 4)
        structure = traffic.structure_errors(data)
        self.assertIn("场景 cold 存在重复 run=2", structure)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx:
            traffic.check_structure(data)
        self.assertEqual(ctx.exception.code, "结构校验失败")
        self.assertIn("重复 run=2", stderr.getvalue())

    def test_each_metric_validation(self):
        base = make_row("cold", 1)
        cases = [
            ("scene", "", "未知场景"),
            ("run", "", "run 缺失"),
            ("run", "0", "run 应为 1-3"),
            ("run", "4", "run 应为 1-3"),
            ("run", "abc", "run 应为 1-3"),
            ("start", "", "start/end 缺失"),
            ("end", "", "start/end 缺失"),
            ("layer", "", "layer 缺失"),
            ("compression", "", "compression 缺失"),
            ("up_bytes", "", "up_bytes 应为非负整数"),
            ("up_bytes", "-1", "up_bytes 应为非负整数"),
            ("up_bytes", "1.5", "up_bytes 应为非负整数"),
            ("up_bytes", "abc", "up_bytes 应为非负整数"),
            ("down_bytes", "", "down_bytes 应为非负整数"),
            ("down_bytes", "-1", "down_bytes 应为非负整数"),
            ("down_bytes", "1.5", "down_bytes 应为非负整数"),
            ("down_bytes", "abc", "down_bytes 应为非负整数"),
        ]
        for field, value, expected in cases:
            with self.subTest(field=field, value=value):
                row = dict(base)
                row[field] = value
                data, errs = traffic.validate([(2, row)])
                self.assertEqual(data, {})
                self.assertIn(expected, "\n".join(errs))

        text_base = make_row("text", 1)
        for value in ("", "0", "-1", "abc"):
            with self.subTest(text_chars=value):
                row = dict(text_base)
                row["chars"] = value
                _, errs = traffic.validate([(2, row)])
                self.assertIn("text 的 chars 必须为正整数", "\n".join(errs))

        for value in ("-1", "abc", "1.5"):
            with self.subTest(non_text_chars=value):
                row = make_row("cold", 1, chars=value)
                _, errs = traffic.validate([(2, row)])
                self.assertIn("chars 应为非负整数", "\n".join(errs))
        _, errs = traffic.validate([(2, make_row("cold", 1, chars=""))])
        self.assertEqual(errs, [])

        extra = dict(base)
        extra[None] = ["unexpected"]
        _, errs = traffic.validate([(2, extra)])
        self.assertIn("列数超过表头", "\n".join(errs))

        for field in (
            "scene", "run", "start", "end", "layer", "compression", "up_bytes", "down_bytes",
        ):
            with self.subTest(missing_field=field):
                row = dict(base)
                row.pop(field)
                data, errs = traffic.validate([(2, row)])
                self.assertEqual(data, {})
                self.assertTrue(errs)

        for field, expected in (
            ("run", "run 缺失"),
            ("start", "start/end 缺失"),
            ("layer", "layer 缺失"),
            ("compression", "compression 缺失"),
            ("up_bytes", "up_bytes 应为非负整数"),
            ("down_bytes", "down_bytes 应为非负整数"),
        ):
            with self.subTest(blank_field=field):
                row = dict(base)
                row[field] = "   "
                data, errs = traffic.validate([(2, row)])
                self.assertEqual(data, {})
                self.assertIn(expected, "\n".join(errs))

    def test_layer_and_compression_consistency(self):
        rows = make_rows()
        rows[0][1]["layer"] = "client"
        data, errs = traffic.validate(rows)
        self.assertEqual(errs, [])
        self.assertIn("layer 应全场一致", traffic.structure_errors(data))

        rows = make_rows()
        rows[0][1]["compression"] = "none"
        data, errs = traffic.validate(rows)
        self.assertEqual(errs, [])
        self.assertIn("compression 应全场一致", traffic.structure_errors(data))

    def test_metrics_and_per_round_threshold(self):
        rows = make_rows()
        values = {
            1: ("150000", "120000"),
            2: ("131072", "131072"),
            3: ("100", "200"),
        }
        for _, row in rows:
            if row["scene"] == "text":
                up, down = values[int(row["run"])]
                row["up_bytes"], row["down_bytes"] = up, down
        data, errs = traffic.validate(rows)
        self.assertEqual(errs, [])
        self.assertEqual(traffic.structure_errors(data), [])
        self.assertEqual(
            traffic.summarize_scene(data["text"]),
            [131072, 150000, 120000, 131072, 262144, 270000],
        )
        self.assertEqual(
            traffic.summarize_scene(data["warm"]),
            [1000, 1000, 2000, 2000, 3000, 3000],
        )

        boundary_cases = (
            (0, 0, False),
            (262144, 0, False),
            (262145, 0, True),
            (0, 262144, False),
            (0, 262145, True),
            (131072, 131072, False),
            (131073, 131072, True),
            (131072, 131073, True),
        )
        for up, down, expected in boundary_cases:
            with self.subTest(up=up, down=down):
                self.assertIs(traffic.text_over_budget(up, down), expected)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            traffic.report(data)
        report = output.getvalue()
        self.assertIn("|text|131072|150000|120000|131072|262144|270000|", report)
        self.assertIn("|warm|1000|1000|2000|2000|3000|3000|", report)
        text_lines = {}
        for line in report.splitlines():
            match = re.match(r"- 第(\d)次文字测试", line)
            if match:
                text_lines[match.group(1)] = line
        self.assertEqual(set(text_lines), {"1", "2", "3"})
        self.assertIn("合计 270000 字节", text_lines["1"])
        self.assertIn("超过 256 KiB", text_lines["1"])
        self.assertIn("合计 262144 字节", text_lines["2"])
        self.assertNotIn("超过 256 KiB", text_lines["2"])
        self.assertIn("合计 300 字节", text_lines["3"])
        self.assertNotIn("超过 256 KiB", text_lines["3"])

    def test_threshold_is_per_round_not_aggregate(self):
        rows = make_rows()
        for _, row in rows:
            if row["scene"] == "text":
                row["up_bytes"], row["down_bytes"] = "100000", "100000"
        data, errs = traffic.validate(rows)
        self.assertEqual(errs, [])
        self.assertEqual(traffic.structure_errors(data), [])

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            traffic.report(data)
        report = output.getvalue()
        self.assertNotIn("超过 256 KiB", report)
        for run in (1, 2, 3):
            self.assertIn("第%d次文字测试生成 1000 字，合计 200000 字节" % run, report)
        self.assertGreater(
            sum(row["up"] + row["down"] for row in data["text"]),
            traffic.KIB,
        )


class SampleTests(unittest.TestCase):
    def test_png_pdf_headers(self):
        png = (SAMPLES / "card.png").read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        width = int.from_bytes(png[16:20], "big")
        height = int.from_bytes(png[20:24], "big")
        self.assertEqual((width, height), (480, 480))

        pdf = (SAMPLES / "sheet.pdf").read_bytes()
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertIn(b"%%EOF", pdf[-32:])

    def test_one_mib_text(self):
        data = (SAMPLES / "one-mib.txt").read_bytes()
        self.assertEqual(len(data), 1024 * 1024)
        line = b"0123456789" * 6 + b"abc" + b"\n"
        self.assertEqual(len(line), 64)
        self.assertEqual(data, line * (1024 * 1024 // 64))

    def test_synthetic_expected_values(self):
        expected = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))
        self.assertEqual(set(expected), {"card_number", "sheet_number", "memory_preference"})
        self.assertRegex(expected["card_number"], r"^[1-9]\d{5}$")
        self.assertRegex(expected["sheet_number"], r"^[1-9]\d{5}$")
        self.assertNotEqual(expected["card_number"], expected["sheet_number"])
        self.assertRegex(expected["memory_preference"], r"^我喜欢的测试花名是薄荷[0-9a-f]{8}$")

        conversations_text = (SAMPLES / "conversations.json").read_text(encoding="utf-8")
        self.assertNotIn(expected["card_number"], conversations_text)
        self.assertNotIn(expected["sheet_number"], conversations_text)

    def test_conversation_branches_and_image_only(self):
        conversations = json.loads((SAMPLES / "conversations.json").read_text(encoding="utf-8"))
        self.assertEqual(len(conversations), 2)
        branch, image_only = conversations
        self.assertEqual(branch["title"], "周末出行建议（合成）")
        mapping = branch["mapping"]
        self.assertEqual(len(mapping), 4)
        root_id = next(nid for nid, node in mapping.items() if node["parent"] is None)
        user_id = mapping[root_id]["children"][0]
        user_node = mapping[user_id]
        self.assertIsNone(mapping[root_id]["message"])
        self.assertEqual(user_node["message"]["author"]["role"], "user")
        self.assertIn("周末想带家人去公园走走", user_node["message"]["content"]["parts"][0])
        self.assertEqual(len(user_node["children"]), 2)

        assistant_ids = user_node["children"]
        texts = []
        for assistant_id in assistant_ids:
            node = mapping[assistant_id]
            message = node["message"]
            self.assertEqual(node["parent"], user_id)
            self.assertEqual(message["author"]["role"], "assistant")
            self.assertEqual(message["status"], "finished_successfully")
            texts.append(message["content"]["parts"][0])
        self.assertTrue(any(text.startswith("建议一") for text in texts))
        self.assertTrue(any(text.startswith("建议二") for text in texts))
        self.assertEqual(branch["current_node"], assistant_ids[-1])
        self.assertIn(branch["current_node"], mapping)

        self.assertEqual(image_only["title"], "纯图片消息（合成）")
        image_mapping = image_only["mapping"]
        image_node = image_mapping[image_only["current_node"]]
        content = image_node["message"]["content"]
        self.assertEqual(content["content_type"], "multimodal_text")
        self.assertEqual(len(content["parts"]), 1)
        self.assertEqual(content["parts"][0]["content_type"], "image_asset_pointer")
        self.assertEqual(image_node["children"], [])

    def test_samples_script_uses_76px_default_font(self):
        tree = parse_python(SCRIPTS / "samples.py")
        functions = {
            node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("scaled_text_image", functions)
        func = functions["scaled_text_image"]
        self.assertEqual([arg.arg for arg in func.args.args], ["text", "scale"])
        self.assertEqual(ast.literal_eval(func.args.defaults[-1]), 8)

        load_defaults = [
            node for node in ast.walk(func)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "load_default"
        ]
        self.assertEqual(len(load_defaults), 1)
        size_kwargs = [
            kw.value.value for kw in load_defaults[0].keywords
            if kw.arg == "size" and isinstance(kw.value, ast.Constant)
        ]
        self.assertEqual(size_kwargs, [76])
        attrs = {
            node.attr for node in ast.walk(func)
            if isinstance(node, ast.Attribute)
        }
        self.assertNotIn("resize", attrs)
        self.assertNotIn("NEAREST", attrs)

        constants = {
            node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        for filename in ("card.png", "sheet.pdf", "one-mib.txt", "conversations.json", "expected.json"):
            self.assertIn(filename, constants)


class ConnectorStaticTests(unittest.TestCase):
    def setUp(self):
        self.connector_path = VENDOR / "openwebui_chatgpt_connect.py"
        self.history_path = VENDOR / "chatgpt_responses_history.py"
        self.connector_tree = parse_python(self.connector_path)
        self.history_tree = parse_python(self.history_path)

    def test_fixed_vendor_digests(self):
        sums = {}
        for line in (VENDOR / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            if line.strip():
                digest, relpath = line.split(None, 1)
                sums[relpath.strip()] = digest
        self.assertEqual(sums, VENDOR_SHA256)
        for relpath, expected in VENDOR_SHA256.items():
            actual = hashlib.sha256((ROOT / relpath).read_bytes()).hexdigest()
            self.assertEqual(actual, expected, relpath)

    def test_filter_gating_ast(self):
        inlet = find_filter_method(self.history_tree, "inlet")
        first = inlet.body[0]
        self.assertIsInstance(first, ast.If)
        self.assertIsInstance(first.test, ast.UnaryOp)
        self.assertIsInstance(first.test.op, ast.Not)
        gate_call = first.test.operand
        self.assertIsInstance(gate_call, ast.Call)
        self.assertEqual(ast.unparse(gate_call.func), "chatgpt_model")
        self.assertEqual([ast.unparse(arg) for arg in gate_call.args], ["__model__"])
        self.assertTrue(returns_named(first.body, "body"))

        upload_gate = any(
            isinstance(node, ast.If)
            and returns_named(node.body, "body")
            and any(isinstance(n, ast.Name) and n.id == "web_search" for n in ast.walk(node.test))
            and any(
                isinstance(n, ast.Name) and n.id == "chat_upload"
                for n in ast.walk(node.test)
            )
            and any(
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name)
                and n.func.id == "any"
                for n in ast.walk(node.test)
            )
            for node in ast.walk(inlet)
        )
        self.assertTrue(upload_gate)

        for method_name, return_name in (("request", "body"), ("stream", "event")):
            with self.subTest(method=method_name):
                method = find_filter_method(self.history_tree, method_name)
                assign = method.body[0]
                self.assertIsInstance(assign, ast.Assign)
                self.assertEqual(ast.unparse(assign.targets[0]), "model_id")
                self.assertIsInstance(assign.value, ast.Call)
                self.assertEqual(ast.unparse(assign.value.func), "chatgpt_model")
                self.assertEqual([ast.unparse(arg) for arg in assign.value.args], ["__model__"])
                guard = method.body[1]
                self.assertIsInstance(guard, ast.If)
                self.assertIsInstance(guard.test, ast.UnaryOp)
                self.assertIsInstance(guard.test.op, ast.Not)
                self.assertEqual(ast.unparse(guard.test.operand), "model_id")
                self.assertTrue(returns_named(guard.body, return_name))

    def test_filter_gating_pure_functions(self):
        constants, namespace = extract_safe_pure(
            self.history_tree,
            {"SOURCE", "REASONING_FORMAT"},
            {"chatgpt_model", "chat_upload"},
        )
        self.assertEqual(constants["SOURCE"], "chatgpt-connect")
        self.assertEqual(constants["REASONING_FORMAT"], "openai-responses-v1")
        chatgpt_model = namespace["chatgpt_model"]
        chat_upload = namespace["chat_upload"]

        self.assertEqual(
            chatgpt_model({"id": "ChatGPT/gpt-4o", "openai": {"source": "chatgpt-connect", "id": "gpt-4o"}}),
            "gpt-4o",
        )
        self.assertEqual(
            chatgpt_model({"id": "ChatGPT/gpt-4o", "openai": {"source": "chatgpt-connect"}}),
            "ChatGPT/gpt-4o",
        )
        self.assertIsNone(chatgpt_model({"id": "ChatGPT/gpt-4o", "openai": {"source": "other"}}))
        self.assertIsNone(chatgpt_model({"id": "ChatGPT/gpt-4o"}))
        self.assertIsNone(chatgpt_model({"id": "codex/gpt-5.2", "openai": {"source": "codex", "id": "codex"}}))

        self.assertTrue(chat_upload({"type": "file", "file": {"id": "f1"}}))
        self.assertFalse(chat_upload({"type": "file", "file": {"id": "f1"}, "legacy": True}))
        self.assertFalse(chat_upload({"type": "image", "file": {"id": "f1"}}))
        self.assertFalse(chat_upload({"type": "file", "file": "not-a-dict"}))

    def test_error_classification_constants_and_fallback(self):
        constants = extract_constants(
            self.connector_tree,
            {"ERROR_STATUS", "TERMINAL_REFRESH_ERRORS", "MAX_FILE_BYTES", "FILE_LIMIT_ERROR"},
        )
        self.assertEqual(constants["ERROR_STATUS"], EXPECTED_ERROR_STATUS)
        self.assertEqual(constants["TERMINAL_REFRESH_ERRORS"], EXPECTED_TERMINAL_REFRESH_ERRORS)
        self.assertEqual(constants["MAX_FILE_BYTES"], 50_000_000)
        self.assertEqual(constants["FILE_LIMIT_ERROR"], "File inputs exceed the 50 MB request limit.")

        fallback_502 = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "ERROR_STATUS"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == 502
            for node in ast.walk(self.connector_tree)
        )
        self.assertTrue(fallback_502)

    def test_connector_not_imported(self):
        self.assertNotIn("openwebui_chatgpt_connect", sys.modules)
        self.assertNotIn("chatgpt_responses_history", sys.modules)


if __name__ == "__main__":
    unittest.main(verbosity=2)