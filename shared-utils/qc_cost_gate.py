#!/usr/bin/env python3
"""qc_cost_gate.py — quality checks and fixes cost less than the build (order R10).

WHY THIS EXISTS. Trevor's order (build document 9B, audit part 07 row 1 and part 09
row R57): "last time we burned up more tokens on the qc and fixes then we did on the
build". The December 6/7 job answered it with caps written as TEXT IN A BRIEF. The
last token report (tokens-20261207-1205.txt) still says "QC+fix vs build since the
cache order: 4.59 to 1" (build 689.3M, checker 1,710.6M, fix 1,445.8M). It got worse
in every report: 0.22, 0.42, 2.81, 2.88, 3.07, 3.42, 3.70, 4.06, 4.49, 4.73, 4.59.
The order was not delivered because nothing MECHANICAL ever refused.

WHAT THIS MODULE ENFORCES (the audit's exact fix list, made executable)
  R1  a unit whose QC+fix tokens pass its build tokens goes to the referee, once
      (`decide`) — the cost decision is a return value, not a judgment call.
  R2  a third fix round is REFUSED here (`decide`); two fix rounds, then the
      referee decides once (build document C11 / 10.0 rule 9).
  R3  the turn caps are numbers this module checks, not prose in a brief: 25 for a
      checker or referee, 60 for a builder, fixer or merge. An agent over its cap
      makes the unit INCOMPLETE — never PASS (9B.2 / audit row 5).
  R4  the job-level ratio is computed from the same rows the token meter prints, so
      "QC+fix vs build" is one number with one source of truth.

HONESTY. A number that was not read is not a number: a missing, negative or
non-numeric field makes the unit UNDETERMINED (exit 2 at the CLI), never a pass.
That is the meter rule from 9B.5 that the December meter broke when the wipe left
it printing "build 0" instead of UNDETERMINED.

USAGE
  from qc_cost_gate import decide, job_ratio, CAPS, MAX_FIX_ROUNDS
  decide({'unit': 'U1', 'build_tokens': 10, 'qcfix_tokens': 4, 'fix_rounds': 0,
          'agents': [{'role': 'checker', 'turns': 12}]})      -> {'verdict': 'pass', ...}

  CLI:
    python3 -I shared-utils/qc_cost_gate.py --ledger FILE --json
    python3 -I shared-utils/qc_cost_gate.py --unit-json FILE
    python3 -I shared-utils/qc_cost_gate.py --self-test
  Exit 0 under budget / allowed; 1 over budget or refused; 2 undetermined or usage.
"""
from __future__ import annotations

import argparse
import json
import sys

# 9B.2 / audit row 5: the caps the December job only wrote in prose.
CAPS = {"checker": 25, "referee": 25, "builder": 60, "fixer": 60, "merge": 60}

# C11 / 10.0 rule 9: two fix rounds, then the referee decides once. No round three.
MAX_FIX_ROUNDS = 2

# The order itself: QC+fix must cost LESS than the build.
MAX_RATIO = 1.0


def _num(row: dict, key: str) -> float | None:
    """A number that was read, or None. Never a zero invented for a missing value."""
    v = row.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if v >= 0 else None


def decide(unit: dict) -> dict:
    """One unit -> one verdict with its reasons. Never raises on a shaped row.

    verdict precedence: undetermined > incomplete > refuse-round-three > referee > pass.
    """
    uid = str(unit.get("unit") or unit.get("id") or "?")
    reasons: list[str] = []

    build = _num(unit, "build_tokens")
    qcfix = _num(unit, "qcfix_tokens")
    rounds = _num(unit, "fix_rounds")
    rounds_req = _num(unit, "fix_rounds_requested")
    if build is None:
        reasons.append("build_tokens not read (missing, negative or not a number)")
    if qcfix is None:
        reasons.append("qcfix_tokens not read (missing, negative or not a number)")
    if rounds_req is not None and rounds is None:
        reasons.append("fix_rounds not read while a further round was requested")

    over = []
    for a in unit.get("agents") or []:
        role = str((a or {}).get("role") or "")
        turns = _num(a or {}, "turns")
        cap = CAPS.get(role)
        if cap is None:
            over.append(f"unknown role {role!r}: its cap is unknown, so its verdict is not PASS")
        elif turns is None:
            over.append(f"{role}: turns not read")
        elif turns > cap:
            over.append(f"{role} at {int(turns)} turns, over its cap of {cap}")
    if over:
        reasons.extend(over)

    if reasons:
        return {"unit": uid, "verdict": "incomplete", "reasons": reasons,
                "build_tokens": build, "qcfix_tokens": qcfix}

    want = rounds_req if rounds_req is not None else rounds
    if want is not None and want > MAX_FIX_ROUNDS:
        return {"unit": uid, "verdict": "refuse-round-three",
                "reasons": [f"{int(want)} fix rounds requested; only {MAX_FIX_ROUNDS} exist, "
                            "then the referee decides once"],
                "build_tokens": build, "qcfix_tokens": qcfix}

    ratio = (qcfix / build) if build else None
    if build == 0:
        return {"unit": uid, "verdict": "undetermined",
                "reasons": ["build_tokens is 0: the ratio is undefined, not a pass"],
                "build_tokens": build, "qcfix_tokens": qcfix}
    if qcfix >= build:  # "cost less than the build" is strict: equal is not less
        return {"unit": uid, "verdict": "referee",
                "reasons": [f"QC+fix {qcfix:.1f} passes build {build:.1f} ({ratio:.2f} to 1): "
                            "send to the referee once"],
                "build_tokens": build, "qcfix_tokens": qcfix, "ratio": ratio}
    return {"unit": uid, "verdict": "pass", "reasons": [],
            "build_tokens": build, "qcfix_tokens": qcfix, "ratio": ratio}


