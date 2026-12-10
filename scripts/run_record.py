#!/usr/bin/env python3
"""run_record.py -- record a workflow launch WITH its saved inputs, and verify a runs file tells the truth.

ORDER R16 (Trevor, December 8 2026): "Every workflow visible; every run recorded."
Addendum Part F rule 5: every launch is written to a runs file with its inputs in the
same message that launches it.

WHAT THIS TOOL REFUSES (fail-closed, never a silent pass):
  * a launch record whose inputs were not saved: `record` needs `--args-file` and the
    file must exist, be non-empty and parse as JSON. A run with no saved inputs is the
    exact defect the audit found (41 of 79 runs had no `args_file`), so it is refused at
    the moment of launch, not discovered later.
  * a duplicate run id (one launch, one row -- a second row for the same id would make
    "how many runs" unknowable).
  * a run row with no run id.

`verify` is the read-only check a person or CI runs afterwards. It names, one line each:
  * every run whose `args_file` is absent, or names a file that is not on disk;
  * every entry with no run id;
  * every `wf_` id named in a log file that has no row in the runs file (the audit's
    "later runs missing": wf_202a2876, wf_8d80aab2, wf_30a61888, wf_dd1a0254,
    wf_a6174cac, wf_8efb0403 were in LOG.md and absent from runs.json).

Exit codes: 0 clean/recorded, 1 verify found defects, 2 refused/usage error.

Usage:
  python3 run_record.py record --runs control/runs.json --run wf_xxxx --kind build \
      --route deepseek-chain --units A,B --args-file control/workflows/x.args.json
  python3 run_record.py verify --runs control/runs.json [--log control/LOG.md] [--json]
"""
import argparse
import json
import os
import re
import sys
import tempfile

WF_ID_RE = re.compile(r"\bwf_[0-9a-f]{6,}\b")


def _load(runs_path):
    try:
        with open(runs_path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except OSError as exc:
        raise SystemExit(f"run-record: cannot read {runs_path}: {exc.strerror}")
    except ValueError as exc:
        raise SystemExit(f"run-record: {runs_path} is not JSON: {exc}")
    if not isinstance(doc, dict) or not isinstance(doc.get("runs"), list):
        raise SystemExit(f"run-record: {runs_path} has no 'runs' list")
    return doc


def _save(runs_path, doc):
    """Atomic replace: a half-written register never exists on disk."""
    directory = os.path.dirname(os.path.abspath(runs_path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=".runs.", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
            fh.write("\n")
        os.replace(tmp, runs_path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _check_args_file(path):
    """Return None when the inputs are really saved, else the reason they are not."""
    if not path:
        return "no --args-file: the launch's inputs are not saved"
    if not os.path.isfile(path):
        return f"args file does not exist: {path}"
    if os.path.getsize(path) == 0:
        return f"args file is empty: {path}"
    try:
        with open(path, encoding="utf-8") as fh:
            json.load(fh)
    except ValueError as exc:
        return f"args file is not JSON ({exc}): {path}"
    except OSError as exc:
        return f"args file cannot be read ({exc.strerror}): {path}"
    return None


def cmd_record(args):
    reason = _check_args_file(args.args_file)
    if reason:
        print(f"run-record: REFUSED {args.run}: {reason}", file=sys.stderr)
        return 2
    doc = _load(args.runs)
    if any(isinstance(r, dict) and r.get("run") == args.run for r in doc["runs"]):
        print(f"run-record: REFUSED {args.run}: already recorded (one launch, one row)", file=sys.stderr)
        return 2
    entry = {
        "run": args.run,
        "kind": args.kind,
        "route": args.route,
        "units": [u.strip() for u in args.units.split(",") if u.strip()],
        "args_file": args.args_file,
        "started": args.started,
    }
    doc["runs"].append(entry)
    _save(args.runs, doc)
    readback = _load(args.runs)["runs"][-1]  # prove the write, never claim it
    print(json.dumps(readback, sort_keys=True))
    print(f"run-record: RECORDED {args.run} args_file={args.args_file}")
    return 0


def cmd_verify(args):
    doc = _load(args.runs)
    reasons = []
    seen = set()
    for i, row in enumerate(doc["runs"]):
        if not isinstance(row, dict) or not isinstance(row.get("run"), str) or not row.get("run"):
            reasons.append(f"entry {i} has no run id")
            continue
        run = row["run"]
        if run in seen:
            reasons.append(f"{run}: recorded twice")
        seen.add(run)
        args_file = row.get("args_file")
        if not args_file:
            reasons.append(f"{run}: no args_file (inputs not saved)")
            continue
        # A recorded path is judged as written; a relative path is taken from the runs file's folder.
        path = args_file if os.path.isabs(args_file) else os.path.join(os.path.dirname(os.path.abspath(args.runs)), args_file)
        if not os.path.isfile(path):
            reasons.append(f"{run}: args_file not on disk: {args_file}")
    if args.log:
        try:
            with open(args.log, encoding="utf-8", errors="replace") as fh:
                named = set(WF_ID_RE.findall(fh.read()))
        except OSError as exc:
            raise SystemExit(f"run-record: cannot read log {args.log}: {exc.strerror}")
        for run in sorted(named - seen):
            reasons.append(f"{run}: named in {args.log} but absent from {os.path.basename(args.runs)}")
    if args.json:
        print(json.dumps({"runs": len(doc["runs"]), "reasons": reasons}, indent=1))
    else:
        for line in reasons:
            print(line)
        if reasons:
            print(f"RUN-RECORD: BROKEN {len(reasons)} reason(s) over {len(doc['runs'])} run(s)")
        else:
            print(f"RUN-RECORD: OK runs={len(doc['runs'])} every run has its saved inputs")
    return 1 if reasons else 0


def main(argv):
    parser = argparse.ArgumentParser(description="Record a workflow launch with its saved inputs; verify a runs file.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="append one launch row, refusing a launch whose inputs are not saved")
    rec.add_argument("--runs", required=True)
    rec.add_argument("--run", required=True)
    rec.add_argument("--kind", default="build")
    rec.add_argument("--route", default="")
    rec.add_argument("--units", default="")
    rec.add_argument("--started", default="")
    rec.add_argument("--args-file", default="")
    ver = sub.add_parser("verify", help="name every run whose inputs are not saved, and every run named elsewhere but missing here")
    ver.add_argument("--runs", required=True)
    ver.add_argument("--log", default="")
    ver.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    return cmd_record(args) if args.cmd == "record" else cmd_verify(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
