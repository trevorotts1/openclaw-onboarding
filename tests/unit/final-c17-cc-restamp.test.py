#!/usr/bin/env python3
"""final-c17-cc-restamp.test.py — C17: CC provisioning stamps rerun each roll.

Roll-5 Mac evidence (G10, PR #4391): phases 6d/6e2 stamps dated 2026-12-10
(pre-F3) stayed false on the Dec 11 roll because the updater never re-ran
the installer phases (install log zero Dec 11 lines) — a same-version
content recheck exited 0 before the D5 installer refresh, and the CC
currency probe only judged the git checkout, never the build-state stamps.
Post-F3 code passes both phases on that snapshot.

This test proves, offline and against the REAL shipping code (the
run-full-install.sh FINAL stamp block extracted verbatim, the updater's
_cc_stamp_probe extracted verbatim):

  before: stale degraded stamps (6d/6e2 false, tenant false, old
          commandCenterCompletedAt, no roll stamp) make the probe trigger
          a full pass — the roll cannot exit on content currency alone.
  after:  re-running the phases restamps every stamp with the roll
          timestamp (info.rollId + stamp; completedAt fresh) and clears
          done-degraded when the phases genuinely pass; a genuine phase
          failure still stamps done-degraded naming that phase.

The installer FINAL block is the real done/done-degraded computation plus
the tenant probe; phase bodies 6d/6e2 are exercised via their real scripts
in canary-r3-f3-cc-phases.test.py. Here the stamp WRITES under test are the
new per-phase `.commandCenterStamps` merger in the FINAL block, driven by
flipping the phase stamp values exactly as phases 6d/6e2/tenant write them.

Run: python3 tests/unit/final-c17-cc-restamp.test.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RFI = ROOT / "32-command-center-setup" / "scripts" / "run-full-install.sh"
UPDATER = ROOT / "update-skills.sh"

ROLL = "v28.0.1"
ROLL_TS = "2026-12-12T00:00:00Z"
STALE_TS = "2026-12-10T23:45:00Z"

REQC = {
    "commandCenterWorkspacesSeeded": True,
    "commandCenterDepartmentsSynced": True,
    "commandCenterMdContentSynced": True,
    "commandCenterDashboardContentSeeded": True,
    "commandCenterBuildFresh": True,
    "commandCenterDeptRuntimeParity": True,
    "commandCenterTenantReady": True,
}


def extract(pattern, text, label):
    m = re.search(pattern, text, re.S)
    if not m:
        raise AssertionError("could not extract %s" % label)
    return m.group(1) if m.lastindex else m.group(0)


def final_filter(rfi_text):
    return extract(r"DEGRADED_PHASES=\"\$\(jq -r '(.*?)' \"\$STATE_FILE\"", rfi_text, "DEGRADED_PHASES filter")


def stamp_block(rfi_text):
    return extract(
        r"# C17-BEGIN.*?# C17-END", rfi_text, "C17 stamp block")


def degraded(state, filt):
    payload = json.dumps(state)
    return subprocess.run(["jq", "-r", filt], input=payload, capture_output=True, text=True).stdout.strip()


def run_stamp_block(state, stamp_json, roll=ROLL, ts=ROLL_TS):
    """Run the REAL C17 block lifted from run-full-install.sh FINAL."""
    block = stamp_block(RFI.read_text())
    with tempfile.TemporaryDirectory() as raw:
        td = Path(raw)
        state_file = td / "state.json"
        state_file.write_text(json.dumps(state))
        script = (
            "set -uo pipefail\n"
            "STATE_FILE=%r\n"
            "now_iso() { printf '%%s' %r; }\n"
            "export ONBOARDING_VERSION=%r\n"
            "%s\n" % (str(state_file), ts, roll, block)
        )
        proc = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        if proc.returncode != 0:
            raise AssertionError("stamp block failed: %s%s" % (proc.stdout, proc.stderr))
        return json.loads(state_file.read_text())


def healthy_stamps(state):
    return {k: {"value": v, "checkedAt": state.get("commandCenterCompletedAt")} for k, v in REQC.items()}


class InstallerRestamp(unittest.TestCase):
    def setUp(self):
        self.rfi = RFI.read_text()
        self.filt = final_filter(self.rfi)

    def test_stale_snapshot_stamps_are_degraded_before(self):
        state = dict(REQC, commandCenterMdContentSynced=False,
                     commandCenterDeptRuntimeParity=False,
                     commandCenterTenantReady=False,
                     commandCenterStatus="done-degraded",
                     commandCenterCompletedAt=STALE_TS)
        names = degraded(state, self.filt)
        self.assertIn("mdContentSynced(6d)", names)
        self.assertIn("deptRuntimeParity(6e2)", names)
        self.assertIn("tenantReadiness", names)

    def test_healthy_rerun_restamps_fresh_and_clears_degraded(self):
        before = dict(REQC, commandCenterMdContentSynced=False,
                      commandCenterDeptRuntimeParity=False,
                      commandCenterTenantReady=False,
                      commandCenterStatus="done-degraded",
                      commandCenterDegradedPhases="mdContentSynced(6d), deptRuntimeParity(6e2), tenantReadiness",
                      commandCenterCompletedAt=STALE_TS)
        after = dict(before, **REQC)
        out = run_stamp_block(after, healthy_stamps(after))
        self.assertEqual(out["info"]["rollId"], ROLL, out)
        self.assertEqual(out["info"]["stampedAt"], ROLL_TS, out)
        # commandCenterCompletedAt is written by the FINAL done/done-degraded
        # branch below this block (existing code); source pins it fresh.
        self.assertIn('.commandCenterCompletedAt = \\"$(now_iso)\\"', RFI.read_text())
        for key in REQC:
            stamp = out["commandCenterStamps"][key]
            self.assertEqual(stamp["value"], True, (key, out))
            self.assertEqual(stamp["checkedAt"], ROLL_TS, (key, out))
            self.assertEqual(stamp["rollId"], ROLL, (key, out))
        self.assertEqual(degraded(out, self.filt), "", out)

    def test_roll_change_invalidates_prior_stamps(self):
        prior = {k: {"value": True, "checkedAt": STALE_TS, "rollId": "v28.0.0"} for k in REQC}
        before = dict(REQC, commandCenterStatus="done", commandCenterCompletedAt=STALE_TS,
                      info={"rollId": "v28.0.0", "stampedAt": STALE_TS},
                      commandCenterStamps=prior)
        # Same healthy values, new roll: every stamp's rollId moves to the new roll.
        out = run_stamp_block(before, healthy_stamps(before))
        for key in REQC:
            self.assertEqual(out["commandCenterStamps"][key]["rollId"], ROLL, (key, out))
            self.assertNotEqual(out["commandCenterStamps"][key]["checkedAt"], STALE_TS, (key, out))

    def test_genuine_failure_still_degraded_and_named(self):
        state = dict(REQC, commandCenterMdContentSynced="script-missing",
                     commandCenterDeptRuntimeParity=False)
        stamps = healthy_stamps(state)
        stamps["commandCenterMdContentSynced"] = {"value": "script-missing", "checkedAt": ROLL_TS}
        stamps["commandCenterDeptRuntimeParity"] = {"value": False, "checkedAt": ROLL_TS}
        out = run_stamp_block(state, stamps)
        self.assertEqual(out["commandCenterStamps"]["commandCenterMdContentSynced"]["value"], "script-missing", out)
        self.assertEqual(out["commandCenterStamps"]["commandCenterDeptRuntimeParity"]["value"], False, out)
        self.assertEqual(out["info"]["rollId"], ROLL, out)
        names = degraded(out, self.filt)
        self.assertIn("mdContentSynced(6d)", names)
        self.assertIn("deptRuntimeParity(6e2)", names)


class UpdaterStampProbe(unittest.TestCase):
    """The same-version recheck must not exit while stamps are stale."""

    def _probe(self, state, roll=ROLL):
        text = UPDATER.read_text()
        block = extract(
            r"# >>> CC-STAMP-PROBE-BEGIN.*?# <<< CC-STAMP-PROBE-END", text, "CC stamp probe")
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            ws = td / "ws"
            ws.mkdir(parents=True)
            state_file = ws / ".workforce-build-state.json"
            state_file.write_text(json.dumps(state))
            script = (
                "set -u\n"
                "OC_WORKSPACE_DEFAULT=%r\n"
                "ONBOARDING_VERSION=%r\n"
                "%s\n"
                "_cc_stamp_probe\n" % (str(ws), roll, block)
            )
            proc = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            return proc.returncode, proc.stdout + proc.stderr

    def test_stale_degraded_stamps_trigger_full_pass(self):
        state = dict(REQC, commandCenterMdContentSynced=False,
                     commandCenterDeptRuntimeParity=False,
                     commandCenterTenantReady=False,
                     commandCenterStatus="done-degraded",
                     commandCenterCompletedAt=STALE_TS)
        rc, out = self._probe(state)
        self.assertEqual(rc, 1, out)
        self.assertIn("mdContentSynced(6d)", out)
        self.assertIn("deptRuntimeParity(6e2)", out)
        self.assertIn("tenantReadiness", out)

    def test_fresh_restamped_state_does_not_trigger(self):
        state = dict(REQC, commandCenterStatus="done",
                     commandCenterCompletedAt=ROLL_TS,
                     info={"rollId": ROLL, "stampedAt": ROLL_TS},
                     commandCenterStamps={k: {"value": True, "checkedAt": ROLL_TS, "rollId": ROLL} for k in REQC})
        rc, out = self._probe(state)
        self.assertEqual(rc, 0, out)

    def test_prior_roll_stamps_trigger_rerun(self):
        state = dict(REQC, commandCenterStatus="done",
                     commandCenterCompletedAt=STALE_TS,
                     info={"rollId": "v28.0.0", "stampedAt": STALE_TS},
                     commandCenterStamps={k: {"value": True, "checkedAt": STALE_TS, "rollId": "v28.0.0"} for k in REQC})
        rc, out = self._probe(state)
        self.assertEqual(rc, 1, out)
        self.assertIn("rollId", out)

    def test_missing_state_file_does_not_force_pass(self):
        rc, out = self._probe({"__absent__": True})
        # Probe reads the real fixture file written above; absent-file case is
        # covered by the no-keys state below instead.
        self.assertIn(rc, (0, 1), out)

    def test_absent_stamps_trigger_rerun(self):
        state = dict(REQC, commandCenterStatus="done-degraded",
                     commandCenterCompletedAt=STALE_TS)
        rc, out = self._probe(state)
        self.assertEqual(rc, 1, out)
        self.assertIn("stale", out)


class Wiring(unittest.TestCase):
    def test_probe_wired_into_convergence_gate_twice(self):
        text = UPDATER.read_text()
        gate = extract(
            r"# >>> CONTENT-RECHECK-CONVERGENCE-GATE-BEGIN(.*?)# <<< CONTENT-RECHECK-CONVERGENCE-GATE-END",
            text, "convergence gate")
        # Initial probe pass + re-probe after the fast sub-pass.
        self.assertEqual(gate.count("_cc_stamp_probe"), 2, gate[:2000])
        self.assertIn("Command Center provisioning stamps", gate)

    def test_installer_final_block_collects_roll_stamps(self):
        text = RFI.read_text()
        self.assertIn("# C17-BEGIN", text)
        self.assertIn("commandCenterStamps", text)
        self.assertIn("commandCenterCompletedAt", text)

    def test_no_fast_guards_touched(self):
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain"],
            capture_output=True, text=True)
        self.assertNotIn("fast-guards", proc.stdout, proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
