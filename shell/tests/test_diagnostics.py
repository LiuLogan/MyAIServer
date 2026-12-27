"""OWU-014 diagnostics tests.

All faults are injected through fake HTTP / command runners and a temporary
data dir. No production container is stopped, no disk is filled for real,
no OAuth token is revoked, and no third-party account is touched.

Run from ``shell/``:
    python -m unittest tests.test_diagnostics -v
"""

from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlparse

import aiohttp

from owu_shell import diagnostics
from owu_shell.diagnostics import (
    PROBE_IDS,
    ProbeContext,
    collect_status,
    export_report,
    get_component_logs,
    redact,
)
from owu_shell.logutil import DiagnosticsLogger


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def _jwt(exp: float) -> str:
    return f"{_b64({'alg': 'HS256'})}.{_b64({'exp': exp})}.sig"


def ps_json(terminal_state: str = "running", webui_state: str = "running") -> str:
    return "\n".join([
        json.dumps({"Service": "terminal", "State": terminal_state,
                    "Status": "Up 1 minute", "Name": "owu_mobile-terminal-1"}),
        json.dumps({"Service": "webui", "State": webui_state,
                    "Status": "Up 1 minute (healthy)", "Name": "owu_mobile-webui-1"}),
    ])


def inspect_json() -> str:
    return json.dumps([{
        "HostConfig": {
            "SecurityOpt": ["seccomp=/opt/owu-mobile/seccomp/terminal.json"],
            "CapDrop": ["ALL"],
            "ReadonlyRootfs": True,
        }
    }])


class FakeDeps:
    def __init__(self, tmp: str):
        self.tmp = Path(tmp)
        self.responses: dict[tuple[str, str], tuple[int, object]] = {}
        self.errors: dict[tuple[str, str], Exception] = {}
        self.cmds: dict[str, tuple[int, str, str]] = {}
        self.cmd_log: list[str] = []
        self.files: dict[str, str] = {}
        self.ports = {("127.0.0.1", 18080): True, ("127.0.0.1", 18081): True}
        self.disk = (30 * 1073741824, 346 * 1073741824, 316 * 1073741824)

    async def http(self, method, url, headers=None, json_body=None, timeout=3.0):
        path = urlparse(url).path
        key = (method.upper(), path)
        if key in self.errors:
            raise self.errors[key]
        return self.responses.get(key, (503, {"detail": "missing"}))

    async def run(self, cmd, timeout=5.0):
        joined = " ".join(cmd)
        self.cmd_log.append(joined)
        for marker, res in self.cmds.items():
            if marker in joined:
                return res
        return 1, "", "no fake result"

    def read(self, path: str) -> str:
        return self.files[path]

    def exists(self, path: str) -> bool:
        return path in self.files

    async def port(self, host: str, port: int) -> bool:
        return self.ports.get((host, port), False)

    def disk_usage(self, path: str):
        return self.disk


def base_responses(fake: FakeDeps, *, connected: bool = True, models: int = 1,
                  configured: bool = True) -> None:
    fake.responses[("GET", "/health")] = (200, {"status": True})
    fake.responses[("POST", "/api/v1/auths/signin")] = (200, {"token": "admin-token-xyz"})
    fake.responses[("GET", "/siwc/admin/status")] = (200, {"connected": connected})
    fake.responses[("GET", "/siwc/admin/models")] = (
        200, {"models": [{"id": "gpt-x", "enabled": True}] * models}
    )
    fake.responses[("GET", "/__owu_remote/healthz")] = (200, {"configured": configured})
    fake.responses[("GET", "/api/v1/configs/machines")] = (
        200, {"MACHINE_CONNECTIONS": [{"id": "owu-terminal", "enabled": True}]}
    )
    fake.responses[("GET", "/backend-api/wham/usage")] = (200, {"rate_limit": {}})


def _valid_auth_json() -> str:
    return json.dumps({"tokens": {"access_token": _jwt(time.time() + 3600),
                                  "refresh_token": "rt-valid"}})


def base_cmds(fake: FakeDeps, *, terminal_state: str = "running",
              auth_json: str | None = None, terminal_code: str = "200") -> None:
    fake.cmds["true"] = (0, "ok", "")
    fake.cmds["docker info"] = (0, "Client: Docker Engine", "")
    fake.cmds["ps --format json"] = (0, ps_json(terminal_state), "")
    fake.cmds["codex --version"] = (0, "codex-cli 0.179.0", "")
    fake.cmds["cat /run/secrets/terminal"] = (0, terminal_code, "")
    fake.cmds["docker inspect"] = (0, inspect_json(), "")
    auth_path = str(fake.tmp / "auth.json")
    fake.files[auth_path] = auth_json if auth_json is not None else _valid_auth_json()


