#!/usr/bin/env python3
"""ROW A19 -- the operator-box canary: five proofs before any client box.

Order A19 (Trevor, December 6): the operator box goes first, its five canary
proofs are measured there, and no client box is converted before that.  The
audit (P2#65, P6#B4) found this NEVER BUILT: no receipt, no proof, nothing that
records the canary happened, and nothing a roll could consult.

The five proofs are the December 6 plan's own list (FABLE-CORE-COMPANY-PLAN,
section 13.9), verbatim ids here:

  head-starts                 a head whose folder contains other agents' folders
                              starts cleanly and loads its files
  three-tasks-overlap         three tasks for three roles under one head overlap
                              in time
  delete-keeps-files          agents.delete with files kept leaves the workspace,
                              the agent folder and the chat history on disk
  rollback-restores           a rollback brings a retired agent back with its
                              history
  startup-report-tool-notes   after an FR2 roll, one agent's start-up report
                              shows the tool notes are loaded

Files (only these, and only under the box's own root):

  <root>/workspace/.core-company-canary.json     the receipt (one per box)
  <repo>/23-ai-workforce-blueprint/canary-approval.json
                                                 written by --approve on the
                                                 operator box, committed to the
                                                 release, read by --check

Commands (``--root`` defaults exactly as core-company-convert.py resolves it):

  core_canary.py --status [--json]
  core_canary.py --record <proof-id> --result pass|fail [--note TEXT]
  core_canary.py --mark-converted
  core_canary.py --approve --out <path>          (operator box only)
  core_canary.py --check [--release <dir>] [--json]

Last line, every mode:

  CORE-CANARY: OPERATOR (<this box is the canary>)
  CORE-CANARY: APPROVED <n>/5 <approval path>
  CORE-CANARY: NOT PROVEN (<why: missing proofs or no approval in the release>)
  CORE-CANARY: INVALID (<why>)
  CORE-CANARY: UNREAD (<what could not be read>)

Exit codes: 0 proven/approved (or OPERATOR for --check), 1 not proven/invalid,
2 unread or refused.  An absent or unreadable receipt is NEVER a pass, and a
client box may never record a proof (the proofs are measurements on the
operator box).

Operator-box detection is the repository's existing convention, the same one
emergency_owner.py uses: IS_OPERATOR_BOX / OPERATOR_BOX / CC_OPERATOR_IS_OWNER
set truthy, a ``.operator-is-owner`` file at the root, or OPERATOR_BOX=1 in
``<root>/secrets/.env``.  An absent marker is NEVER an operator box.
Standard library only, Python 3.8+.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

VERSION = 1
P = "CORE-CANARY:"
RECEIPT_REL = Path("workspace") / ".core-company-canary.json"
BUILD_STATE_REL = Path("workspace") / ".workforce-build-state.json"
CONVERTER_RECEIPT_REL = Path("workspace") / ".core-company-convert.receipt.json"
APPROVAL_REL = Path("23-ai-workforce-blueprint") / "canary-approval.json"
MARKER_KEY, MARKER, PHASE_KEY = "rosterModel", "core-v1", "coreCompanyPhase"
OPERATOR_MARKERS = ("IS_OPERATOR_BOX", "OPERATOR_BOX", "CC_OPERATOR_IS_OWNER")
OPERATOR_FILE = ".operator-is-owner"
SECRETS_ENV = Path("secrets") / ".env"
TRUTHY = ("1", "true", "yes", "on")

PROOFS = (
    ("head-starts",
     "a head whose folder contains other agents' folders starts cleanly and "
     "loads its files"),
    ("three-tasks-overlap",
     "three tasks for three roles under one head overlap in time"),
    ("delete-keeps-files",
     "agents.delete with files kept leaves the workspace, the agent folder and "
     "the chat history on disk"),
    ("rollback-restores",
     "a rollback brings a retired agent back with its history"),
    ("startup-report-tool-notes",
     "after an FR2 roll, one agent's start-up report shows the tool notes are "
     "loaded"),
)
PROOF_IDS = tuple(pid for pid, _label in PROOFS)
RESULTS = ("pass", "fail")


# ─── small helpers ───────────────────────────────────────────────────────────

def resolve_root(explicit=None):
    """Same order as core-company-convert.py: explicit, env, /data, ~/.openclaw."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("OPENCLAW_ROOT") or ""
    if env:
        return Path(env).expanduser().resolve()
    if Path("/data/.openclaw").is_dir():
        return Path("/data/.openclaw")
    return (Path.home() / ".openclaw").resolve()


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _truthy(value):
    return isinstance(value, str) and value.strip().lower() in TRUTHY


def is_operator_box(root, env=None):
    """True only on the operator's own machine.  An absent marker is a client."""
    env = os.environ if env is None else env
    for key in OPERATOR_MARKERS:
        if _truthy(env.get(key)):
            return True
    root = Path(root)
    if (root / OPERATOR_FILE).is_file():
        return True
    try:
        lines = (root / SECRETS_ENV).read_text(encoding="utf-8",
                                               errors="ignore").splitlines()
    except OSError:
        return False
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        name, _, value = line.partition("=")
        if name.strip() in ("OPERATOR_BOX", "IS_OPERATOR_BOX") and _truthy(
                value.strip().strip("\"'")):
            return True
    return False


