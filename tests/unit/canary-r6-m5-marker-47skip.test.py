#!/usr/bin/env python3
"""M5 (rerun4 item 3, Monique roll-5): stale needs_host_restart marker +
47-movie-producer Docker apt-offline.

Defect (a): /data/.openclaw/fleet-refresh/needs_host_restart (stamped
6:13 PM Eastern, registry-parity G4 reason) stayed on disk after the
restart proof passed; qc-completeness then FAILed exit 3. Root cause:
every writer wrote the marker, NO code path ever removed it.

Fix shape asserted here (structural, no box):
  * updater clears the marker on a completed in-container restart
    (openclaw CLI path and launchctl path both call the clearer);
  * updater end-of-run sweep clears a marker stamped BEFORE this run
    once the post registry-parity proof is green, keeps (and names) a
    marker stamped during this run, never clears on doubt;
  * self-update.sh clears a pre-run marker only after a measured
    /healthz 200 on the success path, keeps this-run markers;
  * sqlite store-cap clears the marker when its restart actually ran.

Defect (b): 47 installer failed on Docker because apt-get is offline.
Fix: after the existing retries, a container-proven box (structural
/.dockerenv | /run/.containerenv | /data/.openclaw) is a platform
limitation (skip-with-warning, exit 78 path); bare metal with the
identical apt failure stays an honest failure (control).

Run: python3 -I tests/unit/canary-r6-m5-marker-47skip.test.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UPDATER = REPO / "update-skills.sh"
SELFUPDATE = REPO / "scripts" / "self-update.sh"
SQLITECAP = REPO / "scripts" / "oc-sqlite-store-cap.py"
INSTALL47 = REPO / "47-movie-producer" / "install.sh"


def bash_fn(text, name):
    for pat in (name + "() {", name + "(prefix", name + "(root"):
        if pat in text:
            start = text.index(pat)
            if pat.endswith("(prefix") or pat.endswith("(root"):
                # Python def: slice to the next top-level def at column 0.
                nxt = text.find("\ndef ", start + 1)
                return text[start:(nxt + 1 if nxt > 0 else len(text))]
            end = text.index("\n}\n", start) + 3
            return text[start:end]
    raise ValueError(name)


def run_sh(script, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=120)


class MarkerLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upd = UPDATER.read_text(encoding="utf-8")
        cls.selfupd = SELFUPDATE.read_text(encoding="utf-8")
        cls.cap = SQLITECAP.read_text(encoding="utf-8")
        cls.tmp = Path(tempfile.mkdtemp(prefix="m5-marker-"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_updater_clearer_exists_and_completed_restart_calls_it(self):
        self.assertIn("_gw_clear_restart_marker() {", self.upd)
        self.assertIn('rm -f "$_GW_MARKER"', self.upd)
        # Both completed-restart paths clear BEFORE their success line;
        # the defer path must NOT clear (it just wrote the marker).
        self.assertLess(self.upd.index("_gw_clear_restart_marker\n"), self.upd.index("Gateway restarted (routing config now live)"))
        gw_block = self.upd[self.upd.index("_GW_MARKER="):self.upd.index("Routing config unchanged")]
        self.assertEqual(gw_block.count("_gw_clear_restart_marker"), 3,
                         "def + CLI-restart + launchctl-restart paths must clear; defer must not")

    def test_updater_sweep_after_parity_green_distinguishes_stale_from_real(self):
        # Full-pass call site must sit after the post registry-parity gate.
        # (The fn definition near _content_current_exit is earlier by design;
        # its content-current call is gated on content currency instead.)
        call = self.upd.rindex("_m5_marker_sweep\n")
        parity = self.upd.index("registry_parity_gate post")
        self.assertLess(parity, call, "full-pass sweep call must run only after the post proof")
        self.assertIn("a real pending host restart; left in place for the host", self.upd)
        self.assertIn("never clear on doubt", self.upd)
        # The sweep reads the run-start var the updater actually sets.
        fn = bash_fn(self.upd, "_m5_marker_sweep")
        self.assertIn("_OC_RUN_RECORD_STARTED_AT", fn)

    def test_self_update_clears_only_stale_after_proof(self):
        fn = bash_fn(self.selfupd, "clear_stale_restart_marker")
        self.assertIn('rm -f "$_csm_marker"', fn)
        self.assertIn("never clear on doubt", fn)
        # Called only on the clean success path, gated on a health proof
        # and placed before finish() (which recomputes NEEDS_RESTART).
        call = self.selfupd.index("clear_stale_restart_marker\n")
        gate = self.selfupd.rindex("healthz_ok", 0, call)
        self.assertIn("FIRST_FAIL", self.selfupd[self.selfupd.rindex("if [ -z \"$FIRST_FAIL\"", 0, gate):gate])
        self.assertLess(call, self.selfupd.index('finish "$EX_OK"'))

    def test_self_update_status_still_reports_a_real_marker(self):
        # Behavioural: extract the real clearer + status rule shapes.
        fn = bash_fn(self.selfupd, "clear_stale_restart_marker")
        root = self.tmp / "box"
        marker_dir = root / "fleet-refresh"
        marker_dir.mkdir(parents=True)
        marker = marker_dir / "needs_host_restart"
        helpers = self.tmp / "helpers.inc"
        helpers.write_text(fn, encoding="utf-8")
        script = (
            'REFRESH_DIR="$1"; STARTED="$2"; NEEDS_RESTART=1; '
            'log() { echo "LOG $*"; }; '
            'source "$3"; clear_stale_restart_marker; '
            'if [ -f "$REFRESH_DIR/needs_host_restart" ]; then echo MARKER-PRESENT; '
            'else echo MARKER-GONE; fi; echo "NEEDS_RESTART=$NEEDS_RESTART"\n'
        )

        def run(stamp, started):
            marker.write_text(f"reason=x\nstamped={stamp}\n", encoding="utf-8")
            p = run_sh(script.replace("$1", str(marker_dir)).replace("$2", started).replace("$3", str(helpers)))
            return p.stdout + p.stderr

        out = run("2026-12-11T18:13:00Z", "2026-12-11T22:00:00Z")
        self.assertIn("MARKER-GONE", out, out)
        self.assertIn("NEEDS_RESTART=0", out, out)
        out = run("2026-12-11T23:30:00Z", "2026-12-11T22:00:00Z")
        self.assertIn("MARKER-PRESENT", out, out)
        self.assertIn("real pending restart", out, out)
        out = run("garbage-stamp", "2026-12-11T22:00:00Z")
        self.assertIn("MARKER-PRESENT", out, out)

    def test_updater_sweep_behavioral(self):
        # Behavioural: extract the real sweep fn (shared by the full pass
        # and _content_current_exit) and run every marker shape.
        fn = bash_fn(self.upd, "_m5_marker_sweep")
        fnfile = self.tmp / "sweep.sh"
        fnfile.write_text(fn, encoding="utf-8")
        root = self.tmp / "oc"
        marker = root / "fleet-refresh" / "needs_host_restart"
        marker.parent.mkdir(parents=True)
        script = (
            'OC_ROOT="$1"; _OC_RUN_RECORD_STARTED_AT="$2"; source "$3"; '
            '_m5_marker_sweep; '
            'if [ -f "$OC_ROOT/fleet-refresh/needs_host_restart" ]; then echo MARKER-PRESENT; '
            'else echo MARKER-GONE; fi\n'
        )

        def run_upd(text, started, mtime=None, extra_path=""):
            marker.write_text(text, encoding="utf-8")
            if mtime is not None:
                os.utime(marker, (mtime, mtime))
            env = dict(os.environ)
            if extra_path:
                env["PATH"] = extra_path + os.pathsep + env.get("PATH", "")
            p = subprocess.run(
                ["bash", "-c", script, "_", str(root), started, str(fnfile)],
                capture_output=True, text=True, env=env, timeout=120)
            return p.stdout + p.stderr

        import datetime as _dt
        def ep(y, mo, d, h, mi):
            return int(_dt.datetime(y, mo, d, h, mi, tzinfo=_dt.timezone.utc).timestamp())

        started = "2026-12-11T22:00:00Z"
        # stamped shapes (controls)
        out = run_upd("reason=x\nstamped=2026-12-11T18:13:00Z\n", started)
        self.assertIn("MARKER-GONE", out, out)
        out = run_upd("reason=x\nstamped=2026-12-11T23:30:00Z\n", started)
        self.assertIn("MARKER-PRESENT", out, out)
        out = run_upd("reason=x\nstamped=2026-12-11T22:00:00Z\n", started)
        self.assertIn("MARKER-PRESENT", out, out)
        out = run_upd("reason=x\nstamped=garbage\n", started)
        self.assertIn("MARKER-PRESENT", out, out)
        self.assertIn("never clear on doubt", out, out)
        out = run_upd("reason=x\nstamped=2027-01-01T00:00:00Z\n", started)
        self.assertIn("MARKER-PRESENT", out, out)
        # empty run start: never clear on doubt
        out = run_upd("reason=x\nstamped=2026-12-11T18:13:00Z\n", "")
        self.assertIn("MARKER-PRESENT", out, out)
        # legacy bare shapes: mtime vs run start
        out = run_upd("reason=x\n", started, mtime=ep(2026, 12, 11, 18, 13))
        self.assertIn("MARKER-GONE", out, out)
        out = run_upd("reason=x\n", started, mtime=ep(2026, 12, 11, 22, 0))
        self.assertIn("MARKER-PRESENT", out, out)
        # QC FAIL2 (Darwin TZ skew): bare marker written 2026-12-12T00:28Z is
        # during this run (start 2026-12-11T22:00Z) and must NOT clear.
        out = run_upd("reason=x\n", started, mtime=ep(2026, 12, 12, 0, 28))
        self.assertIn("MARKER-PRESENT", out, out)
        # QC FAIL1 (GNU stat): shim stat where BSD `-f` exits 0 with garbage
        # (GNU stat behaviour). A this-run bare marker must survive; a stale
        # one must still clear via the GNU-first lookup.
        bindir = self.tmp / "gnubin"
        bindir.mkdir(exist_ok=True)
        real_stat = shutil.which("stat")
        (bindir / "stat").write_text(
            '#!/bin/sh\n'
            'if [ "$1" = "-f" ]; then echo garbage-not-epoch; exit 0; fi\n'
            'if [ "$1" = "-c" ]; then shift; fmt="$1"; shift; out="$(' + real_stat + ' -f %m "$1")"; '
            'case "$fmt" in %Y) printf "%s\n" "$out";; *) printf "%s\n" "$out";; esac; exit 0; fi\n'
            f'exec {real_stat} "$@"\n', encoding="utf-8")
        (bindir / "stat").chmod(0o755)
        out = run_upd("reason=x\n", started, mtime=ep(2026, 12, 12, 0, 28),
                      extra_path=str(bindir))
        self.assertIn("MARKER-PRESENT", out, out)
        out = run_upd("reason=x\n", started, mtime=ep(2026, 12, 11, 18, 13),
                      extra_path=str(bindir))
        self.assertIn("MARKER-GONE", out, out)

    def test_content_current_exit_runs_sweep(self):
        # QC FAIL3 (rerun4 scenario): the clean-rerun early exit must run
        # the same sweep before exiting, or a stale marker survives.
        fn = bash_fn(self.upd, "_content_current_exit")
        self.assertIn("_m5_marker_sweep", fn)
        # k7: the catch-up comment above the sweep names wire_ghl_mcp
        # first -- index the CALL sites, not the first mention.
        self.assertLess(fn.index("_m5_marker_sweep || true"),
                        fn.index('wire_ghl_mcp "36-ghl-mcp-setup"'))
        # both call sites target the one sweep fn, defined before its uses
        self.assertEqual(self.upd.count("_m5_marker_sweep"), 4,
                         "def + content-current call + full-pass comment + call")

    def test_no_bsd_first_stat_in_sweep_or_clearer(self):
        # QC FAIL1: GNU-first stat at both sites (CI script-defect-classes).
        self.assertNotIn('stat -f %m "$_M5_MARKER" 2>/dev/null || stat -c %Y', self.upd)
        self.assertNotIn('stat -f %m "$_csm_marker" 2>/dev/null || stat -c %Y', self.selfupd)

    def test_self_update_clears_only_stale_after_proof(self):
        fn = bash_fn(self.cap, "clear_host_restart_marker")
        self.assertIn("os.remove(marker)", fn)
        restart = bash_fn(self.cap, "restart_gateway")
        self.assertEqual(restart.count("clear_host_restart_marker(root)"), 3,
                         "override + CLI + launchctl completed paths must clear")
        self.assertIn("defer_host_restart(root", restart)


class Movie47DockerApt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="m5-47-"))
        cls.text = INSTALL47.read_text(encoding="utf-8")
        begin = cls.text.index("# >>> SKILL47-PLATFORM-LIMIT-BEGIN")
        end = cls.text.index("# <<< SKILL47-PLATFORM-LIMIT-END") + len("# <<< SKILL47-PLATFORM-LIMIT-END")
        block = cls.text[begin:end]
        block = "\n".join(l for l in block.splitlines()
                          if not l.startswith("# >>>") and not l.startswith("# <<<"))
        cls.fnfile = cls.tmp / "fn47.sh"
        cls.fnfile.write_text(block, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fake_env(self, name, apt_mode, in_container):
        d = self.tmp / name
        d.mkdir(parents=True, exist_ok=True)
        for tool in ("bash", "grep", "sed", "awk", "cat", "env", "sleep"):
            p = shutil.which(tool)
            if p:
                link = d / tool
                if not link.exists():
                    link.symlink_to(p)
        (d / "uname").write_text("#!/bin/sh\necho Linux\n")
        (d / "id").write_text("#!/bin/sh\necho 0\n")
        (d / "ldconfig").write_text('#!/bin/sh\necho "libc.so.6 (libc6,x86-64) => /lib/libc.so.6"\n')
        if apt_mode == "offline":
            (d / "apt-get").write_text(
                '#!/bin/sh\necho "Err:1 http://deb.debian.org Temporary failure resolving deb.debian.org" >&2\nexit 100\n')
        elif apt_mode == "ok":
            (d / "apt-get").write_text("#!/bin/sh\nexit 0\n")
        for f in d.iterdir():
            if not f.is_symlink():
                f.chmod(0o755)
        # Container shape is structural in the fn; stub the detector so the
        # test does not depend on the host running this suite.
        stub = 'skill47_in_container() { return %d; }\n' % (0 if in_container else 1)
        return d, stub

    def probe(self, apt_mode="offline", in_container=True, extra=""):
        d, stub = self.fake_env(f"env-{apt_mode}-{int(in_container)}-{abs(hash(extra)) % 99999}", apt_mode, in_container)
        env = dict(os.environ)
        env["PATH"] = str(d) + os.pathsep + env.get("PATH", "")
        env["SKILL47_APT_RETRY_SLEEP"] = "0"
        # Stub the detector AFTER sourcing the real block (override wins),
        # same pattern as onb-fastupdate.test.sh section (4).
        script = f'source "$1"; {stub} skill47_render_libs_not_installable_here'
        p = subprocess.run(["bash", "-c", script, "_", str(self.fnfile)],
                           capture_output=True, text=True, env=env, timeout=120)
        if p.returncode not in (0, 1):
            raise AssertionError(f"probe rc={p.returncode} out={p.stdout} err={p.stderr}")
        return p.returncode

    def test_container_offline_apt_is_skip_with_warning_shape(self):
        self.assertEqual(self.probe("offline", True), 0,
                         "Docker container + apt offline must classify as limitation (rc 78 path)")

    def test_bare_metal_offline_apt_still_fails_honestly(self):
        self.assertEqual(self.probe("offline", False), 1,
                         "bare metal + transient apt failure must stay a real failure")

    def test_working_apt_is_never_a_limitation(self):
        self.assertEqual(self.probe("ok", True), 1)
        self.assertEqual(self.probe("ok", False), 1)

    def test_container_detector_is_structural_not_error_guessed(self):
        fn = bash_fn(self.text, "skill47_in_container")
        self.assertIn("/.dockerenv", fn)
        self.assertIn("/run/.containerenv", fn)
        self.assertIn("/data/.openclaw", fn)

    def test_warning_names_skip_not_failure(self):
        self.assertIn("skip-with-warning, not a failure", self.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