def make_ctx(fake: FakeDeps, **overrides) -> ProbeContext:
    ctx = ProbeContext(
        data_dir=fake.tmp,
        webui_url="http://127.0.0.1:18080",
        remote_url="http://127.0.0.1:18443",
        admin_email="<your-native-admin-email>",
        admin_password="admin-pw-secret",
        codex_auth_path=str(fake.tmp / "auth.json"),
        http_call=fake.http,
        run_cmd=fake.run,
        read_file=fake.read,
        exists=fake.exists,
        port_listening=fake.port,
        disk_usage=fake.disk_usage,
    )
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx


def _item(status: dict, probe_id: str) -> dict:
    return next(i for i in status["items"] if i["id"] == probe_id)


REQUIRED_FIELDS = ("message", "impact", "fix", "verify", "log_file")


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeDeps(self.tmp.name)
        diagnostics._CACHE["status"] = None
        diagnostics._CACHE["at"] = None

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def _collect(self, fake: FakeDeps, **overrides) -> dict:
        return await collect_status(make_ctx(fake, **overrides), force=True)

    # ---- happy path ------------------------------------------------------- #

    async def test_all_ok_path_and_required_fields(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        status = await self._collect(self.fake)

        self.assertEqual(status["overall"], "ok")
        self.assertTrue(status["summary"].startswith("全部正常"), status["summary"])
        self.assertEqual([i["id"] for i in status["items"]], PROBE_IDS)
        for item in status["items"]:
            for field in REQUIRED_FIELDS:
                self.assertIsInstance(item[field], str)
                self.assertTrue(item[field].strip(), f"{item['id']} 缺 {field}")
            self.assertIn(item["status"], ("ok", "warn", "error", "disabled"))

    async def test_every_probe_reported(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        ids = {i["id"] for i in status["items"]}
        self.assertEqual(ids, set(PROBE_IDS))

    # ---- injected faults -------------------------------------------------- #

    async def test_terminal_stopped_is_error(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake, terminal_state="exited")
        status = await self._collect(self.fake)
        term = _item(status, "terminal")
        self.assertEqual(term["status"], "error")
        self.assertEqual(term["code"], "CONTAINER_NOT_RUNNING")
        self.assertTrue(term["impact"])
        self.assertTrue(term["fix"])
        self.assertTrue(term["verify"])

    async def test_wrong_terminal_key_is_credential_error(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake, terminal_code="401")
        status = await self._collect(self.fake)
        item = _item(status, "terminal_auth")
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["code"], "AUTH_CREDENTIAL_INVALID")

    async def test_oauth_not_authorized_is_warn(self) -> None:
        base_responses(self.fake, connected=False)
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        item = _item(status, "chatgpt_connect")
        self.assertEqual(item["status"], "warn")
        self.assertEqual(item["code"], "CONNECTOR_NOT_AUTHORIZED")

    async def test_admin_wrong_password_is_error(self) -> None:
        self.fake.responses[("POST", "/api/v1/auths/signin")] = (401, {"detail": "bad"})
        base_responses(self.fake)
        # reset signin after base_responses overwrote it
        self.fake.responses[("POST", "/api/v1/auths/signin")] = (401, {"detail": "bad"})
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        item = _item(status, "webui_auth")
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["code"], "AUTH_CREDENTIAL_INVALID")

    async def test_no_models_is_warn(self) -> None:
        base_responses(self.fake, models=0)
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        item = _item(status, "models")
        self.assertEqual(item["status"], "warn")
        self.assertEqual(item["code"], "MODEL_NOT_CONFIGURED")

    async def test_docker_down_is_error(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        self.fake.cmds["docker info"] = (1, "", "Cannot connect to the Docker daemon")
        status = await self._collect(self.fake)
        item = _item(status, "docker")
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["code"], "DOCKER_DAEMON_DOWN")

    async def test_disk_low_and_critical(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        self.fake.disk = (3 * 1073741824, 346 * 1073741824, 343 * 1073741824)
        status = await self._collect(self.fake)
        self.assertEqual(_item(status, "disk")["code"], "DISK_LOW")

        self.fake.disk = (1 * 1073741824, 346 * 1073741824, 345 * 1073741824)
        status = await self._collect(self.fake)
        self.assertEqual(_item(status, "disk")["code"], "DISK_CRITICAL")
        self.assertEqual(_item(status, "disk")["status"], "error")

    async def test_port_not_listening_is_warn(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        self.fake.ports[("127.0.0.1", 18081)] = False
        status = await self._collect(self.fake)
        item = _item(status, "ports")
        self.assertEqual(item["status"], "warn")
        self.assertEqual(item["code"], "PORT_NOT_LISTENING")

    async def test_webui_unreachable_is_error(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        self.fake.errors[("GET", "/health")] = aiohttp.ClientError("boom")
        status = await self._collect(self.fake)
        item = _item(status, "webui")
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["code"], "UPSTREAM_UNREACHABLE")

    async def test_cloud_node_disabled_not_red(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        targets = _item(status, "codex_targets")["details"]["targets"]
        cloud = next(t for t in targets if t["id"] == "cloud")
        self.assertFalse(cloud["configured"])
        self.assertFalse(cloud["online"])
        # local online keeps the item green; cloud being undeployed is disabled.
        self.assertEqual(_item(status, "codex_targets")["status"], "ok")

    async def test_running_container_health_down_is_not_online(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake, terminal_code="000")
        status = await self._collect(self.fake)
        item = _item(status, "codex_targets")
        local = next(t for t in item["details"]["targets"] if t["id"] == "local")
        self.assertFalse(local["online"])
        self.assertTrue(local["configured"])
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["code"], "TARGET_OFFLINE")

    async def test_running_health_up_but_not_logged_in_is_warn(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        self.fake.files.pop(str(self.fake.tmp / "auth.json"), None)
        status = await self._collect(self.fake)
        item = _item(status, "codex_targets")
        local = next(t for t in item["details"]["targets"] if t["id"] == "local")
        self.assertTrue(local["online"])
        self.assertFalse(local["codex_logged_in"])
        self.assertEqual(item["status"], "warn")
        self.assertEqual(item["code"], "AUTH_NOT_CONFIGURED")

    async def test_machine_not_registered_is_warn_not_red(self) -> None:
        base_responses(self.fake)
        self.fake.responses[("GET", "/api/v1/configs/machines")] = (
            200, {"MACHINE_CONNECTIONS": []}
        )
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        item = _item(status, "codex_targets")
        self.assertEqual(item["status"], "warn")
        self.assertEqual(item["code"], "MACHINE_NOT_REGISTERED")

    async def test_vault_unconfigured_is_disabled(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        item = _item(status, "vault")
        self.assertEqual(item["status"], "disabled")
        self.assertEqual(item["code"], "OPTIONAL_NOT_CONFIGURED")

    async def test_vault_corrupted_is_error(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        (self.fake.tmp / "vault.enc").write_bytes(b"garbage-bytes")
        (self.fake.tmp / "vault.meta").write_text('{"format_version": 1}')
        status = await self._collect(self.fake)
        item = _item(status, "vault")
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["code"], "VAULT_CORRUPT")

    async def test_expired_codex_token_is_error(self) -> None:
        expired = _jwt(time.time() - 3600)
        auth = json.dumps({"tokens": {"access_token": expired, "refresh_token": "rt-1"}})
        base_responses(self.fake)
        base_cmds(self.fake, auth_json=auth)
        status = await self._collect(self.fake)
        item = _item(status, "codex_login")
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["code"], "TOKEN_EXPIRED")

    async def test_missing_codex_login_is_warn(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        self.fake.files.pop(str(self.fake.tmp / "auth.json"), None)
        status = await self._collect(self.fake)
        item = _item(status, "codex_login")
        self.assertEqual(item["status"], "warn")
        self.assertEqual(item["code"], "AUTH_NOT_CONFIGURED")

    async def test_recovery_after_fault_without_restart(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake, terminal_state="exited")
        first = await self._collect(self.fake)
        self.assertEqual(_item(first, "terminal")["status"], "error")

        # fault heals: container back up; no service restart in this flow.
        self.fake.cmds["ps --format json"] = (0, ps_json("running"), "")
        second = await self._collect(self.fake)
        self.assertEqual(_item(second, "terminal")["status"], "ok")

    # ---- serialization / cache -------------------------------------------- #

    async def test_status_is_json_serializable(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        status = await self._collect(self.fake)
        text = json.dumps(status, ensure_ascii=False)
        self.assertIn("overall", text)

    async def test_short_cache_returns_same(self) -> None:
        base_responses(self.fake)
        base_cmds(self.fake)
        first = await collect_status(make_ctx(self.fake))
        second = await collect_status(make_ctx(self.fake))
        self.assertIs(first, second)

    # ---- redaction --------------------------------------------------------- #

    def test_redact_credential_samples(self) -> None:
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.sig"
        samples = [
            ("password=hunter2", "hunter2"),
            (f"Authorization: Bearer {jwt}", jwt),
            ('{"access_token":"eyJx.Yyy.zzz","refresh_token":"rt-123"}', "rt-123"),
            ("sk-abcDEF1234567890", "sk-abcDEF1234567890"),
            ("Cookie: session=xyz; token=abc", "session=xyz"),
            ("api_key=12345", "12345"),
            ("id_token=idt-789", "idt-789"),
            ("passwd=pw", "pw"),
            ("secret=top", "top"),
            ("key=abc123xyz", "abc123xyz"),
            ('{"key":"hv-999"}', "hv-999"),
        ]
        for raw, secret in samples:
            out = redact(raw)
            self.assertNotIn(secret, out, raw)
            self.assertIn("[REDACTED]", out)

    async def test_report_and_logs_contain_no_plaintext(self) -> None:
        jwt = _jwt(time.time() + 3600)
        auth = json.dumps({"tokens": {"access_token": jwt, "refresh_token": "rt-refresh-999"}})
        base_responses(self.fake)
        base_cmds(self.fake, auth_json=auth)
        status = await self._collect(self.fake)

        report = export_report(status)
        self.assertNotIn("admin-pw-secret", report)
        self.assertNotIn("admin-token-xyz", report)
        self.assertNotIn("rt-refresh-999", report)
        self.assertNotIn(jwt, report)

        dumped = json.dumps(status, ensure_ascii=False)
        self.assertNotIn("rt-refresh-999", dumped)

        logs = get_component_logs("codex_login", data_dir=self.fake.tmp)
        self.assertTrue(logs)
        for line in logs:
            self.assertNotIn("rt-refresh-999", line)
            self.assertNotIn(jwt, line)

    async def test_quota_keeps_no_token_value(self) -> None:
        jwt = _jwt(time.time() + 3600)
        auth = json.dumps({"tokens": {"access_token": jwt, "refresh_token": "rt-7"}})
        base_responses(self.fake)
        base_cmds(self.fake, auth_json=auth)
        status = await self._collect(self.fake)
        quota = _item(status, "quota")
        self.assertEqual(quota["status"], "ok")
        dumped = json.dumps(quota, ensure_ascii=False)
        self.assertNotIn(jwt, dumped)
        self.assertNotIn("rt-7", dumped)

    # ---- log rotation ------------------------------------------------------ #

    def test_log_rotation_and_size_cap(self) -> None:
        logger = DiagnosticsLogger(self.fake.tmp / "logs", "webui",
                                   max_bytes=2048, backup_count=2)
        for _ in range(300):
            logger.log("INFO", "diagnostic line with padding " + "x" * 80)
        logger.close()

        log_dir = self.fake.tmp / "logs"
        files = sorted(p.name for p in log_dir.iterdir())
        self.assertIn("webui.log", files)
        self.assertIn("webui.log.1", files)
        self.assertIn("webui.log.2", files)
        self.assertNotIn("webui.log.3", files)

        total = sum(p.stat().st_size for p in log_dir.iterdir())
        self.assertLess(total, 2048 * 3 + 4096)

    def test_log_line_fields_and_redaction(self) -> None:
        logger = DiagnosticsLogger(self.fake.tmp / "logs", "webui")
        logger.log("ERROR", "health check failed", code="CONTAINER_UNHEALTHY",
                   password="leak-pw", token="leak-token")
        logger.close()
        text = (self.fake.tmp / "logs" / "webui.log").read_text(encoding="utf-8")
        self.assertIn("CONTAINER_UNHEALTHY", text)
        self.assertIn("ERROR", text)
        self.assertNotIn("leak-pw", text)
        self.assertNotIn("leak-token", text)

    async def test_get_component_logs_unknown_component(self) -> None:
        logs = get_component_logs("nope", data_dir=self.fake.tmp)
        self.assertEqual(logs, [])


if __name__ == "__main__":
    unittest.main()