def _read_json(path):
    """(value, problem) -- problem in None, 'missing', 'unread'."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unread"
    try:
        value = json.loads(raw)
    except ValueError:
        return None, "unread"
    return (value if isinstance(value, dict) else None), (None if isinstance(value, dict) else "unread")


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _sha(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


# ─── receipt ─────────────────────────────────────────────────────────────────

def load_receipt(root):
    return _read_json(Path(root) / RECEIPT_REL)


def status(root):
    """The five proofs' results, the converted mark, and what is missing."""
    receipt, problem = load_receipt(root)
    if problem is not None:
        return {"receipt": "absent" if problem == "missing" else "unread",
                "proofs": {}, "proven": 0, "converted": False,
                "missing": list(PROOF_IDS), "problem": problem}
    proofs = {}
    for pid in PROOF_IDS:
        row = (receipt.get("proofs") or {}).get(pid)
        if isinstance(row, dict) and row.get("result") in RESULTS:
            proofs[pid] = {"result": row["result"],
                           "at": str(row.get("at") or ""),
                           "note": str(row.get("note") or "")}
    proven = [pid for pid, row in proofs.items() if row["result"] == "pass"]
    missing = [pid for pid in PROOF_IDS if pid not in proven]
    return {"receipt": "present", "proofs": proofs, "proven": len(proven),
            "converted": bool(receipt.get("converted")),
            "missing": missing, "problem": None}


def record(root, proof_id, result, note=""):
    """Record one proof on the OPERATOR box.  A client box is refused."""
    if proof_id not in PROOF_IDS:
        return 2, "%s refused: unknown proof '%s' (one of: %s)" % (
            P, proof_id, ", ".join(PROOF_IDS))
    if not is_operator_box(root):
        return 2, ("%s refused: a client box may not record canary proofs; the "
                   "five proofs are measured on the operator box" % P)
    receipt, problem = load_receipt(root)
    if problem == "unread":
        return 2, "%s unread: %s exists but is not JSON" % (
            P, Path(root) / RECEIPT_REL)
    receipt = receipt or {}
    receipt["version"] = VERSION
    receipt.setdefault("proofs", {})
    receipt.setdefault("startedAt", _now())
    receipt["proofs"][proof_id] = {"result": result, "at": _now(),
                                   "note": str(note or "")[:400]}
    receipt["updatedAt"] = _now()
    _write_json(Path(root) / RECEIPT_REL, receipt)
    return 0, "%s recorded %s=%s" % (P, proof_id, result)


def mark_converted(root):
    """The canary conversion itself completed on this box (marker core-v1)."""
    if not is_operator_box(root):
        return 2, "%s refused: --mark-converted is the operator box's own act" % P
    state, problem = _read_json(Path(root) / BUILD_STATE_REL)
    if problem is not None:
        return 2, "%s unread: %s (%s)" % (P, Path(root) / BUILD_STATE_REL, problem)
    if state.get(MARKER_KEY) != MARKER or str(state.get(PHASE_KEY) or "") != "retired":
        return 2, ("%s refused: the box is not converted (marker=%s phase=%s); "
                   "run the convert first" % (P, state.get(MARKER_KEY) or "none",
                                              state.get(PHASE_KEY) or "none"))
    receipt, problem = load_receipt(root)
    if problem is not None or receipt is None:
        return 2, "%s unread: no canary receipt to mark" % P
    receipt["converted"] = True
    receipt["convertedAt"] = _now()
    receipt["converterReceiptSha256"] = _sha(Path(root) / CONVERTER_RECEIPT_REL)
    receipt["updatedAt"] = _now()
    _write_json(Path(root) / RECEIPT_REL, receipt)
    return 0, "%s converted marked (converter receipt %s)" % (
        P, (receipt["converterReceiptSha256"] or "absent")[:12])


# ─── approval and the gate ───────────────────────────────────────────────────

def approve(root, out):
    """Write the release approval.  Refuses unless 5/5 pass AND converted."""
    if not is_operator_box(root):
        return 2, "%s refused: only the operator box approves a canary" % P
    st = status(root)
    if st["receipt"] == "unread":
        return 2, "%s unread: %s is not JSON" % (P, Path(root) / RECEIPT_REL)
    if st["receipt"] != "present":
        return 1, ("%s NOT PROVEN: no canary receipt on this box (%s)" % (
            P, st["receipt"]))
    if st["missing"]:
        return 1, "%s NOT PROVEN: missing %s" % (P, ", ".join(st["missing"]))
    if not st["converted"]:
        return 1, ("%s NOT PROVEN: the five proofs pass but the box has not "
                   "completed the conversion (--mark-converted after the convert)" % P)
    approval = {
        "version": VERSION, "proven": True,
        "proofs": {pid: st["proofs"][pid] for pid in PROOF_IDS},
        "converted": True,
        "converterReceiptSha256": _sha(Path(root) / CONVERTER_RECEIPT_REL),
        "approvedAt": _now(),
    }
    _write_json(out, approval)
    return 0, "%s APPROVED 5/5 %s" % (P, out)


