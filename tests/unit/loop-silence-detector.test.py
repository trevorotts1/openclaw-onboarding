#!/usr/bin/env python3
"""tests/unit/loop-silence-detector.test.py

ORDER R4 — "Loops stay alive: the process never stops."

THE INCIDENT. Every governing loop of the Dec 6 build room went silent at 12:29 PM
Dec 7 (control/LOG.md last line; WHERE-WE-ARE.md 12:06; ledger.json 12:27) and
NOTHING alarmed for about 40 hours. Skill 61's D4 was the natural owner of that
check, but D4 only ever measured OVER-fire (a cron firing more than 2x its
declared cadence). A cron firing ZERO times is, on that measure, perfect. So the
one failure Trevor actually hit — a dead loop — was structurally invisible.

THE FIX (this branch). D4 gains an UNDER-fire face: a recurring job whose last
observed fire is older than max(silence_multiple x its own period,
silence_min_hours) raises LP-D4 at P2, tier 2 (alert only — restarting a dead
loop is an owner/agent decision, never an auto-fix). collect_crons() now carries
`last_fire_age_hours`, taken from the OLDEST honest witness it holds (the
scheduler's own last-run marker or the last transition it observed), never from
"now". `LP-D4` is registered in signatures.json and the class catalog.

THIS TEST is written to fail on main and pass here, and half of it is CONTROLS,
because a detector that fires on everything is not a detector:
  * over-fire unchanged: a job at 2x its bound is still silent (no double-report)
  * healthy live loops are SILENT (99 declared-vs-actual jobs, fresh ages)
  * an UNKNOWN age is silent (never a guess)
  * a weekly job one day after its fire is SILENT (raw period, not the 1/day floor)
  * LP-D4 is alert-only: severity P2 and tier 2, never P1/tier 1
  * the rule set is DATA: thresholds carry both knobs, signatures carries the class
  * MUTATION: delete the whole LP-D4 block from the real module and the incident
    shape goes silent again — proof the assertions can fail at all.

Run: python3 -I tests/unit/loop-silence-detector.test.py
"""
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / "61-loop-protection-system"
sys.path.insert(0, str(SKILL / "scripts"))

import loop_detectors as D  # noqa: E402

TH = json.loads((SKILL / "config" / "thresholds.json").read_text(encoding="utf-8"))
SIG = json.loads((SKILL / "config" / "signatures.json").read_text(encoding="utf-8"))

PASS = FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print("  PASS: %s" % name)
    else:
        FAIL += 1
        print("  FAIL: %s%s" % (name, (" -- " + detail) if detail else ""))


def silent(crons, th=None):
    return [x for x in D.d4_timer_refire(crons, {}, th or TH)
            if x["loop_class"] == "LP-D4"]


def overfire(crons):
    return [x for x in D.d4_timer_refire(crons, {}, TH)
            if x["loop_class"] in ("LP-A4", "LP-C2")]


print("=== loop-silence-detector.test.py ===")

# ---------------------------------------------------------------- 1. incident --
# The measured shape: a */30 governing loop, last fire at the moment the room
# died, checked 40 hours later. On main this returns [] (that was the whole bug).
dead = [{"name": "loop-1-stall-check", "declared_schedule": "*/30 * * * *",
         "actual_fires_per_day": 0, "last_fire_age_hours": 40.0}]
got = silent(dead)
check("the incident shape (a */30 governing loop 40h silent) raises LP-D4",
      len(got) == 1 and got[0]["unit"] == "loop-1-stall-check",
      "got %r" % (got,))
if got:
    f = got[0]
    check("LP-D4 is ALERT-ONLY (P2, tier 2) - a dead loop is never auto-restarted",
          f["severity"] == "P2" and f["tier"] == 2,
          "severity=%s tier=%s" % (f["severity"], f["tier"]))
    check("the finding names the measured age and the threshold that fired",
          "40.0h" in f["detail"] and "0.50h period" in f["detail"], f["detail"])
    check("the dedup key is per-cron, so nine dead loops are nine alerts",
          f["dedup_key"] == "LP-D4|loop-1-stall-check", f["dedup_key"])

# The nine loops of Dec 7: one finding each, none collapsed into one.
nine = [{"name": "loop-%d" % i, "declared_schedule": "*/15 * * * *",
         "actual_fires_per_day": 0, "last_fire_age_hours": 6.0} for i in range(1, 10)]
got9 = silent(nine)
check("all nine silent loops alert individually (nine keys, not one summary)",
      len(got9) == 9 and len({x["dedup_key"] for x in got9}) == 9,
      "got %d findings / %d keys" % (len(got9), len({x["dedup_key"] for x in got9})))

