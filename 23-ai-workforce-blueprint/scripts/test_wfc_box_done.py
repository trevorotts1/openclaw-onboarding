#!/usr/bin/env python3
"""test_wfc_box_done.py - ROW P2: a roll never calls a box done unless it is consolidated.

Today's roll called the operator Mac's update finished with 70 agents and no
consolidation marker. ``scripts/box-done.py`` is the stop condition that makes
that impossible: it asks the repository's converter for the box's word and
prints DONE only when the box proves CONSOLIDATED (or its interview never
completed).

Every case here proves one half of the discrimination:

* the DONE branch is reachable (a converted box, a never-interviewed box);
* every near-miss is NOT DONE (a consolidated word with no marker, with the
  wrong phase, with live != expected, with an empty expected roster; work;
  refused; retire-pending; failed);
* what cannot be read is UNREAD and never a pass (no STATUS line, a missing
  converter, a not-applicable word with no build-state file);
* the real converter on an unconverted box is NOT DONE, exit 1 - the exact
  facts of today's Mac;
* the receipt wrapper's ``--done`` passes the verdict through unchanged and
  refuses to be combined with ``--workspace``.

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_box_done.py
Writes only inside its own temporary folder.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
BOX_DONE = REPO / "scripts" / "box-done.py"
RECEIPT = REPO / "scripts" / "fleet-consolidation-receipt.sh"
REAL_CONVERT = HERE / "core-company-convert.py"

FAILS = []
CASES = 0


def check(name, cond):
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


FAKE = r'''#!/usr/bin/env python3
import json, sys
BODY = json.loads(sys.argv[1])
STATUS = sys.argv[2]
if BODY is not None:
    print(json.dumps(BODY, indent=2, sort_keys=True))
if STATUS != "":
    print(STATUS)
'''


ROLL = "fixture-roll"


def make_box(root: Path, interview=True, state=True, proof=True, updater_rc="0"):
    root.mkdir(parents=True, exist_ok=True)
    (root / "openclaw.json").write_text(json.dumps({"agents": {"entries": {}}}),
                                        encoding="utf-8")
    if state:
        (root / "workspace").mkdir(exist_ok=True)
        (root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"interviewComplete": interview, "status": "complete"}),
            encoding="utf-8")
    # B5 defaults: a consolidated box carries proof + updater receipts so the
    # pre-B5 DONE cases stay reachable. Pass proof=False / updater_rc=None
    # for the missing-input cases.
    if proof:
        snap = root / "state-snapshots"
        snap.mkdir(exist_ok=True)
        (snap / ("consolidation-proof-%s.txt" % ROLL)).write_text(
            "CONSOLIDATION-PROOF: CONSOLIDATED agents=34 expected=34 folded=36 sops=1 files=1 roll=%s\n" % ROLL,
            encoding="utf-8")
    if updater_rc is not None:
        job = root / "fleet-refresh" / "bfr"
        job.mkdir(parents=True, exist_ok=True)
        (job / ("status-%s" % ROLL)).write_text(
            "updater_rc=%s\nrc=%s\nfinished=2026-12-12T00:00:00Z\n" % (updater_rc, updater_rc),
            encoding="utf-8")
    return root


def run(script, box, fake=None, extra=(), roll=True):
    env = dict(os.environ)
    if fake is not None:
        env["FCR_BD_CONVERT"] = str(fake)
    argv = [sys.executable, "-I", str(script), "--root", str(box), "--slug", "fixture"]
    if roll:
        argv.extend(["--roll-id", ROLL])
    argv.extend(extra)
    return subprocess.run(argv, capture_output=True, text=True, env=env, timeout=300)


def status(json_body, word, live=34, expected=34, reason="-"):
    return ("core-convert: STATUS=%s live=%d expected=%d added=0 retired=46 kept=17 reason=%s"
            % (word, live, expected, reason))


def write_fake(tmp: Path, name, body, status_line):
    path = tmp / name
    path.write_text("#!/usr/bin/env python3\nimport json, sys\n"
                    "BODY = json.loads(%r)\nSTATUS = %r\n"
                    "if BODY is not None:\n    print(json.dumps(BODY, indent=2, sort_keys=True))\n"
                    "if STATUS:\n    print(STATUS)\n"
                    % (json.dumps(body) if body is not None else "null", status_line),
                    encoding="utf-8")
    path.chmod(0o755)
    return path


def main():
    if not BOX_DONE.is_file():
        print("FAIL scripts/box-done.py is missing")
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="box-done-test-"))
    try:
        box = make_box(tmp / "box")

        # --- the DONE branch is reachable -----------------------------------
        good_body = {"marker": "core-v1", "phase": "retired", "live": 34,
                     "expected": 34, "status": "consolidated"}
        fake = write_fake(tmp, "conv-consolidated",
                          good_body, status(good_body, "consolidated"))
        r = run(BOX_DONE, box, fake)
        check("d1 a consolidated box with marker, retired phase and equal counts is DONE",
              r.returncode == 0 and "BOX-DONE fixture: DONE" in r.stdout)
        check("d2 the DONE line carries no reason text",
              "BOX-DONE fixture: DONE (" not in r.stdout)

        # --- every near-miss is NOT DONE ------------------------------------
        near = [
            ("m1 no marker", dict(good_body, marker=None)),
            ("m2 wrong phase", dict(good_body, phase="added")),
            ("m3 live != expected", dict(good_body, live=70, expected=34)),
            ("m4 empty expected roster", dict(good_body, expected=0, live=0)),
        ]
        for name, body in near:
            f = write_fake(tmp, name.split()[0], body, status(body, "consolidated"))
            r = run(BOX_DONE, box, f)
            ok = r.returncode == 1 and "NOT DONE" in r.stdout
            if name.startswith("m3"):
                ok = ok and "70" in r.stdout and "34" in r.stdout
            if name.startswith("m1"):
                ok = ok and "marker" in r.stdout
            check("d3 %s is NOT DONE with its reason named" % name, ok)

        for word in ("work", "refused", "retire-pending", "failed"):
            f = write_fake(tmp, "conv-" + word, None, status(None, word, reason="a reason"))
            r = run(BOX_DONE, box, f)
            check("d4 converter word %s is NOT DONE (exit 1)" % word,
                  r.returncode == 1 and "NOT DONE" in r.stdout and word in r.stdout)

        # --- what cannot be read is UNREAD, never a pass --------------------
        f = write_fake(tmp, "conv-silent", None, "")
        r = run(BOX_DONE, box, f)
        check("u1 a converter with no STATUS line is UNREAD (exit 2, never DONE)",
              r.returncode == 2 and "UNREAD" in r.stdout)

        missing = tmp / "not-a-converter.py"
        r = run(BOX_DONE, box, missing)
        check("u2 a missing converter is UNREAD (exit 2, never DONE)",
              r.returncode == 2 and "UNREAD" in r.stdout)

        na = {"marker": None, "phase": None, "live": 70, "expected": 0,
              "status": "not-applicable"}
        na_fake = write_fake(tmp, "conv-na", na, status(None, "not-applicable",
                                                       live=70, expected=0,
                                                       reason="interview not complete"))
        no_state = make_box(tmp / "box-no-state", state=False)
        r = run(BOX_DONE, no_state, na_fake)
        check("u3 not-applicable with no build-state file is UNREAD (never DONE)",
              r.returncode == 2 and "UNREAD" in r.stdout)

        # --- not-applicable: only a box that never finished its interview ---
        never = make_box(tmp / "box-never", interview=False)
        r = run(BOX_DONE, never, na_fake)
        check("n1 a box whose interview never completed is DONE as not-applicable",
              r.returncode == 0 and "BOX-DONE fixture: DONE" in r.stdout)

        finished = make_box(tmp / "box-finished", interview=True)
        r = run(BOX_DONE, finished, na_fake)
        check("n2 a finished interview with no departments tree is NOT DONE, never not-applicable",
              r.returncode == 1 and "interview is complete" in r.stdout)

        # --- the control: the real converter on an unconverted box ----------
        bare = make_box(tmp / "box-bare")
        env = dict(os.environ)
        env["FCR_BD_CONVERT"] = str(REAL_CONVERT)
        r = subprocess.run([sys.executable, "-I", str(BOX_DONE), "--root", str(bare),
                            "--slug", "control"], capture_output=True, text=True,
                           env=env, timeout=600)
        check("c1 the real converter on an unconverted box is NOT DONE, exit 1",
              r.returncode == 1 and "NOT DONE" in r.stdout)
        check("c2 the control can never print DONE", "control: DONE" not in r.stdout)
        check("c3 the control names a concrete reason, not a bare word",
              "NOT DONE (" in r.stdout and "NOT DONE (-)" not in r.stdout)

        # --- the receipt wrapper passes the verdict through -----------------
        r = subprocess.run(["bash", str(RECEIPT), "--done", str(box), "--slug", "via-receipt"],
                           capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, FCR_BD_CONVERT=str(na_fake)))
        check("w1 --done on a not-applicable-but-finished box passes exit 1 through",
              r.returncode == 1 and "BOX-DONE via-receipt: NOT DONE" in r.stdout)
        wf = write_fake(tmp, "conv-again", good_body, status(good_body, "consolidated"))
        r = subprocess.run(["bash", str(RECEIPT), "--done", str(box), "--slug", "via-receipt",
                            "--roll-id", ROLL],
                           capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, FCR_BD_CONVERT=str(wf)))
        check("w2 --done on a consolidated box exits 0", r.returncode == 0)

        # --- B5: DONE needs proof CONSOLIDATED + updater rc 0 -----------------
        # Matrix: consolidated+rc0 -> DONE (d1/w2 above); not-consolidated ->
        # NOT DONE; UNREAD proof -> NOT DONE; updater rc nonzero -> NOT DONE;
        # missing proof -> NOT DONE naming it. X2 latch: updater rc 0 alone
        # never decides - the converter/proof verdicts still govern.
        def b5_box(name, proof_text=None, updater=None, proof_name=None,
                   status_name=None):
            b = make_box(tmp / name, proof=False, updater_rc=None)
            if proof_text is not None:
                snap = b / "state-snapshots"
                snap.mkdir(exist_ok=True)
                pn = proof_name or ("consolidation-proof-%s.txt" % ROLL)
                (snap / pn).write_text(proof_text, encoding="utf-8")
            if updater is not None:
                job = b / "fleet-refresh" / "bfr"
                job.mkdir(parents=True, exist_ok=True)
                sn = status_name or ("status-%s" % ROLL)
                (job / sn).write_text(updater, encoding="utf-8")
            return b

        good_proof = ("CONSOLIDATION-PROOF: CONSOLIDATED agents=34 expected=34 "
                      "folded=36 sops=1 files=1 roll=%s\n" % ROLL)
        good_upd = "updater_rc=0\nrc=0\nfinished=2026-12-12T00:00:00Z\n"
        b5 = b5_box("box-b5-good", good_proof, good_upd)
        r = run(BOX_DONE, b5, wf)
        check("b5 consolidated + proof CONSOLIDATED + updater rc0 is DONE",
              r.returncode == 0 and "BOX-DONE fixture: DONE" in r.stdout)

        b5 = b5_box("box-b5-notcons", "CONSOLIDATION-PROOF: NOT CONSOLIDATED (14 reasons)\nREASON D1: x\n", good_upd)
        r = run(BOX_DONE, b5, wf)
        check("b5 proof NOT CONSOLIDATED with updater rc0 is NOT DONE naming proof",
              r.returncode == 1 and "NOT DONE" in r.stdout and "NOT CONSOLIDATED" in r.stdout)

        b5 = b5_box("box-b5-unread", "CONSOLIDATION-PROOF: UNREAD (cc_db_path_missing: snapshot records no Command Center DB path)\n", good_upd)
        r = run(BOX_DONE, b5, wf)
        check("b5 proof UNREAD with updater rc0 is NOT DONE naming UNREAD",
              r.returncode == 1 and "NOT DONE" in r.stdout and "UNREAD" in r.stdout and "cc_db_path_missing" in r.stdout)

        b5 = b5_box("box-b5-updrc", good_proof, "updater_rc=2\nrc=2\nfinished=2026-12-12T00:00:00Z\n")
        r = run(BOX_DONE, b5, wf)
        check("b5 updater rc=2 with proof CONSOLIDATED is NOT DONE naming updater rc",
              r.returncode == 1 and "NOT DONE" in r.stdout and "updater rc=2" in r.stdout)

        b5 = b5_box("box-b5-noproof", None, good_upd)
        r = run(BOX_DONE, b5, wf)
        check("b5 missing proof file is NOT DONE naming proof missing",
              r.returncode == 1 and "NOT DONE" in r.stdout and "proof missing" in r.stdout)

        b5 = b5_box("box-b5-noupd", good_proof, None)
        r = run(BOX_DONE, b5, wf)
        check("b5 missing updater receipt is NOT DONE naming updater receipt missing",
              r.returncode == 1 and "NOT DONE" in r.stdout and "updater receipt missing" in r.stdout)

        # --- B5 round1: stale / disagreeing current-roll binding ------------
        b5 = b5_box("box-b5-noroll", good_proof, good_upd)
        r = run(BOX_DONE, b5, wf, roll=False)
        check("b5r no roll id on consolidated box is NOT DONE naming roll id",
              r.returncode == 1 and "NOT DONE" in r.stdout and "roll id" in r.stdout)

        b5 = b5_box("box-b5-staleupd",
                    good_proof, good_upd, status_name="status-old-roll")
        r = run(BOX_DONE, b5, wf)
        check("b5r stale updater from older roll is NOT DONE naming updater missing",
              r.returncode == 1 and "NOT DONE" in r.stdout
              and "updater receipt missing" in r.stdout)

        b5 = b5_box("box-b5-staleproof",
                    "CONSOLIDATION-PROOF: CONSOLIDATED agents=34 expected=34 roll=old-roll\n",
                    good_upd, proof_name="consolidation-proof-output.txt")
        r = run(BOX_DONE, b5, wf)
        check("b5r stale legacy proof naming another roll is NOT DONE naming stale",
              r.returncode == 1 and "NOT DONE" in r.stdout and "stale" in r.stdout)

        b5 = b5_box("box-b5-disagree", good_proof,
                    "updater_rc=0\nrc=2\nfinished=2026-12-12T00:00:00Z\n")
        r = run(BOX_DONE, b5, wf)
        check("b5r updater_rc=0 rc=2 disagree is NOT DONE naming disagree",
              r.returncode == 1 and "NOT DONE" in r.stdout and "disagree" in r.stdout)

        b5 = b5_box("box-b5-paused", good_proof,
                    "updater_rc=0\nrc=0\npreflight_paused=yes\nfinished=2026-12-12T00:00:00Z\n")
        r = run(BOX_DONE, b5, wf)
        check("b5r preflight_paused=yes with rc0 is NOT DONE naming paused",
              r.returncode == 1 and "NOT DONE" in r.stdout and "paused" in r.stdout)

        b5 = b5_box("box-b5-unfinished", good_proof,
                    "updater_rc=0\nrc=0\n")
        r = run(BOX_DONE, b5, wf)
        check("b5r unfinished current status is NOT DONE naming unfinished",
              r.returncode == 1 and "NOT DONE" in r.stdout and "unfinished" in r.stdout)

        # Wrapper forwards B5 inputs unchanged.
        b5 = b5_box("box-b5-wrap", None, None)
        pf = tmp / ("proof-%s.txt" % ROLL)
        pf.write_text(good_proof, encoding="utf-8")
        uf = tmp / ("status-%s" % ROLL)
        uf.write_text(good_upd, encoding="utf-8")
        r = subprocess.run(["bash", str(RECEIPT), "--done", str(b5), "--slug", "via-receipt",
                            "--roll-id", ROLL,
                            "--proof-output", str(pf), "--updater-receipt", str(uf)],
                           capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, FCR_BD_CONVERT=str(wf)))
        check("b5 wrapper --done forwards proof+updater and exits 0 on green inputs",
              r.returncode == 0 and "BOX-DONE via-receipt: DONE" in r.stdout)
        r = subprocess.run(["bash", str(RECEIPT), "--done", str(box), "--workspace", str(box)],
                           capture_output=True, text=True, timeout=300)
        check("w3 --done cannot be combined with --workspace",
              r.returncode == 2 and "cannot be combined" in r.stderr)

        # --- --json carries the same verdict -------------------------------
        r = subprocess.run([sys.executable, "-I", str(BOX_DONE), "--root", str(box),
                            "--slug", "fixture", "--json"],
                           capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, FCR_BD_CONVERT=str(na_fake)))
        body = None
        try:
            body = json.loads(r.stdout[:r.stdout.rindex("}") + 1])
        except ValueError:
            body = None
        check("j1 --json carries verdict, word and the printed line",
              isinstance(body, dict) and body.get("verdict") == "NOT DONE"
              and body.get("line", "").startswith("BOX-DONE fixture:")
              and body.get("word") == "not-applicable")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILS:
        print("FAIL %d of %d cases: %s" % (len(FAILS), CASES, FAILS))
        return 1
    print("PASS %d cases" % CASES)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
