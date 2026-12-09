#!/usr/bin/env python3
"""The interview completion receipt: one small file that says the interview finished.

Written ONCE, at the moment completion is recorded, carrying the evidence and the
quality verdict that were true then. It is never changed and never deleted, so a
reader arriving later — after the quality rules changed, or after the build-state
file was rewritten, moved or lost — can still answer "this interview finished"
without re-judging old answers against today's rules.

    <workspace>/company-discovery/interview-completion-receipt.json   (canonical)
    <openclaw root>/.interview-completion-receipt.json                (second copy)

Both copies carry the same facts:

    when            the UTC instant completion was recorded
    how             web | telegram | backfill | operator
    evidence        what the completion gate actually saw
    qualityVerdict  the interview quality verdict at that time
    companyName     whose interview this was

CREATE ONLY. `write()` never overwrites an existing receipt and never deletes
one: the first completion is the record, and a retry must not restate it.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

RECEIPT_NAME = "interview-completion-receipt.json"
ROOT_RECEIPT_NAME = ".interview-completion-receipt.json"
DISCOVERY_DIR = "company-discovery"
HOWS = ("web", "telegram", "backfill", "operator")
FIELDS = ("when", "how", "evidence", "qualityVerdict", "companyName")


def openclaw_root() -> Path:
    """The OpenClaw root, by the same environment order every other script uses."""
    for variable in ("OPENCLAW_ROOT", "OC_CONFIG", "OC_ROOT"):
        value = os.environ.get(variable, "").strip()
        if value:
            return Path(value).expanduser()
    if os.path.isdir("/data/.openclaw"):
        return Path("/data/.openclaw")
    return Path.home() / ".openclaw"


def workspace_dirs(workspace=None, state_path=None) -> list:
    """Every workspace this box might mean, most specific first."""
    found = []

    def add(value):
        if not value:
            return
        path = Path(value).expanduser()
        if path not in found:
            found.append(path)

    add(workspace)
    if state_path:
        add(Path(state_path).expanduser().parent)
    stored = os.environ.get("WORKFORCE_BUILD_STATE_FILE", "").strip()
    if stored:
        add(Path(stored).expanduser().parent)
    add(os.environ.get("OPENCLAW_WORKSPACE_PATH", "").strip())
    add(os.environ.get("OPENCLAW_WORKSPACE_ROOT", "").strip())
    if os.path.isdir("/data/.openclaw"):
        add("/data/.openclaw/workspace")
    add(Path.home() / ".openclaw" / "workspace")
    return found


def preferred_workspace(workspace=None, state_path=None) -> Path:
    """The workspace a new receipt belongs in: the first one that exists."""
    candidates = workspace_dirs(workspace=workspace, state_path=state_path)
    for path in candidates:
        if path.is_dir():
            return path
    return candidates[0]


def receipt_paths(workspace=None, state_path=None) -> tuple:
    """The two files, in write order: workspace copy, then the openclaw-root copy."""
    return (preferred_workspace(workspace=workspace, state_path=state_path) / DISCOVERY_DIR / RECEIPT_NAME,
            openclaw_root() / ROOT_RECEIPT_NAME)


def _every_path(workspace=None, state_path=None) -> list:
    """Every place a receipt may already live, most specific first."""
    paths = [directory / DISCOVERY_DIR / RECEIPT_NAME
             for directory in workspace_dirs(workspace=workspace, state_path=state_path)]
    paths.append(openclaw_root() / ROOT_RECEIPT_NAME)
    unique = []
    for path in paths:
        if path not in unique:
            unique.append(path)
    return unique


def read(workspace=None, state_path=None):
    """The first receipt found, as a dict, or None. Never raises."""
    for path in _every_path(workspace=workspace, state_path=state_path):
        try:
            if not path.is_file():
                continue
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(document, dict) and document:
            return document
    return None


def exists(workspace=None, state_path=None) -> bool:
    """True when a completion receipt exists for this box."""
    return read(workspace=workspace, state_path=state_path) is not None


def how_from(asked_by="") -> str:
    """Map the caller's --asked-by onto the receipt's four words."""
    value = str(asked_by or "").strip().lower()
    if value == "interview-web" or value.startswith("web"):
        return "web"
    if "telegram" in value:
        return "telegram"
    return "operator"


def write_for_state(state, asked_by="", workspace=None, state_path=None, when=None):
    """Write the receipt from a completed build-state dict, once.

    Everything the receipt records is read from the state the completion just
    wrote, so the receipt and the state can never tell different stories.
    """
    state = state if isinstance(state, dict) else {}
    qc = state.get("interviewQc") if isinstance(state.get("interviewQc"), dict) else {}
    progress = state.get("interviewProgress") if isinstance(state.get("interviewProgress"), dict) else {}
    return write(
        how_from(asked_by),
        evidence={"questionCount": qc.get("questionCount"),
                  "answersFilePath": progress.get("answersFilePath"),
                  "qcStatus": qc.get("status")},
        quality_verdict=qc.get("status") or "",
        company_name=state.get("companyName") or state.get("companySlug") or "",
        workspace=workspace,
        state_path=state_path,
        when=when,
    )


def _copy_missing(pair, source: Path) -> None:
    """Copy one receipt's exact bytes to whichever of the pair is missing."""
    for index, path in enumerate(pair):
        try:
            if path.is_file():
                continue
            if index and not path.parent.is_dir():
                continue                      # the second copy needs its root to exist already
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.read_bytes())
        except OSError:
            continue


def write(how, evidence=None, quality_verdict="", company_name="",
          workspace=None, state_path=None, when=None):
    """Create the receipt in both places. Never changes or deletes an existing one.

    When one of the two copies already exists and the other is missing, the
    existing bytes are copied across: the box has ONE receipt, so the second
    path is the same record, never a second one composed from today's caller.

    A receipt is telemetry about a completion that has already been accepted, so
    a filesystem problem here is reported and skipped, never raised: it must not
    turn a real completion into an error.
    """
    if how not in HOWS:
        raise ValueError(f"how must be one of {', '.join(HOWS)}: {how!r}")
    pair = receipt_paths(workspace=workspace, state_path=state_path)
    present = [path for path in pair if path.is_file()]
    if len(present) == 1 and read(workspace=workspace, state_path=state_path) is not None:
        # One receipt, one record: heal the missing copy from the existing bytes
        # and never compose a second, different receipt beside it. A file that is
        # not a valid receipt is left alone and falls through to the normal path,
        # so a damaged file never becomes two damaged files and never stops a
        # real receipt from being written (main's behaviour).
        _copy_missing(pair, present[0])
        return read(workspace=workspace, state_path=state_path) or {}
    receipt = {
        "version": 1,
        "when": when or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "how": how,
        "evidence": evidence if isinstance(evidence, dict) else {"note": str(evidence or "")},
        "qualityVerdict": str(quality_verdict or ""),
        "companyName": str(company_name or ""),
    }
    for index, path in enumerate(receipt_paths(workspace=workspace, state_path=state_path)):
        try:
            if path.is_file():
                continue                      # create only: the first completion is the record
            if index and not path.parent.is_dir():
                continue                      # the second copy needs its root to exist already
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except OSError:
            continue
    return read(workspace=workspace, state_path=state_path) or receipt
