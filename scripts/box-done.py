#!/usr/bin/env python3
"""box-done.py - the one verdict a roll may not call a box done without (ROW P2).

Today's roll called the operator Mac's update finished while the box still had
70 agents and no consolidation marker. The done word was measured from "the
update finished", never from "the box is consolidated". This script is that
missing stop condition: it asks the repository's own converter for the box's
consolidation word and refuses DONE unless the box proves it.

    python3 -I scripts/box-done.py --root <box root> [--slug NAME] [--json]
        [--proof-output FILE] [--updater-receipt FILE]

Last line of standard output, always::

    BOX-DONE <slug>: DONE
    BOX-DONE <slug>: NOT DONE (<reason>; <reason>; ...)
    BOX-DONE <slug>: UNREAD (<what could not be read>)

Exit codes: 0 DONE, 1 NOT DONE, 2 UNREAD. UNREAD is never a pass.

What counts as DONE (fix/blocker-b5-done-gate)
---------------------------------------------
* ``consolidated`` from the converter AND ``marker=core-v1`` AND
  ``phase=retired`` AND the live roster equals the planner's expected roster
  (an empty expected list is NOT a match: a planner that cannot name the
  expected roster cannot prove anything), AND the consolidation proof
  verdict is ``CONSOLIDATED``, AND the updater receipt shows rc 0.
  The proof verdict is read from ``--proof-output`` (a saved
  consolidation-proof.py verify output file), else from
  ``$FCR_BD_PROOF_OUTPUT``, else from ``<root>/state-snapshots/
  consolidation-proof-output.txt``. The updater receipt is read from
  ``--updater-receipt``, else ``$FCR_BD_UPDATER_RECEIPT``, else the newest
  finished ``<root>/fleet-refresh/bfr/status-*`` roll job file. A missing
  or unreadable proof or updater receipt is NOT DONE with the missing
  input named - never DONE.
* ``not-applicable`` ONLY when the box's build-state file exists, parses, and
  its ``interviewComplete`` is not ``true``. A box that says it finished its
  interview but has no departments tree is a fault, never "not applicable".
  A not-applicable box needs no proof or updater receipt: there is nothing
  consolidated to prove and no update was expected.
* Everything else - ``work``, ``refused``, ``retire-pending``, ``failed``, a
  missing or unparseable ``STATUS=`` line, a converter that cannot be found -
  is NOT DONE. A converter that is absent or unreadable is UNREAD (exit 2).

Read-only on the box: it writes nothing anywhere. It never prints a setting
value, a token, a chat id or a name - ids, counts, words and reasons only.

The converter that is run is the one beside this script (the checkout under
review), never the box's possibly-old copy. ``FCR_BD_CONVERT`` overrides it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERT = Path(os.environ.get("FCR_BD_CONVERT")
               or HERE.parent / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py")
# B5: DONE also needs proof CONSOLIDATED + updater rc 0. Env overrides keep
# wrapper callers and fixtures explicit; defaults read the box's own files.
PROOF_OUTPUT_ENV = os.environ.get("FCR_BD_PROOF_OUTPUT") or ""
UPDATER_RECEIPT_ENV = os.environ.get("FCR_BD_UPDATER_RECEIPT") or ""
STATUS_RE = re.compile(
    r"core-convert: STATUS=(?P<word>[a-z-]+) live=(?P<live>\d+) expected=(?P<expected>\d+)"
    r" added=(?P<added>\d+) retired=(?P<retired>\d+) kept=(?P<kept>\d+) reason=(?P<reason>.*)")
TIMEOUT = 600


def emit(verdict, slug, reasons, word=None, live=None, expected=None, as_json=False):
    word_text = word or "unknown"
    if verdict == "DONE":
        line = "BOX-DONE %s: DONE" % slug
    elif verdict == "UNREAD":
        line = "BOX-DONE %s: UNREAD (%s)" % (slug, "; ".join(reasons))
    else:
        line = "BOX-DONE %s: NOT DONE (%s)" % (slug, "; ".join(reasons))
    if as_json:
        print(json.dumps({"slug": slug, "verdict": verdict, "word": word,
                          "live": live, "expected": expected,
                          "reasons": reasons, "line": line}, indent=2, sort_keys=True))
    print(line)
    return {"DONE": 0, "NOT DONE": 1, "UNREAD": 2}[verdict]


def read_state(root):
    """(state_or_None, problem_or_None). A state file that will not parse is a problem."""
    path = Path(root) / "workspace" / ".workforce-build-state.json"
    if not path.is_file():
        return None, "the build-state file is absent (%s)" % path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "the build-state file will not parse"
    if not isinstance(data, dict):
        return None, "the build-state file is not an object"
    return data, None


def run_converter(root):
    """(stdout_text, None) or (None, unread_reason)."""
    if not CONVERT.is_file():
        return None, "the converter is not in this checkout (%s)" % CONVERT
    try:
        proc = subprocess.run([sys.executable, "-I", str(CONVERT), "--root", str(root),
                               "--status", "--json"],
                              capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "the converter did not answer within %d seconds" % TIMEOUT
    out = proc.stdout or ""
    if not STATUS_RE.search(out):
        return None, "the converter printed no core-convert STATUS= line"
    return out, None


def proof_problem(root, proof_output=None):
    """None when proof says CONSOLIDATED, else the NOT DONE reason naming it.

    Reads the verify verdict line only - never a bare file presence.
    """
    path = None
    shown = None
    if proof_output:
        path = Path(proof_output)
        shown = str(proof_output)
    elif PROOF_OUTPUT_ENV:
        path = Path(PROOF_OUTPUT_ENV)
        shown = PROOF_OUTPUT_ENV
    else:
        cand = Path(root) / "state-snapshots" / "consolidation-proof-output.txt"
        if cand.is_file():
            path = cand
            shown = str(cand)
    if path is None:
        return ("consolidation proof missing (no proof output file; pass "
                "--proof-output or FCR_BD_PROOF_OUTPUT, or save verify output to "
                "state-snapshots/consolidation-proof-output.txt under the box root)")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "consolidation proof unreadable (%s)" % shown
    verdict_lines = [ln.strip() for ln in text.splitlines()
                     if ln.strip().startswith("CONSOLIDATION-PROOF:")]
    if not verdict_lines:
        return "consolidation proof has no verdict line (%s)" % shown
    verdict = verdict_lines[-1]
    if verdict.startswith("CONSOLIDATION-PROOF: CONSOLIDATED"):
        return None
    if verdict.startswith("CONSOLIDATION-PROOF: NOT CONSOLIDATED"):
        return "consolidation proof NOT CONSOLIDATED (%s)" % verdict
    if verdict.startswith("CONSOLIDATION-PROOF: UNREAD"):
        return "consolidation proof UNREAD (%s)" % verdict
    if verdict.startswith("CONSOLIDATION-PROOF: NOT APPLICABLE"):
        return "consolidation proof NOT APPLICABLE (%s)" % verdict
    return "consolidation proof unknown verdict (%s)" % verdict


def updater_problem(root, updater_receipt=None):
    """None when the roll job receipt shows updater rc 0, else the reason.

    Receipt shape is the bfr-roll box job status file:
    <root>/fleet-refresh/bfr/status-<roll> with ``updater_rc=<n>`` (and
    ``rc=<n>``). The newest finished job wins. JSON receipts carrying
    ``updater_rc``/``rc`` fields are accepted too (--updater-receipt).
    """
    path = None
    shown = None
    if updater_receipt:
        path = Path(updater_receipt)
        shown = str(updater_receipt)
    elif UPDATER_RECEIPT_ENV:
        path = Path(UPDATER_RECEIPT_ENV)
        shown = UPDATER_RECEIPT_ENV
    else:
        d = Path(root) / "fleet-refresh" / "bfr"
        cands = []
        if d.is_dir():
            for c in d.glob("status-*"):
                if c.is_file():
                    cands.append(c)
        finished = []
        for c in cands:
            try:
                t = c.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if re.search(r"^finished=", t, re.M):
                finished.append((c.stat().st_mtime, c, t))
        if finished:
            finished.sort()
            path = finished[-1][1]
            shown = str(path)
            text = finished[-1][2]
            return _updater_rc_problem(text, shown)
        path = None
    if path is None:
        return ("updater receipt missing (no finished roll job status under "
                "fleet-refresh/bfr/status-*; pass --updater-receipt or "
                "FCR_BD_UPDATER_RECEIPT)")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "updater receipt unreadable (%s)" % shown
    return _updater_rc_problem(text, shown)


def _updater_rc_problem(text, shown):
    # JSON receipt: {"updater_rc": 0} / {"rc": 0}
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            data = None
        if isinstance(data, dict):
            rc = data.get("updater_rc", data.get("rc"))
            if rc is None:
                return "updater receipt has no rc field (%s)" % shown
            return None if str(rc) == "0" else "updater rc=%s, not 0 (%s)" % (rc, shown)
    m = None
    for m in re.finditer(r"^updater_rc=(\S+)", text, re.M):
        pass
    if m:
        return None if m.group(1) == "0" else "updater rc=%s, not 0 (%s)" % (m.group(1), shown)
    m = None
    for m in re.finditer(r"^rc=(\S+)", text, re.M):
        pass
    if m:
        return None if m.group(1) == "0" else "updater rc=%s, not 0 (%s)" % (m.group(1), shown)
    return "updater receipt has no rc field (%s)" % shown


def decide(root, slug, as_json=False, proof_output=None, updater_receipt=None):
    state, state_problem = read_state(root)
    out, unread = run_converter(root)
    if unread:
        return emit("UNREAD", slug, [unread], as_json=as_json)

    match = None
    for match in STATUS_RE.finditer(out):
        pass
    word = match.group("word")
    live = int(match.group("live"))
    expected = int(match.group("expected"))
    reason = (match.group("reason") or "-").strip()

    if word == "consolidated":
        problems = []
        # The word alone is not enough: a converter that says consolidated
        # without a marker, without the final phase, or with counts that do not
        # match is exactly the false green this gate exists to stop.
        body = {}
        start = out.find("{")
        if start >= 0:
            try:
                body = json.loads(out[start:out.rindex("}") + 1])
            except ValueError:
                body = {}
        if not isinstance(body, dict):
            body = {}
        # The status object is the same data the STATUS line summarizes; when it
        # parses, its counts are the authoritative ones (a line and an object
        # that disagree is itself a fault the body check below will name).
        if isinstance(body.get("live"), int):
            live = body["live"]
        if isinstance(body.get("expected"), int):
            expected = body["expected"]
        if body.get("marker") != "core-v1":
            problems.append("no consolidation marker (marker=%s)" % (body.get("marker") or "none"))
        if str(body.get("phase") or "") != "retired":
            problems.append("not in the retired phase (phase=%s)" % (body.get("phase") or "none"))
        if expected <= 0:
            problems.append("the planner named no expected roster")
        elif live != expected:
            problems.append("live roster %d is not the expected %d" % (live, expected))
        if not body:
            problems.append("the converter printed no status object to check")
        if problems:
            return emit("NOT DONE", slug, problems, word=word, live=live,
                        expected=expected, as_json=as_json)
        # B5: converter words alone were the false green. DONE also needs the
        # proof verdict CONSOLIDATED and updater rc 0 - fail closed naming
        # each missing or failing input. X2 latch semantics: completed=false
        # / unreadable convert receipts still NOT DONE via the converter word
        # above; a missing proof or updater receipt is never DONE either.
        gate = proof_problem(root, proof_output)
        if gate:
            return emit("NOT DONE", slug, [gate], word=word, live=live,
                        expected=expected, as_json=as_json)
        gate = updater_problem(root, updater_receipt)
        if gate:
            return emit("NOT DONE", slug, [gate], word=word, live=live,
                        expected=expected, as_json=as_json)
        return emit("DONE", slug, [], word=word, live=live, expected=expected,
                    as_json=as_json)

    if word == "not-applicable":
        if state_problem:
            return emit("UNREAD", slug, [state_problem], word=word, as_json=as_json)
        if state.get("interviewComplete") is True:
            return emit("NOT DONE", slug,
                        ["the interview is complete but the converter says not applicable (%s)"
                         % (reason or "no reason")], word=word, as_json=as_json)
        return emit("DONE", slug, [], word=word, live=live, expected=expected,
                    as_json=as_json)

    return emit("NOT DONE", slug, ["converter status %s (%s)" % (word, reason or "no reason")],
                word=word, live=live, expected=expected, as_json=as_json)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Box done = consolidated, or it is not done")
    parser.add_argument("--root", required=True, help="the box root (holds openclaw.json)")
    parser.add_argument("--slug", help="the box's name for the printed line")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--proof-output",
                        help="saved consolidation-proof.py verify output file "
                             "(default: $FCR_BD_PROOF_OUTPUT or "
                             "<root>/state-snapshots/consolidation-proof-output.txt)")
    parser.add_argument("--updater-receipt",
                        help="roll job status file or JSON receipt with updater rc "
                             "(default: $FCR_BD_UPDATER_RECEIPT or newest finished "
                             "<root>/fleet-refresh/bfr/status-*)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    slug = args.slug or root.name or "box"
    if not root.is_dir():
        return emit("UNREAD", slug, ["the box root is not a directory (%s)" % root],
                    as_json=args.json)
    return decide(root, slug, as_json=args.json,
                  proof_output=args.proof_output,
                  updater_receipt=args.updater_receipt)


if __name__ == "__main__":
    raise SystemExit(main())
