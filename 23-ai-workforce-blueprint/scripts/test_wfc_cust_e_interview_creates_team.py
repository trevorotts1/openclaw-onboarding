#!/usr/bin/env python3
"""CUST-E (order A28): the interview creates a new department AND its new agent.

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_cust_e_interview_creates_team.py

The one proof order A28 asks for (P10 row 11): run a fixture interview that asks
for one custom department, then show the three things that team must produce --
  * the department folder on the box,
  * the agent entry in openclaw.json,
  * the Command Center workspace and its head-agent row.
Unlike test_wfc_cust_c (which stubs add-department.sh), this file runs the REAL
add-department.sh end to end over a throwaway HOME, so a name defect in the
call the build makes cannot hide behind a stub.

Named after the interview's own names question: a team the owner names ("Grant
Writing: ...") is created by the interview, and if the owner also gave that head
a name, the created agent carries it -- CORE-15's "Head Of <Name> - <given>".
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
BUILDER = HERE / "build-workforce.py"
REGISTRY = HERE.parent / "interview" / "questions.v2.json"
ADD_DEPT_SCRIPTS = ROOT / "32-command-center-setup" / "scripts"

sys.path.insert(0, str(HERE))
from interview_gate import Gate  # noqa: E402

FAILS: list = []
CASES = 0

TEAM = "Grant Writing: finds grants and writes the applications"
TEAM_SLUG = "grant-writing"


def check(name: str, cond) -> None:
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def answered_interview(state_dir: Path, extra: dict) -> None:
    def g() -> Gate:
        return Gate(REGISTRY, state_dir)

    def answer(qid: str, text: str, times: int = 1) -> None:
        for _ in range(times):
            rc, _out = g().cmd_answer(qid, text, "test", None)
        if rc != 0:
            raise SystemExit(f"fixture: answering {qid} exited {rc}")

    answer("company_name", "Fixture Co")
    answer("industry", "coaching")
    answer("what_you_sell", "Fixture offer", times=2)
    answer("business_stage", "Steady customers")
    answer("ideal_customer", "New managers at mid-size firms")
    answer("unique_differentiator", "I did their job for ten years")
    answer("customer_feeling", "Relieved")
    answer("brand_descriptors", "Honest, fast, friendly")
    for qid in ("brand_evokes", "brand_voice", "brand_primary_color", "brand_logo"):
        rc, _out = g().cmd_skip(qid, False)
        if rc != 0:
            raise SystemExit(f"fixture: skipping {qid} exited {rc}")
    answer("revenue_goal_12mo", "Up to $100,000")
    answer("top_priority_90d", "Get more leads")
    answer("time_drain", "Chasing invoices")
    answer("tools_used", "Stripe|Canva")
    answer("customer_channels", "Instagram")
    answer("department_review", "keep-all")
    answer("focus_dept_1", "Twenty new leads a month")
    for qid, text in extra.items():
        answer(qid, text)
    rc, _out = g().cmd_complete_check()
    if rc != 0:
        raise SystemExit("fixture: the interview did not complete")


def build_surface():
    """build-workforce.py's custom-department functions, exec'd with no module side effects."""
    tree = ast.parse(BUILDER.read_text(encoding="utf-8"))
    nodes = [n for n in tree.body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in {
                 "apply_custom_departments", "_name_words", "_department_words",
                 "_net_new_check", "_attach_sentence", "_collapse_to_canonical"}]
    # Fable Dec 21 E1: the three alias tables are views built from
    # department-aliases.json by _alias_table; exec that helper too.
    nodes += [n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_alias_table"]
    nodes += [n for n in tree.body
              if isinstance(n, ast.Assign)
              and all(isinstance(t, ast.Name) for t in n.targets)
              and all(t.id in ("CANONICAL_ID_ALIASES", "CANONICAL_VARIANT_SLUGS",
                               "_CUSTOM_STOPWORDS") for t in n.targets)]
    # Mirror build-workforce.py's guarded core_roster import: the real
    # head_display_name when core_roster.py is importable, else None (the
    # builder's own fallback then computes the same CORE-15 title).
    try:
        from core_roster import head_display_name as _hdn
    except Exception:  # noqa: BLE001
        _hdn = None
    ns = {"os": os, "re": re, "json": json, "sys": sys, "subprocess": subprocess,
          "_head_display_name": _hdn}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "builder", "exec"), ns)
    ns["__file__"] = str(BUILDER)
    return ns


def make_home(home: Path) -> None:
    """Hermetic $HOME: an OpenClaw root, a build state, and the Command Center DB."""
    oc_root = home / ".openclaw"
    (oc_root / "workspace").mkdir(parents=True, exist_ok=True)
    (oc_root / "openclaw.json").write_text(json.dumps({
        "agents": {"defaults": {"model": "ollama/kimi-k2.6:cloud"},
                   "list": [{"id": "main", "name": "Main", "workspace": "/x/main"}]},
    }, indent=2), encoding="utf-8")
    (oc_root / "workspace" / ".workforce-build-state.json").write_text(
        json.dumps({"interviewComplete": True}), encoding="utf-8")
    db_dir = home / "projects" / "command-center"
    db_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(db_dir / "mission-control.db"))
    db.executescript("""
        CREATE TABLE workspaces (
            id TEXT PRIMARY KEY, name TEXT, slug TEXT, description TEXT,
            icon TEXT, parent TEXT, sort_order INTEGER,
            created_at TEXT, updated_at TEXT
        );
        CREATE TABLE agents (
            id TEXT PRIMARY KEY, workspace_id TEXT, name TEXT, role TEXT,
            role_type TEXT, persona TEXT, description TEXT,
            specialist_type TEXT, status TEXT, avatar_emoji TEXT,
            is_master INTEGER, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, workspace_id TEXT, department TEXT,
            title TEXT, description TEXT, status TEXT, priority TEXT,
            assigned_agent_id TEXT, created_by_agent_id TEXT,
            created_at TEXT, updated_at TEXT
        );
    """)
    db.commit()
    db.close()


def scripts_copy(home: Path) -> Path:
    """A throwaway repo-shaped scripts/ copy (as test_add_department_head_name does),
    so add-department.sh's SCRIPT_DIR-relative lookups never reach the real tree."""
    dest = home / "repo" / "32-command-center-setup" / "scripts"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ADD_DEPT_SCRIPTS, dest)
    skill23 = dest.parent.parent / "23-ai-workforce-blueprint"
    (skill23 / "scripts").mkdir(parents=True)
    for rel in ("scripts/core_roster.py", "scripts/workforce_state.py",
                "department-groups.json"):
        shutil.copy2(ROOT / "23-ai-workforce-blueprint" / rel, skill23 / rel)
    return dest / "add-department.sh"


