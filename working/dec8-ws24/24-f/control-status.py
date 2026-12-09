#!/usr/bin/env python3
"""control-status — WS24-f candidate (half 2 of 2). A drop-in for
`ai-workforce-dec6-fixes/control/status.py` that reports a unit in an unknown state BY NAME
and keeps going, instead of stopping on the first one.

Today's file does this:

    for k, v in units.items():
        if v["state"] not in STAGES:
            sys.exit(f"ledger error: unit {k} has unknown state {v['state']!r}")

On the December 6 ledger that prints `ledger error: unit E10 has unknown state 'blocked'`
and stops, so the build report has printed nothing but that line since E10 was blocked
(the last report with bars is December 7, 11:33 AM). A known-state unit must never be
hidden behind one unknown one.

This file: same command line (`status.py <path to control/ledger.json>`), same bars, same
denominator line, exit 0 clean / 1 anything unknown. A state outside the nine stages is
printed as one `UNKNOWN STATE: unit <id> is '<state>' ...` line, counted in no bar, and
every bar still prints. Nothing else about the numbers changes.

Run:
  python3 -I control-status.py <ledger.json>
Exit: 0 every unit in a known state; 1 at least one unknown (named); 2 the ledger is unreadable.
"""
import hashlib
import json
import sys

STAGES = ["ready", "building", "built", "checking", "fixing", "passed",
          "joined", "handed", "merged"]
NO_STATE = "(no state)"


def bar(n, d, w=20):
    f = round(w * n / d) if d else 0
    return "[" + "#" * f + "-" * (w - f) + "]"


def pct(n, d):
    return round(100 * n / d) if d else 0


def lines_for(ledger_path):
    """(lines, unknown map, unit count). The bars are status.py's own rules, unchanged."""
    raw = open(ledger_path, "rb").read()
    L = json.loads(raw)
    units, d_all = L["units"], L["denominator"]
    unknown = {k: (units[k].get("state") if units[k].get("state") is not None else NO_STATE)
               for k in sorted(units) if units[k].get("state") not in STAGES}
    core = {k: v for k, v in units.items() if v.get("track") == "core"}
    main = {k: v for k, v in units.items() if v.get("track") != "core"}
    d_core = L.get("core_denominator", 0)
    d_main = d_all - d_core

    def at_least(group, stage):
        i = STAGES.index(stage)
        return sorted(k for k, v in group.items()
                      if v.get("state") in STAGES and STAGES.index(v["state"]) >= i)

    out = []
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/New_York")).strftime("%-I:%M %p")
    except Exception:  # noqa: BLE001 - no tz database on this host
        now = ""
    out.append(f"DEC 6 FIXES AI WORKFORCE   {now} Eastern")
    for name, stage, words in (("BUILD", "built", "units built"),
                               ("CHECKED", "passed", "units passed quality control"),
                               ("MERGED", "merged", "units proven on main")):
        n = len(at_least(main, stage))
        out.append(f"{name:<8} {bar(n, d_main)} {pct(n, d_main):>3}%   {n} of {d_main} {words}")
    left = [k for k in sorted(main) if k not in at_least(main, "built")]
    out.append("Not built yet: " + (", ".join(left) if left else "none (list is empty)"))
    if d_core:
        b, c, m = (len(at_least(core, s)) for s in ("built", "passed", "merged"))
        out.append(f"CORE     {bar(m, d_core)} {pct(m, d_core):>3}% merged   "
                   f"built {b} of {d_core}, passed {c} of {d_core}, merged {m} of {d_core}")
        path = L.get("conversion_path", [])
        pm = [k for k in path if units.get(k, {}).get("state") == "merged"]
        out.append(f"Conversion path: {len(pm)} of {len(path)} merged"
                   + (f" (merged: {', '.join(pm)})" if pm else ""))
        cleft = [k for k in sorted(core) if k not in at_least(core, "built")]
        out.append("CORE not built yet: " + (", ".join(cleft) if cleft else "none (list is empty)"))
        tb, tm = len(at_least(units, "built")), len(at_least(units, "merged"))
        out.append(f"ALL      built {tb} of {d_all} ({pct(tb, d_all)}%), merged {tm} of {d_all} ({pct(tm, d_all)}%)")
    for k in sorted(unknown):
        out.append(f"UNKNOWN STATE: unit {k} is {unknown[k]!r} - not one of the nine stages; "
                   f"counted in no bar, named here")
    if not unknown:
        out.append("UNKNOWN STATE: none")
    rounds = {k: v.get("fix_rounds", 0) for k, v in units.items() if v.get("fix_rounds", 0)}
    out.append(f"Fix rounds: {sum(rounds.values())} total; at the limit (2): "
               + (", ".join(k for k, r in rounds.items() if r >= 2) or "none"))
    b = sum(v.get("build_min", 0) for v in units.values())
    q = sum(v.get("qcfix_min", 0) for v in units.values())
    if b and q > 2 * b:
        out.append(f"ALARM: checking and fixing ({q} min) is more than twice building ({b} min)")
    out.append(f"Denominator: {d_all} ({L.get('denominator_note', '')}); "
               f"ledger sha256 {hashlib.sha256(raw).hexdigest()[:12]}")
    return out, unknown, len(units)


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if not a:
        print("usage: control-status.py <path to control/ledger.json>")
        return 2
    try:
        out, unknown, _ = lines_for(a[0])
    except (OSError, ValueError, KeyError) as e:
        print(f"ledger unreadable: {e.__class__.__name__}: {e}")
        return 2
    print("\n".join(out))
    return 1 if unknown else 0


if __name__ == "__main__":
    sys.exit(main())
