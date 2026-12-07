#!/usr/bin/env python3
"""queue-custom-authoring.py — CUST-D: the department head writes the instructions.

Run once at the END of a build (after build-workforce.py finishes):

    python3 -B 23-ai-workforce-blueprint/scripts/queue-custom-authoring.py

Fixes CUST-4: the owner's custom department and custom procedure answers used to
be a side note for one department. Now each one becomes ONE Command Center task
for that department's head, who writes the step-by-step instructions using the
owner's own words as ground truth, following the existing
CUSTOM-AUTHORING-AND-MERGE-STANDARD.md, and files it with the existing
add-sop.sh. One independent check, at most two rounds; then it is filed as
"owner review" with one plain question to the owner. Finalization does not wait
for any of it.

WHAT IT QUEUES (from the build state, never invented)
  * one task per CREATED custom department
    (canonicalReconciliation... top-level `customDepartmentsApplied`, outcome
    "created"); a name that routed into a department the company already has
    creates nothing, so it queues nothing here — the head of that existing
    department already owns the work through the procedure card below;
  * one task per owner procedure (`canonicalReconciliation.customSops[<dept>]`,
    a string or {"title","procedure"}).

WHOSE TASK ("that department's head")
  On a core-roster box the head of a standard department is that department's
  head (the agent whose persona is `dept-<slug>`); a new custom department keeps
  its own head, named "Head Of <Name>" (CORE-15). Resolution order inside the
  department's workspace: persona `dept-<slug>`, then a name starting
  "Head Of ", then any agent row there. No head found -> that item is reported,
  not guessed, and the rest still queue.

IDEMPOTENT: each card's id is derived from (company, kind, department, title),
so a second run inserts nothing — and a card the client already moved (or
cancelled) is never re-created or resurrected. INSERT OR IGNORE, no UPDATE.

Exit codes
  0  ran (queued or nothing to do; a missing Command Center DB is a no-op)
  1  the build state cannot be read as a JSON object (nothing was queued)

Python 3 standard library only. The Command Center database is opened
read-write; no file is created when it is absent.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHARED_UTILS = HERE.parent.parent / "shared-utils"
sys.path.insert(0, str(SHARED_UTILS))

STANDARD = "23-ai-workforce-blueprint/CUSTOM-AUTHORING-AND-MERGE-STANDARD.md"
ADD_SOP = "32-command-center-setup/scripts/add-sop.sh"

TASK_TEMPLATE = """\
Write the step-by-step instructions for {what}, using the owner's own words
below as the ground truth. Follow the custom authoring standard at {standard}
(the six-field SOP skeleton: When to run, Frequency, Inputs, Steps, Outputs,
Hand to, Failure mode; atomic executable steps, each naming a real tool).
File the finished procedure with the existing add-sop.sh: {add_sop}
--dept {dept} --title "<title>" --file <the markdown you wrote>.

Owner's own words (verbatim, never reworded):
\"\"\"
{words}
\"\"\"

Working rule: one independent check by this department's quality checker, at
most two rounds. If the second round still does not pass, file the draft as
"owner review" and ask the owner one plain question about it.
Finalization does not wait for this task.
"""


def log(msg: str) -> None:
    print(f"[queue-custom-authoring] {msg}", file=sys.stderr)


# ─── the build state ────────────────────────────────────────────────────────
def default_state_path() -> str:
    """The same resolution build-workforce.py uses (env override first)."""
    env = os.environ.get("WORKFORCE_BUILD_STATE_FILE", "").strip()
    if env:
        return env
    if os.path.isdir("/data/.openclaw"):
        return "/data/.openclaw/workspace/.workforce-build-state.json"
    return os.path.join(str(Path.home()), ".openclaw", "workspace", ".workforce-build-state.json")


def load_state(path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("build state is not a JSON object")
    return data


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60] or "item"


def _first_line_title(text: str) -> str:
    """'Refunds: the owner ...' -> 'Refunds'; a plain sentence keeps its first clause."""
    head, sep, _rest = text.partition(":")
    if sep and 0 < len(head.strip()) <= 60:
        return head.strip()
    words = text.strip().split()
    return " ".join(words[:8]) + ("..." if len(words) > 8 else "")


def _owner_sentences(state: dict) -> dict:
    """name -> the owner's sentence, from the interview's customDepartments list."""
    recon = state.get("canonicalReconciliation") or {}
    out = {}
    for item in recon.get("customDepartments") or []:
        if isinstance(item, dict) and item.get("name"):
            out[str(item["name"]).strip()] = str(item.get("sentence") or "").strip()
    return out


def items(state: dict) -> list:
    """Every custom item as one dict: kind, dept, title, words. Never invented."""
    out = []
    sentences = _owner_sentences(state)
    seen = set()

    for rec in state.get("customDepartmentsApplied") or []:
        if not isinstance(rec, dict) or rec.get("outcome") != "created":
            continue
        dept = str(rec.get("department") or "").strip()
        if not dept:
            continue
        name = str(rec.get("name") or dept).strip()
        words = sentences.get(name) or name
        key = ("department", dept)
        if key in seen:
            continue
        seen.add(key)
        out.append({"kind": "department", "dept": dept,
                    "title": f"Write the step-by-step instructions for {name}",
                    "what": f"the {name} department", "words": words})

    recon = state.get("canonicalReconciliation") or {}
    sops = recon.get("customSops") or {}
    if isinstance(sops, dict):
        for dept, entries in sops.items():
            for entry in entries or []:
                if isinstance(entry, dict):
                    title = str(entry.get("title") or "").strip()
                    words = str(entry.get("procedure") or entry.get("text") or "").strip()
                else:
                    words = str(entry or "").strip()
                    title = ""
                if not words:
                    continue
                title = title or _first_line_title(words)
                key = ("procedure", str(dept), _slug(title))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"kind": "procedure", "dept": str(dept),
                            "title": f"Write the step-by-step instructions: {title}",
                            "what": f"the procedure \"{title}\"", "words": words})
    return out


# ─── the Command Center ─────────────────────────────────────────────────────
def resolve_db_path():
    try:
        from resolve_db import find_dashboard_db, is_db_found  # type: ignore
    except ImportError:
        return None
    db = find_dashboard_db()
    return db if is_db_found(db) else None


def head_for(conn, dept: str):
    """That department's head: persona dept-<slug>, then 'Head Of ', then any row."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agents)")}
    order = []
    if "persona" in cols:
        order.append("CASE WHEN persona = ? THEN 0 ELSE 1 END")
    if "name" in cols:
        order.append("CASE WHEN name LIKE 'Head Of %' THEN 0 ELSE 1 END")
        order.append("name")
    sql = "SELECT id FROM agents WHERE workspace_id = ?"
    params: list = [dept]
    if order:
        sql += " ORDER BY " + ", ".join(order)
        if "persona" in cols:
            params.append(f"dept-{dept}")
    row = conn.execute(sql + " LIMIT 1", params).fetchone()
    return row[0] if row else None


