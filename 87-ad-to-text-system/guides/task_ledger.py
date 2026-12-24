#!/usr/bin/env python3
"""Record approved generation intents and adapter receipts without calling Kie."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path

from happywan import MODEL, text


def connect(path):
    connection = sqlite3.connect(path, isolation_level=None)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS guide_tasks (
            job_key TEXT PRIMARY KEY, library TEXT NOT NULL, cap INTEGER NOT NULL,
            credits INTEGER NOT NULL, authorization TEXT NOT NULL,
            task_id TEXT UNIQUE, status TEXT NOT NULL
        )
    """)
    return connection


def reserve(db, job_key, library, authorization, credits, cap):
    if not re.fullmatch(r"[a-f0-9]{64}", job_key) or type(credits) is not int or type(cap) is not int or not 0 < credits <= cap:
        raise ValueError("Use a prepared job key and a bounded positive credit estimate")
    library = text(library, "Owner-approved library version")
    authorization = text(authorization, "Budget authorization reference")
    db.execute("BEGIN IMMEDIATE")
    try:
        existing = db.execute("SELECT task_id, status, library, authorization, credits, cap FROM guide_tasks WHERE job_key = ?", (job_key,)).fetchone()
        if existing:
            if existing[2:] != (library, authorization, credits, cap):
                raise ValueError("Stored guide receipt belongs to a different authorization")
            db.commit()
            return {"authorizedToSubmit": False, "taskId": existing[0], "state": existing[1]}
        owners = db.execute("SELECT DISTINCT authorization, cap FROM guide_tasks WHERE library = ?", (library,)).fetchall()
        if owners and owners != [(authorization, cap)]:
            raise ValueError("This guide library already has a different budget authorization")
        total = db.execute("SELECT COALESCE(SUM(credits), 0) FROM guide_tasks WHERE library = ?", (library,)).fetchone()[0]
        if total + credits > cap:
            raise ValueError("This task would exceed the approved guide library credit cap")
        db.execute("INSERT INTO guide_tasks VALUES (?, ?, ?, ?, ?, NULL, 'reserved')", (job_key, library, cap, credits, authorization))
        db.commit()
        return {"authorizedToSubmit": True, "taskId": None, "state": "reserved"}
    except Exception:
        db.rollback()
        raise


def receipt(db, job_key, response):
    if response.get("model_id") != MODEL or response.get("adapter") != "74-kie-live-adapter" or response.get("adapter_mode") != "active":
        raise ValueError("The receipt did not come from the active Skill 74 HappyWan route")
    task = text(response.get("task_id"), "Provider task ID")
    state = response.get("state")
    if state not in ("queued", "running", "success", "fail"):
        raise ValueError("Unknown provider task state")
    db.execute("BEGIN IMMEDIATE")
    try:
        current = db.execute("SELECT task_id, status FROM guide_tasks WHERE job_key = ?", (job_key,)).fetchone()
        if not current or current[0] not in (None, task):
            raise ValueError("Receipt has no matching reservation or conflicts with the stored task ID")
        if current[1] in ("success", "fail") and state != current[1]:
            raise ValueError("A reconciled terminal receipt cannot regress")
        db.execute("UPDATE guide_tasks SET task_id = ?, status = ? WHERE job_key = ?", (task, state, job_key))
        db.commit()
    except Exception:
        db.rollback()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    modes = parser.add_subparsers(dest="operation", required=True)
    intent = modes.add_parser("reserve")
    for name in ("job_key", "library", "authorization"):
        intent.add_argument(name)
    intent.add_argument("credits", type=int)
    intent.add_argument("cap", type=int)
    adapter = modes.add_parser("receipt")
    adapter.add_argument("job_key")
    adapter.add_argument("response", type=Path)
    args = parser.parse_args()
    database = connect(args.ledger)
    try:
        if args.operation == "reserve":
            print(json.dumps(reserve(database, args.job_key, args.library, args.authorization, args.credits, args.cap)))
        else:
            with args.response.open(encoding="utf-8") as handle:
                receipt(database, args.job_key, json.load(handle))
    finally:
        database.close()


if __name__ == "__main__":
    main()
