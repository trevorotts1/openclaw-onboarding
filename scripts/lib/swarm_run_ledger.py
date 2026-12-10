#!/usr/bin/env python3
"""Swarm run ledger: measure swarm size, critical path first, and speed (order R26).

Why this exists (Dec 8 audit rows P1#15, P7#25, P8#115): the December 6 swarm room
recorded its runs with bare clock times ("10:39 AM", no date) in control/runs.json,
so the peak number of live workflows and agents -- the thing Trevor ordered to be
20 workflows of up to 10 agents, critical path first -- cannot be computed from the
record, and "caps were replaced by later orders" lives only in order files nobody
consults. A record that cannot answer the question must say so; it must never print
a number it cannot compute.

Order in force at an instant is the newest dated cap whose effective time is at or
before that instant (Dec 6 doc -> BUILD-CAP-8 -> MAX-SWARM -> LIGHT-QC -> ENDGAME
-> Trevor 2026-12-09 3:12 AM: up to 20 workflows, up to 10 agents each).

Record schema (JSON file, one object):
  {"runs": [
     {"workflow": "wf_x", "kind": "build|qc|fix|merge",
      "started_at": "2026-12-07T06:40:00-05:00", "ended_at": "...|null",
      "agents": 10,
      "units": [{"id": "CORE-06", "critical_path": true}]}
  ]}
started_at/ended_at must be ISO-8601 WITH a date and an offset. An open run
(ended_at null) counts as live until the latest timestamp in the record; the count
of open runs is printed so the lower bound is visible.

CLI:
  python3 scripts/lib/swarm_run_ledger.py measure --runs FILE [--json]
  python3 scripts/lib/swarm_run_ledger.py record --runs FILE --workflow W --agents N \\
      [--kind build] [--critical UNIT]... [--ended WORKFLOW]
Exit: 0 WITHIN, 1 BREACH, 2 UNMEASURABLE. Every mode prints one summary line
`SWARM-MEASURE: ...` and one `REASON <id>: ...` line per defect.
"""
import argparse
import json
import sys
from datetime import datetime

# (effective_from, max_workflows, max_agents_per_workflow, max_total_agents, source)
CAPS = [
    ("2026-12-06T00:00:00-05:00", 23, 10, 230,
     "DEC 6 FIXES AI WORKFORCE 10.0 rules 1-3, 10.4 (20 build + 3 QC, 10 agents each)"),
    ("2026-12-07T06:35:00-05:00", 11, 10, None,
     "ORDER-BUILD-CAP-8-20261207.md (8 build + 3 QC)"),
    ("2026-12-07T07:00:00-05:00", 24, 10, None,
     "ORDER-MAX-SWARM-20261207.md (20 build + 4 QC/fix)"),
    ("2026-12-07T08:00:00-05:00", 16, 10, 16,
     "ORDER-LIGHT-QC-MAX-CHECKERS-20261207.md (12 QC + 4 build/fix, 16 agents)"),
    ("2026-12-07T08:50:00-05:00", 16, 10, 16,
     "ORDER-ENDGAME-MAX-SWARM-20261207.md (16 agents, any split, <=8 build/fix)"),
    ("2026-12-09T03:12:00-05:00", 20, 10, 200,
     "Trevor 2026-12-09 3:12 AM (up to 20 workflows, up to 10 agents each)"),
]