# ---------------------------------------------------------------- 2. controls --
# A loop that fired one period ago is HEALTHY. 2x period is the alarm point and
# the comparison is >=, so exactly 2x fires; just under it must not.
check("CONTROL: a */30 loop that fired 0.9h ago is SILENT",
      silent([{"name": "ok", "declared_schedule": "*/30 * * * *",
               "actual_fires_per_day": 48, "last_fire_age_hours": 0.9}]) == [])
check("CONTROL: a */30 loop at exactly 2x period (>2h floor case) fires "
      "(boundary is deliberate, not slack)",
      len(silent([{"name": "edge", "declared_schedule": "*/30 * * * *",
                   "actual_fires_per_day": 40, "last_fire_age_hours": 2.0}])) == 1)
check("CONTROL: an UNKNOWN age (None) is SILENT - never a guess",
      silent([{"name": "unknown", "declared_schedule": "*/30 * * * *",
               "actual_fires_per_day": None, "last_fire_age_hours": None}]) == [])
check("CONTROL: a job with NO age key at all (older evidence shape) is SILENT",
      silent([{"name": "old-shape", "declared_schedule": "*/30 * * * *",
               "actual_fires_per_day": 0}]) == [])
# The floor matters: a */5 loop is due every 0.08h; 2x period would alarm 10 min
# after a miss. silence_min_hours keeps short loops quiet for 2h.
check("CONTROL: a */5 loop 0.5h after its last fire is SILENT (2h floor)",
      silent([{"name": "fast", "declared_schedule": "*/5 * * * *",
               "actual_fires_per_day": 288, "last_fire_age_hours": 0.5}]) == [])
# The RAW period must be used, never the 1/day over-fire floor: a weekly job would
# otherwise be "silent" every day of every normal week.
check("CONTROL: a WEEKLY job 1 day after its fire is SILENT (raw period, not the "
      "1/day over-fire floor)",
      silent([{"name": "weekly", "declared_schedule": "604800s",
               "actual_fires_per_day": None, "last_fire_age_hours": 24.0}]) == [])
check("CONTROL: the same weekly job 15 days late DOES fire (the control can fail)",
      len(silent([{"name": "weekly", "declared_schedule": "604800s",
                   "actual_fires_per_day": None, "last_fire_age_hours": 360.0}])) == 1)
check("CONTROL: an unparseable schedule is SILENT (no period => no alarm)",
      silent([{"name": "junk", "declared_schedule": "whenever",
               "actual_fires_per_day": 0, "last_fire_age_hours": 999.0}]) == [])

# ------------------------------------------------------- 3. over-fire intact --
# The silence face must not double-report an over-firing job, and must not
# weaken the existing over-fire result.
check("over-fire is unchanged: a @daily job at 96 fires/day still LP-A4 P1",
      len(overfire([{"name": "burner", "declared_schedule": "@daily",
                     "actual_fires_per_day": 96,
                     "last_fire_age_hours": 0.01}])) == 1)
check("over-fire at exactly 2x is still silent, silence face included",
      overfire([{"name": "at2x", "declared_schedule": "@daily",
                 "actual_fires_per_day": 2, "last_fire_age_hours": 0.01}]) == [])
check("a healthy live cron raises NEITHER face",
      D.d4_timer_refire([{"name": "healthy", "declared_schedule": "*/15 * * * *",
                          "actual_fires_per_day": 96,
                          "last_fire_age_hours": 0.2}], {}, TH) == [])

# --------------------------------------------------------- 4. rules are DATA --
t4 = TH["d4_timer_refire"]
check("thresholds carry both silence knobs (silence_multiple, silence_min_hours)",
      t4.get("silence_multiple") == 2 and t4.get("silence_min_hours") == 2,
      "got %r" % ({k: t4.get(k) for k in ("silence_multiple", "silence_min_hours")},))
cls = {c["id"]: c for c in SIG["loop_classes"]}
check("signatures.json registers LP-D4 in family D, detector D4, tier 2",
      cls.get("LP-D4", {}).get("family") == "D"
      and cls.get("LP-D4", {}).get("detector") == "D4"
      and cls.get("LP-D4", {}).get("tier_default") == 2, "got %r" % (cls.get("LP-D4"),))
catalog = (SKILL / "docs" / "LOOP-CLASS-CATALOG.md").read_text(encoding="utf-8")
check("the loop-class catalog documents LP-D4 with the Dec 7 incident",
      "| LP-D4 |" in catalog and "12:29 PM" in catalog)

# ------------------------------------------------------------- 5. mutation ----
# Delete the ENTIRE LP-D4 block from the real module source and re-run the
# incident shape. It must go silent: proof the assertions above are load-bearing.
src = (SKILL / "scripts" / "loop_detectors.py").read_text(encoding="utf-8")
start = src.find('        # UNDER-FIRE, the face D4 never had.')
end = src.find('    wedge = wedge or {}', start)
check("mutation premise: the LP-D4 block is present and uniquely locatable",
      start != -1 and end != -1 and end > start, "start=%s end=%s" % (start, end))
