#!/usr/bin/env python3
"""A paused updater run exits 75 (EX_TEMPFAIL), never 0, and every in-repo caller reads 75 as
"paused, retry next time": not a failure, no client alert.

Before this, update-skills.sh printed FLEET-PREFLIGHT-PAUSED and exited 0, so the fleet roll
and the 3x-weekly weekly-onboarding-update command believed the update had happened.

Hermetic: temp dirs, stub curl on PATH, no network, no box state.

    python3 tests/unit/updater-paused-exit-75.test.py
"""
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
import fleet_refresh_runner as fr  # noqa: E402


def block_text():
    sh = (REPO / "update-skills.sh").read_text()
    return sh[sh.index("#=== BEGIN FLEET-PREFLIGHT-V1 ==="):sh.index("#=== END FLEET-PREFLIGHT-V1 ===")]


class UpdaterExitCode(unittest.TestCase):
    """The real FLEET-PREFLIGHT-V1 block of update-skills.sh, extracted and run."""

    def run_block(self, **env):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td, "root")
            (root / "skills").mkdir(parents=True)
            (root / "skills" / "shared-utils").symlink_to(REPO / "shared-utils")
            blk = re.sub(r"^[ \t]*fleet_preflight_checks[ \t]*$", ":", block_text(), count=1, flags=re.M)
            f = Path(td, "blk.sh")
            f.write_text(blk + "\nfleet_preflight_checks\necho __AFTER__\n")
            e = {**os.environ, "OPENCLAW_ROOT": str(root), "OC_CONFIG": str(root), "HOME": td,
                 "FLEET_PREFLIGHT_NO_SEND": "1", **env}
            return subprocess.run(["bash", str(f)], capture_output=True, text=True, env=e)

    def test_memory_pressure_pause_exits_75_with_one_plain_line(self):
        r = self.run_block(FLEET_PREFLIGHT_FREE_BYTES="1")
        self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
        self.assertNotIn("__AFTER__", r.stdout)
        self.assertIn("FLEET-PREFLIGHT-PAUSED: ", r.stdout)          # the marker line callers read
        lines = [l for l in r.stdout.splitlines() if l.startswith("Update paused (pre-flight check)")]
        self.assertEqual(len(lines), 1)
        self.assertIn("will retry on the next scheduled run", lines[0])

    def test_a_clear_run_still_goes_on_and_bypass_still_works(self):
        for extra in ({}, {"FLEET_PREFLIGHT_FREE_BYTES": "1", "FLEET_PREFLIGHT_BYPASS": "1"}):
            r = self.run_block(**extra)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("__AFTER__", r.stdout)

    def test_no_exit_zero_remains_in_the_pause_branch(self):
        blk = block_text()
        branch = blk[blk.index('if [ "$_rc" = "10" ]'):]
        self.assertIn("exit 75", branch)
        self.assertNotRegex(branch.split("fi\n}", 1)[0], r"\bexit 0\b")


class RunnerReadsPaused(unittest.TestCase):
    """shared-utils/fleet_refresh_runner.py step_pull_onboarding: the fleet roll."""

    def pull(self, rc, out):
        with tempfile.TemporaryDirectory() as td:
            onb = Path(td, "onb"); onb.mkdir()
            (onb / "update-skills.sh").write_text("#!/bin/sh\n")
            skills = Path(td, "root", "skills"); skills.mkdir(parents=True)
            res = fr.BoxResult("t", dry_run=False)
            done = subprocess.CompletedProcess([], rc, out, "")
            with mock.patch.object(fr, "_run_tree", return_value=done):
                fr.step_pull_onboarding({"root": str(Path(td, "root")), "skills": str(skills)}, onb, "vB", res, dry_run=False)
            return res

    def test_exit_75_with_the_marker_is_a_skip_not_a_failure(self):
        res = self.pull(75, "  FLEET-PREFLIGHT-PAUSED: memory pressure\nUpdate paused (pre-flight check): ...\n")
        self.assertEqual(res.steps["pull-onboarding"], "skip:paused-preflight: memory pressure")
        self.assertEqual(res.errors, [])

    def test_an_older_bundle_exit_0_with_the_marker_is_still_a_skip(self):
        res = self.pull(0, "  FLEET-PREFLIGHT-PAUSED: storage\n")
        self.assertEqual(res.steps["pull-onboarding"], "skip:paused-preflight: storage")

    def test_exit_75_without_the_marker_is_not_waved_through(self):
        res = self.pull(75, "something else entirely\n")
        self.assertTrue(res.steps["pull-onboarding"].startswith("failed"), res.steps)

    def test_a_real_failure_is_still_a_failure(self):
        res = self.pull(1, "ERROR: boom\n")
        self.assertTrue(res.steps["pull-onboarding"].startswith("failed"), res.steps)


