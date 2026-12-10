#!/usr/bin/env python3
"""test-install-status.py -- what a test install on a named box actually proved, from the roll's own receipts.

P11's order ("test installs on Monique Tucker's, Donna Izzard's and Nicole Hill's boxes") was closed
as UNVERIFIED because no receipt was read and no client box may be read. Every fact needed is already
in the operator's roll folders: each roll writes `<roll>/receipts/<slug>.json` and appends `verify`
and `end` lines to `<roll>/LEDGER.md`. This script reads those files, read-only, and states one
verdict per box:

  PROVEN-CURRENT  the newest receipt says updated/already-current, it carries no failed job and no
                  failed reason, its box job re-reads rc=0, and its LEDGER end line re-reads as the
                  same green outcome with no failed updater run. Anything that cannot be re-read
                  (no job, no rc, no end line, updater_rc=None) is UNPROVEN, never a pass
  UNPROVEN        a green receipt whose own facts contradict it (a box job that did not exit 0, a
                  job timeout, a Command Center pre-merge that was blocked) or that leaves its
                  updater run unproven. A green that cannot be re-read is not a pass
  RED             needs-fix, blocked, unreachable or paused
  NO-RECEIPT      no receipt for that box under --rolls: nothing was measured, which is not a pass

Exit: 0 every named box is PROVEN-CURRENT; 1 anything else; 2 usage or unreadable input.
Never prints a token, key, chat id or setting value, and never contacts a box.
"""
import argparse, json, sys
from pathlib import Path

GREEN = ("updated", "already-current")
RED = ("needs-fix", "blocked", "unreachable", "paused", "needs-decision")


def load_receipts(rolls: Path, slug: str):
    out = []
    for p in sorted(rolls.glob("*/receipts/%s.json" % slug)):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out.append({"roll": p.parent.parent.name, "unreadable": True})
            continue
        d["roll"] = p.parent.parent.name
        out.append(d)
    out.sort(key=lambda r: (str(r.get("end_utc") or r.get("start_utc") or ""), r["roll"]))
    return out


def ledger_end(rolls: Path, slug: str, roll: str):
    """The last `<roll> <slug> end ...` line the roll wrote, if any."""
    f = rolls / roll / "LEDGER.md"
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    hits = [l for l in lines if "\t%s\tend\t" % slug in l or ("\t%s\t" % slug in l and "\tend\t" in l)]
    return hits[-1] if hits else ""


def verdict(rec, end_line):
    """(word, why) from the receipt's own facts and the roll's end line."""
    if rec.get("unreadable"):
        return "NO-RECEIPT", "receipt unreadable"
    outcome = str(rec.get("outcome") or "").strip()
    failed = rec.get("failed") or []
    job = rec.get("job") or {}
    last = rec.get("last_failed") or []
    job_rc = str(job.get("rc", "")) if isinstance(job, dict) else ""
    premerge = str(job.get("cc_premerge", "")) if isinstance(job, dict) else ""
    # ponytail: fail closed. Real end lines never carry updater_rc=0 (0/45 surveyed),
    # so proven needs an end line re-reading as this same green outcome, not updater_rc=0 text.
    fields = end_line.split("\t") if end_line else []
    end_outcome = fields[4].split()[0] if len(fields) > 4 and fields[4].split() else ""
    run_failed = bool(end_line) and "updater_rc=" in end_line and "updater_rc=0" not in end_line
    if outcome in RED:
        return "RED", outcome + ("; " + failed[0] if failed else "")
    if outcome not in GREEN:
        return "UNPROVEN", "outcome %r is not a pass" % (outcome or "missing")
    why = []
    if failed:
        why.append("failed: " + "; ".join(str(x) for x in failed[:2]))
    if job_rc and job_rc != "0":
        why.append("box job rc=%s" % job_rc)
    if premerge == "blocked":
        why.append("Command Center pre-merge blocked")
    if last:
        why.append("last attempt: " + str(last[0]))
    if job_rc != "0":
        why.append("box job rc cannot be re-read as 0 (rc=%r)" % (job_rc or "missing"))
    if not end_line:
        why.append("no LEDGER end line to re-read")
    elif end_outcome != outcome:
        why.append("LEDGER end line outcome %r does not re-read as %r" % (end_outcome or "missing", outcome))
    if run_failed:
        why.append("the roll's end line shows the updater did not exit 0")
    if why:
        return "UNPROVEN", "; ".join(why)
    return "PROVEN-CURRENT", "no failed job, no failed reason, updater run clean"


def main(argv=None):
    ap = argparse.ArgumentParser(description="what each named test install proved, from roll receipts only")
    ap.add_argument("--rolls", required=True, help="the big-fleet-roll rolls folder")
    ap.add_argument("--boxes", required=True, help="comma-separated box slugs")
    a = ap.parse_args(argv)
    rolls = Path(a.rolls)
    if not rolls.is_dir():
        print("usage: --rolls is not a folder: %s" % rolls, file=sys.stderr)
        return 2
    slugs = [s.strip() for s in a.boxes.split(",") if s.strip()]
    if not slugs:
        print("usage: --boxes is empty", file=sys.stderr)
        return 2
    counts = {"PROVEN-CURRENT": 0, "UNPROVEN": 0, "RED": 0, "NO-RECEIPT": 0}
    for slug in slugs:
        recs = load_receipts(rolls, slug)
        if not recs:
            counts["NO-RECEIPT"] += 1
            print("TEST-INSTALL %s: NO-RECEIPT no receipt under %s (nothing was measured)" % (slug, rolls))
            continue
        rec = recs[-1]
        word, why = verdict(rec, ledger_end(rolls, slug, rec["roll"]))
        counts[word] += 1
        print("TEST-INSTALL %s: %s roll=%s outcome=%s %s" % (slug, word, rec["roll"], rec.get("outcome") or "?", why))
        for prev in recs[:-1]:
            if prev.get("unreadable"):
                continue
            same = " (same as newest)" if (prev.get("outcome"), prev.get("end_utc")) == (rec.get("outcome"), rec.get("end_utc")) else ""
            print("  earlier: %s %s %s%s" % (prev["roll"], prev.get("outcome") or "?", prev.get("end_utc") or "", same))
    print("TEST-INSTALL RESULT: %d proven, %d unproven, %d red, %d no-receipt"
          % (counts["PROVEN-CURRENT"], counts["UNPROVEN"], counts["RED"], counts["NO-RECEIPT"]))
    return 0 if counts["PROVEN-CURRENT"] == len(slugs) else 1


if __name__ == "__main__":
    sys.exit(main())