def parse_stamp(value):
    """ISO-8601 datetime with a date. A bare clock time ("10:39 AM") returns None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def cap_at(instant):
    """The newest dated cap whose effective time is at or before `instant`."""
    chosen = None
    for eff, flows, per_flow, total, source in CAPS:
        if parse_stamp(eff) <= instant:
            chosen = (flows, per_flow, total, source)
    return chosen


def load_runs(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    runs = data.get("runs") if isinstance(data, dict) else data
    if not isinstance(runs, list):
        raise ValueError("record has no runs list")
    return runs


def measure(runs):
    """Return (verdict, summary dict, [reason strings]). Deterministic, no clock reads."""
    reasons = []
    dated, undated = [], []
    for run in runs:
        name = str(run.get("workflow") or run.get("run") or "?")
        raw_start = run.get("started_at", run.get("started"))
        raw_end = run.get("ended_at", run.get("ended"))
        start = parse_stamp(raw_start)
        end = parse_stamp(raw_end)
        if start is None:
            undated.append((name, raw_start))
            continue
        if raw_end is not None and end is None:
            undated.append((name, raw_end))
            continue
        dated.append({"name": name, "start": start, "end": end,
                      "agents": int(run.get("agents") or 0),
                      "units": run.get("units") or []})

    for name, value in undated:
        reasons.append(f'undated_run {name}: timestamp "{value}" carries no date; '
                       f"peak swarm size cannot be computed")

    summary = {
        "runs": len(runs),
        "dated": len(dated),
        "undated": len(undated),
        "open_runs": sum(1 for d in dated if d["end"] is None),
        "peak_workflows": None,
        "peak_agents": None,
        "critical_first": "unknown",
        "span_hours": None,
        "verdict": "UNMEASURABLE",
    }

    if not dated:
        if not runs:
            reasons.append("no_runs: the record holds no runs")
        else:
            reasons.append("undated_record: no run carries a dated start; "
                           "peak workflows, peak agents and speed are all unknown")
        return "UNMEASURABLE", summary, reasons

    # An open run counts as live until the latest timestamp in the record (lower bound).
    latest = max((d["end"] or d["start"]) for d in dated)
    for d in dated:
        if d["end"] is None:
            d["end"] = latest

    # Sweep line over interval edges; a run is live on [start, end).
    edges = sorted({d["start"] for d in dated} | {d["end"] for d in dated})
    peak_flows = peak_agents = 0
    breaches = {}
    for instant in edges:
        live = [d for d in dated if d["start"] <= instant < d["end"]]
        if not live:
            continue
        flows, agents = len(live), sum(d["agents"] for d in live)
        cap = cap_at(instant)
        if flows > peak_flows:
            peak_flows = flows
        if agents > peak_agents:
            peak_agents = agents
        if cap:
            max_flows, max_per_flow, max_total, source = cap
            if flows > max_flows and not any(r.startswith("peak_over_cap") for r in reasons):
                reasons.append(f"peak_over_cap {instant.isoformat()} workflows={flows} "
                               f"cap={max_flows} source={source}")
            if max_total is not None and agents > max_total:
                reasons.append(f"agents_over_cap {instant.isoformat()} agents={agents} "
                               f"cap={max_total} source={source}")
            for d in live:
                if max_per_flow is not None and d["agents"] > max_per_flow:
                    reasons.append(f"agents_per_workflow {d['name']} agents={d['agents']} "
                                   f"cap={max_per_flow} source={source}")
        breaches[instant] = (flows, agents)

    summary["peak_workflows"] = peak_flows
    summary["peak_agents"] = peak_agents
    summary["span_hours"] = round((latest - min(d["start"] for d in dated)).total_seconds() / 3600.0, 2)

    # Critical path first: the earliest-started run must carry a critical-path unit
    # whenever the record holds one.
    flagged = [d for d in dated if any(u.get("critical_path") for u in d["units"])]
    if not flagged:
        summary["critical_first"] = "unknown"
        reasons.append("critical_path_unflagged: no run marks a critical-path unit; "
                       "launch order cannot be judged")
    else:
        first = min(dated, key=lambda d: d["start"])
        if any(u.get("critical_path") for u in first["units"]):
            summary["critical_first"] = "yes"
        else:
            summary["critical_first"] = "no"
            critical_names = sorted({u.get("id") for d in flagged for u in d["units"]
                                     if u.get("critical_path")})
            reasons.append(f"critical_not_first: earliest run {first['name']} launched no "
                           f"critical-path unit; critical units {', '.join(map(str, critical_names))} "
                           f"waited behind it")

    hard = [r for r in reasons if not r.startswith("critical_path_unflagged")]
    if undated:
        return "UNMEASURABLE", summary, reasons
    verdict = "BREACH" if hard else "WITHIN"
    summary["verdict"] = verdict
    return verdict, summary, reasons


def render(summary, reasons):
    cf = summary["critical_first"]
    pw = summary["peak_workflows"] if summary["peak_workflows"] is not None else "UNKNOWN"
    pa = summary["peak_agents"] if summary["peak_agents"] is not None else "UNKNOWN"
    span = summary["span_hours"] if summary["span_hours"] is not None else "UNKNOWN"
    lines = [f"SWARM-MEASURE: runs={summary['runs']} dated={summary['dated']} "
             f"undated={summary['undated']} open={summary['open_runs']} "
             f"peak_workflows={pw} peak_agents={pa} critical_first={cf} "
             f"span_hours={span} verdict={summary['verdict']}"]
    lines += [f"REASON {r}" for r in reasons]
    return "\n".join(lines)


def record(path, workflow, agents, kind="build", critical=(), ended=None, now=None):
    """Write a dated run row. `now` is injected so the test never reads the clock.

    A run is dated when it starts, so the peak can always be computed later --
    the exact defect that made the December 6 record unmeasurable.
    """
    runs = []
    if path:
        try:
            runs = load_runs(path)
        except (OSError, ValueError):
            runs = []
    if not isinstance(runs, list):
        runs = []
    stamp = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
    units = [{"id": u, "critical_path": True} for u in critical]
    if ended:
        for r in runs:
            if (r.get("workflow") or r.get("run")) == ended and r.get("ended_at") is None:
                r["ended_at"] = stamp
                break
    else:
        if any((r.get("workflow") or r.get("run")) == workflow and r.get("ended_at") is None
               for r in runs):
            raise SystemExit(f"SWARM-RECORD: refused -- {workflow} is already open; end it first")
        runs.append({"workflow": workflow, "kind": kind, "started_at": stamp,
                     "ended_at": None, "agents": int(agents), "units": units})
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"runs": runs}, fh, indent=1, sort_keys=True)
            fh.write("\n")
    print(f"SWARM-RECORD: workflow={workflow} agents={agents} "
          f"{'ended' if ended else 'started'} at {stamp} runs={len(runs)}")
    return runs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure", help="measure a runs record against the caps in force")
    m.add_argument("--runs", required=True)
    m.add_argument("--json", action="store_true")
    r = sub.add_parser("record", help="write one dated run row (start, or end an open run)")
    r.add_argument("--runs", required=True)
    r.add_argument("--workflow", required=True)
    r.add_argument("--agents", type=int, required=True)
    r.add_argument("--kind", default="build", choices=["build", "qc", "fix", "merge"])
    r.add_argument("--critical", action="append", default=[], metavar="UNIT")
    r.add_argument("--ended", metavar="WORKFLOW", help="mark this open workflow ended instead")
    a = ap.parse_args(argv)
    if a.cmd == "record":
        record(a.runs, a.workflow, a.agents, a.kind, a.critical, a.ended)
        return 0
    try:
        runs = load_runs(a.runs)
    except (OSError, ValueError) as exc:
        print(f"SWARM-MEASURE: verdict=UNMEASURABLE")
        print(f"REASON unreadable_record: {exc}")
        return 2
    verdict, summary, reasons = measure(runs)
    if a.json:
        print(json.dumps({"summary": summary, "reasons": reasons}, indent=1, sort_keys=True))
    else:
        print(render(summary, reasons))
    return {"WITHIN": 0, "BREACH": 1, "UNMEASURABLE": 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