def head_row(home: Path, slug: str):
    db = sqlite3.connect(str(home / "projects" / "command-center" / "mission-control.db"))
    db.row_factory = sqlite3.Row
    try:
        return db.execute(
            "SELECT name FROM agents WHERE workspace_id = ? "
            "AND role LIKE '%Department Head' ORDER BY created_at LIMIT 1", (slug,)).fetchone()
    finally:
        db.close()


def workspace_row(home: Path, slug: str):
    db = sqlite3.connect(str(home / "projects" / "command-center" / "mission-control.db"))
    db.row_factory = sqlite3.Row
    try:
        return db.execute("SELECT id, name FROM workspaces WHERE id = ?", (slug,)).fetchone()
    finally:
        db.close()


def agent_entry(home: Path, agent_id: str):
    cfg = json.loads((home / ".openclaw" / "openclaw.json").read_text(encoding="utf-8"))
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    if agent_id in entries:
        return entries[agent_id]
    for row in (agents.get("list") or []):
        if isinstance(row, dict) and row.get("id") == agent_id:
            return row
    return None


def run_case(home: Path, names_answer: str | None, expect_head: str, title: str) -> None:
    make_home(home)
    state_dir = home / "answers"
    state_dir.mkdir()
    extra = {"custom_departments": TEAM}
    if names_answer:
        extra["agent_names"] = names_answer
    answered_interview(state_dir, extra)

    # answers_to_config: the interview's answers -> the build config.
    state = home / "build-state.json"
    state.write_text(json.dumps({"canonicalReconciliation": {"decisions": {}}}), encoding="utf-8")
    out = home / "config.json"
    p = subprocess.run([sys.executable, "-B", str(HERE / "answers_to_config.py"),
                        "--state", str(state), "--state-dir", str(state_dir), "--out", str(out)],
                       capture_output=True, text=True, timeout=300)
    check(f"{title}: answers_to_config exits 0", p.returncode == 0)
    config = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
    teams = config.get("customDepartments") or []
    check(f"{title}: the interview's team reaches the build config",
          [t.get("name") for t in teams] == ["Grant Writing"])

    # The build's own call, running the REAL add-department.sh.
    env_keys = ("CUSTOM_DEPT_ADD_SCRIPT", "HOME")
    saved = {k: os.environ.get(k) for k in env_keys}
    try:
        # apply_custom_departments reads the override from os.environ, so the
        # throwaway copy (never the repo's own tree) is what runs.
        os.environ["CUSTOM_DEPT_ADD_SCRIPT"] = str(scripts_copy(home))
        os.environ["HOME"] = str(home)
        surface = build_surface()
        selected, depts_config = {}, {}
        records = surface["apply_custom_departments"](config, selected, depts_config)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    created = [r for r in records if r.get("outcome") == "created"]
    check(f"{title}: the team is created (not routed, not failed)", len(created) == 1)
    # The build's own record feeds SOUL/IDENTITY, departments.json headTitle
    # and any later agent factory: it must carry the same CORE-15 title, never
    # the old "Head of <name>" with the owner's given name dropped.
    check(f"{title}: the build record carries {expect_head}",
          (selected.get(TEAM_SLUG) or {}).get("head") == expect_head)

    folder = home / ".openclaw" / "workspace" / "departments" / TEAM_SLUG
    check(f"{title}: the department folder exists on the box", folder.is_dir())

    entry = agent_entry(home, f"dept-{TEAM_SLUG}")
    check(f"{title}: the agent entry is in openclaw.json", isinstance(entry, dict))
    # On a converted (core-v1) box the entry's title is CORE-04's head name; on a
    # plain box the title is governed by row A16 (materialize's own name rule),
    # not by this order, so only presence and a non-empty title are asserted here.
    check(f"{title}: the agent entry carries a title",
          isinstance(entry, dict) and bool(str(entry.get("name") or "").strip()))

    ws = workspace_row(home, TEAM_SLUG)
    check(f"{title}: the Command Center workspace row exists", ws is not None)
    row = head_row(home, TEAM_SLUG)
    check(f"{title}: the head-agent row exists", row is not None)
    check(f"{title}: the head-agent row carries {expect_head}",
          row is not None and row["name"] == expect_head)

    # The roster record CORE-04 reads: the team is the client's own, never offered
    # for retirement. (Its printed title comes from the live entry name on a plain
    # box, which is row A16 / WS3-a's rule, not this order's.)
    state = json.loads((home / ".openclaw" / "workspace" / ".workforce-build-state.json")
                       .read_text(encoding="utf-8"))
    rows = {r.get("slug"): r for r in (state.get("customDepartments") or [])
            if isinstance(r, dict)}
    check(f"{title}: the roster records the team as the client's own",
          (rows.get(TEAM_SLUG) or {}).get("origin") == "client")
    check(f"{title}: the owner's given name is recorded for the new head",
          ((state.get("company") or {}).get("agentNames") or {}).get(
              "custom:%s" % TEAM_SLUG) == (expect_head.rsplit(" - ", 1)[-1]
                                           if " - " in expect_head else None))


def main() -> int:
    if not (BUILDER.is_file() and REGISTRY.is_file()
            and (ADD_DEPT_SCRIPTS / "add-department.sh").is_file()):
        print("FAIL required file missing")
        return 1
    if Path("/data/.openclaw").exists():
        print("FAIL refusing to run: /data/.openclaw exists on this host")
        return 1

    tmp_root = Path(tempfile.mkdtemp(prefix="cust-e-"))
    try:
        run_case(tmp_root / "plain", None, "Head Of Grant Writing", "no name given")
        run_case(tmp_root / "named", "Grant Writing: Ana", "Head Of Grant Writing - Ana",
                 "owner named the head")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    if FAILS:
        print(f"FAIL {len(FAILS)} of {CASES} cases: {FAILS}")
        return 1
    print(f"PASS {CASES} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
