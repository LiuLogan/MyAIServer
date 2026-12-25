"""Offline static-contract tests for the setup exit-code flow and install/uninstall
boundaries.

No script under test is executed: assertions read script text and check the
current implementation contract. Real install/uninstall/systemctl/tailscale
invocation is out of scope for these tests.
"""
import re
import unittest

from _ops_common import index_of, lines, read


PS1 = "scripts/remote.ps1"
CTL = "scripts/remote-ctl.sh"
SELFTEST_SH = "scripts/selftest.sh"
CHECK_UPSTREAM = "scripts/check-upstream.py"
INSTALL = "deploy/install.sh"
UNINSTALL = "deploy/uninstall.sh"
ADMIN_WRAPPER = "deploy/owu-remote-admin.sh"


class Ps1SetupExitCodeTests(unittest.TestCase):
    """remote.ps1 setup: 10/11 must map to the owner-wait state, not success/failure."""

    def setUp(self):
        self.text = read(PS1)
        self.lines = lines(PS1)

    def test_install_stage_nonzero_propagates(self):
        # [1/3] install: any non-zero rc exits with that rc, not swallowed to 0.
        i = index_of(self.lines, "$rc = Invoke-Ctl $installArgs")
        self.assertIn("if ($rc -ne 0) { exit $rc }", self.lines[i + 1])

    def test_tailscale_install_stage_nonzero_propagates(self):
        i = index_of(self.lines, "$rc = Invoke-Ctl @('tailscale-install')")
        self.assertIn("if ($rc -ne 0) { exit $rc }", self.lines[i + 1])

    def test_tailscale_up_code_10_is_wait_state_not_success(self):
        i = index_of(self.lines, "$rc = Invoke-Ctl @('tailscale-up'")
        self.assertIn("if ($rc -eq 10)", self.lines[i + 1])
        block = self.lines[i + 1 : i + 5]
        self.assertTrue(any("exit 10" in b for b in block), block)
        self.assertFalse(any("exit 0" in b for b in block), block)

    def test_funnel_up_code_10_or_11_is_wait_state(self):
        i = index_of(self.lines, "$rc = Invoke-Ctl $funnelArgs")
        self.assertIn("if ($rc -eq 10 -or $rc -eq 11)", self.lines[i + 1])
        block = self.lines[i + 1 : i + 5]
        self.assertTrue(any("exit $rc" in b for b in block), block)
        self.assertFalse(any("exit 0" in b for b in block), block)

    def test_wait_branch_exits_before_success_banner(self):
        # The enroll/next-step banner is only reachable after rc == 0.
        banner = index_of(self.lines, "=== 下一步")
        funnel_branch = index_of(self.lines, "if ($rc -eq 10 -or $rc -eq 11)")
        self.assertLess(funnel_branch, banner)
        # The funnel waiting branch exits before the banner line.
        self.assertTrue(any("exit $rc" in l for l in self.lines[funnel_branch:banner]))

    def test_10_from_tailscale_up_does_not_reach_funnel_stage(self):
        up = index_of(self.lines, "$rc = Invoke-Ctl @('tailscale-up'")
        funnel = index_of(self.lines, "$rc = Invoke-Ctl $funnelArgs")
        self.assertLess(up, funnel)
        block = self.lines[up:funnel]
        self.assertTrue(any("exit 10" in l for l in block))

    def test_purge_flags_map_to_admin_scripts(self):
        reset = index_of(self.lines, "'reset' {")
        reset_block = self.lines[reset : reset + 4]
        self.assertTrue(any("'--purge-credentials'" in l for l in reset_block))
        uninstall = index_of(self.lines, "'uninstall' {")
        uninstall_block = self.lines[uninstall : uninstall + 4]
        self.assertTrue(any("'--purge'" in l for l in uninstall_block))

    def test_port_and_ttl_validated_before_dispatch(self):
        self.assertIn("if ($Port -lt 1 -or $Port -gt 65535)", self.text)
        self.assertIn("if ($Ttl -lt 1)", self.text)

    def test_ps1_delegates_everything_to_wsl_no_direct_systemctl(self):
        self.assertNotIn("systemctl", self.text)
        self.assertNotIn("tailscale up", self.text)
        self.assertIn("wsl.exe", self.text)


