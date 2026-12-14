#!/usr/bin/env python3
"""box-done.py - the one verdict a roll may not call a box done without (ROW P2).

Today's roll called the operator Mac's update finished while the box still had
70 agents and no consolidation marker. The done word was measured from "the
update finished", never from "the box is consolidated". This script is that
missing stop condition: it asks the repository's own converter for the box's
consolidation word and refuses DONE unless the box proves it.

    python3 -I scripts/box-done.py --root <box root> [--slug NAME] [--json]
        [--roll-id ID] [--roll-dir DIR]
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
  Both inputs are bound to the CURRENT roll: ``--roll-id ID`` (or
  ``$FCR_BD_ROLL_ID``) is required on the consolidated path, or a
  ``--roll-dir DIR`` whose basename is the roll id plus receipts named
  for that roll. Explicit ``--proof-output`` / ``--updater-receipt``
  paths (or ``$FCR_BD_PROOF_OUTPUT`` / ``$FCR_BD_UPDATER_RECEIPT``) for
  the current roll win. Defaults read only inside the current roll: the
  status file ``<root>/fleet-refresh/bfr/status-<roll>``, and the
  per-roll proof output
  ``<root>/state-snapshots/consolidation-proof-<roll>.txt`` (the legacy
  ``consolidation-proof-output.txt`` is accepted only when its newest
  verdict line names the current roll id). A stale file from another
  roll, an unfinished status, a ``preflight_paused=yes`` status, or
  ``updater_rc`` and ``rc`` that disagree or are not both 0 is NOT DONE
  naming the input - never DONE. Without a current roll id the
  consolidated path is NOT DONE (fail closed).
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
# B5 round1: proof+updater bound to the CURRENT roll. Env overrides keep
# wrapper callers explicit; defaults read only inside the current roll.
PROOF_OUTPUT_ENV = os.environ.get("FCR_BD_PROOF_OUTPUT") or ""
UPDATER_RECEIPT_ENV = os.environ.get("FCR_BD_UPDATER_RECEIPT") or ""
ROLL_ID_ENV = os.environ.get("FCR_BD_ROLL_ID") or ""
STATUS_RE = re.compile(
    r"core-convert: STATUS=(?P<word>[a-z-]+) live=(?P<live>\d+) expected=(?P<expected>\d+)"
    r" added=(?P<added>\d+) retired=(?P<retired>\d+) kept=(?P<kept>\d+) reason=(?P<reason>.*)")
TIMEOUT = 600
VERSION = 2  # Z07: versioned result; missing evidence fails closed


def emit(verdict, slug, reasons, word=None, live=None, expected=None, as_json=False,
         result=None):
    """Print the verdict line (unchanged contract) and, with --json, ONE
    versioned result. Z07/B1: chart, receipt and ledger read this object
    instead of re-deriving the verdict from the line. `result` carries the
    extra contract keys (client, attempt, pins, scope, evidence, checks,
    pending_work) built by decide(); its verdict/reasons always come from here
    so the line and the JSON can never disagree."""
    if verdict == "DONE":
        line = "BOX-DONE %s: DONE" % slug
    elif verdict == "UNREAD":
        line = "BOX-DONE %s: UNREAD (%s)" % (slug, "; ".join(reasons))
    else:
        line = "BOX-DONE %s: NOT DONE (%s)" % (slug, "; ".join(reasons))
    if as_json:
        doc = {"tool": "box-done", "version": VERSION, "mode": "decide",
               "slug": slug, "verdict": verdict, "word": word,
               "live": live, "expected": expected,
               "reasons": reasons, "line": line,
               "checks": [{"id": i + 1, "reason": r} for i, r in enumerate(reasons)],
               "pending_work": [] if verdict == "DONE" else list(reasons),
               "client": "", "attempt": "", "pins": {}, "scope": {}, "evidence": {}}
        if isinstance(result, dict):
            doc.update(result)
        print(json.dumps(doc, indent=2, sort_keys=True))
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
    """(stdout_text, unread_reason, rc). Unread only when no word can be read."""
    if not CONVERT.is_file():
        return None, "the converter is not in this checkout (%s)" % CONVERT, None
    try:
        proc = subprocess.run([sys.executable, "-I", str(CONVERT), "--root", str(root),
                               "--status", "--json"],
                              capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "the converter did not answer within %d seconds" % TIMEOUT, None
    out = proc.stdout or ""
    # Z07/B2: blank output at rc 0 is not evidence, and neither is a nonzero
    # child. A nonzero exit WITH a readable STATUS= line keeps its own word
    # (that is an existing specific diagnostic - e.g. STATUS=divergent when
    # the roster proves nothing); decide() then refuses DONE on the rc. A
    # nonzero exit with no line at all is UNREAD, never a word.
    if not out.strip():
        return None, "the converter printed nothing (rc=%s, blank output)" % proc.returncode, proc.returncode
    if not STATUS_RE.search(out):
        return None, ("the converter printed no core-convert STATUS= line (rc=%s)"
                      % proc.returncode), proc.returncode
    return out, None, proc.returncode


def _in_roll_window(path, roll_id):
    """Explicit receipt path belongs to the current roll when it names the
    roll id, sits under a roll-id directory, or carries roll=<id>."""
    if not roll_id:
        return False
    p = str(path)
    if roll_id in p:
        return True
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(re.search(r"(?:^|\s)roll=%s\b" % re.escape(roll_id), text))


def proof_problem(root, proof_output=None, roll_id=None):
    """None when the CURRENT roll's proof says CONSOLIDATED, else reason.

    Reads the newest verify verdict line only - never bare presence.
    Explicit paths must belong to the current roll; defaults read only
    ``consolidation-proof-<roll>.txt`` (legacy shared file accepted only
    when its verdict line names the roll id). Stale = NOT DONE.
    """
    roll_id = roll_id or ""
    path = None
    shown = None
    explicit = bool(proof_output or PROOF_OUTPUT_ENV)
    if proof_output:
        path, shown = Path(proof_output), str(proof_output)
    elif PROOF_OUTPUT_ENV:
        path, shown = Path(PROOF_OUTPUT_ENV), PROOF_OUTPUT_ENV
    else:
        if not roll_id:
            return ("consolidation proof missing (no current roll id; pass "
                    "--roll-id/--roll-dir or FCR_BD_ROLL_ID, or --proof-output "
                    "for the current roll)")
        cand = Path(root) / "state-snapshots" / ("consolidation-proof-%s.txt" % roll_id)
        if cand.is_file():
            path, shown = cand, str(cand)
        else:
            legacy = (Path(root) / "state-snapshots"
                      / "consolidation-proof-output.txt")
            if legacy.is_file():
                path, shown = legacy, str(legacy)
    if path is None:
        return ("consolidation proof missing (no proof output for roll %s; pass "
                "--proof-output for the current roll or save verify output to "
                "state-snapshots/consolidation-proof-%s.txt under the box root)"
                % (roll_id or "?", roll_id or "?"))
    if explicit and not _in_roll_window(path, roll_id):
        return ("consolidation proof stale: %s is not for current roll %s"
                % (shown, roll_id or "?"))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "consolidation proof unreadable (%s)" % shown
    verdict_lines = [ln.strip() for ln in text.splitlines()
                     if ln.strip().startswith("CONSOLIDATION-PROOF:")
                     or ln.strip().startswith("READY-CHECK:")]
    if not verdict_lines:
        return "consolidation proof has no verdict line (%s)" % shown
    verdict = verdict_lines[-1]
    if path.name == "consolidation-proof-output.txt" and roll_id \
            and roll_id not in verdict:
        return ("consolidation proof stale: %s verdict does not name current "
                "roll %s (%s)" % (shown, roll_id, verdict))
    if verdict.startswith("CONSOLIDATION-PROOF: CONSOLIDATED") or verdict == "READY-CHECK: READY":
        return None
    if verdict.startswith("CONSOLIDATION-PROOF: NOT CONSOLIDATED"):
        return "consolidation proof NOT CONSOLIDATED (%s)" % verdict
    if verdict.startswith("READY-CHECK: NOT READY"):
        return "ready-check NOT READY (%s)" % verdict
    if verdict.startswith("CONSOLIDATION-PROOF: UNREAD"):
        return "consolidation proof UNREAD (%s)" % verdict
    if verdict.startswith("CONSOLIDATION-PROOF: NOT APPLICABLE"):
        return "consolidation proof NOT APPLICABLE (%s)" % verdict
    return "consolidation proof unknown verdict (%s)" % verdict


def updater_problem(root, updater_receipt=None, roll_id=None):
    """None when the CURRENT roll's job finished with updater_rc==0 AND
    rc==0 and no preflight pause, else the NOT DONE reason naming it.

    Receipt shape is the bfr-roll box job status file
    ``<root>/fleet-refresh/bfr/status-<roll>``. Explicit paths must
    belong to the current roll. No newest-mtime fallback: a stale
    finished job from an older roll never decides. JSON receipts
    carrying ``updater_rc``/``rc`` are accepted too when bound to the
    roll; both fields, when present, must agree and be 0.
    """
    roll_id = roll_id or ""
    path = None
    shown = None
    explicit = bool(updater_receipt or UPDATER_RECEIPT_ENV)
    if updater_receipt:
        path, shown = Path(updater_receipt), str(updater_receipt)
    elif UPDATER_RECEIPT_ENV:
        path, shown = Path(UPDATER_RECEIPT_ENV), UPDATER_RECEIPT_ENV
    else:
        if not roll_id:
            return ("updater receipt missing (no current roll id; pass "
                    "--roll-id/--roll-dir or FCR_BD_ROLL_ID, or "
                    "--updater-receipt for the current roll)")
        cand = (Path(root) / "fleet-refresh" / "bfr"
                / ("status-%s" % roll_id))
        if cand.is_file():
            path, shown = cand, str(cand)
    if path is None:
        return ("updater receipt missing (no status file for current roll "
                "%s under fleet-refresh/bfr/status-%s; pass "
                "--updater-receipt for the current roll)"
                % (roll_id or "?", roll_id or "?"))
    if explicit and not _in_roll_window(path, roll_id):
        return ("updater receipt stale: %s is not for current roll %s"
                % (shown, roll_id or "?"))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "updater receipt unreadable (%s)" % shown
    return _updater_rc_problem(text, shown)


def _kv_rc_problem(text, shown):
    """(updater_rc, rc) last values from key=value status, or JSON fields."""
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            data = None
        if isinstance(data, dict):
            u = data.get("updater_rc")
            r = data.get("rc")
            return (None if u is None else str(u),
                    None if r is None else str(r))
    u = r = None
    for m in re.finditer(r"^updater_rc=(\S+)", text, re.M):
        u = m.group(1)
    for m in re.finditer(r"^rc=(\S+)", text, re.M):
        r = m.group(1)
    return u, r


def _updater_rc_problem(text, shown):
    if not re.search(r"^finished=", text, re.M):
        return "updater receipt unfinished (no finished= in %s)" % shown
    if re.search(r"^preflight_paused=yes\s*$", text, re.M):
        return "updater preflight paused (%s)" % shown
    u, r = _kv_rc_problem(text, shown)
    if u is None and r is None:
        return "updater receipt has no rc field (%s)" % shown
    if u is not None and r is not None and u != r:
        return ("updater rc disagree updater_rc=%s rc=%s (%s)"
                % (u, r, shown))
    bad = u if u is not None else r
    if bad != "0":
        return "updater rc=%s, not 0 (%s)" % (bad, shown)
    return None


def body_ids(body, *keys):
    """Planned/live agent-id list from a converter status object, or []."""
    for k in keys:
        v = (body or {}).get(k) if isinstance(body, dict) else None
        if isinstance(v, list):
            return [str(x) for x in v if x]
        if isinstance(v, int):
            return []
    return []
def decide(root, slug, as_json=False, proof_output=None, updater_receipt=None,
           roll_id=None, roll_dir=None):
    if not roll_id and roll_dir:
        roll_id = Path(roll_dir).name or ""
    if not roll_id:
        roll_id = ROLL_ID_ENV or ""
    state, state_problem = read_state(root)
    out, unread, conv_rc = run_converter(root)
    if unread:
        return emit("UNREAD", slug, [unread], as_json=as_json)

    match = None
    for match in STATUS_RE.finditer(out):
        pass
    word = match.group("word")
    live = int(match.group("live"))
    expected = int(match.group("expected"))
    reason = (match.group("reason") or "-").strip()
    _bstart = out.find("{")
    _body = {}
    if _bstart >= 0:
        try:
            _body = json.loads(out[_bstart:out.rindex("}") + 1])
        except ValueError:
            _body = {}
    if not isinstance(_body, dict):
        _body = {}
    _pl_ids = body_ids(_body, "live_agents")
    _ex_ids = body_ids(_body, "expected_agents") or body_ids(_body, "expected")
    result = {"client": os.environ.get("FCR_BD_CLIENT") or "",
              "attempt": roll_id,
              "pins": {"onboarding_sha": os.environ.get("FCR_BD_ONBOARDING_SHA") or ""},
              "scope": {"root": str(root), "slug": slug,
                        "proof_output": str(proof_output or PROOF_OUTPUT_ENV or ""),
                        "updater_receipt": str(updater_receipt or UPDATER_RECEIPT_ENV or "")},
              "evidence": {"converter_rc": conv_rc, "word": word,
                           "live": live, "expected": expected,
                           "live_ids": _pl_ids, "expected_ids": _ex_ids}}
    # Z07/B2: a nonzero child can never produce DONE, whatever word it printed.
    if conv_rc not in (0, None):
        return emit("NOT DONE", slug,
                    ["converter exited rc=%s (nonzero child cannot be DONE)" % conv_rc],
                    word=word, live=live, expected=expected, as_json=as_json, result=result)

    if word == "consolidated":
        problems = []
        # The word alone is not enough: a converter that says consolidated
        # without a marker, without the final phase, or with counts that do not
        # match is exactly the false green this gate exists to stop.
        body = _body
        # The status object is the same data the STATUS line summarizes; when it
        # parses, its counts are the authoritative ones (a line and an object
        # that disagree is itself a fault the body check below will name).
        if isinstance(body.get("live"), int):
            live = body["live"]
        elif isinstance(body.get("live_count"), int):
            live = body["live_count"]
        elif isinstance(body.get("live_agents"), int):
            live = body["live_agents"]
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
        _live_ids = body_ids(body, "live_agents")
        _exp_ids = body_ids(body, "expected_agents") or body_ids(body, "expected")
        if _live_ids or _exp_ids:
            if not _live_ids:
                problems.append("the converter named no live agent ids (plan IDs unproven)")
            elif not _exp_ids:
                problems.append("the converter named no planned agent ids (plan IDs unproven)")
            elif set(_live_ids) != set(_exp_ids):
                _miss = sorted(set(_exp_ids) - set(_live_ids))[:4]
                _extra = sorted(set(_live_ids) - set(_exp_ids))[:4]
                problems.append("live agent ids != planned ids (missing %s; extra %s)"
                                  % (", ".join(_miss) or "-", ", ".join(_extra) or "-"))
        if not body:
            problems.append("the converter printed no status object to check")
        if problems:
            return emit("NOT DONE", slug, problems, word=word, live=live,
                        expected=expected, as_json=as_json, result=result)
        # B5: converter words alone were the false green. DONE also needs the
        # proof verdict CONSOLIDATED and updater rc 0 - fail closed naming
        # each missing or failing input. X2 latch semantics: completed=false
        # / unreadable convert receipts still NOT DONE via the converter word
        # above; a missing proof or updater receipt is never DONE either.
        if not roll_id:
            return emit("NOT DONE", slug,
                        ["no current roll id (pass --roll-id/--roll-dir or "
                         "FCR_BD_ROLL_ID; proof and updater receipts must "
                         "belong to the current roll)"],
                        word=word, live=live, expected=expected,
                        as_json=as_json, result=result)
        gate = proof_problem(root, proof_output, roll_id)
        if gate:
            return emit("NOT DONE", slug, [gate], word=word, live=live,
                        expected=expected, as_json=as_json, result=result)
        gate = updater_problem(root, updater_receipt, roll_id)
        if gate:
            return emit("NOT DONE", slug, [gate], word=word, live=live,
                        expected=expected, as_json=as_json, result=result)
        return emit("DONE", slug, [], word=word, live=live, expected=expected,
                    as_json=as_json, result=result)

    if word == "not-applicable":
        if state_problem:
            return emit("UNREAD", slug, [state_problem], word=word, as_json=as_json)
        if state.get("interviewComplete") is True:
            return emit("NOT DONE", slug,
                        ["the interview is complete but the converter says not applicable (%s)"
                         % (reason or "no reason")], word=word, as_json=as_json)
        # Z07/B3: not-applicable is an OPTIONAL absence of the whole
        # consolidation, so it needs a recorded reason. The old code accepted
        # any non-True value, including an absent key, so a build-state file
        # without the field read DONE with nothing recorded anywhere.
        if state.get("interviewComplete") is not False and not reason_or_none(reason):
            return emit("NOT DONE", slug,
                        ["not applicable with no recorded reason and interviewComplete "
                         "not explicitly false (optional absence unproven)"],
                        word=word, as_json=as_json)
        if reason_or_none(reason):
            print("OPTIONAL-ABSENT consolidation: %s" % reason.strip())
        return emit("DONE", slug, [], word=word, live=live, expected=expected,
                    as_json=as_json, result=result)

    return emit("NOT DONE", slug, ["converter status %s (%s)" % (word, reason or "no reason")],
                word=word, live=live, expected=expected, as_json=as_json, result=result)


def reason_or_none(reason):
    """A converter reason word, or None when it records nothing."""
    r = str(reason or "").strip()
    return r if r and r not in ("-", "?", "none") else None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Box done = consolidated, or it is not done")
    parser.add_argument("--root", required=True, help="the box root (holds openclaw.json)")
    parser.add_argument("--slug", help="the box's name for the printed line")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--roll-id",
                        help="current roll id the proof and updater receipts "
                             "must belong to (default: basename of "
                             "--roll-dir, else $FCR_BD_ROLL_ID); required "
                             "for DONE on a consolidated box")
    parser.add_argument("--roll-dir",
                        help="current roll folder; its basename is the roll "
                             "id when --roll-id is absent")
    parser.add_argument("--proof-output",
                        help="saved consolidation-proof.py verify output file "
                             "for the current roll (default: "
                             "$FCR_BD_PROOF_OUTPUT or "
                             "<root>/state-snapshots/consolidation-proof-<roll>.txt)")
    parser.add_argument("--updater-receipt",
                        help="roll job status file or JSON receipt with updater rc "
                             "for the current roll (default: "
                             "$FCR_BD_UPDATER_RECEIPT or "
                             "<root>/fleet-refresh/bfr/status-<roll>)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    slug = args.slug or root.name or "box"
    if not root.is_dir():
        return emit("UNREAD", slug, ["the box root is not a directory (%s)" % root],
                    as_json=args.json)
    return decide(root, slug, as_json=args.json,
                  proof_output=args.proof_output,
                  updater_receipt=args.updater_receipt,
                  roll_id=args.roll_id, roll_dir=args.roll_dir)


if __name__ == "__main__":
    raise SystemExit(main())
