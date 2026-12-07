#!/usr/bin/env python3
"""CUST-D: the department head writes the custom instructions.

Run: HOME=$(mktemp -d) python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_cust_d_queue_custom_authoring.py

Proof for build-doc unit CUST-D (fixes CUST-4):
  * two custom items (one created custom department, one owner procedure) give
    exactly two Command Center tasks;
  * each task is assigned to that department's head and carries the owner's own
    words, the custom authoring standard, add-sop.sh and the one-check/two-round
    then "owner review" rule;
  * a second run gives none (deterministic ids, never a duplicate card);
  * a routed custom name (nothing created) queues nothing for a new department;
  * no Command Center database is a clean no-op, not a crash.

Everything runs against a throwaway SQLite file this file creates; nothing
outside the temporary folder is written or read.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "queue-custom-authoring.py"

FAILS: list = []
CASES = 0


def check(name: str, cond) -> None:
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def load_module():
    spec = importlib.util.spec_from_file_location("queue_custom_authoring", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SCHEMA = """
CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE);
CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT, name TEXT, role TEXT);
CREATE TABLE tasks (id TEXT PRIMARY KEY, workspace_id TEXT, department TEXT,
    title TEXT, description TEXT, status TEXT, priority TEXT,
    assigned_agent_id TEXT, created_by_agent_id TEXT,
    created_at TEXT, updated_at TEXT);
"""


def make_db(path: Path, extra_agents=()) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO workspaces VALUES ('grant-writing','Grant Writing','grant-writing')")
    conn.execute("INSERT INTO workspaces VALUES ('podcast','Podcast','podcast')")
    conn.execute("INSERT INTO agents VALUES ('a-head','grant-writing','Head Of Grant Writing','Grant Writing Department Head')")
    conn.execute("INSERT INTO agents VALUES ('p-head','podcast','Head Of Podcast','Podcast Department Head')")
    conn.execute("INSERT INTO agents VALUES ('g-lead','grant-writing','Grant Writing Lead','Grant Writing Department Head')")
    for row in extra_agents:
        conn.execute("INSERT INTO agents VALUES (?,?,?,?)", row)
    conn.commit()
    return conn


def build_state(tmp: Path) -> Path:
    """A build state with ONE created custom department and ONE routed name (which
    must not queue anything new) plus ONE owner procedure in another department."""
    p = tmp / ".workforce-build-state.json"
    p.write_text(json.dumps({
        "companySlug": "acme-test",
        "customDepartmentsApplied": [
            {"name": "Grant Writing", "outcome": "created", "department": "grant-writing"},
            {"name": "Billing and Legal", "outcome": "routed", "departments": ["billing-finance"]},
        ],
        "canonicalReconciliation": {
            "customDepartments": [
                {"name": "Grant Writing", "sentence": "finds grants and writes the applications"},
            ],
            "customSops": {
                "podcast": [
                    "Refunds: the owner hears the request, checks the invoice, and answers in one day",
                ],
            },
        },
    }), encoding="utf-8")
    return p


def run_script(env_extra: dict, *args) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(env_extra)
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args],
                          capture_output=True, text=True, env=env, timeout=120)


def tasks(conn):
    return list(conn.execute("SELECT id, workspace_id, department, title, description, "
                             "status, assigned_agent_id FROM tasks ORDER BY id"))


def main() -> int:
    if not SCRIPT.is_file():
        print(f"FAIL script missing: {SCRIPT}")
        return 1
    mod = load_module()
    tmp = Path(tempfile.mkdtemp(prefix="cust-d-"))
    db_path = tmp / "mission-control.db"
    conn = make_db(db_path)
    state = build_state(tmp)

    # ---- first run: exactly two cards -------------------------------------
    rc, summary = mod.run(db_path, state)
    conn.commit()
    rows = tasks(conn)
    check("the first run reports success", rc == 0)
    check("two custom items give exactly two tasks", len(rows) == 2)
    check("the summary reports two queued", summary.get("queued") == 2)

    by_dept = {r[2]: r for r in rows}
    check("one card lands in the new custom department", "grant-writing" in by_dept)
    check("one card lands in the department that owns the procedure", "podcast" in by_dept)

    gw = by_dept.get("grant-writing") or ()
    pd = by_dept.get("podcast") or ()
    check("the custom department card is for its own head (Head Of <Name>)",
          gw[6] == "a-head")
    check("the procedure card is for that department's head", pd[6] == "p-head")
    check("the custom department card names the team", "Grant Writing" in str(gw[3]))
    check("the custom department card carries the owner's own words",
          "Grant Writing" in str(gw[4]))
    check("the procedure card carries the owner's own words verbatim",
          "the owner hears the request" in str(pd[4]))
    check("the procedure card carries its title", "Refunds" in str(pd[3]))
    for label, row in (("custom department", gw), ("procedure", pd)):
        text = f"{row[3]}\n{row[4]}"
        check(f"the {label} card names the custom authoring standard",
              "CUSTOM-AUTHORING-AND-MERGE-STANDARD.md" in text)
        check(f"the {label} card names add-sop.sh", "add-sop.sh" in text)
        check(f"the {label} card states one independent check", "one independent check" in text.lower())
        check(f"the {label} card caps the rounds at two", "two rounds" in text.lower())
        check(f"the {label} card files as owner review after the cap",
              "owner review" in text.lower())
        check(f"the {label} card carries one plain question to the owner",
              "one plain question" in text.lower())
        check(f"the {label} card says finalization does not wait",
              "finalization does not wait" in text.lower())
        check(f"the {label} card is real work, not dispatch-held", row[5] == "backlog")

    routed = [r for r in rows if "Billing and Legal" in f"{r[3]}{r[4]}"]
    check("a routed custom name queues nothing for a new department", not routed)

    # ---- second run: none --------------------------------------------------
    before = {r[0] for r in rows}
    rc2, summary2 = mod.run(db_path, state)
    conn.commit()
    after = tasks(conn)
    check("the second run reports success", rc2 == 0)
    check("a second run gives none", len(after) == len(rows) and {r[0] for r in after} == before)
    check("the second run reports zero queued", summary2.get("queued") == 0)
    check("the second run reports every item already present", summary2.get("already") == 2)

    # ---- a card the client cancelled is not resurrected --------------------
    cancelled = after[0]
    conn.execute("UPDATE tasks SET status = 'cancelled' WHERE id = ?", (cancelled[0],))
    conn.commit()
    rc3, summary3 = mod.run(db_path, state)
    conn.commit()
    check("a cancelled card stays cancelled and is not re-created",
          summary3.get("queued") == 0
          and len(tasks(conn)) == len(after))

    # ---- no Command Center database: a clean no-op ------------------------
    rc4, summary4 = mod.run(tmp / "nowhere.db", state)
    check("a missing Command Center database is a clean no-op", rc4 == 0 and summary4.get("queued") == 0)

    # ---- that department's head is the dept-<slug> persona agent ----------
    # The core-roster case: a standard department's head is its department
    # agent (persona dept-<slug>), even when its display name is not "Head Of".
    persona_db = tmp / "persona.db"
    pconn = sqlite3.connect(persona_db)
    pconn.executescript(SCHEMA + """