def task_description(item: dict) -> str:
    return TASK_TEMPLATE.format(
        what=item["what"], standard=STANDARD, add_sop=ADD_SOP,
        dept=item["dept"], words=item["words"])


def task_id(company: str, item: dict) -> str:
    """Deterministic: the same item always maps to the same card."""
    seed = "|".join((company, item["kind"], item["dept"], _slug(item["title"])))
    return "custauth-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def run(db_path, state_path) -> tuple:
    """Queue every custom item once. Returns (rc, summary). Never raises on IO."""
    state_path = state_path or default_state_path()
    try:
        state = load_state(state_path)
    except (OSError, ValueError) as exc:
        log(f"cannot read the build state ({exc}); nothing queued")
        return 1, {"queued": 0, "already": 0, "skipped": 0, "error": str(exc)}

    wanted = items(state)
    summary = {"items": len(wanted), "queued": 0, "already": 0, "skipped": 0}
    if not wanted:
        print(json.dumps(summary, separators=(",", ":")))
        return 0, summary
    if not db_path or not Path(db_path).is_file():
        log("no Command Center database on this box; nothing queued (the build is final)")
        summary["skipped"] = len(wanted)
        print(json.dumps(summary, separators=(",", ":")))
        return 0, summary

    company = str(state.get("companySlug") or state.get("clientSlug") or "")
    try:
        conn = sqlite3.connect(str(db_path), timeout=10)
    except sqlite3.Error as exc:
        log(f"cannot open the Command Center database ({exc}); nothing queued")
        summary["skipped"] = len(wanted)
        print(json.dumps(summary, separators=(",", ":")))
        return 0, summary
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
        if not {"id", "title", "description", "status"} <= cols:
            log("the tasks table does not match the Command Center schema; nothing queued")
            summary["skipped"] = len(wanted)
            print(json.dumps(summary, separators=(",", ":")))
            return 0, summary
        for item in wanted:
            tid = task_id(company, item)
            exists = conn.execute("SELECT 1 FROM tasks WHERE id = ?", (tid,)).fetchone()
            if exists:
                summary["already"] += 1
                continue
            head = head_for(conn, item["dept"])
            if not head:
                log(f"no head found in '{item['dept']}'; '{item['title']}' not queued")
                summary["skipped"] += 1
                continue
            data = {
                "id": tid, "workspace_id": item["dept"], "department": item["dept"],
                "title": item["title"][:200], "description": task_description(item),
                "status": "backlog", "priority": "medium",
                "assigned_agent_id": head, "created_by_agent_id": head,
                "created_at": _now(), "updated_at": _now(),
            }
            use = {k: v for k, v in data.items() if k in cols}
            conn.execute(f"INSERT OR IGNORE INTO tasks ({','.join(use)}) "
                         f"VALUES ({','.join('?' * len(use))})", list(use.values()))
            summary["queued"] += 1
        conn.commit()
    except sqlite3.Error as exc:
        log(f"the Command Center database rejected a card ({exc}); what was written stays")
        summary["skipped"] += len(wanted) - summary["queued"] - summary["already"]
    finally:
        conn.close()
    print(json.dumps(summary, separators=(",", ":")))
    return 0, summary


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Queue one Command Center card per custom item: the head writes the instructions.")
    ap.add_argument("--state-file", default="", help="build state (default: this box's live state)")
    ap.add_argument("--db", default="", help="Command Center DB (default: the one the app uses)")
    args = ap.parse_args(argv)
    rc, _summary = run(args.db or resolve_db_path(), args.state_file or default_state_path())
    return rc


if __name__ == "__main__":
    sys.exit(main())
