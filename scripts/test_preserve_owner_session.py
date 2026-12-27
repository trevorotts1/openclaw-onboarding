#!/usr/bin/env python3
"""Run with python3 -B scripts/test_preserve_owner_session.py. No live boxes or I/O."""
import io
import json
import sys
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "shared-utils"
sys.path.insert(0, str(SHARED))
import fleet_refresh_runner as runner

STEP = "sessions-reset-CEO"
SKIP = "skip:preserve-owner-session"
FLAG = "--preserve-owner-session"


class PreserveOwnerSession(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(sys, "path", sys.path.copy()))
        mock = stack.enter_context
        mock(patch("cc_compat.load_cc_compat", return_value={"onboardingVersion": "v1"}))
        self.paths = {"root": ROOT}
        mock(patch.object(runner, "_load_paths", return_value=self.paths))
        mock(patch.object(runner, "_BoxLock")).return_value.acquire.return_value = None
        mock(patch.object(runner, "os")).environ = {}
        mock(patch.object(runner, "tempfile")).mkstemp.return_value = (99, "marker")
        mock(patch.object(Path, "is_file", return_value=False))
        self.write = mock(patch.object(Path, "write_text"))
        self.read = mock(patch.object(Path, "read_text"))
        mock(patch.object(runner.subprocess, "Popen", side_effect=AssertionError("unexpected command")))
        for name in ("step_detect", "wave5_deploy_preflight", "step_update_999",
                     "step_agnes_30_upgrade", "step_pull_cc", "step_build_cc",
                     "step_restart_cc", "_wait_gateway", "_wait_cc", "take_snapshot"):
            mock(patch.object(runner, name, return_value=True))
        for name, value in (("step_preflight_early", None), ("step_pin_resolve", "cc"),
                            ("step_pull_onboarding", "v1"), ("probe_health", {}),
                            ("probe_integrity", {}), ("_client_extra_skills", []),
                            ("_resolve_ceo_session_key", "agent:main:main")):
            mock(patch.object(runner, name, return_value=value))
        self.reset = mock(patch.object(runner, "reset_ceo_once"))
        self.rpc = mock(patch.object(runner, "step_sessions_reset_ceo"))
        self.gate = mock(patch.object(runner, "heal_and_gate", return_value="done"))
        self.finish = mock(patch.object(runner, "_finish_run", side_effect=lambda res, *args: res))

    def apply(self, **options):
        return runner.run_box(box="fixture", shared_utils=SHARED, repo_root=ROOT,
                              dry_run=False, verify_only=False, local=False,
                              force_cc=False, expected_sha=None, host_restart=True, **options)

    def suspend(self, **options):
        # Exercise real save/load serialization without writing a restart file.
        def suspend_at_gate(paths, repo, res, baseline, ctx):
            runner.save_heal_state(res, baseline, ctx)
            return "needs-host-restart"
        self.gate.side_effect = suspend_at_gate
        pending = self.apply(**options)
        self.assertEqual(pending.result, "pending_host_restart")
        self.finish.assert_not_called()
        self.reset.assert_not_called()
        self.write.assert_called_once()
        self.read.return_value = self.write.call_args.args[0]
        self.gate.side_effect = None
        return json.loads(self.read.return_value)["res"]["steps"]

    def assert_preserved(self, result):
        self.assertEqual(result.to_dict()["steps"][STEP], SKIP)
        self.reset.assert_not_called()
        self.rpc.assert_not_called()
        self.finish.assert_called_once()
        self.assertFalse(result.errors)

    def test_normal_apply_keeps_owner_and_reaches_final_verification(self):
        self.assert_preserved(self.apply(preserve_owner_session=True))
        self.gate.assert_called_once()

    def test_resume_keeps_saved_preference_without_repeating_flag(self):
        self.assertEqual(self.suspend(preserve_owner_session=True)[STEP], SKIP)
        self.assert_preserved(self.apply(continue_heal=Path("heal-state.json")))
        self.assertEqual(self.gate.call_count, 2)

    def test_resume_can_protect_an_older_pending_run(self):
        self.assertNotIn(STEP, self.suspend())
        self.assert_preserved(self.apply(continue_heal=Path("heal-state.json"),
                                         preserve_owner_session=True))

    def test_default_apply_still_requests_one_reset(self):
        result = self.apply()
        self.reset.assert_called_once_with(self.paths, result, False)
        self.finish.assert_called_once()

    def test_default_resume_still_requests_one_reset(self):
        self.suspend()
        result = self.apply(continue_heal=Path("heal-state.json"))
        self.reset.assert_called_once_with(self.paths, result, False)
        self.finish.assert_called_once()

    def test_cli_opt_in_and_default(self):
        for enabled in (False, True):
            args = ["runner", "--apply", "--repo-root", str(ROOT), "--shared-utils", str(SHARED)]
            if enabled:
                args.append(FLAG)
            result = runner.BoxResult("fixture", False)
            result.result = "ok"
            with self.subTest(enabled=enabled), patch.object(sys, "argv", args), \
                    patch.object(runner, "run_box", return_value=result) as call, \
                    redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exit_code:
                runner.main()
            self.assertEqual(exit_code.exception.code, 0)
            self.assertIs(call.call_args.kwargs["preserve_owner_session"], enabled)


class ShellForwarding(unittest.TestCase):
    def test_shell_accepts_and_forwards_flag(self):
        # Inspect the wrapper as text. Executing it would trigger fleet discovery.
        wrapper = (ROOT / "scripts/fleet-refresh.sh").read_text()
        self.assertRegex(wrapper, r"(?m)^\s*--preserve-owner-session\)")
        self.assertRegex(wrapper, r'(?m)^\s*[^#\n]*RUNNER_FLAGS=.*--preserve-owner-session')


if __name__ == "__main__":
    unittest.main()