ALTER TABLE agents ADD COLUMN persona TEXT;
""")
    pconn.execute("INSERT INTO workspaces VALUES ('podcast','Podcast','podcast')")
    pconn.execute("INSERT INTO agents VALUES ('lead','podcast','Podcast Lead','Head','dept-podcast')")
    pconn.execute("INSERT INTO agents VALUES ('other','podcast','Someone Else','Head','other')")
    pconn.commit()
    persona_db_path = persona_db
    hold, db_path = db_path, persona_db_path
    rc6, summary6 = mod.run(db_path, state)
    pconn.commit()
    prow = pconn.execute("SELECT assigned_agent_id, department FROM tasks").fetchall()
    db_path = hold
    check("a core-roster department's head is its dept-<slug> persona agent",
          rc6 == 0 and len(prow) == 1 and prow[0] == ("lead", "podcast"))
    pconn.close()

    # ---- a build with nothing custom queues nothing -----------------------
    plain = tmp / "plain-state.json"
    plain.write_text(json.dumps({"companySlug": "acme-test"}), encoding="utf-8")
    rc5, summary5 = mod.run(db_path, plain)
    check("a build with no custom items queues nothing", rc5 == 0 and summary5.get("queued") == 0)

    # ---- the CLI is the same entry point ----------------------------------
    cli_db = tmp / "cli.db"
    make_db(cli_db)
    proc = run_script({"WORKFORCE_BUILD_STATE_FILE": str(state),
                       "DASHBOARD_DB_PATH": str(cli_db)})
    check("the CLI exits 0", proc.returncode == 0, )
    check("the CLI prints one JSON summary line",
          any(line.strip().startswith("{") and '"queued"' in line
              for line in proc.stdout.splitlines()))

    conn.close()
    print(f"\n{CASES} cases, {len(FAILS)} failed")
    for f in FAILS:
        print(f"  FAIL {f}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
