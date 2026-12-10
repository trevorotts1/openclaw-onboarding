#!/usr/bin/env python3
"""Read-only. Prints the BUILD / CHECKED / MERGED bars for the units of sections 7 to 7C,
then the CORE line (section 7D), the conversion path line, and one ALL line.
Units with "track": "core" are counted only on the CORE lines, so the first bars never move backward.
Usage: python3 -I status.py <path to control/ledger.json>"""
import hashlib, json, sys
from datetime import datetime
from zoneinfo import ZoneInfo

STAGES = ["ready", "building", "built", "checking", "fixing", "passed",
          "joined", "handed", "merged"]

def bar(n, d, w=20):
    f = round(w * n / d) if d else 0
    return "[" + "#" * f + "-" * (w - f) + "]"

def pct(n, d):
    return round(100 * n / d) if d else 0

raw = open(sys.argv[1], "rb").read()
L = json.loads(raw)
units, d_all = L["units"], L["denominator"]
for k, v in units.items():
    if v["state"] not in STAGES:
        sys.exit(f"ledger error: unit {k} has unknown state {v['state']!r}")
core = {k: v for k, v in units.items() if v.get("track") == "core"}
main = {k: v for k, v in units.items() if v.get("track") != "core"}
d_core = L.get("core_denominator", 0)
d_main = d_all - d_core

def at_least(group, stage):
    i = STAGES.index(stage)
    return sorted(k for k, v in group.items() if STAGES.index(v["state"]) >= i)

now = datetime.now(ZoneInfo("America/New_York")).strftime("%-I:%M %p")
print(f"DEC 6 FIXES AI WORKFORCE   {now} Eastern")
for name, stage, words in (("BUILD", "built", "units built"),
                           ("CHECKED", "passed", "units passed quality control"),
                           ("MERGED", "merged", "units proven on main")):
    n = len(at_least(main, stage))
    print(f"{name:<8} {bar(n, d_main)} {pct(n, d_main):>3}%   {n} of {d_main} {words}")
left = [k for k in sorted(main) if k not in at_least(main, "built")]
print("Not built yet: " + (", ".join(left) if left else "none (list is empty)"))
if d_core:
    b, c, m = (len(at_least(core, s)) for s in ("built", "passed", "merged"))
    print(f"CORE     {bar(m, d_core)} {pct(m, d_core):>3}% merged   "
          f"built {b} of {d_core}, passed {c} of {d_core}, merged {m} of {d_core}")
    path = L.get("conversion_path", [])
    pm = [k for k in path if units.get(k, {}).get("state") == "merged"]
    print(f"Conversion path: {len(pm)} of {len(path)} merged"
          + (f" (merged: {', '.join(pm)})" if pm else ""))
    cleft = [k for k in sorted(core) if k not in at_least(core, "built")]
    print("CORE not built yet: " + (", ".join(cleft) if cleft else "none (list is empty)"))
    tb, tm = len(at_least(units, "built")), len(at_least(units, "merged"))
    print(f"ALL      built {tb} of {d_all} ({pct(tb, d_all)}%), merged {tm} of {d_all} ({pct(tm, d_all)}%)")
rounds = {k: v.get("fix_rounds", 0) for k, v in units.items() if v.get("fix_rounds", 0)}
print(f"Fix rounds: {sum(rounds.values())} total; at the limit (2): "
      + (", ".join(k for k, r in rounds.items() if r >= 2) or "none"))
b = sum(v.get("build_min", 0) for v in units.values())
q = sum(v.get("qcfix_min", 0) for v in units.values())
if b and q > 2 * b:
    print(f"ALARM: checking and fixing ({q} min) is more than twice building ({b} min)")
print(f"Denominator: {d_all} ({L.get('denominator_note', '')}); "
      f"ledger sha256 {hashlib.sha256(raw).hexdigest()[:12]}")
