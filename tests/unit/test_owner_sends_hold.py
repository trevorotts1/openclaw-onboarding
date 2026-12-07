#!/usr/bin/env python3
"""The owner-sends hold stops every automatic owner message, on every path.

Proves, with a stub `openclaw` that records every send:
  * owner_sends_hold.py: OPT-IN -- absent (any consent source) -> clear,
    explicit true -> held, hold/release, unreadable state -> held
  * the Presentations welcome sends nothing while held (--force included), and
    still sends when clear (control: the stub does record sends)
  * verify-library-gate.sh fires the welcome ONLY on a full pass: a failing gate
    (rc 9 with every status "done") fires nothing
  * the Skill 37 celebration sender sends nothing while held
  * run-closeout.sh stops before TELEGRAM, and resume-closeout-cron.sh /
    resume-workforce-build.sh HOP-4 check the hold before launching run-closeout.sh
  * nothing but owner_sends_hold.py ever writes ownerSendsHold (it never auto-clears)
  * end to end: a box whose build tree is now found (the resolver fix) and whose
    gate passes sends NOTHING to the owner while held

Run: python3 tests/unit/test_owner_sends_hold.py
"""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "shared-utils" / "owner_sends_hold.py"
S23 = ROOT / "23-ai-workforce-blueprint" / "scripts"
S37 = ROOT / "37-zhc-closeout" / "scripts"
WELCOME = S23 / "send-presentation-dept-welcome.sh"
GATE = S23 / "verify-library-gate.sh"
CELEBRATE = S37 / "send-telegram-celebration.sh"


def ready_state(**extra):
    s = {"ownerName": "Pat Owner", "companyName": "Fixture Co", "ownerChat": "111",
         "departments": [{"slug": "presentations", "wiringStatus": "done",
                          "roleLibraryFilled": True, "sopLibraryFilled": True}]}
    s.update(extra)
    return s


class _Box(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.home = Path(self._t.name)
        self.ws = self.home / ".openclaw" / "workspace"
        self.ws.mkdir(parents=True)
        self.state = self.ws / ".workforce-build-state.json"
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.sends = self.home / "sends.log"
        stub = self.bin / "openclaw"
        stub.write_text('#!/bin/sh\necho "$*" >> "%s"\necho \'{"messageId":"m1"}\'\n' % self.sends)
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        self.env = dict(os.environ, HOME=str(self.home), PATH=f"{self.bin}:{os.environ['PATH']}",
                        ZHC_STATE_FILE=str(self.state), ZHC_SKIP_TG_PREFLIGHT="1")

    def tearDown(self):
        self._t.cleanup()

    def write(self, state):
        self.state.write_text(json.dumps(state))

    def sent(self):
        return self.sends.read_text() if self.sends.exists() else ""

    def run_sh(self, *args, **kw):
        return subprocess.run(["bash", *map(str, args)], capture_output=True, text=True,
                              env=self.env, timeout=120, **kw)

    def check(self):
        return subprocess.run([sys.executable, str(HELPER), "check", str(self.state)],
                              capture_output=True, text=True).returncode


class TestHelper(_Box):
    def test_states(self):
        self.write(ready_state())
        self.assertEqual(self.check(), 1, "absent flag, owner consent: clear (unchanged)")
        self.write(ready_state(ownerConsent={"source": "operator-directive"}))
        self.assertEqual(self.check(), 1, "opt-in only: no default hold for any consent source")
        self.write(ready_state(ownerSendsHold=False))
        self.assertEqual(self.check(), 1)
        self.write(ready_state(ownerSendsHold=True))
        self.assertEqual(self.check(), 0)
        self.state.write_text("{not json")
        self.assertEqual(self.check(), 0, "unreadable state holds")

    def test_hold_and_release_keep_everything_else(self):
        self.write(ready_state(companySlug="fixture-co"))
        subprocess.run([sys.executable, str(HELPER), "hold", str(self.state), "setup in progress"], check=True)
        self.assertEqual(self.check(), 0)
        subprocess.run([sys.executable, str(HELPER), "release", str(self.state)], check=True)
        s = json.loads(self.state.read_text())
        self.assertIs(s["ownerSendsHold"], False)
        self.assertEqual(s["companySlug"], "fixture-co")
        self.assertEqual(self.check(), 1)


class TestWelcome(_Box):
    def test_held_sends_nothing_even_with_force(self):
        self.write(ready_state(ownerSendsHold=True))
        for extra in ([], ["--force"]):
            r = self.run_sh(WELCOME, *extra)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("HELD", r.stdout)
        self.assertEqual(self.sent(), "")

    def test_clear_still_sends_control(self):
        self.write(ready_state())
        r = self.run_sh(WELCOME)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("message send", self.sent())


def _gate_autosend_block():
    src = GATE.read_text()
    a = src.index("# AUTO-SEND: Presentations Department Welcome")
    b = src.index("# ---- exit code = the gate verdict")
    return src[a:b]


class TestGateFiresOnlyOnFullPass(_Box):
    def _run_block(self, gate_rc):
        fake = self.home / "fake-scripts"
        fake.mkdir(exist_ok=True)
        (fake / "send-presentation-dept-welcome.sh").write_text(f'echo fired >> "{self.sends}"\n')
        script = ("GATE_RC=%s; BOUNDARY_STATUS=done; TRIO_STATUS=done; ROLE_STATUS=done; SOP_STATUS=done\n"
                  "SCRIPT_DIR=%s\n%s") % (gate_rc, fake, _gate_autosend_block())
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=self.env)

    def test_failing_gate_fires_nothing(self):
        self._run_block(9)
        self.assertEqual(self.sent(), "", "welcome fired on a FAILED gate (rc 9)")

    def test_passing_gate_fires_control(self):
        self._run_block(0)
        self.assertIn("fired", self.sent())


