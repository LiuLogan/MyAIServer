r"""Offline static UI assertions for the OwuMobile thin shell.

覆盖 OWU-001～014 的纯静态口径：关键控件/文案存在、负面装饰与低频设置不出现、
无外链、关键 API 调用与本地记忆键存在。不启动服务、不访问网络。

Run from ``shell/``:
    ..\.local\shell-venv\Scripts\python.exe -m unittest discover -s tests -v
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"


class StaticUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.js = (STATIC / "app.js").read_text(encoding="utf-8")
        cls.css = (STATIC / "style.css").read_text(encoding="utf-8")

    # 既有 T-002 钩子必须保留（回归保护）
    def test_html_keeps_existing_hooks(self) -> None:
        self.assertIn("OwuMobile", self.html)
        self.assertIn('id="chat-view"', self.html)
        self.assertIn('id="message-list"', self.html)
        self.assertIn("返回列表", self.html)

    def test_html_has_all_view_controls(self) -> None:
        required = [
            'id="model-select"',
            'id="reasoning-select"',
            'id="message-input"',
            'id="send"',
            'id="upload-btn"',
            'id="file-input"',
            'id="attachment-chips"',
            'id="stop-gen"',
            'id="codex-targets"',
            'id="codex-workdir"',
            'id="codex-prompt"',
            'id="codex-create"',
            'id="codex-session-list"',
            'id="status-items"',
            'id="status-summary"',
            'id="status-refresh"',
            'id="status-report"',
            'id="settings-list"',
            'id="quota-primary-label"',
            'id="quota-secondary-label"',
            'id="quota-pop"',
        ]
        for needle in required:
            self.assertIn(needle, self.html, f"缺少控件 {needle}")

    def test_html_no_greeting_or_feedback_decor(self) -> None:
        for needle in ["点赞", "点踩", "欢迎", "问候", "建议卡"]:
            self.assertNotIn(needle, self.html, f"出现装饰文案：{needle}")
        self.assertNotIn('type="search"', self.html)

    def test_html_no_low_frequency_settings(self) -> None:
        removed = [
            "齿轮", "设为默认", "工作空间", "资源库", "日历", "自动化",
            "试验场", "侧边栏", "用户管理", "键盘", "语音", "个人资料",
            "桌面通知", "无障碍", "震动", "新功能介绍", "更新通知",
        ]
        for needle in removed:
            self.assertNotIn(needle, self.html, f"出现低频设置项：{needle}")

    def test_no_external_urls(self) -> None:
        for name, text in (("index.html", self.html), ("app.js", self.js), ("style.css", self.css)):
            self.assertNotRegex(text, r"https?://", f"{name} 出现外链")

    def test_js_core_routing_and_api_calls(self) -> None:
        for needle in [
            "AbortController",
            "detailSeq",
            "/api/me",
            "/api/${action}",
            "/api/logout",
            "/api/chats/",
            "/api/chats",
            "getReader",
            "data: ",
            "hashchange",
            "#chat=",
            "#codex",
            "#status",
            "#settings",
        ]:
            self.assertIn(needle, self.js, f"app.js 缺少 {needle}")

    def test_js_model_reasoning_and_quota(self) -> None:
        for needle in [
            "/api/models",
            "reasoning_level",
            "reasoning_levels",
            "default_reasoning_level",
            "owu.reasoning.",
            "/api/quota",
            "remaining_percent",
            "ok === false",
        ]:
            self.assertIn(needle, self.js, f"app.js 缺少 {needle}")

    def test_js_codex_status_file_flows(self) -> None:
        for needle in [
            "/api/codex/targets",
            "/api/codex/sessions",
            "/api/status",
            "/api/status/check",
            "/api/status/report",
            "/api/status/logs/",
            "/api/files",
            "/stop",
        ]:
            self.assertIn(needle, self.js, f"app.js 缺少 {needle}")

    def test_js_message_edit_delete_wired(self) -> None:
        for needle in [
            "DELETE",
            "messages/${encodeURIComponent(message.id)}",
            "startEdit",
            "startDelete",
            "消息内容不能为空",
        ]:
            self.assertIn(needle, self.js, f"app.js 缺少 {needle}")
        for stale in ["编辑消息待后端接口支持", "删除消息待后端接口支持"]:
            self.assertNotIn(stale, self.js, f"旧占位文案未移除：{stale}")

    def test_js_no_credential_storage(self) -> None:
        # 前端 localStorage 只允许保存模型偏好，不落密码/token/cookie。
        for match in re.finditer(r"localStorage\.setItem\(([^,)]+)", self.js):
            key = match.group(1).strip().strip('"').strip("'").strip("`")
            self.assertTrue(
                key.startswith("owu."), f"localStorage 出现非偏好键：{key}"
            )
        for needle in ["password", "token", "cookie", "authorization"]:
            self.assertNotIn(f'localStorage.setItem("{needle}"', self.js)

    def test_js_no_feedback_buttons(self) -> None:
        self.assertNotIn("点赞", self.js)
        self.assertNotIn("点踩", self.js)

    def test_css_no_external_assets(self) -> None:
        self.assertNotRegex(self.css, r"url\(\s*https?://")


if __name__ == "__main__":
    unittest.main()