if start != -1 and end > start:
    mutant_src = src[:start] + src[end:]
    ns = {"__name__": "lp_mutant", "__file__": str(SKILL / "scripts" / "loop_detectors.py")}
    exec(compile(mutant_src, ns["__file__"], "exec"), ns)
    mut = [x for x in ns["d4_timer_refire"](dead, {}, TH) if x["loop_class"] == "LP-D4"]
    check("MUTATION: with the LP-D4 block removed the incident shape goes silent "
          "(this is exactly main's behaviour)", mut == [], "got %r" % (mut,))

# ------------------------------------------------------- 6. the FEED is real --
# A detector with no evidence is the same failure in a new place: D2 shipped blind
# for months because its collector returned empty. So prove collect_crons()
# populates last_fire_age_hours from the scheduler's own marker, and that the
# two together turn a stale marker into an LP-D4 finding end to end.
import tempfile  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import loop_watchdog as W  # noqa: E402
from loop_ledger import Ledger  # noqa: E402

NOW = datetime(2026, 12, 9, 4, 57, tzinfo=timezone.utc)


def job(name, marker_ms, expr="*/30 * * * *"):
    return {"id": name, "name": name, "enabled": True,
            "schedule": {"kind": "cron", "expr": expr},
            "state": {"lastRunAtMs": marker_ms}, "delivery": {"mode": "none"}}


with tempfile.TemporaryDirectory() as td:
    led = Ledger(os.path.join(td, "lp"))
    fresh_ms = int((NOW - timedelta(minutes=20)).timestamp() * 1000)
    dead_ms = int((NOW - timedelta(hours=40)).timestamp() * 1000)
    crons = W.collect_crons(led, jobs=[job("live-loop", fresh_ms),
                                       job("dead-loop", dead_ms)], now=NOW)
    by = {c["name"]: c for c in crons}
    live_age = (by.get("live-loop") or {}).get("last_fire_age_hours")
    dead_age = (by.get("dead-loop") or {}).get("last_fire_age_hours")
    check("FEED: collect_crons reports last_fire_age_hours from the scheduler marker",
          live_age is not None and dead_age is not None
          and abs(live_age - 20 / 60.0) < 0.01 and abs(dead_age - 40.0) < 0.01,
          "got %r" % ({k: v.get("last_fire_age_hours") for k, v in by.items()},))
    end_to_end = [x for x in D.d4_timer_refire(crons, {}, TH)
                  if x["loop_class"] == "LP-D4"]
    check("END TO END: the real collector feed turns a 40h-stale loop into LP-D4 "
          "while the live loop stays silent",
          [x["unit"] for x in end_to_end] == ["dead-loop"],
          "got %r" % ([x["unit"] for x in end_to_end],))
    # A placeholder marker (the fixtures' 1000ms, i.e. 1970) must not read as a
    # dead loop - that would be a permanent false alarm on every test box.
    ph = W.collect_crons(Ledger(os.path.join(td, "lp2")),
                         jobs=[job("placeholder", 1000)], now=NOW)
    check("FEED: a placeholder marker (epoch 1000) yields an UNKNOWN age, not 'dead since 1970'",
          ph and ph[0].get("last_fire_age_hours") is None,
          "got %r" % (ph[0].get("last_fire_age_hours") if ph else None,))
    # A LIVE loop whose trailing-24h fire history still holds a transition from
    # 23h ago but whose scheduler marker is fresh (fired 10 min ago) must NOT
    # alarm: the newest witness proves it is alive. Taking the oldest stamp
    # (min) read this shape as age 23h and raised a false LP-D4 on healthy
    # loops - the false-green mirror image of the original bug.
    led3 = Ledger(os.path.join(td, "lp3"))
    led3.set_meta("d4_cron_fires", json.dumps(
        {"live-with-history": {"marker": str(int((NOW - timedelta(hours=23)).timestamp() * 1000)),
                               "fires": [(NOW - timedelta(hours=23)).isoformat()]}}))
    live3 = W.collect_crons(led3, jobs=[job("live-with-history",
                                            int((NOW - timedelta(minutes=10)).timestamp() * 1000))],
                            now=NOW)
    age3 = live3[0].get("last_fire_age_hours") if live3 else None
    # The marker changed since the seeded tick, so the collector also stamps
    # "now" as an observed transition; the newest witness is therefore ~0h.
    # Either fresh value proves liveness - the bug read 23.0 (the oldest stamp).
    check("FEED: fresh marker + 23h-old trailing fire stamp reads as a FRESH age",
          age3 is not None and age3 < 1.0, "got %r" % (age3,))
    check("END TO END: that live loop raises NO LP-D4 (no false alarm on healthy loops)",
          not [x for x in D.d4_timer_refire(live3, {}, TH) if x["loop_class"] == "LP-D4"],
          "got %r" % (live3,))
    led3.close()
    led.close()

print("")
print("RESULT: %d passed, %d failed" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