class TestCloseoutPaths(_Box):
    def test_celebration_sender_sends_nothing_while_held(self):
        self.write(ready_state(ownerSendsHold=True, commandCenterUrl="https://cc.example"))
        r = self.run_sh(CELEBRATE)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.sent(), "", r.stdout + r.stderr)

    def _before(self, path, check_pat, act_pat):
        src = path.read_text()
        c, a = re.search(check_pat, src), re.search(act_pat, src)
        self.assertTrue(c and a, f"{path.name}: pattern missing")
        self.assertLess(c.start(), a.start(), f"{path.name}: hold check must come first")
        return src

    # ---- run-closeout.sh: EVERY send call site must follow a hold check that exits ----
    _CALL = re.compile(r'^(\s*)(?:if\s+)?(_zhc_stage2?_send)\s+"([a-z0-9-]+)"')
    _CHECK = re.compile(r'^(\s*)if owner_sends_held; then\s*$')

    @classmethod
    def hold_problems(cls, text):
        """Every problem with how run-closeout.sh orders the hold check and the sends.

        A send call site is a line that CALLS _zhc_stage_send / _zhc_stage2_send with a
        literal label (the wrapper's own `"$1"` forwarding line is not a call site).
        A call at indent N is governed by the nearest PRECEDING hold check at the SAME
        indent: a main-path call (indent 0) is therefore never excused by the check
        inside the --redeliver block (indent 2). The governing check's block must
        exit. The stage-one and final-pass sends must additionally have no other send
        between their check and themselves, so deleting either main-path check fails.
        """
        lines = text.splitlines()
        calls = []   # (lineno, indent, label)
        checks = []  # (lineno, indent, exits)
        for i, line in enumerate(lines):
            m = cls._CALL.match(line)
            if m:
                calls.append((i, len(m.group(1)), m.group(3)))
            m = cls._CHECK.match(line)
            if m:
                indent, exits = len(m.group(1)), False
                for j in range(i + 1, len(lines)):
                    if re.match(r'^' + ' ' * indent + r'fi\b', lines[j]):
                        break
                    if re.search(r'\bexit\b', lines[j]):
                        exits = True
                checks.append((i, indent, exits))
        problems = []
        if not calls:
            problems.append("no send call sites found (pattern drift)")
        for (ln, indent, label) in calls:
            governing = [c for c in checks if c[0] < ln and c[1] == indent]
            if not governing:
                problems.append(f"send '{label}' (line {ln + 1}) has no preceding hold check at its indent")
                continue
            chk = governing[-1]
            if not chk[2]:
                problems.append(f"send '{label}' (line {ln + 1}): governing hold check (line {chk[0] + 1}) does not exit")
            if label in ("stage-one", "final-pass"):
                between = [c for c in calls if chk[0] < c[0] < ln and c[1] == indent]
                if between:
                    problems.append(f"send '{label}' (line {ln + 1}): another send (line {between[0][0] + 1}) sits between it and its hold check")
        labels = [c[2] for c in calls]
        for needed in ("redeliver", "stage-one", "final-pass"):
            if needed not in labels:
                problems.append(f"expected send call site '{needed}' not found")
        return problems

    def test_every_launch_path_checks_the_hold_first(self):
        src = (S37 / "run-closeout.sh").read_text()
        self.assertEqual(self.hold_problems(src), [])
        self._before(S37 / "resume-closeout-cron.sh", r"if owner_sends_held; then",
                     r'nohup bash "\$_CLOSEOUT_SCRIPT"')
        self._before(S23 / "resume-workforce-build.sh", r"owner_sends_hold\.py\" check",
                     r'nohup bash "\$_CLOSEOUT_SCRIPT"')

    def test_hold_guard_bites_when_a_main_path_check_is_deleted(self):
        """Mutation proof: deleting either main-path check (or both) must be caught."""
        src = (S37 / "run-closeout.sh").read_text()
        lines = src.splitlines()
        main_checks = [i for i, l in enumerate(lines) if re.match(r'^if owner_sends_held; then\s*$', l)]
        self.assertGreaterEqual(len(main_checks), 2, "expected the stage-one and final-pass main-path checks")

        def delete_check(idx_list):
            out, skip = [], False
            for i, l in enumerate(lines):
                if i in idx_list:
                    skip = True
                if skip:
                    if re.match(r'^fi\b', l):
                        skip = False
                    continue
                out.append(l)
            return "\n".join(out)

        for label, victims in (("first", [main_checks[0]]), ("last", [main_checks[-1]]), ("both", [main_checks[0], main_checks[-1]])):
            self.assertTrue(self.hold_problems(delete_check(victims)),
                            f"deleting the {label} main-path hold check was NOT caught")
        # And a check that does not exit is caught too.
        loose = src.replace('stage one NOT sent; closeout stops before delivery', 'x').replace(
            "  exit 0\nfi\nexport ZHC_VIDEO_STATUS=skipped", "fi\nexport ZHC_VIDEO_STATUS=skipped", 1)
        self.assertNotEqual(loose, src)
        self.assertTrue(self.hold_problems(loose), "a hold check that does not exit was NOT caught")

    def test_lib_function_reports_held(self):
        self.write(ready_state(ownerSendsHold=True))
        r = subprocess.run(["bash", "-c", f'STATE_FILE="{self.state}"; source "{S37}/lib-closeout-state.sh"; '
                                          'if owner_sends_held; then echo HELD; else echo CLEAR; fi'],
                           capture_output=True, text=True, env=self.env)
        self.assertIn("HELD", r.stdout, r.stderr)

    def test_nothing_but_the_helper_writes_the_flag(self):
        writers = []
        for p in list(ROOT.rglob("*.sh")) + list(ROOT.rglob("*.py")):
            if p == HELPER or "tests" in p.parts or "archive" in p.parts or "node_modules" in p.parts:
                continue
            try:
                txt = p.read_text(errors="ignore")
            except OSError:
                continue
            if re.search(r"ownerSendsHold\s*[=:]|\.ownerSendsHold\s*=", txt):
                writers.append(str(p.relative_to(ROOT)))
        self.assertEqual(writers, [], "only owner_sends_hold.py may write ownerSendsHold")