def approval_problem(approval):
    """None when the approval is valid; a plain reason otherwise."""
    if not isinstance(approval, dict):
        return "not a JSON object"
    if approval.get("version") != VERSION:
        return "version is %r, not %d" % (approval.get("version"), VERSION)
    if approval.get("proven") is not True:
        return "not marked proven"
    proofs = approval.get("proofs") if isinstance(approval.get("proofs"), dict) else {}
    bad = [pid for pid in PROOF_IDS
           if not (isinstance(proofs.get(pid), dict)
                   and proofs[pid].get("result") == "pass")]
    if bad:
        return "proofs not passing: %s" % ", ".join(bad)
    if approval.get("converted") is not True:
        return "the canary box did not complete the conversion"
    return None


def release_gate(root, script_dir=None, env=None):
    """(decision, why); decision in operator|approved|not-proven|invalid|unread.

    This is what a roll calls before converting any box:
      operator   this box is the operator box; it IS the canary
      approved   the release carries a valid canary approval
      not-proven no approval in the release (the canary has not run)
      invalid    an approval exists but is stale, tampered or incomplete
      unread     the approval file could not be read
    """
    if is_operator_box(root, env=env):
        return "operator", "this box is the operator box (the canary)"
    path = approval_path(script_dir)
    approval, problem = _read_json(path)
    if problem == "missing":
        return "not-proven", ("no canary approval in the release (%s); the "
                              "operator box must run the five proofs first" % path)
    if problem == "unread":
        return "unread", "%s is not readable JSON" % path
    wrong = approval_problem(approval)
    if wrong:
        return "invalid", "%s: %s" % (path, wrong)
    return "approved", str(path)


def approval_path(script_dir=None):
    """<repo>/23-ai-workforce-blueprint/canary-approval.json from the script dir."""
    base = Path(script_dir) if script_dir else Path(__file__).resolve().parent
    base = base.resolve()
    # The script lives at <repo>/23-ai-workforce-blueprint/scripts/
    if base.name == "scripts":
        base = base.parent
    return base / "canary-approval.json"


# ─── cli ────────────────────────────────────────────────────────────────────

def _report(st):
    for pid, label in PROOFS:
        row = st["proofs"].get(pid)
        word = ("%s" % row["result"]) if row else "pending"
        print("  %-26s %-7s %s" % (pid, word, label))
    return ("%s %s %d/%d converted=%s%s" % (
        P, "PROVEN" if not st["missing"] else "NOT PROVEN",
        st["proven"], len(PROOF_IDS), "yes" if st["converted"] else "no",
        "" if not st["missing"] else "  missing: " + ", ".join(st["missing"])))


def main(argv=None):
    parser = argparse.ArgumentParser(description="ROW A19 core-company canary")
    parser.add_argument("--root", help="OpenClaw root (default /data/.openclaw or ~/.openclaw)")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--record", metavar="PROOF_ID")
    parser.add_argument("--result", choices=RESULTS)
    parser.add_argument("--note", default="")
    parser.add_argument("--mark-converted", action="store_true")
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--out", help="with --approve: the approval file to write")
    parser.add_argument("--check", action="store_true",
                        help="may this box be converted? (operator, or a release with a valid approval)")
    parser.add_argument("--release", help="with --check: the release directory holding the approval "
                                          "(default: this script's own repository)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = resolve_root(args.root)

    if args.record:
        if not args.result:
            print("%s refused: --record needs --result pass|fail" % P)
            return 2
        code, line = record(root, args.record, args.result, args.note)
        print(line)
        return code

    if args.mark_converted:
        code, line = mark_converted(root)
        print(line)
        return code

    if args.approve:
        if not args.out:
            print("%s refused: --approve needs --out" % P)
            return 2
        code, line = approve(root, args.out)
        print(line)
        return code

    if args.check:
        decision, why = release_gate(root, args.release)
        if args.json:
            print(json.dumps({"decision": decision, "why": why}, indent=2,
                             sort_keys=True))
        word = {"operator": "OPERATOR", "approved": "APPROVED"}.get(
            decision, "UNREAD" if decision == "unread" else
            ("INVALID" if decision == "invalid" else "NOT PROVEN"))
        if decision == "approved":
            print("%s APPROVED 5/5 %s" % (P, why))
        elif decision == "operator":
            print("%s OPERATOR (%s)" % (P, why))
        else:
            print("%s %s (%s)" % (P, word, why))
        return 0 if decision in ("operator", "approved") else (
            2 if decision == "unread" else 1)

    # default: --status
    st = status(root)
    if st["receipt"] == "unread":
        print("%s UNREAD (%s is not JSON)" % (P, Path(root) / RECEIPT_REL))
        return 2
    if args.json:
        print(json.dumps(st, indent=2, sort_keys=True))
        print(_report(st))
        return 0 if (not st["missing"] and st["converted"]) else 1
    line = _report(st)
    print(line)
    return 0 if (not st["missing"] and st["converted"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