def job_ratio(units: list[dict]) -> dict:
    """R4: the job-level "QC+fix vs build" number, from the same rows decide() reads."""
    build = qcfix = 0.0
    unread = []
    for u in units:
        b = _num(u, "build_tokens")
        q = _num(u, "qcfix_tokens")
        if b is None or q is None:
            unread.append(str(u.get("unit") or u.get("id") or "?"))
            continue
        build += b
        qcfix += q
    if build == 0:
        return {"build_tokens": build, "qcfix_tokens": qcfix, "ratio": None,
                "alert": False, "undetermined": "build_tokens total is 0"}
    ratio = qcfix / build
    return {"build_tokens": build, "qcfix_tokens": qcfix, "ratio": ratio,
            "alert": ratio > MAX_RATIO, "undetermined": None,
            "unread_units": unread}


def gate(units: list[dict]) -> dict:
    """The whole ledger -> per-unit verdicts plus the job number and one gate verdict."""
    verdicts = [decide(u) for u in units]
    blocking = [v for v in verdicts if v["verdict"] != "pass"]
    j = job_ratio(units)
    hard = next((w for w in ("undetermined", "incomplete", "refuse-round-three")
                 if any(v["verdict"] == w for v in verdicts)), None)
    if hard:
        word = hard
    elif blocking or j["alert"]:
        word = "over-budget"   # a unit over its build cost, or the job over 1.0 to 1
    else:
        word = "under-budget"
    return {"gate": word, "job": j, "units": verdicts,
            "blocking_units": [v["unit"] for v in blocking]}


def _self_test() -> int:
    # The December job's own last report, measured: build 689.3M, checker 1710.6M,
    # fix 1445.8M, referee 7.1M -> the report's own "4.59 to 1".
    dec6 = {"unit": "DEC6", "build_tokens": 689.3e6,
            "qcfix_tokens": 1710.6e6 + 1445.8e6 + 7.1e6, "fix_rounds": 1}
    d = decide(dec6)
    assert d["verdict"] == "referee", d
    assert abs(d["ratio"] - 4.59) < 0.005, d["ratio"]
    # The job-start control (0.22 to 1): the gate is not stuck in one polarity.
    good = {"unit": "OK", "build_tokens": 100.0, "qcfix_tokens": 22.0, "fix_rounds": 0,
            "agents": [{"role": "checker", "turns": 12}, {"role": "builder", "turns": 40}]}
    assert decide(good)["verdict"] == "pass"
    assert job_ratio([dec6])["alert"] is True and job_ratio([good])["alert"] is False
    # R2: a third round is refused before any ratio is consulted.
    three = dict(good, fix_rounds_requested=3)
    assert decide(three)["verdict"] == "refuse-round-three", decide(three)
    assert decide(dict(good, fix_rounds=2))["verdict"] == "pass"   # two rounds are legal
    # R3: over-cap is INCOMPLETE, never PASS, whatever the ratio.
    over = dict(good, agents=[{"role": "checker", "turns": 26}])
    assert decide(over)["verdict"] == "incomplete" and "over its cap" in decide(over)["reasons"][0]
    # A missing number is undetermined, never a zero.
    assert decide({"unit": "X", "qcfix_tokens": 5})["verdict"] == "incomplete"
    assert decide(dict(good, build_tokens=0))["verdict"] == "undetermined"
    g = gate([dec6, good])
    assert g["gate"] == "over-budget" and g["blocking_units"] == ["DEC6"], g
    print("self-test OK")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ledger", help="JSON: a list of unit rows, or {'units': [...]}")
    ap.add_argument("--unit-json", help="JSON: one unit row, or a list")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    src = a.ledger or a.unit_json
    if not src:
        ap.error("pass --ledger, --unit-json or --self-test")
    try:
        doc = json.load(open(src, encoding="utf-8"))
    except Exception as e:  # unreadable is undetermined, never a pass
        print(f"QC-COST: UNDETERMINED - cannot read {src} ({type(e).__name__})")
        return 2
    units = doc.get("units") if isinstance(doc, dict) else doc
    if isinstance(doc, dict) and "units" not in doc and "unit" in doc:
        units = [doc]   # one unit row from --unit-json
    if not isinstance(units, list):
        print("QC-COST: UNDETERMINED - no unit list in the file")
        return 2
    out = gate(units)
    j = out["job"]
    ratio = f"{j['ratio']:.2f} to 1" if j["ratio"] is not None else "n/a (build 0)"
    line = (f"QC-COST: {out['gate'].upper()} units={len(out['units'])} "
            f"build={j['build_tokens']:.1f} qcfix={j['qcfix_tokens']:.1f} ratio={ratio}")
    print(line)
    for v in out["units"]:
        if v["verdict"] != "pass":
            print(f"UNIT {v['unit']}: {v['verdict'].upper()} - {'; '.join(v['reasons'])}")
    if a.json:
        print(json.dumps(out, sort_keys=True))
    if out["gate"] in ("incomplete", "refuse-round-three", "over-budget"):
        return 1
    if out["gate"] == "undetermined":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