class WeeklyCronCommand(unittest.TestCase):
    """OC_BOX_UPDATE_COMMAND (shared-utils/cron-lib.sh): what the 3x-weekly cron runs."""

    def command(self):
        txt = (REPO / "shared-utils/cron-lib.sh").read_text()
        m = re.search(r"^OC_BOX_UPDATE_COMMAND='(.*)'$", txt, re.M)
        self.assertIsNotNone(m)
        return m.group(1)

    def run_cmd(self, updater_rc, log_is_dir=False):
        with tempfile.TemporaryDirectory() as td:
            bindir = Path(td, "bin"); bindir.mkdir()
            curl = bindir / "curl"
            # stub curl: writes the "downloaded" updater (exits with updater_rc, prints a line) to the -o path
            curl.write_text('#!/bin/bash\nwhile [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done\n'
                            f'printf \'echo updater-stdout-line\\nexit {updater_rc}\\n\' > "$out"\n')
            curl.chmod(curl.stat().st_mode | stat.S_IXUSR)
            (Path(td, ".openclaw", "skills")).mkdir(parents=True)
            if log_is_dir:
                (Path(td, ".openclaw/skills/.update-log")).mkdir()
            e = {**os.environ, "HOME": td, "PATH": f"{bindir}:{os.environ['PATH']}", "TMPDIR": td}
            r = subprocess.run(["bash", "-c", self.command()], capture_output=True, text=True, env=e)
            logp = Path(td, ".openclaw/skills/.update-log")
            log = logp.read_text() if logp.is_file() else ""
            return r.returncode, log, r.stdout + r.stderr

    def test_paused_run_is_logged_and_is_not_a_cron_failure(self):
        rc, log, _out = self.run_cmd(75)
        self.assertEqual(rc, 0)
        self.assertIn("update paused (exit 75)", log)

    def test_a_real_failure_still_fails_the_cron(self):
        rc, log, _out = self.run_cmd(2)
        self.assertEqual(rc, 2)
        self.assertNotIn("update paused", log)

    def test_success_is_success(self):
        self.assertEqual(self.run_cmd(0)[0], 0)

    def test_output_streams_to_stdout_and_log(self):
        # VPS FIX 3: `>> log` only starved the job runner (noOutputTimeout kill).
        # Output must reach stdout (tee) AND the log file, exit codes intact.
        rc, log, out = self.run_cmd(0)
        self.assertEqual(rc, 0)
        self.assertIn("updater-stdout-line", out)
        self.assertIn("updater-stdout-line", log)

    def test_command_is_tee_not_redirect_only(self):
        cmd = self.command()
        self.assertIn("tee -a", cmd)
        self.assertNotIn('bash "$f" >>', cmd)

    def test_tee_failure_fails_the_job_even_when_updater_succeeds(self):
        # QC (cron-lib.sh:283): tee's status was discarded, so a log-write
        # failure (log path is a directory) was reported as success.
        rc, _log, out = self.run_cmd(0, log_is_dir=True)
        self.assertEqual(rc, 1)
        self.assertIn("updater-stdout-line", out)
        self.assertIn("update log write failed", out)

    def test_tee_failure_keeps_the_updater_failure_code(self):
        rc, _log, _out = self.run_cmd(2, log_is_dir=True)
        self.assertEqual(rc, 2)

    def test_paused_run_with_tee_failure_is_not_a_quiet_pause(self):
        rc, log, out = self.run_cmd(75, log_is_dir=True)
        self.assertEqual(rc, 1)
        self.assertNotIn("update paused (exit 75)", log)
        self.assertIn("update log write failed", out)


