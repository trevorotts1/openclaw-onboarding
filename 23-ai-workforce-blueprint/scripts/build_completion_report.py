#!/usr/bin/env python3
"""What "the box's own build is complete" means, counted the way the tree is read.

DEC8 row B9 (order: "The box's own build is complete"). On the operator Mac the
build record counts the OLD fine-grained departments (64 rows, 37 done, parked
since August 19) while the tree on disk is already in the ten-department layout.
Counting the record alone can therefore never reach "all done" on a converted
box: the HOP-4 writer in resume-workforce-build.sh compares done rows with the
record's own row count, so buildCompletedAt is never stamped and the closeout is
never reached.

This script answers the one question, read-only:

    BUILD-COMPLETE <done>/<total>            (exit 0)
    BUILD-NOT-COMPLETE <done>/<total> ...    (exit 1)
    BUILD-UNREAD <what could not be read>    (exit 2)

`total` is every REAL specialty folder the tree holds, read with the same
``department_layout.iter_specialties`` the one lister (migrate-departments-to-ten
``--list-departments``) is built on: a link is never a department, the old flat
layout and the migrated layout both count, and a client's own folder counts under
its real name. A specialty is DONE when the build record holds a row with that
id or slug at status "done".

Deliberately conservative: a specialty with no record row is NOT done, and an
unreadable state or tree is UNREAD (never a pass). Nothing is written; no lock,
no state file, no tree edit.

Writes: nothing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))


def _row_id(row):
    if not isinstance(row, dict):
        return None
    for key in ("id", "slug", "name"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def tree_departments(departments_dir):
    """One row per REAL department folder: (department, [specialties], done_specialties).

    Reads through the one reader, so a link is never a department and the old
    flat layout and the migrated layout give the same answer.
    """
    import department_layout  # same folder; the module the lister is built on

    root = Path(departments_dir)
    if not root.is_dir():
        raise OSError("departments tree is not readable: %s" % root)
    rows = {}
    for department, specialty, _real in department_layout.iter_specialties(root):
        # A client's own folder is its own department, not one shared "custom"
        # bucket: one unfinished client folder must not block the other nine.
        key = specialty if department == "custom" else department
        rows.setdefault(key, []).append(specialty)
    return rows


def count(state, departments_dir):
    """(word, done, total, rows, reason); complete / not-complete / unread.

    A DEPARTMENT is one real department folder the tree holds: a ten-department
    container, ``general``, or a client's own folder (counted by its real name,
    never one shared "custom" bucket). It is DONE when the build record holds a
    done row for every specialty folder inside it. A specialty with no done row
    is not done, and an unreadable state or tree is UNREAD -- never a pass.
    """
    record = state.get("departments")
    if not isinstance(record, list):
        return "unread", 0, 0, [], "the build record has no departments list"
    try:
        departments = tree_departments(departments_dir)
    except (OSError, RuntimeError, ImportError) as error:
        return "unread", 0, 0, [], str(error)
    if not departments:
        return "unread", 0, 0, [], "the departments tree holds no department folder"
    done_ids = set()
    for row in record:
        if isinstance(row, dict) and row.get("status") == "done":
            identity = _row_id(row)
            if identity:
                done_ids.add(identity.lower())
    detail = []
    done = 0
    for department, specialties in sorted(departments.items()):
        missing = sorted(s for s in specialties if s.lower() not in done_ids)
        is_done = not missing
        done += 1 if is_done else 0
        detail.append({"department": department, "status": "done" if is_done else "not-done",
                       "specialties": sorted(specialties), "not_done": missing})
    word = "complete" if done == len(detail) else "not-complete"
    return word, done, len(detail), detail, None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", default=None,
                        help="build state (default: $WORKFORCE_BUILD_STATE_FILE or <root>/workspace/.workforce-build-state.json)")
    parser.add_argument("--departments", default=None,
                        help="departments folder (default: <state dir>/departments)")
    parser.add_argument("--counts", action="store_true",
                        help="print '<done> <total>' only (for shell callers)")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args(argv)

    if args.state:
        state_path = Path(args.state)
    else:
        import os
        state_path = Path(os.environ.get("WORKFORCE_BUILD_STATE_FILE")
                          or _HERE.parent / "workspace" / ".workforce-build-state.json")
    if not args.departments:
        departments = state_path.parent / "departments"
    else:
        departments = Path(args.departments)

    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("state is not a JSON object")
    except (OSError, ValueError) as error:
        word, done, total, detail, reason = "unread", 0, 0, [], "build state is not readable: %s" % error
    else:
        word, done, total, detail, reason = count(state, departments)

    if args.counts:
        # "<done> <total> <pending>"; "0 0 0" on UNREAD: a caller that trusts this
        # must treat a zero total as unread and change nothing.
        print("%d %d %d" % (done, total, total - done) if word != "unread" else "0 0 0")
        return 0 if word != "unread" else 2
    if args.json:
        payload = {"verdict": word, "done": done, "total": total, "departments": detail}
        if reason:
            payload["reason"] = reason
        print(json.dumps(payload, indent=2, sort_keys=True))
    elif word == "unread":
        print("BUILD-UNREAD %s" % reason)
    elif word == "complete":
        print("BUILD-COMPLETE %d/%d" % (done, total))
    else:
        missing = ", ".join(row["department"] for row in detail if row["status"] != "done")
        print("BUILD-NOT-COMPLETE %d/%d department folders done; not done: %s"
              % (done, total, missing))
    return 0 if word == "complete" else 1 if word == "not-complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