class CtlShellExitCodeTests(unittest.TestCase):
    """remote-ctl.sh: 10/11 must not be swallowed; enroll/resettable guard rails."""

    def setUp(self):
        self.text = read(CTL)
        self.lines = lines(CTL)

    def test_dispatch_does_not_wrap_tailscale_or_funnel_in_true(self):
        for action in ("tailscale-up", "funnel-up"):
            line = next(l for l in self.lines if re.match(rf"\s*{re.escape(action)}\)", l))
            self.assertNotIn("|| true", line, line)

    def test_tailscale_up_returns_10_for_owner_action(self):
        self.assertGreaterEqual(self.text.count("return 10"), 2)
        self.assertIn("TAILSCALE_LOGIN_REQUIRED", self.text)

    def test_funnel_up_returns_11_for_console_approval(self):
        self.assertIn("return 11", self.text)
        self.assertIn("FUNNEL_APPROVAL_REQUIRED", self.text)

    def test_funnel_up_refuses_to_overwrite_conflict(self):
        self.assertIn("[ \"$routes\" != conflict ] || die", self.text)

    def test_enroll_intercepts_missing_admin_origin_and_non_tty(self):
        self.assertIn('[ -x "$ADMIN_BIN" ] || die', self.text)
        self.assertIn('[ -n "$origin" ] || die', self.text)
        self.assertIn('[ -t 2 ] || die', self.text)

    def test_enroll_token_goes_to_stderr_only(self):
        self.assertIn('"$ADMIN_BIN" enroll-token --ttl "$ttl" >&2', self.text)

    def test_reset_dispatch_passes_flags_through(self):
        self.assertIn('"$ADMIN_BIN" reset-all "$@"', self.text)

    def test_test_and_selftest_do_not_swallow_failure(self):
        test_line = next(l for l in self.lines if re.match(r"\s*test\)", l))
        self.assertNotIn("|| true", test_line)
        selftest_line = next(l for l in self.lines if re.match(r"\s*selftest\)", l))
        self.assertNotIn("|| true", selftest_line)

    def test_owner_url_hidden_when_not_interactive(self):
        self.assertIn("[ -t 2 ]", self.text)
        self.assertIn("已隐藏授权链接", self.text)


class SelftestScriptTests(unittest.TestCase):
    """selftest.sh: --offline exits before deployment drift/service checks."""

    def setUp(self):
        self.text = read(SELFTEST_SH)
        self.lines = lines(SELFTEST_SH)

    def test_offline_flag_parsed_upfront(self):
        self.assertIn("1:--offline) offline=true", self.text)

    def test_offline_exit_precedes_source_diff_check(self):
        offline_block = index_of(self.lines, 'if "$offline"')
        diff = index_of(self.lines, "diff -qr")
        self.assertLess(offline_block, diff)
        offline_section = self.lines[offline_block:diff]
        self.assertTrue(any("OFFLINE_SOURCE_OK" in l for l in offline_section))
        self.assertTrue(any("exit 0" in l for l in offline_section))

    def test_non_offline_diff_excludes_bytecode_and_checks_deployed_dir(self):
        diff_line = next(l for l in self.lines if "diff -qr" in l)
        self.assertIn("--exclude='__pycache__'", diff_line)
        self.assertIn("--exclude='*.pyc'", diff_line)
        self.assertIn('"$APP_DIR/owu_remote"', diff_line)

    def test_non_offline_still_checks_deployed_service_after_diff(self):
        diff = index_of(self.lines, "diff -qr")
        service = index_of(self.lines, "systemctl is-active owu-remote-gateway")
        self.assertLess(diff, service)


class CheckUpstreamScriptTests(unittest.TestCase):
    """check-upstream.py: existence, read-only posture, no secret output."""

    def test_file_exists(self):
        self.assertTrue((__import__("_ops_common").REMOTE_DIR / CHECK_UPSTREAM).is_file())

    def test_uses_temp_state_dir_not_production_paths(self):
        self.assertIn("TemporaryDirectory", self.text)
        self.assertNotIn("/etc/owu-remote", self.text)
        self.assertNotIn("/var/lib/owu-remote", self.text)

    def test_does_not_write_bytecode_or_log_secrets(self):
        self.assertIn("sys.dont_write_bytecode = True", self.text)
        self.assertIn("logging.disable(logging.CRITICAL)", self.text)
        # Output surface is PASS/FAIL status lines only.
        self.assertNotIn("print(token", self.text)
        self.assertNotIn("print(cookie", self.text)

    def setUp(self):
        self.text = read(CHECK_UPSTREAM)