class HeartbeatLifecycle(unittest.TestCase):
    """weekly-full-update.sh heartbeat: stopping it must close the output
    pipe promptly (no orphaned sleep), and the fallback path must chain the
    lease EXIT trap instead of overwriting it (QC findings :204 and :420)."""

    def heartbeat_block(self):
        sh = (REPO / "scripts/weekly-full-update.sh").read_text()
        start = sh.index("_wfu_heartbeat_start() {")
        stop_end = sh.index("\n}\n", sh.index("_wfu_heartbeat_stop() {")) + 3
        return sh[start:stop_end]

    def test_stopping_heartbeat_closes_the_pipe_promptly(self):
        import time
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            block = self.heartbeat_block().replace("sleep 300", "sleep 3")
            probe = td / "probe.sh"
            probe.write_text(
                "log() { echo \"[probe] $*\"; }\n"
                "WFU_HEARTBEAT_PID=\"\"\n" + block +
                "(_wfu_heartbeat_start 'probe stage'; "
                "echo $WFU_HEARTBEAT_PID > '" + str(td) + "/hb.pid'; "
                "sleep 0.3; _wfu_heartbeat_stop; echo parent-exit) "
                "| cat > '" + str(td) + "/out'\n")
            t0 = time.monotonic()
            r = subprocess.run(["bash", str(probe)], capture_output=True, text=True, timeout=10)
            elapsed = time.monotonic() - t0
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            # Old code: the orphaned foreground sleep held the pipe to 3.01s.
            self.assertLess(elapsed, 2.0, f"pipeline took {elapsed:.2f}s")
            self.assertIn("parent-exit", (td / "out").read_text())
            hb = int((td / "hb.pid").read_text().strip())
            alive = subprocess.run(["kill", "-0", str(hb)], capture_output=True).returncode == 0
            self.assertFalse(alive, f"heartbeat subshell {hb} still alive")

    def test_fallback_trap_chains_the_lease_trap(self):
        sh = (REPO / "scripts/weekly-full-update.sh").read_text()
        # The fallback must keep heartbeat stop + lease release on EXIT.
        self.assertIn("trap '_wfu_heartbeat_stop; _wfu_stage \"total\"; _wfu_lease_release; rm -f \"$tmp\"' EXIT", sh)
        # And the bare overwrite must be gone.
        self.assertNotRegex(sh, r"trap 'rm -f \"\$tmp\"' EXIT")


class OtherCallers(unittest.TestCase):
    """Callers whose code path cannot be run hermetically: pinned by their text."""

    def test_fleet_refresh_treats_a_paused_box_as_75_not_failed(self):
        sh = (REPO / "scripts/fleet-refresh.sh").read_text()
        self.assertRegex(sh, r"skipped\)[\s\S]{0,700}paused-preflight[\s\S]{0,200}ANY_PAUSED=1")
        # failures and unknowns still win over a pause
        tail = sh[sh.index("if [ $ANY_FAILED -eq 1 ]; then"):]
        self.assertLess(tail.index("exit 2"), tail.index("exit 3"))
        self.assertLess(tail.index("exit 3"), tail.index("exit 75"))
        self.assertLess(tail.index("exit 75"), tail.index("exit 0"))

    def test_weekly_full_update_passes_75_through_both_transports(self):
        sh = (REPO / "scripts/weekly-full-update.sh").read_text()
        # VPS FIX 3: no `exec` (stage timing + heartbeat wrap the long stage);
        # the fleet-refresh exit code passes straight through as this script's.
        self.assertIn('bash "$R/scripts/fleet-refresh.sh" --local --apply $WFU_FLAGS\n_rc=$?', sh)
        self.assertIn('exit "$_rc"', sh)                                                # both transports
        self.assertNotRegex(sh, r'bash "\$tmp" \$WFU_FLAGS\n\s*exit \$\?')
        self.assertIn("still working:", sh)                                             # heartbeat line
        self.assertIn("stage:", sh)                                                     # per-stage timing
        self.assertNotRegex(sh, r"message send|sendMessage")                            # never messages the client

    def test_force_update_apply_reports_paused_and_exits_75(self):
        sh = (REPO / "force-update.sh").read_text()
        self.assertRegex(sh, r'"\$_FU_RC" -eq 75[\s\S]{0,900}"paused": true[\s\S]{0,300}exit 75')

    def test_client_chat_prompt_says_75_is_not_a_failure_and_not_a_message(self):
        txt = (REPO / "cron-prompt.txt").read_text()
        m = re.search(r"Exit 75 = [^\n]*?Exit 2 =", txt)
        self.assertIsNotNone(m)
        self.assertIn("do NOT message the client", m.group(0))


if __name__ == "__main__":
    unittest.main()
