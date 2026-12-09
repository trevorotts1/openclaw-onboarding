#!/usr/bin/env python3
"""box-update-cadence.py — how many times a week does this box update itself?

Trevor's order (row O11): "make sure that, in the latest update, it updates more
than a couple times a week. Tell me how many times."

Nothing in the repo answered that: the schedule existed only as a literal in
shared-utils/cron-lib.sh, and the only cadence math lived inside a bash heredoc
in scripts/rr-triage.sh that judges jobs against their OWN declared cadence (it
answers "did this job run on time", never "how often does the box update").

    python3 scripts/box-update-cadence.py                  # ask the live box
    python3 scripts/box-update-cadence.py --jobs saved.json # ask a saved cron list

Last line, every mode, always:
    box-update-cadence: UPDATES_PER_WEEK=<n|-> FLOOR=>2 STATUS=<word>

STATUS   pass            strictly more than 2 a week
         below-floor    2 or fewer a week (Trevor's floor is "more than 2")
         not-registered no enabled job with that name
         cannot-tell    cron list unreadable, or the schedule unparseable

Exit: 0 pass   1 below-floor   3 not-registered   5 cannot-tell

Read-only: never creates, edits or removes a cron job.
"""
import argparse
import json
import subprocess
import sys

FLOOR = 2  # "more than a couple times a week" == strictly more than 2
NAME = "weekly-onboarding-update"

_ALIAS = {name: i for i, name in enumerate("sun mon tue wed thu fri sat".split())}


def _num(text, dow):
    text = text.strip().lower()
    if dow and text in _ALIAS:
        return _ALIAS[text]
    return int(text) if text.isdigit() else None


def _field(text, lo, hi, dow=False):
    """Values a single 5-field cron field matches, or None if unparseable."""
    out = set()
    for part in text.split(","):
        if not part:
            return None
        step = 1
        if "/" in part:
            part, _, raw_step = part.partition("/")
            if not raw_step.isdigit() or int(raw_step) < 1:
                return None
            step = int(raw_step)
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            left, _, right = part.partition("-")
            a, b = _num(left, dow), _num(right, dow)
            if a is None or b is None:
                return None
        else:
            a = _num(part, dow)
            if a is None:
                return None
            b = hi if step > 1 else a
        if a > b:
            return None
        for v in range(a, b + 1, step):
            out.add(0 if (dow and v == 7) else v)
    good = {v for v in out if lo <= v <= hi}
    return good or None


def fires_per_week(expr):
    """Runs per week for a 5-field cron expression, or None if unparseable."""
    f = (expr or "").split()
    if len(f) != 5:
        return None
    mi = _field(f[0], 0, 59)
    ho = _field(f[1], 0, 23)
    dom = _field(f[2], 1, 31)
    mo = _field(f[3], 1, 12)
    dw = _field(f[4], 0, 6, dow=True)
    if None in (mi, ho, dom, mo, dw):
        return None
    per_day = len(mi) * len(ho) * (len(mo) / 12.0)
    dom_star, dw_star = len(dom) == 31, len(dw) == 7
    if dom_star and dw_star:
        days = 7.0
    elif dom_star:
        days = float(len(dw))
    elif dw_star:
        days = len(dom) * 7.0 / 30.0
    else:
        return None  # Vixie cron ORs the two day fields; not a single number
    return per_day * days


def load_jobs(path=None):
    """The box's cron list. Raises RuntimeError when it cannot be read."""
    if path:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        try:
            res = subprocess.run(
                ["openclaw", "cron", "list", "--json"],
                capture_output=True, text=True, timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("cannot run openclaw: %s" % exc)
        if res.returncode != 0:
            raise RuntimeError("openclaw cron list failed (%s): %s"
                               % (res.returncode, (res.stderr or "").strip()))
        raw = res.stdout
        try:
            data = json.loads(raw)
        except ValueError:
            start = min([i for i in (raw.find("{"), raw.find("[")) if i >= 0] or [0])
            data = json.loads(raw[start:])
    if isinstance(data, dict):
        data = data.get("jobs") or data.get("crons") or data.get("data") or []
    return [j for j in data if isinstance(j, dict)]


def main(argv=None):
    ap = argparse.ArgumentParser(description="How many times a week this box updates itself.")
    ap.add_argument("--jobs", help="read a saved `openclaw cron list --json` instead of the live box")
    ap.add_argument("--name", default=NAME, help="the box-update job name (default: %(default)s)")
    args = ap.parse_args(argv)

    try:
        jobs = load_jobs(args.jobs)
    except (RuntimeError, OSError, ValueError) as exc:
        print("box-update-cadence: UPDATES_PER_WEEK=- FLOOR=>%d STATUS=cannot-tell" % FLOOR)
        print("  %s" % exc, file=sys.stderr)
        return 5

    mine = [j for j in jobs if j.get("name") == args.name and j.get("enabled", True) is not False]
    if not mine:
        print("box-update-cadence: UPDATES_PER_WEEK=0 FLOOR=>%d STATUS=not-registered" % FLOOR)
        return 3

    best, bad = None, []
    for job in mine:
        expr = (job.get("schedule") or {}).get("expr")
        per_week = fires_per_week(expr)
        if per_week is None:
            bad.append(expr)
        elif best is None or per_week > best:
            best = per_week
    if best is None:
        print("box-update-cadence: UPDATES_PER_WEEK=- FLOOR=>%d STATUS=cannot-tell" % FLOOR)
        print("  unparseable schedule(s): %s" % (bad,), file=sys.stderr)
        return 5

    ok = best > FLOOR
    print("box-update-cadence: runs %g time(s) a week (%s, %d job(s))"
          % (best, (mine[0].get("schedule") or {}).get("expr"), len(mine)))
    print("box-update-cadence: UPDATES_PER_WEEK=%g FLOOR=>%d STATUS=%s"
          % (best, FLOOR, "pass" if ok else "below-floor"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