class InstallScriptTests(unittest.TestCase):
    """install.sh: preserve existing RP id, no secret generation, idempotent staging."""

    def setUp(self):
        self.text = read(INSTALL)
        self.lines = lines(INSTALL)

    def test_existing_rp_id_is_preserved(self):
        self.assertIn('RP_ID="$(env_existing OWU_REMOTE_RP_ID)"', self.text)
        self.assertIn("OWU_REMOTE_RP_ID=$RP_ID", self.text)

    def test_script_generates_no_key_material(self):
        self.assertIsNone(re.search(r"openssl|secrets\.token|ssh-keygen|PRIVATE KEY", self.text))

    def test_staging_copies_python_sources_not_pycache(self):
        stage = next(l for l in self.lines if "install -m 0644" in l and "owu_remote/*.py" in l)
        self.assertIn("*.py", stage)
        self.assertNotIn("cp -r", self.text)
        self.assertNotIn("cp -a", self.text)
        self.assertNotIn("__pycache__", stage)

    def test_loopback_and_port_validation_before_write(self):
        self.assertIn("127\\.0\\.0\\.1|localhost|\\[::1\\]", self.text)
        self.assertIn("127\\.0\\.0\\.1|localhost", self.text)
        self.assertIn("gateway and upstream ports must differ", self.text)

    def test_public_origin_url_validated_before_write(self):
        self.assertIn("invalid --public-origin", self.text)
        self.assertNotIn("user:password@", self.text)

    def test_existing_env_values_are_reused_when_unset(self):
        self.assertIn('UPSTREAM="$(env_existing OWU_REMOTE_UPSTREAM)"', self.text)
        self.assertIn('LISTEN="$(env_existing OWU_REMOTE_LISTEN)"', self.text)
        self.assertIn("if [ ! -x \"$VENV_DIR/bin/python\" ]", self.text)

    def test_tuning_keys_preserved_but_rp_id_not_regenerated(self):
        preserve = next(l for l in self.lines if "RP_NAME" in l and "sed" in l)
        self.assertNotIn("RP_ID", preserve)

    def test_env_file_declares_no_secrets(self):
        self.assertIn("不含密钥/令牌", self.text)


class UninstallScriptTests(unittest.TestCase):
    """uninstall.sh: keep state by default; purge only deletes state/user/group."""

    def setUp(self):
        self.text = read(UNINSTALL)
        self.lines = lines(UNINSTALL)

    def test_purge_flag_defaults_off_and_unknown_arg_fails(self):
        self.assertIn("PURGE=0", self.text)
        self.assertIn("--purge) PURGE=1", self.text)
        self.assertIn("exit 2", self.text)

    def test_state_dir_removed_under_purge_only(self):
        purge_block_start = index_of(self.lines, 'if [ "$PURGE" = 1 ]')
        purge_section = self.lines[purge_block_start:]
        self.assertTrue(any("/var/lib/owu-remote" in l for l in purge_section))
        state_line = index_of(self.lines, "rm -rf /var/lib/owu-remote")
        self.assertGreater(state_line, purge_block_start)
        self.assertTrue(any("userdel owu-remote" in l for l in purge_section))
        self.assertTrue(any("groupdel owu-remote" in l for l in purge_section))

    def test_default_branch_message_keeps_state(self):
        self.assertIn("state kept at /var/lib/owu-remote", self.text)

    def test_clears_run_residue_and_reset_failed(self):
        self.assertIn("reset-failed", self.text)
        self.assertIn("/run/owu-remote-tailscale-up.log", self.text)
        self.assertIn("/run/owu-remote-tailscale-up.pid", self.text)

    def test_removal_paths_are_scoped_to_this_module(self):
        self.assertNotIn("/opt/owu-mobile", self.text)
        rm_lines = [l.strip() for l in self.lines if l.strip().startswith("rm -rf")]
        self.assertEqual(len(rm_lines), 2)
        self.assertIn("/opt/owu-remote", rm_lines[0])
        self.assertIn("/etc/owu-remote", rm_lines[0])
        self.assertIn("/var/lib/owu-remote", rm_lines[1])

    def test_funnel_down_runs_before_disable(self):
        down = index_of(self.lines, "funnel-down")
        disable = index_of(self.lines, "systemctl disable --now")
        self.assertLess(down, disable)


class AdminWrapperTests(unittest.TestCase):
    """owu-remote-admin.sh: no env/key material leaked into root shell."""

    def setUp(self):
        self.text = read(ADMIN_WRAPPER)

    def test_runs_clean_env_as_service_user(self):
        self.assertIn("exec runuser -u owu-remote", self.text)
        self.assertIn("env -i", self.text)
        self.assertNotRegex(self.text, r"^\s*(\.|source)\s+/etc/owu-remote")

    def test_config_passed_as_file_path_not_sourced(self):
        self.assertIn("OWU_REMOTE_CONFIG_FILE=", self.text)
        self.assertIn("owu_remote.admin", self.text)

    def test_missing_installation_fails_closed(self):
        self.assertIn('missing $VENV_PY', self.text)
        self.assertIn('config missing: $CONFIG_FILE', self.text)


if __name__ == "__main__":
    unittest.main()