class TestResolverFixSendsNothingWhileHeld(_Box):
    """A box whose gate newly passes because the build tree is now found."""

    def test_newly_passing_box_is_silent_while_held(self):
        # Build tree in master-files (now found), floor-fill stubs in the workspace.
        build = self.home / "Downloads" / "openclaw-master-files" / "zero-human-company" / "fixture-co"
        for d in ("marketing", "sales", "presentations"):
            (build / "departments" / d).mkdir(parents=True)
            (self.ws / "departments" / d).mkdir(parents=True, exist_ok=True)
        self.write(ready_state(companyRoot=str(build), companySlug="fixture-co",
                               ownerSendsHold=True))  # set explicitly, as the operator does
        sys.path.insert(0, str(S23))
        from _qc_paths import departments_root_for  # noqa: E402
        self.assertEqual(departments_root_for(self.ws), build / "departments")
        # The gate passes (rc 0): its auto-send block runs the REAL welcome sender.
        script = ("GATE_RC=0; BOUNDARY_STATUS=done; TRIO_STATUS=done; ROLE_STATUS=done; SOP_STATUS=done\n"
                  "SCRIPT_DIR=%s\n%s") % (S23, _gate_autosend_block())
        subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=self.env, timeout=120)
        self.run_sh(CELEBRATE)
        self.assertEqual(self.sent(), "", "an owner message went out while held")


if __name__ == "__main__":
    unittest.main(verbosity=2)
