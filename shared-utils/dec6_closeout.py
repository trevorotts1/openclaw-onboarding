#!/usr/bin/env python3
"""
dec6_closeout.py -- the December 6 job's close-out.

Trevor's order R24: "At 100 percent, clean up everything, close the ledger,
tell Trevor plainly."

WHY THIS EXISTS
---------------
The audit (dec8-fixes/audit/part-08.md rows 24, 41, 49, 50, 93; part-09 R61)
found the close-out was never built: the ledger had no landed/cut/later lists,
control/loops/STOP did not exist, and no final report was ever written. The
WS25 unit produced the lists and a cleanup DRY RUN only.

FAIL-CLOSED: nothing is written unless every gate holds.
  G1 every unit's state is exactly "merged" (an unknown state is an
     instrument error, exit 2 -- mirrors status.py, never a silent pass)
  G2 the ledger's denominator equals the number of units (it never shrinks)
  G3 every pins_pending entry is closed (state done / merged / closed)
Any unmet gate prints one BLOCKER line and the run exits 1, writing nothing.
The words "Built 100 percent. Merged 100 percent." exist on one path only:
after every gate has held.

With the gates met and --apply, in this order:
  1. ledger gets "closed" holding the three lists: landed / cut / later
     (atomic: same-folder tmp file + os.replace)
  2. the loops stop: control/loops/STOP is written (loop-runner polls it)
  3. ONE line is appended to supervisor/ACKS.md (old bytes never rewritten)
  4. the cleanup runs: stale lanes/ and clones/ dirs are deleted, bytes
     measured before deletion so the report states freed space, not a claim
  5. reports/FINAL-REPORT-<slot>.txt is written in plain English

Without --apply it is a full dry run: it names every directory it WOULD
delete and writes nothing. Deleting on Trevor's drive is his word
(addendum Part D line 22), so --apply is only ever passed deliberately.

Usage:
  python3 -I shared-utils/dec6_closeout.py --job <job folder>            # dry run
  python3 -I shared-utils/dec6_closeout.py --job <job folder> --apply    # close

Exit: 0 closed (or already closed) | 1 blocked (gate unmet) | 2 instrument error
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

# status.py's stage ladder. An unknown state is never merged and never guessed.
STAGES = ["ready", "building", "built", "checking", "fixing", "passed",
          "joined", "handed", "merged"]
CLOSED_PIN_STATES = {"done", "merged", "closed"}
CLEANUP_FRESH_SECONDS = 6 * 3600   # anything written in the last 6 hours is in use
KEEP_MARKER = ".hygiene-keep"


class InstrumentError(Exception):
    """The tool cannot read its inputs honestly. Exit 2, never a pass."""


def eastern_now():
    return datetime.now(ZoneInfo("America/New_York")).strftime("%-I:%M %p")


def load_ledger(path):
    try:
        with open(path, "rb") as fh:
            return json.loads(fh.read())
    except FileNotFoundError:
        raise InstrumentError("ledger not found: %s" % path)
    except ValueError as exc:
        raise InstrumentError("ledger does not parse: %s (%s)" % (path, exc))


def gate(ledger):
    """Return (ok, blockers). Blockers are exact, one line each."""
    blockers = []
    units = ledger.get("units")
    if not isinstance(units, dict) or not units:
        raise InstrumentError("ledger has no units map")
    for uid, row in units.items():
        state = row.get("state") if isinstance(row, dict) else None
        if state not in STAGES:
            raise InstrumentError(
                "unit %s has unknown state %r -- the ledger cannot be judged" % (uid, state))
        if state != "merged":
            blockers.append("G1 unit %s is %s, not merged" % (uid, state))
    denom = ledger.get("denominator")
    if denom != len(units):
        blockers.append("G2 denominator %r does not equal the %d units present"
                        % (denom, len(units)))
    for pid, pin in (ledger.get("pins_pending") or {}).items():
        state = pin.get("state") if isinstance(pin, dict) else None
        if state not in CLOSED_PIN_STATES:
            blockers.append("G3 pin %s is %r, not closed" % (pid, state))
    return (not blockers), blockers


def three_lists(ledger):
    """landed / cut / later, each row carrying its evidence from the ledger."""
    landed = []
    for uid in sorted(ledger["units"]):
        row = ledger["units"][uid]
        if row.get("state") != "merged":
            continue
        landed.append({"unit": uid,
                       "repo": row.get("repo"),
                       "pr": row.get("pr"),
                       "commit": row.get("commit")})
    cut = []
    for uid, row in sorted((ledger.get("excluded") or {}).items()):
        cut.append({"unit": uid,
                    "what": row.get("what") if isinstance(row, dict) else row,
                    "why": row.get("why") if isinstance(row, dict) else None})
    for uid, row in sorted((ledger.get("deferred") or {}).items()):
        cut.append({"unit": uid,
                    "what": row.get("what") if isinstance(row, dict) else row,
                    "why": row.get("why") if isinstance(row, dict) else None})
    later = []
    for wid, row in sorted((ledger.get("watch") or {}).items()):
        later.append({"unit": wid,
                      "what": row.get("what") if isinstance(row, dict) else row,
                      "pr": row.get("pr") if isinstance(row, dict) else None})
    return {"landed": landed, "cut": cut, "later": later}


def is_fresh(path, cutoff):
    """True when any file under path was written after cutoff (early exit)."""
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                if os.lstat(os.path.join(root, name)).st_mtime > cutoff:
                    return True
            except OSError:
                continue
    return False


def dir_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def cleanup_plan(job, active, now):
    """Split lanes/ and clones/ children into delete and keep, with byte counts.

    A directory is KEPT when it holds .hygiene-keep, is named in active, or any
    file under it changed in the last six hours. Nothing outside lanes/ and
    clones/ is ever considered. ponytail: git worktree admin entries in other
    clones are left in place; `git worktree prune` there is the follow-up.
    """
    cutoff = now - CLEANUP_FRESH_SECONDS
    active = set(active or [])
    to_delete, kept = [], []
    for sub in ("lanes", "clones"):
        root = os.path.join(job, sub)
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            p = os.path.join(root, name)
            if not os.path.isdir(p) or os.path.islink(p):
                continue
            reason = None
            if os.path.exists(os.path.join(p, KEEP_MARKER)):
                reason = "has %s" % KEEP_MARKER
            elif name in active:
                reason = "named active"
            elif is_fresh(p, cutoff):
                reason = "written in the last 6 hours"
            size = dir_size(p)
            if reason:
                kept.append({"path": p, "bytes": size, "why": reason})
            else:
                to_delete.append({"path": p, "bytes": size})
    return to_delete, kept


def atomic_write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def apply_cleanup(to_delete):
    freed = 0
    for row in to_delete:
        shutil.rmtree(row["path"])
        freed += row["bytes"]
    return freed


def final_report(ledger, lists, freed, deleted, kept, stop_path, acks_path,
                 report_path, now_text):
    """Plain English, measured numbers only (December 6 document section 16.6)."""
    n = len(ledger["units"])
    m = len(lists["landed"])
    pins = ", ".join("%s %s" % (pid, (pin or {}).get("state"))
                     for pid, pin in sorted((ledger.get("pins_pending") or {}).items())) or "none"
    lines = [
        "DEC 6 FIXES AI WORKFORCE -- CLOSED",
        "Closed %s Eastern." % now_text,
        "",
        "Built 100 percent. Merged 100 percent. All features on main, pinned.",
        "No fleet rollout.",
        "",
        "Units: %d of %d merged (%d%%)." % (m, n, round(100 * m / n) if n else 0),
        "Pins: %s." % pins,
        "Landed: %d units (each row with its repo, pull request and commit is in the "
        "ledger's closed.lists.landed)." % m,
        "Cut: %d (deliberately not built; reasons in closed.lists.cut)." % len(lists["cut"]),
        "Later: %d watched items (human list stays in control/LATER.md)." % len(lists["later"]),
        "Cleanup: freed %d bytes (%d MB) -- %d lane/clone dirs deleted. "
        "Kept %d dirs (%d MB): .hygiene-keep, named active, or written in the last 6 hours."
        % (freed, round(freed / 1e6, 1), len(deleted), len(kept),
           round(sum(k["bytes"] for k in kept) / 1e6, 1)),
        "Loops: stopped (%s written; the runner exits within one 5-minute pass)." % stop_path,
        "ACKS: one final line appended to %s." % acks_path,
        "Report: %s" % report_path,
    ]
    return "\n".join(lines) + "\n"


def run(job, apply, now_text=None, active=None):
    """Return (exit_code, message). All writes happen only inside job."""
    job = os.path.abspath(job)
    if not os.path.isdir(job):
        raise InstrumentError("job folder is not a directory: %s" % job)
    control = os.path.join(job, "control")
    ledger_path = os.path.join(control, "ledger.json")
    ledger = load_ledger(ledger_path)
    now_text = now_text or eastern_now()

    if ledger.get("closed"):
        return 0, "ALREADY CLOSED at %s -- nothing to do." % (
            (ledger["closed"] or {}).get("at") or "an earlier run")

    ok, blockers = gate(ledger)
    if not ok:
        return 1, ("BLOCKED: %d gate(s) unmet; nothing written.\n%s"
                   % (len(blockers), "\n".join(blockers)))

    lists = three_lists(ledger)
    to_delete, kept = cleanup_plan(job, active, time.time())

    if not apply:
        out = ["DRY RUN: every gate holds; nothing written.",
               "Would close the ledger with %d landed / %d cut / %d later."
               % (len(lists["landed"]), len(lists["cut"]), len(lists["later"])),
               "Would write control/loops/STOP.",
               "Would append one line to supervisor/ACKS.md.",
               "Would delete %d lane/clone dirs (%d bytes); keep %d dirs:"
               % (len(to_delete), sum(r["bytes"] for r in to_delete), len(kept))]
        out += ["  delete %s (%d bytes)" % (r["path"], r["bytes"]) for r in to_delete]
        out += ["  keep   %s (%s)" % (k["path"], k["why"]) for k in kept]
        return 0, "\n".join(out)

    ledger["closed"] = {
        "at": now_text,
        "lists": lists,
        "counts": {"units": len(ledger["units"]),
                   "landed": len(lists["landed"]),
                   "cut": len(lists["cut"]),
                   "later": len(lists["later"])},
    }
    atomic_write_json(ledger_path, ledger)

    stop_path = os.path.join(control, "loops", "STOP")
    os.makedirs(os.path.dirname(stop_path), exist_ok=True)
    with open(stop_path, "w") as fh:
        fh.write("stop: DEC 6 job closed at %s Eastern\n" % now_text)

    acks_path = os.path.join(job, "supervisor", "ACKS.md")
    os.makedirs(os.path.dirname(acks_path), exist_ok=True)
    with open(acks_path, "a") as fh:
        fh.write("DEC6 CLOSED -- %s Eastern -- built %d of %d, merged %d of %d, "
                 "pins %s; cleanup freed %d bytes; loops stopped; final report "
                 "in reports/.\n"
                 % (now_text, len(ledger["units"]), len(ledger["units"]),
                    len(lists["landed"]), len(ledger["units"]),
                    ",".join(sorted((ledger.get("pins_pending") or {}))) or "none",
                    sum(r["bytes"] for r in to_delete)))

    freed = apply_cleanup(to_delete)

    slot = datetime.now(ZoneInfo("America/New_York")).strftime("%Y%m%d-%H%M")
    reports = os.path.join(job, "reports")
    os.makedirs(reports, exist_ok=True)
    report_path = os.path.join(reports, "FINAL-REPORT-%s.txt" % slot)
    text = final_report(ledger, lists, freed, to_delete, kept, stop_path,
                        acks_path, report_path, now_text)
    with open(report_path, "w") as fh:
        fh.write(text)
    return 0, text


def main(argv=None):
    ap = argparse.ArgumentParser(description="December 6 job close-out (R24), fail-closed")
    ap.add_argument("--job", required=True, help="job folder holding control/ledger.json")
    ap.add_argument("--apply", action="store_true",
                    help="actually close, stop loops, clean up and write the report")
    ap.add_argument("--now", default=None,
                    help='Eastern time label, e.g. "5:00 AM Eastern, December 9 2026"')
    ap.add_argument("--active", action="append", default=[],
                    help="lane name that is still in use and is never deleted")
    args = ap.parse_args(argv)
    try:
        code, message = run(args.job, args.apply, args.now, args.active)
    except InstrumentError as exc:
        print("INSTRUMENT_ERROR: %s" % exc, file=sys.stderr)
        return 2
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
