#!/usr/bin/env python3
"""DONE-C: backfill the interview completion receipt, then heal the flag.

About forty scripts read `interviewComplete` straight out of the build-state file
and fall back to false when the file is missing, unreadable, or has lost the
flag. Repair the DATA once instead of editing forty readers:

  step 1  write   a receipt when the box already shows finished by any one of the
                  evidence kinds below, recording which one fired;
  step 2  heal    when a receipt exists and the flag is not true, set
                  interviewComplete: true (and interviewCompletedAt from the
                  receipt's `when` when the state has none).

Evidence kinds (any one is enough): the interviewComplete flag, buildCompletedAt,
closeoutStatus done|sent, the Command Center latch file, or an answers file over
512 bytes with at least one built department folder. Nothing is written when
there is no evidence.

The receipt is scripts/interview_receipt.py (DONE-A), created once, never changed.

    backfill-interview-receipt.py [--workspace DIR] [--state FILE] [--dry-run] [--json]
    backfill-interview-receipt.py --operator --reason "<text>"

Exit: 0 ran, 2 usage error, 3 the receipt module is not installed on this box.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
MIN_ANSWERS_BYTES = 512
CLOSEOUT_FINISHED = ("done", "sent")
CC_MARKER_NAME = ".interview-complete-latch.json"
ANSWER_FILES = (
    "workforce-interview-answers.md",
    "memory/workforce-interview-answers.md",
    "company-discovery/workforce-interview-answers.md",
    "company-discovery/interview-answers.jsonl",
)


def receipt_module():
    """The DONE-A receipt module, from any layout: beside us, repo scripts/, or <root>/scripts."""
    candidates = [SCRIPT_DIR, SCRIPT_DIR.parents[1] / "scripts"]
    for variable in ("OPENCLAW_ROOT", "OC_CONFIG", "OC_ROOT"):
        value = os.environ.get(variable, "").strip()
        if value:
            candidates.append(Path(value).expanduser() / "scripts")
    candidates.append(Path.home() / ".openclaw" / "scripts")
    for directory in candidates:
        if directory.is_dir() and str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
    try:
        import interview_receipt  # noqa: PLC0415 -- optional on an older box
    except ImportError:
        return None
    return interview_receipt


def find_state_path(explicit=None) -> Path:
    """The build-state file, by the same order build-workforce.py uses."""
    if explicit:
        return Path(explicit).expanduser()
    stored = os.environ.get("WORKFORCE_BUILD_STATE_FILE", "").strip()
    if stored:
        return Path(stored).expanduser()
    if os.path.isdir("/data/.openclaw"):
        return Path("/data/.openclaw/workspace/.workforce-build-state.json")
    return Path.home() / ".openclaw" / "workspace" / ".workforce-build-state.json"


def read_state(path: Path):
    """(state, problem). A missing file is ({}, None); a damaged one is a problem."""
    try:
        if not path.is_file():
            return {}, None
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, "unreadable: %s" % exc
    if not isinstance(document, dict):
        return {}, "not a JSON object"
    return document, None


def _answers_file(workspace: Path):
    """The first answers file over the size floor, in any known location."""
    for relative in ANSWER_FILES:
        path = workspace / relative
        try:
            if path.is_file() and path.stat().st_size > MIN_ANSWERS_BYTES:
                return path
        except OSError:
            continue
    return None


def _count_specialties(departments: Path) -> int:
    """Built specialty folders under one departments tree, in any layout."""
    if not departments.is_dir():
        return 0
    try:
        from department_layout import iter_specialties  # noqa: PLC0415
        return sum(1 for _ in iter_specialties(departments))
    except Exception:  # noqa: BLE001 -- a naming map we cannot read decides nothing
        try:
            return sum(1 for child in departments.iterdir()
                       if child.is_dir() and any(entry.is_dir() for entry in child.iterdir()))
        except OSError:
            return 0


def _departments_roots(workspace: Path, state: dict) -> list:
    """Every departments tree this box may have written."""
    roots = [workspace / "departments"]
    zhc = workspace / "zero-human-company"
    try:
        roots.extend(child / "departments" for child in zhc.iterdir()
                     if (child / "departments").is_dir())
    except OSError:
        pass
    company_root = state.get("companyRoot")
    if isinstance(company_root, str) and os.path.isabs(company_root):
        roots.append(Path(company_root) / "departments")
    return roots


def evidence_for(workspaces, state: dict) -> list:
    """Every evidence kind that is true, each with the fact that proved it."""
    found = []
    if state.get("interviewComplete") is True:
        found.append({"kind": "interviewComplete", "detail": "the state flag is true"})
    completed_at = state.get("buildCompletedAt")
    if isinstance(completed_at, str) and completed_at.strip():
        found.append({"kind": "buildCompletedAt", "detail": completed_at})
    closeout = state.get("closeoutStatus")
    if isinstance(closeout, str) and closeout.strip().lower() in CLOSEOUT_FINISHED:
        found.append({"kind": "closeoutStatus", "detail": closeout})
    for workspace in workspaces:
        if (workspace / CC_MARKER_NAME).is_file():
            found.append({"kind": "commandCenterMarker", "detail": str(workspace / CC_MARKER_NAME)})
            break
    for workspace in workspaces:
        answers = _answers_file(workspace)
        if answers is None:
            continue
        for departments in _departments_roots(workspace, state):
            if _count_specialties(departments) > 0:
                found.append({"kind": "answersAndDepartments",
                              "detail": "%s with %s" % (answers, departments)})
                return found
    return found


def heal(state_path: Path, receipt) -> dict:
    """Set the flag from the receipt. Never invents a state file, never overwrites a damaged one."""
    if not isinstance(receipt, dict) or not receipt:
        return {"healed": False, "reason": "no-receipt"}
    if not state_path.is_file():
        return {"healed": False, "reason": "no-state-file"}
    state, problem = read_state(state_path)
    if problem:
        return {"healed": False, "reason": "state-%s" % problem}
    if state.get("interviewComplete") is True:
        return {"healed": False, "reason": "already-true"}
    when = str(receipt.get("when") or "").strip()
    try:
        import workforce_state  # noqa: PLC0415 -- serialized read-modify-write

        def mutate(live):
            live["interviewComplete"] = True
            if not live.get("interviewCompletedAt") and when:
                live["interviewCompletedAt"] = when

        workforce_state.update(state_path, mutate)
    except Exception as exc:  # noqa: BLE001 -- report the failure, never half-write
        return {"healed": False, "reason": "write-failed: %s" % exc}
    return {"healed": True, "reason": "receipt", "interviewCompletedAt": when or None}


def run(workspace=None, state=None, dry_run=False, operator_reason=None, module=None) -> dict:
    """Do the two steps and return what happened, as data."""
    module = module or receipt_module()
    if module is None:
        raise SystemExit("backfill-interview-receipt: interview_receipt.py is not installed "
                         "beside this script or under <openclaw root>/scripts")
    state_path = find_state_path(state)
    state_data, problem = read_state(state_path)
    workspaces = module.workspace_dirs(workspace=workspace, state_path=state_path)
    target = Path(workspace).expanduser() if workspace else module.preferred_workspace(
        state_path=state_path)
    report = {"workspace": str(target), "state": str(state_path), "stateProblem": problem,
              "evidence": [], "receipt": "none", "heal": None}
    company = state_data.get("companyName") or state_data.get("companySlug") or ""
    if operator_reason is not None:
        if dry_run:
            raise SystemExit("backfill-interview-receipt: --operator and --dry-run do not combine")
        module.write("operator",
                     evidence={"reason": operator_reason,
                               "recordedBy": "mark-interview-complete.sh",
                               "sources": ["operator"]},
                     quality_verdict="", company_name=company,
                     workspace=target, state_path=state_path)
        report["evidence"] = [{"kind": "operator", "detail": operator_reason}]
        report["receipt"] = "written"
    else:
        report["evidence"] = evidence_for(workspaces, state_data)
        if report["evidence"] and not dry_run:
            qc = state_data.get("interviewQc") if isinstance(state_data.get("interviewQc"), dict) else {}
            module.write("backfill",
                         evidence={"sources": [item["kind"] for item in report["evidence"]],
                                   "facts": report["evidence"]},
                         quality_verdict=str(qc.get("status") or ""), company_name=company,
                         workspace=target, state_path=state_path,
                         when=(state_data.get("buildCompletedAt")
                               or state_data.get("interviewCompletedAt") or None))
            report["receipt"] = ("written"
                                 if module.exists(workspace=target, state_path=state_path)
                                 else "failed")
        elif report["evidence"]:
            # A receipt already on disk is the record: a dry run says so instead of
            # promising a write that create-only would never make.
            report["receipt"] = ("exists"
                                 if module.exists(workspace=target, state_path=state_path)
                                 else "would-write")
    if not dry_run:
        receipt = module.read(workspace=target, state_path=state_path)
        if receipt is not None and report["receipt"] == "none":
            report["receipt"] = "exists"
        report["heal"] = heal(state_path, receipt)
    elif report["receipt"] == "none" and module.exists(workspace=target, state_path=state_path):
        # A receipt already on disk is the record: the dry run says so even when
        # none of the evidence kinds fired today.
        report["receipt"] = "exists"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Backfill the interview completion receipt and heal the flag")
    parser.add_argument("--workspace")
    parser.add_argument("--state")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--operator", action="store_true",
                        help="record the operator's word as the evidence (needs --reason)")
    parser.add_argument("--reason", default="")
    args = parser.parse_args()
    reason = args.reason.strip()
    if args.operator and not reason:
        print('backfill-interview-receipt: --operator needs --reason "<text>"', file=sys.stderr)
        return 2
    report = run(workspace=args.workspace, state=args.state, dry_run=args.dry_run,
                 operator_reason=reason if args.operator else None)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        kinds = ", ".join(item["kind"] for item in report["evidence"]) or "none"
        heal_text = report["heal"] or {}
        print("evidence: %s | receipt: %s | heal: %s" %
              (kinds, report["receipt"], heal_text.get("reason", "skipped")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
