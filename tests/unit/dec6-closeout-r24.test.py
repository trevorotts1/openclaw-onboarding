#!/usr/bin/env python3
"""R24: the December 6 job closes only when it is truly 100 percent.

Fails on main (shared-utils/dec6_closeout.py does not exist there).

Checks
  g1  a unit not yet merged blocks the close: exit 1, nothing written
  g2  a denominator that does not match the units blocks the close
  g3  a pin that is not closed blocks the close
  g4  an unknown unit state is an instrument error (exit 2), never a pass
  g5  every gate met: a dry run writes nothing and names the deletions
  g6  --apply closes the ledger with landed / cut / later, one row per unit
  g7  --apply writes control/loops/STOP so the runner stops
  g8  --apply appends exactly ONE ACKS line and never rewrites old bytes
  g9  --apply deletes only stale lane/clone dirs: .hygiene-keep, active lanes
      and dirs written in the last 6 hours survive
  r1  the final report states the measured freed bytes and the plain sentence
  r2  a second --apply says ALREADY CLOSED and appends nothing
"""
import importlib.util
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MOD_PATH = os.path.join(ROOT, "shared-utils", "dec6_closeout.py")
assert os.path.isfile(MOD_PATH), "shared-utils/dec6_closeout.py missing"

spec = importlib.util.spec_from_file_location("dec6_closeout", MOD_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

failures = []


def check(name, ok, why=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <- " + why))
    if not ok:
        failures.append(name)


def ledger(units, denom=None, pins=None, excluded=None, watch=None):
    return {
        "job": "DEC 6 FIXES AI WORKFORCE",
        "denominator": len(units) if denom is None else denom,
        "units": units,
        "pins_pending": pins or {},
        "excluded": excluded or {},
        "watch": watch or {},
    }


def make_job(tmp, led, stale_lane=True):
    job = tempfile.mkdtemp(dir=tmp)
    os.makedirs(os.path.join(job, "control", "loops"))
    os.makedirs(os.path.join(job, "supervisor"))
    os.makedirs(os.path.join(job, "lanes"))
    with open(os.path.join(job, "control", "ledger.json"), "w") as fh:
        json.dump(led, fh)
    with open(os.path.join(job, "supervisor", "ACKS.md"), "w") as fh:
        fh.write("OLD LINE -- keep byte for byte\n")
    old = time.time() - 8 * 3600

    def lane(name, age, marker=False):
        p = os.path.join(job, "lanes", name)
        os.makedirs(p)
        f = os.path.join(p, "file.txt")
        open(f, "w").write("x" * 1000)
        os.utime(f, (age, age))
        if marker:
            open(os.path.join(p, ".hygiene-keep"), "w").write("keep\n")
        return p

    stale = lane("STALE-LANE", old) if stale_lane else None
    kept_marker = lane("KEEP-MARKED", old, marker=True)
    fresh = lane("FRESH-LANE", time.time())
    active = lane("ACTIVE-LANE", old)
    return job, {"stale": stale, "marked": kept_marker, "fresh": fresh, "active": active}


def run(job, apply=False, active=None):
    try:
        return mod.run(job, apply, now_text="5:00 AM Eastern, December 9 2026",
                       active=active or [])
    except mod.InstrumentError as exc:
        return 2, "INSTRUMENT_ERROR: %s" % exc


with tempfile.TemporaryDirectory() as tmp:
    # g1: one handed unit blocks everything
    job, _ = make_job(tmp, ledger({"A": {"state": "merged"}, "B": {"state": "handed"}}))
    code, msg = run(job)
    led = json.load(open(os.path.join(job, "control", "ledger.json")))
    check("g1 a handed unit blocks the close, nothing written",
          code == 1 and "G1 unit B is handed" in msg and not led.get("closed")
          and not os.path.exists(os.path.join(job, "control", "loops", "STOP")),
          "code=%r msg=%r" % (code, msg[:120]))

    # g2: denominator mismatch
    job, _ = make_job(tmp, ledger({"A": {"state": "merged"}}, denom=5))
    code, msg = run(job)
    check("g2 a wrong denominator blocks the close",
          code == 1 and "G2 denominator 5" in msg, "code=%r msg=%r" % (code, msg[:120]))

    # g3: an open pin blocks
    job, _ = make_job(tmp, ledger({"A": {"state": "merged"}},
                                  pins={"PIN-A": {"state": "blocked"}}))
    code, msg = run(job)
    check("g3 an open pin blocks the close",
          code == 1 and "G3 pin PIN-A is 'blocked'" in msg,
          "code=%r msg=%r" % (code, msg[:160]))

    # g4: unknown state is instrument error
    job, _ = make_job(tmp, ledger({"A": {"state": "almost"}}))
    code, msg = run(job)
    check("g4 an unknown state is an instrument error (exit 2), never a pass",
          code == 2 and "cannot be judged" in msg,
          "code=%r msg=%r" % (code, msg[:120]))

    # g5..g9, r1, r2: a fully merged ledger
    merged = {"U%d" % i: {"state": "merged", "repo": "onb", "pr": 4000 + i,
                          "commit": "%040x" % i} for i in range(1, 6)}
    merged_led = ledger(merged,
                        pins={"PIN-A": {"state": "done"}},
                        excluded={"E13": {"what": "box test", "why": "no box tests"}},
                        watch={"DEC6-01": {"what": "cc main red", "pr": "cc#891"}})
    job, lanes = make_job(tmp, merged_led)

    code, msg = run(job)
    led = json.load(open(os.path.join(job, "control", "ledger.json")))
    check("g5 dry run writes nothing and names the deletions",
          code == 0 and "DRY RUN" in msg and "delete %s" % lanes["stale"] in msg
          and not led.get("closed")
          and os.path.isdir(lanes["stale"]),
          "code=%r msg=%r" % (code, msg[:160]))

    code, msg = run(job, apply=True, active=["ACTIVE-LANE"])
    led = json.load(open(os.path.join(job, "control", "ledger.json")))
    lists = (led.get("closed") or {}).get("lists") or {}
    check("g6 --apply closes the ledger with landed / cut / later",
          code == 0 and (led.get("closed") or {}).get("counts", {}).get("landed") == 5
          and len(lists.get("landed", [])) == 5
          and lists["cut"][0]["unit"] == "E13"
          and lists["later"][0]["unit"] == "DEC6-01",
          "closed=%r" % ((led.get("closed") or {}).get("counts"),))

    stop = os.path.join(job, "control", "loops", "STOP")
    check("g7 control/loops/STOP is written so the runner stops",
          os.path.isfile(stop) and "closed" in open(stop).read(),
          "stop exists=%r" % os.path.exists(stop))

    acks = open(os.path.join(job, "supervisor", "ACKS.md")).read()
    check("g8 ACKS keeps old bytes and gains exactly one final line",
          acks.startswith("OLD LINE -- keep byte for byte\n")
          and acks.count("DEC6 CLOSED") == 1,
          "acks=%r" % acks[:160])

    check("g9 cleanup deletes only the stale lane and keeps marked/active/fresh",
          not os.path.isdir(lanes["stale"])
          and os.path.isdir(lanes["marked"])
          and os.path.isdir(lanes["fresh"])
          and os.path.isdir(lanes["active"]),
          "stale=%r marked=%r fresh=%r active=%r"
          % (os.path.exists(lanes["stale"]), os.path.exists(lanes["marked"]),
             os.path.exists(lanes["fresh"]), os.path.exists(lanes["active"])))

    reports = [f for f in os.listdir(os.path.join(job, "reports"))
               if f.startswith("FINAL-REPORT-")]
    body = open(os.path.join(job, "reports", reports[0])).read() if reports else ""
    check("r1 the report states measured freed bytes and the plain sentence",
          len(reports) == 1
          and "Built 100 percent. Merged 100 percent. All features on main, pinned."
          in body
          and "freed 1000 bytes" in body,
          "reports=%r body=%r" % (reports, body[:200]))

    code, msg = run(job, apply=True)
    acks2 = open(os.path.join(job, "supervisor", "ACKS.md")).read()
    check("r2 a second --apply is ALREADY CLOSED and appends nothing",
          code == 0 and "ALREADY CLOSED" in msg and acks2 == acks,
          "code=%r msg=%r" % (code, msg[:120]))

print()
if failures:
    print("RESULT FAIL %d" % len(failures))
    sys.exit(1)
print("RESULT PASS 11 of 11")
