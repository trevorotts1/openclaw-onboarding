#!/usr/bin/env python3
"""Dec 22 U26: the Command Center matches the consolidation.

    python3 -I tests/unit/dec22-u26-workspace-heads.test.py

On a box whose agents are already consolidated the board still showed the old
company: live workspaces headed by an inactive card, by no card, or by nothing,
while --prove-consolidated printed 8/8. One --apply must leave every live
workspace headed by an ACTIVE card bound to a live agent, and condition 9 of the
proof must fail on any that is not.

The Command Center app is the other writer of these rows, so every shape below
is replayed through a small port of its own passes after the converter ran:
  app_roster_pass   src/lib/agents/roster-reconcile.ts (one active row per
                    registered id over the whole table, first row wins)
  app_task_pass     src/lib/jobs/heal-phantom-assignments.ts, then
                    src/lib/routing/department-router.ts (tasks.department ->
                    workspace -> a card IN it; is_active is not read), then
                    src/lib/jobs/intake-advance-sweep.ts (the card must sit in
                    the task's own workspace)

Every fixture is a throwaway tree; the gateway is the shared fake; ids and
company names are neutral; nothing live is read.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


g2 = _load("u26_g2", REPO / "tests" / "unit" / "dec21-fable-g2-reconcile-before-gate.test.py")
repair = _load("u26_repair", SCRIPTS / "core_ceo_repair.py")
conv = _load("u26_conv", SCRIPTS / "core-company-convert.py")
TABLE = repair.roster.department_table()
GROUPS = TABLE["departments"]
OPEN = "lower(status) NOT IN ('done','completed','cancelled','canceled') AND archived_at IS NULL"

SCHEMA = """
CREATE TABLE companies (id TEXT PRIMARY KEY, name TEXT, slug TEXT);
CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE, company_id TEXT DEFAULT 'default',
  head_agent_id TEXT, department_group TEXT, sort_order INTEGER DEFAULT 1000, archived_at TEXT, archived_reason TEXT);
CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, description TEXT, avatar_emoji TEXT,
  status TEXT DEFAULT 'standby', is_master INTEGER DEFAULT 0, workspace_id TEXT DEFAULT 'default', role_type TEXT,
  specialist_type TEXT DEFAULT 'on-call', openclaw_agent_id TEXT, is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT, updated_at TEXT);
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, assigned_agent_id TEXT, workspace_id TEXT, department TEXT,
  assignment_version INTEGER NOT NULL DEFAULT 0, routing_reason TEXT, source TEXT, killed_at TEXT, archived_at TEXT);
"""
OLD_SCHEMA = """
CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE, company_id TEXT, head_agent_id TEXT);
CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT, role TEXT, is_master INTEGER DEFAULT 0, workspace_id TEXT,
  openclaw_agent_id TEXT);
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, assigned_agent_id TEXT, workspace_id TEXT);
"""


class Board:
    """A fixture board: add rows, read rows."""

    def __init__(self, path, schema=SCHEMA):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)  # a fixture board always starts fresh
        self.run(schema)

    def run(self, sql, args=None):
        con = sqlite3.connect(str(self.path))
        try:
            with con:
                return con.executescript(sql).fetchall() if args is None and sql.count(";") > 1 \
                    else con.execute(sql, args or ()).fetchall()
        finally:
            con.close()

    def put(self, table, **row):
        self.run("INSERT INTO %s (%s) VALUES (%s)" % (table, ",".join(row), ",".join("?" * len(row))), list(row.values()))

    def ws(self, slug, company="client-a", head=None, group=None, wid=None, **more):
        self.put("workspaces", id=wid or slug, name=more.pop("name", slug.replace("-", " ").title()), slug=slug,
                 company_id=company, head_agent_id=head, department_group=group, **more)

    def card(self, cid, ws, bound=None, active=1, role="Department Head", **more):
        self.put("agents", id=cid, name=cid, role=role, workspace_id=ws, openclaw_agent_id=bound, is_active=active, **more)

    def task(self, tid, card, ws, status="backlog", **more):
        self.put("tasks", id=tid, title="work", status=status, assigned_agent_id=card, workspace_id=ws,
                 **dict({"department": ws}, **more))

    def dump(self):
        return {t: {r[0]: r for r in self.run("SELECT * FROM %s" % t)} for t in ("workspaces", "agents", "tasks")}

    def heads(self):
        return dict(self.run("SELECT slug, head_agent_id FROM workspaces WHERE archived_at IS NULL"))

    def open_tasks(self):
        return dict(self.run("SELECT id, assigned_agent_id FROM tasks WHERE " + OPEN))


# ─── the app's own passes ──────────────────────────────────────────────────
SPECIALTIES = {s: g for g, d in GROUPS.items() for k in ("specialties", "industry", "library_only", "compatibility")
               for s in d.get(k) or ()}


def is_client_team(slug, name):
    """departmentGroupForWorkspaceRow(...) === null, for the slugs these fixtures use."""
    for raw in (slug, name.lower().replace(" ", "-")):
        raw = {"ceo": "master-orchestrator", "general": "general-task"}.get(raw, raw)
        if raw not in GROUPS and raw in SPECIALTIES:
            return False
    return True


def app_roster_pass(board, registry):
    """reconcileAgentRoster. Returns the rows it changed (updated_at aside)."""
    before = board.dump()
    con = sqlite3.connect(str(board.path))
    with con:
        teams = {i for i, slug, name in con.execute("SELECT id, slug, name FROM workspaces") if is_client_team(slug, name)}
        rows = con.execute("SELECT id, role, role_type, is_active, workspace_id, openclaw_agent_id FROM agents").fetchall()
        seed = re.compile(r"^(head-agent|qc-agent|research-agent|da-agent|dept)-")
        teams |= {r[4] for r in rows if r[4] and not seed.match(r[0]) and r[1].startswith("Head Of ")}
        first = {}
        for cid, _role, kind, active, ws, bound in rows:
            reg = cid if cid in registry else bound if bound in registry else None
            keep = reg is not None or (ws in teams and kind not in ("healer", "deep-research"))
            want = 0 if reg in first else int(keep)
            if active != want:
                con.execute("UPDATE agents SET is_active=? WHERE id=?", (want, cid))
            if reg:
                first.setdefault(reg, cid)
        ids = {i for i, in con.execute("SELECT id FROM workspaces")}
        spare = "default" if "default" in ids else con.execute("SELECT id FROM workspaces ORDER BY sort_order, id").fetchone()[0]
        for reg in registry:
            if reg not in first:
                own = reg[5:] if reg.startswith("dept-") and reg[5:] in ids else spare
                con.execute("INSERT INTO agents (id, name, role, workspace_id) VALUES (?,?,?,?)", (reg, reg, reg, own))
                first[reg] = reg
        if "main" in first:
            con.execute("UPDATE agents SET is_master=0 WHERE is_master=1")
            con.execute("UPDATE agents SET is_master=1 WHERE id=?", (first["main"],))
    con.close()
    after = board.dump()
    return {k for k, r in after["agents"].items() if before["agents"].get(k) != r}


def app_task_pass(board):
    """One intake sweep: clear an assignee whose card is missing or inactive, give an unassigned task
    a card out of the workspace its department names, and say which tasks could start."""
    con = sqlite3.connect(str(board.path))
    with con:
        con.execute("UPDATE tasks SET assigned_agent_id=NULL WHERE assigned_agent_id IS NOT NULL AND " + OPEN +
                    " AND assigned_agent_id NOT IN (SELECT id FROM agents WHERE is_active=1)")
        for tid, dept in con.execute("SELECT id, department FROM tasks WHERE assigned_agent_id IS NULL AND " + OPEN).fetchall():
            ws = con.execute("SELECT id, slug FROM workspaces WHERE slug=? AND archived_at IS NULL", (dept,)).fetchone()
            pick = ws and con.execute("SELECT id FROM agents WHERE workspace_id=? AND is_master=0 AND status<>'offline' "
                                      "AND COALESCE(role_type,'')<>'qc' ORDER BY id LIMIT 1", (ws[0],)).fetchone()
            if pick:
                con.execute("UPDATE tasks SET assigned_agent_id=?, workspace_id=?, department=? WHERE id=?", (pick[0],) + ws + (tid,))
    start = {t for t, in con.execute("SELECT t.id FROM tasks t JOIN agents a ON a.id=t.assigned_agent_id "
                                     "AND a.workspace_id=t.workspace_id WHERE t.status IN ('backlog','assigned')")}
    con.close()
    return start


def app_department_head(board, dept, company, registry):
    """resolveDepartmentHead: one bound live card, else one live head of the group, else of the slug."""
    home = SPECIALTIES.get(dept)
    for group in [dept] + ([home] if home and home != dept else []):
        run = "dept-general-task" if group in ("general", "general-task") else "dept-" + group
        if run in registry:
            got = board.run("SELECT a.id FROM agents a JOIN workspaces w ON w.id=a.workspace_id WHERE lower(a.openclaw_agent_id)=? "
                            "AND w.company_id=? AND w.archived_at IS NULL LIMIT 2", (run, company))
            if got:
                return got[0][0] if len(got) == 1 else "AMBIGUOUS"
        for where in ("lower(w.department_group)=?", "lower(w.slug)=?"):
            got = board.run("SELECT a.id FROM workspaces w JOIN agents a ON a.id=w.head_agent_id WHERE w.archived_at IS NULL "
                            "AND w.company_id=? AND " + where + " LIMIT 3", (company, group))
            if got:
                return got[0][0] if len(got) == 1 else "AMBIGUOUS"
    return None


FOLDED = ("audio", "marketing", "sales", "accounting")


class Consolidated(g2._BoxCase):
    """One converted box; each test gets its own copy and puts a board on it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.done = cls("setUp0").converted("u26-base")

    def setUp0(self):  # a method name for the instance that builds the shared box
        pass

    def box(self, name):
        self.root = self.tmp / name / ".openclaw"
        shutil.copytree(self.done, self.root, symlinks=True)
        for path in self.root.rglob("*"):  # the tree carries its own absolute paths
            if path.is_file() and not path.is_symlink() and path.suffix in (".json", ".jsonl", ".md"):
                text = path.read_text(encoding="utf-8", errors="surrogateescape")
                if str(self.done.parent) in text:
                    path.write_text(text.replace(str(self.done.parent), str(self.root.parent)), encoding="utf-8",
                                    errors="surrogateescape")
        self.live = sorted(json.loads((self.root / "openclaw.json").read_text())["agents"]["entries"])
        return self.root

    @property
    def data(self):
        return self.root / "data"

    def evidence_board(self, path=None):
        """Two companies: the placeholder holds the consolidated rows (their cards bound but inactive)
        and the engine rows; the client's holds the folded specialties, one of which owns the binding."""
        b = Board(path or self.data / "mission-control.db")
        b.put("companies", id="default", name="Default", slug="default")
        b.put("companies", id="client-a", name="Client A", slug="client-a")
        for gid, dept in sorted(GROUPS.items()):
            if gid == "general":
                continue
            old = {"creative-media": "audio", "sales-partnerships": "sales", "marketing-growth": "marketing",
                   "finance-legal": "accounting"}.get(gid)
            if old:  # the app reads this row first, so ITS card is the active one
                b.ws(old, head="head-agent-" + old, group=gid)
                b.card("head-agent-" + old, old, dept["agent"], 1)
            b.ws(gid, "default", head="head-agent-dept-" + gid, group=gid, wid="dept-" + gid, name=dept["label"])
            b.card("head-agent-dept-" + gid, "dept-" + gid, dept["agent"], 0 if old else 1)
            b.card("da-agent-dept-" + gid, "dept-" + gid, None, 1, role="Devil's Advocate", role_type="devils-advocate")
        b.ws("video", head="head-agent-video", group="creative-media")
        b.card("head-agent-video", "video", None, 0)
        b.ws("anthology", "default", head="head-agent-anthology", group="marketing-growth")
        b.card("head-agent-anthology", "anthology", None, 0)
        for kept in ("podcast", "presentations"):  # never folded: own live agent, own active card
            b.ws(kept, "default", head="head-agent-" + kept, group="creative-media")
            b.card("head-agent-" + kept, kept, None, 0)
            b.card("dept-" + kept, kept, "dept-" + kept, 1, role="Specialist")
        b.ws("ceo", head="head-agent-ceo", group="leadership-planning")
        b.card("head-agent-ceo", "ceo", None, 0)
        b.card("main", "ceo", "main", 1, role="CEO", is_master=1)
        b.ws("general-task", head="dept-general-task", group="general")
        b.card("dept-general-task", "general-task", "dept-general-task", 1)
        for agent in self.live:  # every other live agent already has its card
            if not b.run("SELECT 1 FROM agents WHERE openclaw_agent_id=?", (agent,)):
                b.card(agent, "ceo", agent, 1, role="Specialist")
        b.task("t-folded", "head-agent-accounting", "accounting")
        b.task("t-review", "head-agent-video", "video", status="review")
        b.task("t-podcast", "head-agent-podcast", "podcast")
        b.task("t-gone", "card-that-never-was", "sales")
        b.task("t-nobody", None, "marketing", status="inbox")
        b.task("t-other", "main", "video")           # on a live card, in a lane whose head was wrong
        b.task("t-inbox", None, "ceo", status="inbox")
        b.task("t-given", "dept-podcast", "ceo")     # handed out from the CEO's lane, on a live card
        b.task("t-done", "head-agent-video", "video", status="done")
        return b

    # ── the two questions every shape answers ──────────────────────────────
    def prove(self, **env):
        proc = self.run_conv(self.root, "--prove-consolidated", "--json", env_extra=env)
        return json.loads(proc.stdout), {c["n"]: c for c in json.loads(proc.stdout)["checks"]}

    def apply(self, **env):
        proc = self.run_conv(self.root, env_extra=env)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        return proc.stdout

    def assert_headed(self, b, live=None):
        live = set(live or self.live)
        rows = b.run("SELECT w.slug, a.id, a.openclaw_agent_id, a.is_active FROM workspaces w LEFT JOIN agents a "
                     "ON a.id=w.head_agent_id WHERE w.archived_at IS NULL")
        bad = [r for r in rows if r[3] != 1 or not ({r[1], r[2]} & live)]
        self.assertEqual(bad, [], "live workspaces not headed by a live agent's active card")
        self.assertTrue(rows)

    def assert_settled(self, b, company="client-a", **env):
        """prove passes; a second --apply changes no row; the app's own passes leave the invariant and
        every moved task standing; a further --apply is still a no-op."""
        result, checks = self.prove(**env)
        self.assertTrue(checks[9]["ok"], checks[9]["detail"])
        self.assertTrue(result["ok"], result["checks"])
        self.assert_headed(b)
        settled = b.dump()
        self.apply(**env)
        self.assertEqual(b.dump(), settled, "a second --apply changed the board")
        self.assertEqual(app_roster_pass(b, self.live), set(), "the app's roster pass changed a card")
        moved = b.open_tasks()
        app_task_pass(b)
        self.assertEqual({t: a for t, a in b.open_tasks().items() if moved[t]}, {t: a for t, a in moved.items() if a})
        self.assert_headed(b)
        for gid, dept in GROUPS.items():
            if company and dept["agent"] in self.live:
                bound = b.run("SELECT id FROM agents WHERE openclaw_agent_id=?", (dept["agent"],))
                self.assertEqual([(app_department_head(b, gid, company, self.live),)], bound, gid)
        after_app = b.dump()
        self.apply(**env)
        self.assertEqual(b.dump(), after_app, "--apply after the app's passes changed the board")


class EvidenceShape(Consolidated):
    def test_one_apply_heads_every_live_workspace_and_the_app_leaves_it_so(self):
        self.box("evidence")
        b = self.evidence_board()
        before = b.dump()
        result, checks = self.prove()
        self.assertEqual([n for n, c in checks.items() if not c["ok"] and n != 5], [9], checks)
        self.assertRegex(checks[9]["detail"], r"creative-media \[default\]: head head-agent-dept-creative-media is inactive")
        self.assertIn("STATUS=work", self.status_line(self.run_conv(self.root, "--check").stdout))
        self.apply()
        self.assertIn("STATUS=consolidated", self.status_line(self.run_conv(self.root, "--check").stdout))
        heads = b.heads()
        # (a) a consolidated row keeps its own card, now the one active card, in the client's company
        for gid in ("creative-media", "marketing-growth", "sales-partnerships", "finance-legal"):
            self.assertEqual(heads[gid], "head-agent-dept-" + gid)
        self.assertEqual({r[0] for r in b.run("SELECT company_id FROM workspaces WHERE id LIKE 'dept-%'")}, {"client-a"})
        # (b) a kept department answers through its own agent, never the group head, and stays where the app pinned it
        self.assertEqual((heads["podcast"], heads["presentations"]), ("dept-podcast", "dept-presentations"))
        self.assertEqual(b.run("SELECT company_id, archived_at FROM workspaces WHERE slug IN ('podcast','anthology','presentations')"),
                         [("default", None)] * 3)
        # (c) every folded specialty answers through its department's head
        self.assertEqual([heads[s] for s in FOLDED + ("video", "anthology")],
                         ["head-agent-dept-" + g for g in ("creative-media", "marketing-growth", "sales-partnerships",
                                                           "finance-legal", "creative-media", "marketing-growth")])
        self.assertEqual(heads["ceo"], "main")
        after = b.dump()
        self.assertEqual(set(before["agents"]) - set(after["agents"]), set(), "a card was deleted")
        self.assertEqual([r[0] for r in b.run("SELECT id FROM workspaces WHERE archived_at IS NOT NULL")], [])
        self.assert_settled(b)

    def test_no_open_task_is_lost_and_each_ends_on_the_live_head(self):
        self.box("tasks")
        b = self.evidence_board()
        was = b.run("SELECT id, status FROM tasks ORDER BY id")
        self.apply()
        self.assertEqual(b.run("SELECT id, status FROM tasks ORDER BY id"), was)
        self.assertEqual(b.open_tasks(), {
            "t-folded": "head-agent-dept-finance-legal", "t-review": "head-agent-dept-creative-media",
            "t-podcast": "dept-podcast", "t-gone": "head-agent-dept-sales-partnerships",
            "t-nobody": "head-agent-dept-marketing-growth", "t-other": "head-agent-dept-creative-media",
            "t-given": "dept-podcast", "t-inbox": None})  # the CEO's lane holds work for everybody: the app routes it
        self.assertEqual(b.run("SELECT assigned_agent_id, workspace_id FROM tasks WHERE id='t-done'"), [("head-agent-video", "video")])
        self.assertEqual(b.run("SELECT DISTINCT w.company_id FROM tasks t JOIN workspaces w ON w.id=t.workspace_id "
                               "WHERE t.id<>'t-podcast'"), [("client-a",)])

    def test_a_moved_task_is_not_put_back_by_the_app(self):
        """The app cleared the converter's target (inactive in ITS pass) and re-routed the task by its
        department, back onto the dead card. The task now carries the live department with it."""
        self.box("putback")
        b = self.evidence_board()
        self.apply()
        for _ in range(3):  # the sweep runs every two minutes, the roster pass on every gateway sync
            app_roster_pass(b, self.live)
            start = app_task_pass(b)
        self.assertEqual(b.run("SELECT assigned_agent_id, workspace_id, department FROM tasks WHERE id='t-folded'"),
                         [("head-agent-dept-finance-legal", "dept-finance-legal", "finance-legal")])
        self.assertLessEqual({"t-folded", "t-gone", "t-podcast"}, start, "the app would never start a moved task")

    def test_a_card_the_gateway_sync_adds_later_does_not_take_the_binding(self):
        # agent-sync.ts inserts one row per gateway agent, id = the runtime id, active by default
        self.box("sync")
        b = self.evidence_board()
        self.apply()
        for gid, dept in GROUPS.items():
            if gid != "general":
                b.card(dept["agent"], "dept-" + gid, None, 1, role="Specialist")
        app_roster_pass(b, self.live)
        kept = b.dump()
        self.apply()
        self.assertEqual(b.dump(), kept)
        self.assert_settled(b)

    def test_the_apps_own_card_for_the_agent_keeps_the_binding_when_the_app_reads_it_first(self):
        # its id IS the runtime id, so it can never be unbound: any later card would lose every pass
        self.box("first")
        b = self.evidence_board()
        con = sqlite3.connect(str(b.path))
        with con:  # rowid 0 puts it before every other card in table order
            con.execute("INSERT INTO agents (rowid, id, name, role, workspace_id, is_active) VALUES "
                        "(0, 'dept-creative-media', 'x', 'x', 'audio', 0)")
        con.close()
        self.apply()
        self.assertEqual(b.heads()["creative-media"], "dept-creative-media")
        self.assertEqual(b.run("SELECT workspace_id, is_active FROM agents WHERE id='dept-creative-media'"), [("dept-creative-media", 1)])
        app_roster_pass(b, self.live)  # the app keeps every card in a department's own row active, bound or not
        self.assert_settled(b)

    def test_rollback_restores_the_rows_companies_included(self):
        self.box("rollback")
        b = self.evidence_board()
        b.ws("listings", head="head-agent-video", group="sales-partnerships", archived_at="2026-12-01", archived_reason="operator")
        before = b.dump()
        self.apply()
        self.assertNotEqual(b.dump()["workspaces"], before["workspaces"])
        receipt = self.receipt(self.root)["cc_board"]
        self.assertEqual(receipt["workspaces"]["dept-creative-media"]["company_id"], ["default", "client-a"])
        self.run_conv(self.root, "--rollback")
        after = b.dump()
        for table in ("workspaces", "agents"):
            self.assertEqual({k: after[table][k] for k in before[table]}, before[table], table)
        version = 6  # the task rows match too, their edit counter aside
        self.assertEqual({k: r[:version] + r[version + 1:] for k, r in after["tasks"].items()},
                         {k: r[:version] + r[version + 1:] for k, r in before["tasks"].items()})
        self.assertNotIn("cc_board", self.receipt(self.root))

    def test_rollback_leaves_a_later_edit_alone(self):
        b = Board(self.tmp / "later.db")
        b.ws("video", head="old")
        b.task("t1", "old", "video")
        journal = {"workspaces": {"video": {"head_agent_id": ["old", "new"]}},
                   "tasks": {"t1": {"assigned_agent_id": ["older", "new"], "workspace_id": ["x", "video"]}}}
        b.run("UPDATE workspaces SET head_agent_id='operator-choice'", ())
        self.assertEqual(repair.undo_changes(b.path, journal, {}), (0, {}))
        self.assertEqual((b.heads()["video"], b.open_tasks()["t1"]), ("operator-choice", "old"))


class LiveBoardDec23(Consolidated):
    """Two shapes measured on a live board Dec 23: '' bindings, and one live id
    held by an old active card in the placeholder company."""

    def test_empty_string_unbound_cards_on_a_settled_box_stay_consolidated(self):
        self.box("empty-str-settled")
        b = self.evidence_board()
        self.apply()
        b.run("UPDATE agents SET openclaw_agent_id='' WHERE openclaw_agent_id IS NULL", ())
        self.assertGreater(b.run("SELECT COUNT(*) FROM agents WHERE openclaw_agent_id=''", ())[0][0], 0)
        result, checks = self.prove()
        self.assertTrue(checks[9]["ok"], checks[9]["detail"])
        self.assertIn("two_cards=0", checks[9]["detail"])
        self.assertTrue(result["ok"], result["checks"])
        self.assertIn("STATUS=consolidated", self.status_line(self.run_conv(self.root, "--check").stdout))
        settled = b.dump()
        self.apply()
        self.assertEqual(b.dump(), settled, "a second --apply changed the board")
        self.assert_settled(b)

    def test_duplicated_live_id_old_active_card_in_default_loses_to_consolidated_card(self):
        self.box("dup-live-id")
        b = self.evidence_board()
        # the live arrangement for dept-marketing-growth: the consolidated row
        # sits in the client company with its own INACTIVE head card bound to
        # the agent; an old specialty row in the placeholder 'default' company
        # holds the ACTIVE card bound to the same live id.
        b.run("UPDATE workspaces SET company_id='client-a' WHERE id='dept-marketing-growth'", ())
        b.run("UPDATE agents SET openclaw_agent_id='dept-marketing-growth', is_active=1 "
              "WHERE id='head-agent-anthology'", ())
        b.run("UPDATE agents SET openclaw_agent_id='dept-marketing-growth', is_active=0 "
              "WHERE id='head-agent-dept-marketing-growth'", ())
        b.run("UPDATE agents SET openclaw_agent_id='', is_active=0 WHERE id='head-agent-marketing'", ())
        self.assertEqual(b.run("SELECT company_id FROM workspaces WHERE slug='anthology'"), [("default",)])
        _result, checks = self.prove()
        self.assertFalse(checks[9]["ok"], checks[9]["detail"])
        self.assertIn("dept-marketing-growth on two cards: head-agent-anthology, head-agent-dept-marketing-growth",
                      checks[9]["detail"])
        self.apply()
        self.assertEqual(b.heads()["marketing-growth"], "head-agent-dept-marketing-growth")
        self.assertEqual(b.run("SELECT workspace_id, openclaw_agent_id, is_active FROM agents "
                               "WHERE id='head-agent-dept-marketing-growth'"),
                         [("dept-marketing-growth", "dept-marketing-growth", 1)])
        self.assertEqual(b.run("SELECT id FROM agents WHERE openclaw_agent_id='dept-marketing-growth'"),
                         [("head-agent-dept-marketing-growth",)])
        # the old card is unbound and inactive, never deleted; its workspace is re-headed
        self.assertEqual(b.run("SELECT workspace_id, COALESCE(openclaw_agent_id,''), is_active FROM agents "
                               "WHERE id='head-agent-anthology'"), [("anthology", "", 0)])
        self.assertEqual(b.heads()["anthology"], "head-agent-dept-marketing-growth")
        result, checks = self.prove()
        self.assertTrue(checks[9]["ok"], checks[9]["detail"])
        self.assertIn("STATUS=consolidated", self.status_line(self.run_conv(self.root, "--check").stdout))
        self.assert_settled(b)


# ids as the writers mint them: uuid4 by the app's own doors and seed.ts, token_hex(8) by our scripts
UUID = "00000000-0000-4000-8000-%012d"
HEX = "00000000000000%02d"
ORCHESTRATOR = {"role": "Team Lead & Orchestrator",
                "description": "The master orchestrator who coordinates all agents and manages the mission queue"}

class CardOrigin(Consolidated):
    """U35: a card is switched off only when it is provably ours. One of unknown origin stays on, keeps the
    agent it names and its open tasks, and the proof prints it as a warning."""

    def our_cards(self, b):
        """Leftovers of every writer of ours inside shipped departments, none with a live agent."""
        trio = _load("u35_trio", REPO / "32-command-center-setup" / "scripts" / "lib-trio-quad-rows.py")
        con = sqlite3.connect(str(b.path))
        with con:  # the real writer: qc, deep research, devil's advocate, healer
            trio.ensure_trio_quad_rows(con, "video", "Video", "video", "")
        con.close()
        folded = next(r["id"] for r in self.receipt(self.root)["retired"] if r.get("done") and not r.get("restored"))
        b.card("research-agent-video", "video", None, 1, role="Research Specialist", role_type="research")
        b.card(HEX % 1, "video", None, 1, role="Video Department Head")             # add-department.sh's head
        b.card("legacy-agent-dept-video", "video", None, 1, role="Specialist")      # release_group's
        b.card(UUID % 1, "video", folded, 1, role="Specialist")                     # stands for an agent the converter retired
        b.card(UUID % 2, "ceo", None, 1, specialist_type="permanent", **ORCHESTRATOR)  # seed.ts
        ids = ["research-agent-video", HEX % 1, "legacy-agent-dept-video", UUID % 1, UUID % 2] + [
            r[0] for r in b.run("SELECT id FROM agents WHERE name LIKE '% -- Video'")]
        self.assertEqual(len(ids), 9)
        return sorted(ids)

    def client_cards(self, b):
        """What the app's create-an-agent door and its subagent door write (a uuid, no role_type), and
        add-role.sh's card for a role the client asked for. Returns the ids the proof warns about."""
        for n, fields in ((11, {"name": "Grant Writer", "role": "Grant Writer"}),
                          (12, {"name": "Healer -- Video", "role": "QC Specialist"}),            # only looks like ours
                          (13, {"name": "Helper", "role": "Helper", "bound": "client-helper"}),  # its agent is gone
                          (14, {"name": "Bot", "role": "Bot", "bound": "dept-garden-bot"})):     # a client's own dept- id
            b.put("agents", id=UUID % n, name=fields["name"], role=fields["role"], workspace_id="video",
                  specialist_type="permanent", openclaw_agent_id=fields.get("bound"))
        b.put("agents", id=UUID % 15, name="spawned", role="Sub-Agent", description="Automatically created sub-agent",
              status="working", workspace_id="general-task", specialist_type="on-call")
        b.put("agents", id=HEX % 16, name="Grant Reader", role="Grant Reader", workspace_id="video")
        b.ws("garden-club", name="Garden Club", head="head-agent-dept-customer-success")  # a client's own team
        b.put("agents", id=UUID % 17, name="Gardener", role="Gardener", workspace_id="garden-club", specialist_type="permanent")
        for n in (11, 13):
            b.task("t-client-%d" % n, UUID % n, "video")
        return sorted([UUID % n for n in range(11, 16)] + [HEX % 16])

    def test_a_client_card_in_a_shipped_department_stays_on_and_our_leftovers_go_off(self):
        self.box("origin")
        b = self.evidence_board()
        ours, unknown = self.our_cards(b), self.client_cards(b)
        b.task("t-ours", UUID % 1, "video")
        everyone = unknown + [UUID % 17]
        before = b.dump()
        result, checks = self.prove()
        for card in ours:
            self.assertIn("active card with no live agent: " + card, checks[9]["detail"])
        self.assertEqual((sorted(result["board_gaps"]["retire"]), result["board_gaps"]["unknown_cards"]),
                         (ours, unknown))
        for run in (1, 2):
            self.apply()
            after = b.dump()
            self.assertEqual({c: after["agents"][c] for c in everyone}, {c: before["agents"][c] for c in everyone}, run)
            for tid in ("t-client-11", "t-client-13"):
                self.assertEqual(after["tasks"][tid], before["tasks"][tid], run)
            self.assertEqual({after["agents"][c][11] for c in ours}, {0}, "a card of ours is still on")
            self.assertEqual(b.open_tasks()["t-ours"], "head-agent-dept-creative-media")
            result, checks = self.prove()
            self.assertTrue(result["ok"], result["checks"])
            self.assertEqual((result["board_gaps"]["retire"], result["board_gaps"]["unknown_cards"]), ([], unknown))
        self.assertLessEqual(set(before["agents"]), set(after["agents"]), "a card was deleted")
        out = self.run_conv(self.root, "--prove-consolidated").stdout
        self.assertRegex(out, r"(?m)^unknown-cards: 6 WARNING: .*: %s$" % ", ".join(unknown))
        self.assertIn("PROVE-CONSOLIDATED: PASS (9/9)", out)
        self.assertIn("STATUS=consolidated", self.status_line(self.run_conv(self.root, "--check").stdout))
        # a leftover of ours that comes back on fails condition 9 as before; the warning does not hide it
        for card in ours:
            b.run("UPDATE agents SET is_active=1 WHERE id=?", (card,))
            result, checks = self.prove()
            self.assertEqual([n for n, c in checks.items() if not c["ok"]], [9], card)
            self.assertIn("active card with no live agent: " + card, checks[9]["detail"])
            self.assertEqual(result["board_gaps"]["unknown_cards"], unknown)
            b.run("UPDATE agents SET is_active=0 WHERE id=?", (card,))

    def test_no_unknown_card_prints_zero(self):
        self.box("origin-none")
        self.evidence_board()
        self.apply()
        self.assertRegex(self.run_conv(self.root, "--prove-consolidated").stdout, r"(?m)^unknown-cards: 0$")

class OtherShapes(Consolidated):
    def test_shape_a_every_head_null(self):
        self.box("null-heads")
        b = self.evidence_board()
        b.ws("default", "default", name="Default")
        b.run("UPDATE workspaces SET head_agent_id=NULL", ())
        _result, checks = self.prove()
        self.assertIn("ceo [client-a]: no head", checks[9]["detail"])
        self.apply()
        heads = b.heads()
        self.assertEqual((heads["ceo"], heads["default"]), ("main", "dept-general-task"))
        self.assert_settled(b)

    def test_shape_c_missing_and_stray_cards(self):
        self.box("drift")
        b = self.evidence_board()
        gone = ("main", "dept-podcast", "dept-presentations") + tuple(a for a in self.live if a in ("remote-rescue", "dept-rescue-rangers"))
        for agent in gone:
            b.run("DELETE FROM agents WHERE id=?", (agent,))
        b.ws("garden-club", name="Garden Club", head="head-agent-dept-customer-success")  # a client's own team
        b.card("0123456789abcdef", "garden-club", None, 1, role="Head Of Garden Club")
        b.card("research-agent-video", "video", None, 1, role="Research Specialist", role_type="research")
        _result, checks = self.prove()
        for part in ("main: no card", "dept-podcast: no card", "active card with no live agent: research-agent-video"):
            self.assertIn(part, checks[9]["detail"])
        self.apply()
        for agent in gone:
            self.assertEqual(b.run("SELECT openclaw_agent_id, is_active FROM agents WHERE id=?", (agent,)), [(agent, 1)], agent)
        self.assertEqual(b.run("SELECT workspace_id FROM agents WHERE id IN ('main','dept-podcast') ORDER BY id"), [("podcast",), ("ceo",)])
        self.assertEqual(dict(b.run("SELECT id, is_active FROM agents WHERE id IN ('0123456789abcdef','research-agent-video')")),
                         {"0123456789abcdef": 1, "research-agent-video": 0})
        self.assertEqual(b.heads()["garden-club"], "head-agent-dept-customer-success")
        self.assert_settled(b)

    def test_a_client_team_with_no_live_agent_is_named_never_guessed(self):
        self.box("team")
        b = self.evidence_board()
        b.ws("garden-club", name="Garden Club", head="0123456789abcdef")
        b.card("0123456789abcdef", "garden-club", None, 1, role="Head Of Garden Club")
        proc = self.run_conv(self.root)
        self.assertIn("board:garden-club", self.status_line(proc.stdout))
        _result, checks = self.prove()
        self.assertIn("wrong_heads=1 ", checks[9]["detail"])
        self.assertIn("garden-club [client-a]: head 0123456789abcdef is bound to no live agent", checks[9]["detail"])
        self.assertEqual(b.heads()["garden-club"], "0123456789abcdef")

    def test_an_old_board_without_the_new_columns(self):
        self.box("old")
        b = Board(self.data / "mission-control.db", OLD_SCHEMA)
        for slug in ("ceo", "default", "podcast", "video", "marketing", "general-task") + tuple(GROUPS):
            b.put("workspaces", id=slug, name=slug, slug=slug, company_id="client-a", head_agent_id=None)
        for agent in self.live:
            if agent != "dept-podcast":
                b.put("agents", id=agent, name=agent, role="r", workspace_id="default", openclaw_agent_id=None)
        b.put("agents", id="head-agent-video", name="old", role="r", workspace_id="video", openclaw_agent_id=None)
        b.put("tasks", id="t1", title="w", status="backlog", assigned_agent_id="head-agent-video", workspace_id="video")
        columns = [b.run("PRAGMA table_info(%s)" % t, ()) for t in ("workspaces", "agents", "tasks")]
        self.assertFalse(self.prove()[1][9]["ok"])
        self.apply()
        _result, checks = self.prove()
        self.assertTrue(checks[9]["ok"], checks[9]["detail"])
        self.assertEqual([b.run("PRAGMA table_info(%s)" % t, ()) for t in ("workspaces", "agents", "tasks")], columns)
        heads = dict(b.run("SELECT slug, head_agent_id FROM workspaces"))
        self.assertEqual([heads[s] for s in ("ceo", "podcast", "video", "marketing", "default")],
                         ["main", "dept-podcast", "dept-creative-media", "dept-marketing-growth", "dept-general-task"])
        self.assertEqual(b.run("SELECT assigned_agent_id FROM tasks"), [("dept-creative-media",)])
        settled = [b.run("SELECT * FROM %s" % t) for t in ("workspaces", "agents", "tasks")]
        self.apply()
        self.assertEqual([b.run("SELECT * FROM %s" % t) for t in ("workspaces", "agents", "tasks")], settled)


CFG_IDS = ["main", "dept-general-task", "dept-podcast", "dept-frontdoor-a", "dept-custom-a", "dept-marketing-growth",
           "dept-creative-media"]
CFG = {"agents": {"entries": {a: {"name": a} for a in CFG_IDS}, "ownership": "explicit"},
       "bindings": [{"agentId": "main", "match": {"channel": "telegram"}}]}
STATE = {"keptAgents": [{"id": "dept-frontdoor-a", "reason": "owner front door"}],
         "customDepartments": [{"name": "Custom A", "slug": "custom-a"}, {"name": "Custom B", "slug": "custom-b"}]}


class NeverTouched(unittest.TestCase):
    """Customs, front doors, an operator's archive and a second client's rows (one module call each)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="u26-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        saved = {k: os.environ.pop(k, None) for k in ("MC_COMPANY_ID", "CC_APP_DIR", "HOME")}
        os.environ["HOME"] = str(self.tmp)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in saved] and os.environ.update(
            {k: v for k, v in saved.items() if v is not None}))
        self.b = Board(self.tmp / "board" / "m.db")

    def reconcile(self, state=STATE, cfg=CFG):
        return repair.reconcile_cc(self.b.path, cfg, state)

    def test_customs_front_doors_and_an_operator_archive(self):
        b = self.b
        b.ws("custom-a", head="0123456789abcdef")
        b.card("0123456789abcdef", "custom-a", None, 1, role="Head Of Custom A")
        b.ws("custom-b", head="fedcba9876543210")
        b.card("fedcba9876543210", "custom-b", None, 1, role="Head Of Custom B")  # no live agent of its own
        b.ws("frontdoor-a", head="dept-frontdoor-a")
        b.card("dept-frontdoor-a", "frontdoor-a", "dept-frontdoor-a", 1, role="Front Door")
        b.ws("legal", head="head-agent-legal", group="finance-legal", archived_at="2026-12-01", archived_reason="operator")
        b.card("head-agent-legal", "legal", None, 0)
        b.ws("ceo", head="dept-podcast")          # an operator's own choice, on a live agent
        b.card("dept-podcast", "ceo", "dept-podcast", 1)
        door, legal = b.dump()["agents"]["dept-frontdoor-a"], b.dump()["workspaces"]["legal"]
        self.reconcile()
        after = b.dump()
        self.assertEqual(after["agents"]["dept-frontdoor-a"], door)
        self.assertEqual(after["workspaces"]["legal"], legal)
        self.assertEqual({s: b.heads()[s] for s in ("custom-a", "custom-b", "frontdoor-a", "ceo")},
                         {"custom-a": "dept-custom-a", "custom-b": "fedcba9876543210", "frontdoor-a": "dept-frontdoor-a",
                          "ceo": "dept-podcast"})
        self.assertEqual(b.run("SELECT is_active FROM agents WHERE id IN ('0123456789abcdef','fedcba9876543210')"), [(1,), (1,)])
        gaps = repair.cc_head_gaps(b.path, CFG)
        self.assertEqual(gaps["heads"], [["custom-b", "client-a", "head fedcba9876543210 is bound to no live agent"]])
        self.assertEqual((gaps["no_card"], gaps["two_cards"], gaps["retire"]), ([], [], []))

    def test_a_department_row_an_operator_archived_holds_its_head(self):
        b = self.b
        b.ws("creative-media", wid="dept-creative-media", group="creative-media", archived_at="2026-12-01", archived_reason="operator")
        b.ws("video", head="head-agent-video", group="creative-media")
        b.card("head-agent-video", "video", None, 1)
        b.ws("ceo")
        row = b.dump()["workspaces"]["dept-creative-media"]
        res = self.reconcile()
        self.assertIn("dept-creative-media", res["held"])
        self.assertEqual(b.dump()["workspaces"]["dept-creative-media"], row, "an operator's archive was written")
        self.assertEqual(b.run("SELECT COUNT(*) FROM agents WHERE workspace_id='dept-creative-media'"), [(0,)])
        self.assertEqual(b.heads()["video"], "head-agent-video", "nothing is guessed for a held department")
        self.assertIn("video", [h[0] for h in repair.cc_head_gaps(b.path, CFG)["heads"]])

    def test_a_second_client_company_is_reported_and_never_changed(self):
        b = self.b
        for co in ("client-a", "client-b"):
            b.put("companies", id=co, name=co, slug=co)
            b.ws("creative-media-" + co, co, wid="ws-" + co, group="creative-media")
            b.ws("video-" + co, co, head="head-video-" + co, group="creative-media")
            b.card("head-video-" + co, "video-" + co, "dept-creative-media", 1)
            b.card("dead-" + co, "video-" + co, "dept-graphics", 1)
            b.task("t-" + co, "dead-" + co, "video-" + co)
        b.ws("creative-media", "default", wid="dept-creative-media", group="creative-media")
        theirs = [r for t in b.dump().values() for r in t.values() if "client-b" in str(r)]
        res = self.reconcile(dict(STATE, companyId="client-a"))
        self.assertEqual([r for t in b.dump().values() for r in t.values() if "client-b" in str(r)], theirs)
        self.assertEqual(res["others"], ["dead-client-b"])
        self.assertEqual(res["rehomed"], 0, "two clients: no company is changed")
        self.assertEqual(b.run("SELECT company_id FROM workspaces WHERE id='dept-creative-media'"), [("default",)])
        self.assertNotIn(b.open_tasks()["t-client-a"], ("dead-client-a", None))
        gaps = repair.cc_head_gaps(b.path, CFG)
        self.assertIn("dept-creative-media", [a for a, _ids in gaps["two_cards"]], "the other company is counted, not masked")

    def test_two_client_companies_and_no_name_changes_nothing(self):
        b = self.b
        b.run("DROP TABLE companies", ())
        for co in ("client-a", "client-b"):
            b.ws("video-" + co, co, group="creative-media")
        before = b.dump()
        res = self.reconcile()
        self.assertEqual(b.dump(), before)
        self.assertIn("none is named", res["company_note"])

    def test_the_apps_team_rule_is_ported_exactly(self):
        # expected values read off canonical-slug.ts and departments.config.ts departmentGroupForWorkspaceRow
        for slug, name, want in (("ceo", "CEO", "leadership-planning"), ("webdev", "x", "technology-automation"),
                                 ("dept-marketing", "x", "marketing-growth"), ("sales-dept", "x", "sales-partnerships"),
                                 ("bookkeeping", "x", "finance-legal"), ("general", "x", "general"),
                                 ("creative-media", "Creative & Media", None), ("garden-club", "Garden Club", None),
                                 ("default", "Default", None), ("default", "General", "general"),
                                 ("account-management-dept", "x", None)):
            self.assertEqual(repair._app_group({"slug": slug, "id": slug, "name": name}, TABLE), want, slug)

    def test_a_kept_agents_own_card_is_never_written_and_the_app_reactivates_it(self):
        # D2: a front door / kept department / custom department whose own card
        # is inactive: reconcile_cc leaves the card byte-identical (its open
        # tasks stay put) and the proof names it; the app's own roster pass
        # (roster-reconcile.ts:268-286, first claiming row wins) switches it
        # back on, after which the proof is clean for those workspaces.
        b = self.b
        for slug, agent in (("frontdoor-a", "dept-frontdoor-a"), ("custom-a", "dept-custom-a"),
                            ("podcast", "dept-podcast")):
            b.ws(slug, head=agent)
            b.card(agent, slug, agent, 0, role="Specialist")
            b.task("t-" + slug, agent, slug)
        before = b.dump()
        tasks_before = b.open_tasks()
        self.reconcile()
        kept = ("dept-frontdoor-a", "dept-custom-a", "dept-podcast")
        self.assertEqual({k: b.dump()["agents"].get(k) for k in kept},
                         {k: before["agents"].get(k) for k in kept}, "a kept agent's card was written")
        self.assertEqual(b.open_tasks(), tasks_before, "a kept agent's open task moved")
        for slug, agent in (("frontdoor-a", "dept-frontdoor-a"), ("custom-a", "dept-custom-a"),
                            ("podcast", "dept-podcast")):
            self.assertEqual(b.run("SELECT assigned_agent_id FROM tasks WHERE id=?", ("t-" + slug,)), [(agent,)])
        gaps = repair.cc_head_gaps(b.path, CFG)
        self.assertEqual({g[0] for g in gaps["heads"]}, {"frontdoor-a", "custom-a", "podcast"})
        app_roster_pass(b, CFG_IDS)
        for agent in ("dept-frontdoor-a", "dept-custom-a", "dept-podcast"):
            self.assertEqual(b.run("SELECT is_active FROM agents WHERE id=?", (agent,)), [(1,)], agent)
        settled = b.dump()
        self.reconcile()
        self.assertEqual({k: b.dump()["agents"].get(k) for k in kept},
                         {k: settled["agents"].get(k) for k in kept},
                         "reconcile wrote a kept card after the app pass")
        gaps = repair.cc_head_gaps(b.path, CFG)
        self.assertEqual([g for g in gaps["heads"] if g[0] in ("frontdoor-a", "custom-a", "podcast")], [])

    def test_an_unclaimed_seed_duplicate_in_a_kept_workspace_is_retired(self):
        # U35: an old seed card left active beside a kept agent's own card failed condition 9 on every
        # run: settle skipped the whole workspace while the proof counted the card.
        b = self.b
        b.ws("podcast", head="dept-podcast")
        b.card("dept-podcast", "podcast", "dept-podcast", 1, role="Specialist")
        b.card("head-agent-podcast", "podcast", None, 1)
        b.card("qc-agent-podcast", "podcast", "dept-podcast", 1, role="QC")  # bound: unbound first, then retired
        b.ws("custom-a", head="dept-custom-a")
        b.card("dept-custom-a", "custom-a", "dept-custom-a", 1, role="Specialist")
        b.card("client-writer", "custom-a", None, 1, role="Writer")          # a client's own team member
        b.task("t-own", "dept-podcast", "podcast")
        b.task("t-old", "head-agent-podcast", "podcast", status="done")
        before = b.dump()
        self.assertEqual(repair.cc_head_gaps(b.path, CFG)["retire"], ["head-agent-podcast"])
        self.reconcile()
        after = b.dump()
        self.assertEqual(b.run("SELECT id, is_active FROM agents WHERE id IN ('head-agent-podcast','qc-agent-podcast') "
                               "ORDER BY id"), [("head-agent-podcast", 0), ("qc-agent-podcast", 0)])
        for card in ("dept-podcast", "dept-custom-a", "client-writer"):
            self.assertEqual(after["agents"][card], before["agents"][card], "%s was written" % card)
        self.assertEqual(after["tasks"], before["tasks"], "a task moved")
        self.assertLessEqual(set(before["agents"]), set(after["agents"]), "a card was deleted")
        gaps = repair.cc_head_gaps(b.path, CFG)
        self.assertEqual((gaps["retire"], gaps["two_cards"], gaps["heads"]), ([], [], []))

    # U35: (id, columns, ours) - every shape settle and proof must judge alike, all in a shipped department
    ORIGINS = (
        ("head-agent-audio", {}, True), ("da-agent-audio", {"role_type": "devils-advocate"}, True),
        ("dept-audio", {}, True), ("dept-garden-club", {}, True), ("podcast-editor", {}, True),
        ("remote-rescue", {}, True), ("legacy-agent-dept-audio", {}, True),
        (HEX % 1, {"role": "Audio Department Head"}, True),
        (HEX % 2, {"role": "QC Specialist", "role_type": "qc", "name": "QC Specialist -- Audio"}, True),
        (HEX % 3, {"role": "Renamed", "role_type": "devils-advocate"}, True),
        (HEX % 4, {"role": "Healer", "name": "Healer -- Audio"}, True),
        (UUID % 1, {"bound": "dept-graphics"}, True), (UUID % 2, {"bound": "old-helper"}, True),  # shipped; folded
        (UUID % 3, {}, True),                                            # unbound from old-helper by an earlier run
        (UUID % 4, ORCHESTRATOR, True), ("client-bot", {}, True),        # seed.ts; the converter made this one
        (UUID % 11, {"role": "Grant Writer"}, False), (UUID % 12, {"role": "Healer", "name": "Healer -- Audio"}, False),
        (UUID % 13, {"bound": "client-helper"}, False), (UUID % 14, {"bound": "dept-garden-bot"}, False),
        (UUID % 15, {"role": "Team Lead & Orchestrator", "description": "Runs my launch"}, False),
        (UUID % 16, {"bound": "was-restored"}, False),
        (HEX % 17, {"role": "Grant Writer"}, False), (HEX % 18, {"role": "QC Specialist", "name": "QC Specialist"}, False),
        (HEX % 19, {"bound": "dept-garden-bot"}, False), ("client-helper", {"role_type": "specialist"}, False),
        ("a-card", {}, False))
    RECEIPT = {"retired": [{"id": "old-helper", "done": True}, {"id": "was-restored", "done": True, "restored": True},
                           {"id": "client-helper", "done": False}],
               "cc_rebound": {UUID % 3: "old-helper"}, "cc_board": {"agents": {"client-bot": {"made": True}}}}

    def origin_board(self, schema=SCHEMA):
        b = self.b = Board(self.b.path, schema)
        b.ws("ceo")
        b.ws("audio", group="creative-media")
        columns = {r[1] for r in b.run("PRAGMA table_info(agents)", ())}
        for cid, fields, _ours in self.ORIGINS:
            row = dict({"name": cid, "role": "Specialist", "description": None, "role_type": None}, **fields)
            row.update(id=cid, workspace_id="audio", openclaw_agent_id=row.pop("bound", None))
            b.put("agents", **{k: v for k, v in row.items() if k in columns})
            b.task("t-" + cid, cid, "audio")
        return b

    def assert_settle_and_proof_agree(self, b, ours, theirs):
        """The proof names the same cards before and after, and the settle changes exactly those."""
        receipt = json.loads(json.dumps(self.RECEIPT))
        before = b.dump()
        gaps = repair.cc_head_gaps(b.path, CFG, receipt=receipt)
        self.assertEqual((gaps["retire"], gaps["unknown_cards"]), (sorted(ours), sorted(theirs)))
        res = repair.reconcile_cc(b.path, CFG, STATE, receipt=receipt)
        for card, old in res["was"].items():
            receipt["cc_rebound"].setdefault(card, old)
        after = b.dump()
        active = dict(b.run("SELECT id, is_active FROM agents"))
        self.assertEqual({c for c in ours + theirs if not active[c]}, set(ours))
        self.assertEqual({c: after["agents"][c] for c in theirs}, {c: before["agents"][c] for c in theirs})
        self.assertEqual({t for t, r in after["tasks"].items() if r == before["tasks"][t]}, {"t-" + c for c in theirs})
        gaps = repair.cc_head_gaps(b.path, CFG, receipt=receipt)
        self.assertEqual((gaps["retire"], gaps["unknown_cards"]), ([], sorted(theirs)))
        stale = repair.cc_stale_refs(b.path, CFG, state=STATE, receipt=receipt)
        self.assertEqual((stale["dead_bound"], stale["tasks_on_dead_cards"]), ([], []))
        repair.reconcile_cc(b.path, CFG, STATE, receipt=receipt)
        again = b.dump()
        self.assertEqual(({c: again["agents"][c] for c in ours + theirs}, again["tasks"]),
                         ({c: after["agents"][c] for c in ours + theirs}, after["tasks"]), "a second pass changed a card")

    def test_settle_and_proof_agree_on_every_kind_of_card(self):
        self.assert_settle_and_proof_agree(self.origin_board(), [c for c, _f, o in self.ORIGINS if o],
                                           [c for c, _f, o in self.ORIGINS if not o])

    def test_the_repair_step_asks_the_same_question_with_the_receipt(self):
        # repair.finish settles the board first in a run: without the receipt it judged by a weaker test than the proof
        b = self.origin_board()
        others = ("carry_memories", "regenerate_files", "routing_text", "shared_drift", "unify_shared",
                  "guard_accepts_links", "persona_context")
        with mock.patch.multiple(repair, find_cc_db=lambda *_a: b.path, **{n: lambda *_a, **_k: None for n in others}):
            repair.finish(b.path.parent, CFG, STATE, json.loads(json.dumps(self.RECEIPT)))
        active = dict(b.run("SELECT id, is_active FROM agents"))
        self.assertEqual({c for c, _f, _o in self.ORIGINS if not active[c]}, {c for c, _f, o in self.ORIGINS if o})

    def test_a_board_without_the_evidence_columns_leaves_the_card_on(self):
        # no role_type and no description: what only those columns could prove is unknown, never ours
        b = self.origin_board(SCHEMA.replace(" role_type TEXT,\n", "\n").replace(" description TEXT,", ""))
        self.assertFalse({"role_type", "description"} & {r[1] for r in b.run("PRAGMA table_info(agents)", ())})
        lost = {HEX % 3, UUID % 4}
        self.assert_settle_and_proof_agree(b, [c for c, _f, o in self.ORIGINS if o and c not in lost],
                                           [c for c, _f, o in self.ORIGINS if not o or c in lost])

    def test_a_card_in_a_clients_own_team_is_as_before_and_keeps_its_work(self):
        b = self.b
        b.ws("custom-a", head="dept-custom-a")
        b.card("dept-custom-a", "custom-a", "dept-custom-a", 1, role="Specialist")
        b.card(UUID % 1, "custom-a", None, 1, role="Writer")
        b.card(HEX % 2, "custom-a", None, 1, role="QC Specialist", role_type="qc")
        b.card(HEX % 3, "custom-a", None, 1, role="Healer", role_type="healer")  # the app retires this one in a team too
        b.card(UUID % 4, "custom-a", "client-helper", 1, role="Helper")          # its agent is gone
        b.task("t-writer", UUID % 1, "custom-a")
        self.assertEqual(repair.cc_head_gaps(b.path, CFG)["unknown_cards"], [UUID % 1, UUID % 4], "each failed the proof")
        self.reconcile()
        self.assertEqual(b.run("SELECT openclaw_agent_id, is_active FROM agents WHERE id=?", (UUID % 4,)), [("client-helper", 1)])
        active = dict(b.run("SELECT id, is_active FROM agents"))
        self.assertEqual([active[c] for c in ("dept-custom-a", UUID % 1, HEX % 2, HEX % 3)], [1, 1, 1, 0])
        self.assertEqual(b.open_tasks()["t-writer"], UUID % 1)
        stale = repair.cc_stale_refs(b.path, CFG)
        self.assertEqual((stale["tasks_on_dead_cards"], stale["dead_bound"]), ([], []))
        b.run("UPDATE tasks SET status='done'", ())
        self.assertEqual(repair.cc_head_gaps(b.path, CFG)["unknown_cards"], [UUID % 4], "an idle team member is no finding")

    def test_a_clients_second_card_for_a_live_agent_is_unbound_but_stays_on(self):
        # one card per live agent is unchanged: the work follows the agent; only switching the card off needs proof
        b = self.b
        b.ws("custom-a", head="dept-custom-a")
        b.card("dept-custom-a", "custom-a", "dept-custom-a", 1, role="Specialist")
        b.ws("video", group="creative-media")
        b.card(UUID % 1, "video", "dept-custom-a", 1, role="Writer")
        b.task("t-1", UUID % 1, "video")
        res = self.reconcile()
        self.assertEqual(b.run("SELECT openclaw_agent_id, is_active FROM agents WHERE id=?", (UUID % 1,)), [("", 1)])
        self.assertEqual(b.open_tasks()["t-1"], "head-agent-dept-creative-media")
        gaps = repair.cc_head_gaps(b.path, CFG, receipt={"cc_rebound": res["was"]})
        self.assertEqual((gaps["retire"], gaps["two_cards"], gaps["unknown_cards"]), ([], [], [UUID % 1]))

    def test_a_clients_master_card_is_never_taken_for_the_ceo(self):
        for cid, fields, taken in ((UUID % 1, ORCHESTRATOR, True), ("a-ceo", {"role": "CEO"}, True),
                                   (UUID % 1, {"role": "Coach"}, False)):
            with self.subTest(card=cid, taken=taken):
                b = self.b = Board(self.b.path)
                b.ws("ceo")
                b.card(cid, "ceo", None, 1, is_master=1, **fields)
                self.reconcile()
                self.assertEqual(b.run("SELECT openclaw_agent_id, is_active FROM agents WHERE id=?", (cid,)),
                                 [("main" if taken else None, 1)])
                self.assertEqual(b.run("SELECT id FROM agents WHERE openclaw_agent_id='main'"), [(cid if taken else "main",)])

    def test_release_group_never_makes_a_second_card_for_a_live_agent(self):
        b = self.b
        b.ws("video", group="creative-media")
        b.card("k", "video", "main", 1)
        b.card("old", "video", "", 0)
        repair.release_group(b.path, CFG, "creative-media", "dept-creative-media", {"old": "main"})
        self.assertEqual(b.run("SELECT id FROM agents WHERE openclaw_agent_id='main'"), [("k",)])

    def test_empty_string_ids_are_unbound_not_a_binding(self):
        # Live boards carry openclaw_agent_id = '' (empty string, not NULL) on
        # unbound cards: '' must read exactly like NULL everywhere.
        b = self.b
        b.ws("video", head="head-agent-video", group="creative-media")
        b.card("head-agent-video", "video", "", 1)
        b.card("spare-video", "video", "", 1, role="Specialist")  # a second '' card: still no binding
        b.ws("podcast", head="head-agent-podcast")
        b.card("head-agent-podcast", "podcast", "", 1)  # dept-podcast's ONLY card carries ''
        gaps = repair.cc_head_gaps(b.path, CFG)
        self.assertEqual(gaps["two_cards"], [], gaps)
        self.assertIn(["dept-creative-media", "no card"], gaps["no_card"], gaps)
        self.assertIn(["dept-podcast", "no card"], gaps["no_card"], gaps)
        self.assertIn(["video", "client-a", "head head-agent-video is bound to no live agent"], gaps["heads"], gaps)
        self.assertIn(["podcast", "client-a", "head head-agent-podcast is bound to no live agent"], gaps["heads"], gaps)


class ProofControls(Consolidated):
    """Condition 9 fails separately for each of its reasons, and names it."""

    def test_each_reason_fails_the_proof(self):
        self.box("controls")
        b = self.evidence_board()
        self.apply()
        good = b.path.read_bytes()
        self.assertTrue(self.prove()[1][9]["ok"])
        for sql, want in (
                ("UPDATE workspaces SET head_agent_id=NULL WHERE slug='video'", "video [client-a]: no head"),
                ("UPDATE workspaces SET head_agent_id='ghost' WHERE slug='video'", "video [client-a]: head ghost is no card"),
                ("UPDATE workspaces SET head_agent_id='head-agent-video' WHERE slug='video'",
                 "video [client-a]: head head-agent-video is inactive"),
                ("UPDATE workspaces SET head_agent_id='da-agent-dept-general' WHERE slug='anthology'", "anthology [default]: head"),
                ("UPDATE workspaces SET head_agent_id='da-agent-dept-creative-media' WHERE slug='video'",
                 "video [client-a]: head da-agent-dept-creative-media is bound to no live agent"),
                ("DELETE FROM agents WHERE id='dept-rescue-rangers'", "dept-rescue-rangers: no card"),
                ("UPDATE agents SET openclaw_agent_id='dept-podcast' WHERE id='head-agent-podcast'", "dept-podcast on two cards"),
                ("UPDATE agents SET is_active=1 WHERE id='head-agent-video'", "active card with no live agent: head-agent-video")):
            b.path.write_bytes(good)
            b.run(sql, ())
            result, checks = self.prove()
            self.assertFalse(result["ok"], sql)
            self.assertEqual([n for n, c in checks.items() if not c["ok"]], [9], sql)
            self.assertIn(want, checks[9]["detail"], sql)
            self.assertIn("STATUS=work", self.status_line(self.run_conv(self.root, "--check").stdout), sql)

    def test_a_board_that_cannot_be_read_is_unproven_never_zero(self):
        self.box("unread")
        path = self.data / "mission-control.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"SQLite format 3\x00" + b"\x00" * 5000)
        result, checks = self.prove(DATABASE_PATH=str(path))
        self.assertFalse(checks[9]["ok"])
        self.assertIn("unproven", checks[9]["detail"])

    def test_a_recorded_command_center_without_a_board_is_unfinished_not_consolidated(self):
        # This box's own records say a Command Center is installed (the updater's
        # marker, the build state) and no board is there: prove fails 5/9 unproven
        # and --apply / --check say unfinished (work / retire-pending), naming
        # those conditions. A box with none at all is NoCommandCenter below.
        self.box("recorded")
        (self.data / "mission-control.db").unlink(missing_ok=True)
        _result, checks = self.prove()
        for n in (5, 9):
            self.assertIn("unproven: the updater's marker says one is installed", checks[n]["detail"])
            self.assertIn("the build state says one is installed (commandCenterRoot)", checks[n]["detail"])
        chk = self.run_conv(self.root, "--check")
        self.assertIn("STATUS=work", self.status_line(chk.stdout), chk.stdout)
        self.assertIn("5 command center clean", chk.stdout, chk.stdout)
        proc = self.run_conv(self.root)
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("5 command center clean", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("9 command center matches roster", proc.stdout, proc.stdout + proc.stderr)


class WhichDatabase(Consolidated):
    """The board the RUNNING app opened, never a look-alike beside it."""

    def install(self, where=".openclaw/command-center", env=None):
        app = self.root.parent / where
        app.mkdir(parents=True, exist_ok=True)
        (app / "package.json").write_text('{"name": "mission-control"}')
        if env:
            (app / ".env.local").write_text("DATABASE_PATH=%s\n" % env)
        return app

    def stale(self, path):
        b = self.evidence_board(path)
        b.run("CREATE TABLE filler (x TEXT)", ())
        b.run("INSERT INTO filler VALUES (?)", ("x" * 200000,))
        os.utime(b.path, (1700000000, 1700000000))
        return b, b.path.read_bytes()

    def assert_untouched(self, b, raw):
        self.assertEqual((b.path.read_bytes() == raw, int(b.path.stat().st_mtime)), (True, 1700000000), "the stale board was written")

    def test_a_zero_byte_stub_never_hides_the_live_board(self):
        self.box("stub")
        app = self.install()
        (app / "mission-control.db").touch()
        b = self.evidence_board()
        self.apply()
        self.assertIn(str(b.path), self.prove()[0]["board"])
        self.assert_settled(b)
        self.assertEqual((app / "mission-control.db").stat().st_size, 0)

    def test_env_local_names_openclaw_db_beside_a_larger_stale_board(self):
        self.box("envlocal")
        self.install(env="../data/openclaw.db")
        live = self.evidence_board(self.data / "openclaw.db")
        old, raw = self.stale(self.data / "mission-control.db")
        self.assertIn("/.env.local", self.prove()[0]["board"])
        self.apply()
        self.assert_headed(live)
        self.assertTrue(self.prove()[1][9]["ok"])
        self.assert_untouched(old, raw)

    def holder(self, app, *paths):
        """A stub Command Center: its working directory is the install dir and it holds the files open."""
        code = "import sys,time\nh=[open(p,'rb') for p in sys.argv[1:]]\nprint('up',flush=True)\ntime.sleep(600)"
        proc = subprocess.Popen([sys.executable, "-I", "-c", code] + [str(p) for p in paths], cwd=str(app),
                                stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.kill(), proc.wait(), proc.stdout.close()))
        proc.stdout.readline()
        return proc

    def test_the_file_the_running_app_holds_open_wins_over_its_own_configuration(self):
        if not (os.path.isdir("/proc/self/fd") or shutil.which("lsof") or os.path.exists("/usr/sbin/lsof")):
            self.skipTest("no way to read a process's open files here")
        self.box("process")
        live = self.evidence_board(self.data / "openclaw.db")
        old, raw = self.stale(self.data / "mission-control.db")
        app = self.install(env=str(old.path))  # the configuration disagrees: both paths are printed
        gateway = self.root / "gateway"
        gateway.mkdir()
        (gateway / "package.json").write_text('{"name": "openclaw"}')
        self.holder(gateway, old.path)  # another process, another working directory: not the app
        self.holder(app, live.path)
        out = self.apply()
        board = self.prove()[0]["board"]
        self.assertRegex(board, r"^%s \(open in the running Command Center \(pid \d+\)\); not used: %s$" % (
            re.escape(os.path.realpath(live.path)), re.escape(str(old.path))))
        self.assertIn("command center board: %s" % os.path.realpath(live.path), out)
        self.assert_headed(live)
        self.assert_untouched(old, raw)

    def test_two_boards_nothing_names_are_both_left_alone(self):
        self.box("two")
        (self.data / "mission-control.db").unlink(missing_ok=True)  # only the two boards below exist
        home = self.root.parent
        self.install()
        one, raw1 = self.stale(home / "projects" / "command-center" / "mission-control.db")
        two, raw2 = self.stale(self.root / "workspace" / "mission-control.db")
        proc = self.run_conv(self.root)
        self.assertIn("STATUS=retire-pending", proc.stdout)
        result, checks = self.prove()
        for n in (5, 9):
            self.assertIn("unproven", checks[n]["detail"])
            self.assertIn(str(one.path), checks[n]["detail"])
            self.assertIn(str(two.path), checks[n]["detail"])
        self.assertIn("STATUS=work", self.status_line(self.run_conv(self.root, "--check").stdout))
        self.assert_untouched(one, raw1)
        self.assert_untouched(two, raw2)

    def test_an_unnamed_board_beside_an_openclaw_db_board_is_left_alone(self):
        self.box("beside")
        self.install()
        self.evidence_board(self.data / "openclaw.db")
        old, raw = self.stale(self.data / "mission-control.db")
        self.run_conv(self.root)
        self.assertIn("unproven", self.prove()[1][9]["detail"])
        self.assert_untouched(old, raw)

    def test_a_symlink_and_its_target_are_one_board(self):
        self.box("symlink")
        app = self.install(".openclaw/workspaces/command-center")
        b = self.evidence_board(self.root.parent / "projects" / "command-center" / "mission-control.db")
        (app / "mission-control.db").symlink_to(b.path)
        self.apply()
        self.assert_settled(b)

    def test_the_shared_resolver_finds_the_new_folders_and_keeps_every_older_answer(self):
        self.box("resolver")
        home = self.root.parent
        env = dict({k: v for k, v in os.environ.items() if k not in ("DATABASE_PATH", "DASHBOARD_DB_PATH")}, HOME=str(home))

        def path():
            return subprocess.run([sys.executable, str(REPO / "shared-utils" / "resolve_db.py"), "--path"], env=env,
                                  capture_output=True, text=True).stdout.strip()
        old = self.evidence_board(self.data / "mission-control.db")
        self.assertEqual(path(), str(old.path))
        live = self.evidence_board(self.data / "openclaw.db")
        self.assertEqual(path(), str(live.path))
        first = self.evidence_board(home / "projects" / "command-center" / "mission-control.db")
        self.assertEqual(path(), str(first.path), "a box that resolved before keeps its answer")


class ApplyProveGate(Consolidated):
    """D1: --apply never prints STATUS=consolidated (exit 0) unless its own
    prove passes. A named-tenant board with a second real client company is
    the case the converter may not repair: apply must say unfinished."""

    def test_named_tenant_two_company_apply_fails_like_check_and_prove(self):
        self.box("d1")
        b = self.evidence_board()
        b.run("UPDATE workspaces SET company_id='client-a' WHERE id LIKE 'dept-%'", ())  # group rows in the client's company, as the probe fixture had them
        b.put("companies", id="client-b", name="Client B", slug="client-b")
        b.ws("creative-media-b", "client-b", head="head-b-creative", group="creative-media", wid="ws-b-creative")
        b.card("head-b-creative", "ws-b-creative", "dept-creative-media", 1)
        b.ws("video-b", "client-b", head="head-b-video", group="creative-media", wid="ws-b-video")
        b.card("head-b-video", "ws-b-video", "dept-creative-media", 1)
        b.task("t-b1", "head-b-creative", "ws-b-video")
        stp = self.root / "workspace" / ".workforce-build-state.json"
        st = json.loads(stp.read_text())
        st["companyId"] = "client-a"
        stp.write_text(json.dumps(st))
        keep = ("ws-b-creative", "ws-b-video", "head-b-creative", "head-b-video", "t-b1")
        theirs = {t: {k: r for k, r in b.dump()[t].items() if "client-b" in str(r) or k in keep} for t in b.dump()}
        proc = self.run_conv(self.root)
        line = self.status_line(proc.stdout + proc.stderr)
        self.assertNotIn("STATUS=consolidated", proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", line)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("prove-consolidated failed", line)
        self.assertIn("9 command center matches roster", line)
        self.assertIn("STATUS=work", self.status_line(self.run_conv(self.root, "--check").stdout))
        _result, checks = self.prove()
        self.assertFalse(checks[9]["ok"], checks[9]["detail"])
        self.assertEqual({t: {k: r for k, r in b.dump()[t].items() if "client-b" in str(r) or k in keep} for t in b.dump()}, theirs)
        # the client's own side was still repaired; only the word is honest
        self.assertEqual(b.heads()["creative-media"], "head-agent-dept-creative-media")
        self.assertEqual(b.run("SELECT is_active FROM agents WHERE id='head-agent-dept-creative-media'"), [(1,)])


class StatusGateNoExceptions(Consolidated):
    """The STATUS gate has no exceptions: --apply's word and exit code are
    decided by --prove-consolidated on the same state. One test per former
    exemption (condition 3 always; 5/9 when no board was read -- covered by
    ProofControls.test_a_recorded_command_center_without_a_board_is_unfinished_not_consolidated
    and NoCommandCenter; 6 when settings_proof_failure was the only fact left)."""

    def test_condition3_missing_archived_folder_blocks_the_word(self):
        self.box("gate3")
        self.evidence_board()
        self.apply()
        rc = json.loads((self.root / "workspace" / ".core-company-convert.receipt.json").read_text())
        row = next(r for r in rc["retired"] if r.get("done") and not r.get("restored") and r.get("archived_to"))
        folder = Path(row["archived_to"])
        self.assertTrue(folder.is_dir(), row)
        shutil.move(str(folder), str(self.root / "gone" / folder.name))  # outside agents-retired: no glob matches
        _result, checks = self.prove()
        self.assertFalse(checks[3]["ok"], checks[3]["detail"])
        proc = self.run_conv(self.root)
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("STATUS=consolidated", proc.stdout + proc.stderr)
        line = self.status_line(proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", line)
        self.assertIn("3 retired rows archived", line)
        _result, checks = self.prove()  # same state: prove still fails it
        self.assertFalse(checks[3]["ok"], checks[3]["detail"])

    def test_condition6_settings_proof_failure_alone_blocks_check_and_word(self):
        self.box("gate6")
        self.evidence_board()
        self.apply()
        rc_path = self.root / "workspace" / ".core-company-convert.receipt.json"
        rc = json.loads(rc_path.read_text())
        rc["settings_proof_failure"] = "settings changed an agent outside the plan: dept-podcast"
        rc_path.write_text(json.dumps(rc))
        _result, checks = self.prove()
        self.assertFalse(checks[6]["ok"], checks[6]["detail"])
        chk = self.run_conv(self.root, "--check")
        self.assertIn("STATUS=work", self.status_line(chk.stdout), chk.stdout)
        proc = self.run_conv(self.root)
        # --apply may clear the recorded failure into history and finish; then
        # prove on the final state must pass. What it may never do is print
        # consolidated while prove still fails condition 6 on that state.
        result, checks = self.prove()
        if "STATUS=consolidated" in proc.stdout:
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(result["ok"], result["checks"])
            self.assertNotIn("settings_proof_failure", json.loads(rc_path.read_text()))
        else:
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse(checks[6]["ok"], checks[6]["detail"])
            self.assertIn("6 receipt finished", self.status_line(proc.stdout + proc.stderr))


class TwoWorkspaceLimit(Consolidated):
    """Two live workspaces naming two different cards of one agent: the app
    keeps one card per agent active, so one workspace ends inactive-headed.
    Prove always prints the count and the cases (read from what live
    workspaces name, so it survives the app switching one card off); the
    field changes no verdict by itself."""

    def _settled(self, name):
        self.box(name)
        b = self.evidence_board()
        self.apply()
        return b

    def test_none_prints_zero_in_text_and_json(self):
        self._settled("tw-none")
        result, checks = self.prove()
        self.assertTrue(result["ok"], result["checks"])
        self.assertEqual(result["two_workspace_cards"], [])
        self.assertEqual(result["board_gaps"]["two_workspace_cards"], [])
        out = self.run_conv(self.root, "--prove-consolidated").stdout
        self.assertIn("two-workspace-cards: 0", out)

    def test_two_cards_both_active_are_listed(self):
        b = self._settled("tw-both")
        b.put("companies", id="client-b", name="Client B", slug="client-b")
        b.ws("creative-media-b", "client-b", head="head-b-creative", group="creative-media", wid="ws-b-creative")
        b.card("head-b-creative", "ws-b-creative", "dept-creative-media", 1)
        result, checks = self.prove()
        self.assertFalse(checks[9]["ok"], checks[9]["detail"])  # duplicate already fails 9
        self.assertIn("two_workspace_cards=1", checks[9]["detail"])
        tw = result["two_workspace_cards"]
        self.assertEqual([a for a, _e in tw], ["dept-creative-media"])
        self.assertIn(["creative-media-b", "client-b", "head-b-creative", 1], tw[0][1])
        self.assertIn(["creative-media", "client-a", "head-agent-dept-creative-media", 1], tw[0][1])
        out = self.run_conv(self.root, "--prove-consolidated").stdout
        self.assertIn("two-workspace-cards: 1 dept-creative-media:", out)
        self.assertIn("creative-media-b [client-b] card=head-b-creative active=1", out)
        self.assertIn("creative-media [client-a] card=head-agent-dept-creative-media active=1", out)

    def test_one_card_already_switched_off_by_the_app_is_still_listed(self):
        b = self._settled("tw-off")
        b.put("companies", id="client-b", name="Client B", slug="client-b")
        b.ws("creative-media-b", "client-b", head="head-b-creative", group="creative-media", wid="ws-b-creative")
        b.card("head-b-creative", "ws-b-creative", "dept-creative-media", 1)
        app_roster_pass(b, self.live)  # the app keeps the first claiming card, switches this one off
        self.assertEqual(b.run("SELECT is_active FROM agents WHERE id='head-b-creative'"), [(0,)])
        result, checks = self.prove()
        self.assertFalse(checks[9]["ok"], checks[9]["detail"])  # inactive head already fails 9
        tw = result["two_workspace_cards"]
        self.assertEqual([a for a, _e in tw], ["dept-creative-media"])
        self.assertIn(["creative-media-b", "client-b", "head-b-creative", 0], tw[0][1])
        self.assertIn(["creative-media", "client-a", "head-agent-dept-creative-media", 1], tw[0][1])
        out = self.run_conv(self.root, "--prove-consolidated").stdout
        self.assertIn("two-workspace-cards: 1 dept-creative-media:", out)
        self.assertIn("creative-media-b [client-b] card=head-b-creative active=0", out)


FOREIGN = {"package.json": '{"name": "some-other-program"}', ".env.local": "PORT=3000\nDATABASE_PATH=./other.db\n",
           "ecosystem.config.cjs": "module.exports = {apps: [{name: 'some-other-program'}]}"}

class NoCommandCenter(Consolidated):
    """A box that TRULY has no Command Center passes; anything short of that proof fails as before."""

    install, holder = WhichDatabase.install, WhichDatabase.holder

    def bare(self, name):
        """A converted box where nothing says a Command Center is, or was, here."""
        self.box(name)
        self.home = self.root.parent
        shutil.rmtree(self.data)
        (self.root / "skills" / ".command-center-state").write_text(  # what the updater writes when it finds no checkout
            "state=absent\ndir=\nhead=\nbranch=\nchecked_utc=2026-12-22T00:00:00Z\n")
        self.record(commandCenterRoot=None)

    def record(self, **fields):
        path = self.root / "workspace" / ".workforce-build-state.json"
        state = {k: v for k, v in dict(json.loads(path.read_text()), **fields).items() if v is not None}
        path.write_text(json.dumps(state))

    def put(self, rel, text=""):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def assert_none(self):
        """Every reader says so: prove as text and JSON, --check, --apply."""
        proc = self.run_conv(self.root, "--prove-consolidated")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        for line in (r"5\. N/A command center clean: no Command Center on this box",
                     r"9\. N/A command center matches roster: no Command Center on this box",
                     r"command-center: none on this box \(looked at: \d+ app folders, .*",
                     r"two-workspace-cards: not applicable \(no Command Center on this box\)",
                     r"PROVE-CONSOLIDATED: PASS \(7/7; 2 not applicable\)"):
            self.assertRegex(proc.stdout, r"(?m)^%s" % line)
        result, checks = self.prove()
        self.assertEqual((checks[5]["ok"], checks[9]["ok"], result["ok"]), (None, None, True), "never counted as passed")
        self.assertEqual(result["not_applicable"], [5, 9, "two_workspace_cards"])
        self.assertEqual(result["command_center"]["case"], "none")
        for args, name in ((("--check",), "--check"), ((), "--apply"), (("--apply", "--phase", "catchup-retired"), "catch-up")):
            proc = self.run_conv(self.root, *args)
            line = self.status_line(proc.stdout)
            self.assertEqual(proc.returncode, 0, name + proc.stdout + proc.stderr)
            self.assertIn("STATUS=consolidated", line, name)
            self.assertIn("reason=no Command Center on this box", line, name)
        return result

    def assert_unproven(self, *reasons, board=None):
        """No reader may say there is none: 5 and 9 fail with the reason, and no run says consolidated."""
        result, checks = self.prove()
        self.assertEqual((checks[5]["ok"], checks[9]["ok"], result["ok"]), (False, False, False), result["command_center"])
        self.assertEqual((result["command_center"]["case"], result["not_applicable"]), ("unproven", []))
        for reason in reasons:
            self.assertIn(reason, checks[9]["detail"])
        out = self.run_conv(self.root, "--prove-consolidated")
        self.assertNotEqual(out.returncode, 0)
        self.assertRegex(out.stdout, r"(?m)^command-center: present but unproven: ")
        self.assertIn("STATUS=work", self.status_line(self.run_conv(self.root, "--check").stdout))

    def test_a_box_with_none_is_consolidated_and_looking_creates_nothing(self):
        self.bare("none")
        before = sorted(str(p) for p in self.home.rglob("*"))
        self.prove()
        self.assertEqual(sorted(str(p) for p in self.home.rglob("*")), before)
        self.assert_none()

    def test_a_foreign_app_folder_an_empty_file_and_a_failed_install_do_not_block_none(self):
        self.bare("foreign")
        for name, text in FOREIGN.items():
            self.put("projects/mission-control/" + name, text)
        self.put("projects/mission-control/other.db", "its own database")
        self.holder(self.home / "projects" / "mission-control")
        self.holder(self.put("site/.env.local", "PORT=3000\n").parent)  # a program with no package.json at all
        empty = self.put(".openclaw/data/mission-control.db")
        # interview-launch.py seeds the address with the identity; "failed" is an install that landed nothing
        self.record(commandCenterUrl="https://client-a.example", commandCenterStatus="failed",
                    commandCenterFailureReason="phase=1: npm install -g pm2 failed", commandCenterBranding=False)
        self.put(".pm2/dump.pm2", json.dumps([{"name": "some-other-program", "env": {"KEY": "pm2-env-value"}}]))
        self.put("Library/LaunchAgents/com.example.other.plist", "<plist/>")
        result = self.assert_none()
        self.assertEqual(result["command_center"]["empty"], [str(empty)])
        out = self.run_conv(self.root, "--prove-consolidated").stdout
        self.assertIn("0-byte file, not a database: %s" % empty, out)
        self.assertNotIn("pm2-env-value", out)

    def test_each_sign_of_a_command_center_fails_with_its_reason(self):
        self.bare("signs")
        plain = self.home.with_name("signs-plain")
        shutil.copytree(self.home, plain, symlinks=True)
        app = "projects/command-center/"
        locked = os.getuid() != 0  # root reads everything
        for name, plant, reason in (
                ("an app folder without a database", lambda: self.put(app + "package.json", '{"name": "mission-control"}'),
                 "an app folder is at %s (package.json)" % (self.home / app)),
                ("a checkout known by its remote only", lambda: self.put(
                    "command-center/.git/config", '[remote "origin"]\n\turl = https://example.test/x/blackceo-command-center.git\n'),
                 "(git remote)"),
                ("the app's settings in another program's folder", lambda: (
                    self.put(app + "package.json", FOREIGN["package.json"]), self.put(app + ".env.local", "MC_API_TOKEN=token-value\n")),
                 "(.env.local)"),
                ("a broken package.json", lambda: self.put(app + "package.json", "{"), "command-center could not be read"),
                ("a link to a drive that is not mounted", lambda: (
                    (self.home / "projects").mkdir(), (self.home / app[:-1]).symlink_to("/nowhere/command-center")),
                 "command-center could not be read (a link to something that is not there)"),
                ("a leftover database", lambda: self.put(".openclaw/data/mission-control.db", "left over"), "board unread"),
                ("a leftover database in the app's data folder", lambda: self.put(app + "data/mission-control.db", "left over"),
                 "a database file is left at"),
                ("a launchd service", lambda: self.put("Library/LaunchAgents/com.example.mission-control.plist"),
                 "com.example.mission-control.plist is the Command Center's"),
                ("a systemd service", lambda: self.put(".config/systemd/user/board.service", "WorkingDirectory=%h/command-center"),
                 "board.service is the Command Center's"),
                ("a pm2 app", lambda: self.put(".openclaw/.pm2/dump.pm2", json.dumps(
                    [{"name": "blackceo-command-center", "env": {"KEY": "pm2-env-value"}}])),
                 "pm2 lists the app blackceo-command-center"),
                ("a broken pm2 list", lambda: self.put(".pm2/dump.pm2", "null"), "pm2's list in"),
                ("the updater's marker", lambda: self.put(".openclaw/skills/.command-center-state", "state=dirty\ndir=/srv/cc\n"),
                 "the updater's marker says one is installed (state=dirty dir=/srv/cc)"),
                ("a broken marker", lambda: self.put(".openclaw/skills/.command-center-state", "x"), ".command-center-state could not be read"),
                ("a finished install in the build state", lambda: self.record(commandCenterStatus="done"),
                 "the build state says one is installed (commandCenterStatus)"),
                ("an install cut off half way", lambda: self.record(commandCenterStatus="building"), "(commandCenterStatus)"),
                ("one hosted on another machine", lambda: self.record(commandCenterHosting="remote"),
                 "the build state says one is hosted on another machine (commandCenterHosting)"),
                ("a folder without permission", lambda: self.put("projects/x").parent.chmod(0) if locked else self.record(
                    commandCenterStatus="done"), "ermission denied" if locked else "the build state"),
                ("a service folder without permission", lambda: self.put("Library/LaunchAgents/x").parent.chmod(0) if locked
                    else self.record(commandCenterStatus="done"), "LaunchAgents could not be read" if locked else "the build state")):
            with self.subTest(name):
                for d in ("projects", "Library/LaunchAgents"):
                    if (self.home / d).is_dir():
                        (self.home / d).chmod(0o755)
                shutil.rmtree(self.home)
                shutil.copytree(plain, self.home, symlinks=True)
                plant()
                self.assert_unproven(reason)
                self.assertNotIn("-value", self.run_conv(self.root, "--prove-consolidated", "--json").stdout, "a secret was printed")
        for d in ("projects", "Library/LaunchAgents"):
            if (self.home / d).is_dir():
                (self.home / d).chmod(0o755)

    def test_an_unreadable_database_and_two_unnamed_boards_still_fail_an_apply(self):
        self.bare("unreadable")
        db = self.put(".openclaw/data/mission-control.db", "SQLite format 3\0" + "\0" * 5000)
        self.assert_unproven("board unread")
        proc = self.run_conv(self.root)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", self.status_line(proc.stdout))
        self.assertIn("board unreadable", self.status_line(proc.stdout))
        db.unlink()
        self.install()  # the app without a database: the same two conditions, and the reason
        proc = self.run_conv(self.root)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", self.status_line(proc.stdout))
        line = self.status_line(proc.stdout)
        self.assertIn("5 command center clean", line)
        self.assertIn("9 command center matches roster", line)
        self.assertIn("an app folder is at", self.status_line(proc.stdout))
        one = self.evidence_board(self.home / "projects" / "command-center" / "mission-control.db")
        two = self.evidence_board(self.root / "workspace" / "mission-control.db")
        self.assert_unproven("nothing says which one the app opened", str(one.path), str(two.path))
        proc = self.run_conv(self.root)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("nothing says which one the app opened", self.status_line(proc.stdout))

    def test_a_running_app_and_an_environment_setting_are_signs(self):
        self.bare("running")
        app = self.install("elsewhere/cc")  # a folder no list knows, found through its process
        self.assert_none()
        self.holder(app)
        self.assert_unproven("works in the app folder %s (package.json)" % os.path.realpath(app))
        self.bare("env")
        for key in ("DATABASE_PATH", "DASHBOARD_DB_PATH", "CC_APP_DIR", "BLACKCEO_COMMAND_CENTER_ROOT"):
            result, checks = self.prove(**{key: str(self.home / "gone")})
            self.assertFalse(checks[9]["ok"], key)
            self.assertIn("%s names" % key, checks[9]["detail"])

    def test_a_lookup_that_cannot_run_is_unproven(self):
        self.bare("lookups")
        saved = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.addCleanup(os.environ.__setitem__, "HOME", saved)

        def case(**patch):
            conv.repair._OPEN_BOARDS.clear()
            old = {k: getattr(conv.repair, k) for k in patch}
            try:
                for k, v in patch.items():
                    setattr(conv.repair, k, v)
                board = conv._prove_board(conv.Box(self.root))
            finally:
                for k, v in old.items():
                    setattr(conv.repair, k, v)
            return board["case"], board["why"]

        def broken():
            raise OSError("no lsof here")
        self.assertEqual(case(), ("none", ""), "the control: the same box reads none when every lookup runs")
        self.assertEqual(case(_cwds=broken), ("unproven", "the process list could not be read"))
        self.assertEqual(case(_cwds=dict), ("unproven", "the process list could not be read"))  # an empty answer is no answer
        got = case(HERE=self.home / "a" / "b")
        self.assertEqual(got[0], "unproven")
        self.assertIn("resolve_db.py is missing", got[1])
        other = self.put("app/.env.local", "PORT=3000\n").parent  # what a container's own /app can look like
        self.assertEqual(case(CC_APP_CANDIDATES=(str(other),)), ("none", ""))
        self.put("app/ecosystem.config.cjs", "module.exports = {apps: [{name: 'blackceo-command-center'}]}")
        self.assertIn("(ecosystem.config.cjs)", case(CC_APP_CANDIDATES=(str(other),))[1])
        # a machine-wide service file is this box's when it points into it, or when HOME is the account's own
        units = self.tmp / "machine-units"
        units.mkdir()
        unit = units / "mission-control.service"
        unit.write_text("WorkingDirectory=/home/someone-else/board")
        self.assertEqual(case(_UNIT_DIRS=(str(units),))[0], "none", "a throwaway HOME saw the machine it runs on")
        with mock.patch("pwd.getpwuid", return_value=mock.Mock(pw_dir=str(self.home))):
            self.assertEqual(case(_UNIT_DIRS=(str(units),))[0], "unproven")
        unit.write_text("WorkingDirectory=%s/board" % os.path.realpath(self.home))
        self.assertEqual(case(_UNIT_DIRS=(str(units),))[0], "unproven")

    def test_conditions_3_and_6_still_fail_on_a_none_box(self):
        """No Command Center waives only 5 and 9: a missing archived folder
        (3) blocks every word, and a recorded settings failure (6) blocks
        the word unless the apply itself clears it -- then prove passes."""
        self.bare("none-gate3")
        self.apply()
        rc = json.loads((self.root / "workspace" / ".core-company-convert.receipt.json").read_text())
        row = next(r for r in rc["retired"] if r.get("done") and not r.get("restored") and r.get("archived_to"))
        folder = Path(row["archived_to"])
        self.assertTrue(folder.is_dir(), row)
        shutil.move(str(folder), str(self.root / "gone" / folder.name))
        _result, checks = self.prove()
        self.assertFalse(checks[3]["ok"], checks[3]["detail"])
        self.assertIsNone(checks[5]["ok"], checks[5])
        self.assertIsNone(checks[9]["ok"], checks[9])
        self.assertIn("STATUS=work", self.status_line(self.run_conv(self.root, "--check").stdout))
        for args in ((), ("--apply", "--phase", "retire"), ("--apply", "--phase", "catchup-retired")):
            proc = self.run_conv(self.root, *args)
            line = self.status_line(proc.stdout + proc.stderr)
            self.assertNotEqual(proc.returncode, 0, (args, proc.stdout))
            self.assertIn("STATUS=retire-pending", line, (args, line))
            self.assertIn("3 retired rows archived", line, (args, line))
        self.bare("none-gate6")
        rc_path = self.root / "workspace" / ".core-company-convert.receipt.json"
        rc = json.loads(rc_path.read_text())
        rc["settings_proof_failure"] = "settings changed an agent outside the plan: dept-podcast"
        rc_path.write_text(json.dumps(rc))
        _result, checks = self.prove()
        self.assertFalse(checks[6]["ok"], checks[6]["detail"])
        proc = self.run_conv(self.root)
        result, checks = self.prove()
        if "STATUS=consolidated" in proc.stdout:
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(result["ok"], result["checks"])
            self.assertNotIn("settings_proof_failure", json.loads(rc_path.read_text()))
        else:
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse(checks[6]["ok"], checks[6]["detail"])
            self.assertIn("6 receipt finished", self.status_line(proc.stdout + proc.stderr))

    def test_retire_phase_on_a_none_box(self):
        self.bare("none-retire")
        proc = self.run_conv(self.root, "--apply", "--phase", "retire")
        line = self.status_line(proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", line)
        self.assertIn("reason=no Command Center on this box", line)

    def test_the_places_and_names_are_the_ones_the_updater_uses(self):
        text = (REPO / "update-skills.sh").read_text(encoding="utf-8")
        walked = set(re.findall(r'"((?:\$HOME|/data|/opt|\$\{OC_(?:ROOT|CONFIG):-\$HOME/\.openclaw\})?(?:/[\w.-]+)*'
                                r'/(?:blackceo-command-center|command-center|mission-control)|/app)"', text))
        self.assertGreaterEqual(len(walked), 9, "the updater's folder lists moved: this test no longer reads them")
        self.assertEqual({re.sub(r"^\$(HOME|\{OC_(ROOT|CONFIG):-\$HOME)", "~", w).replace("}", "") for w in walked}
                         - set(repair.CC_APP_CANDIDATES), set(), "the updater walks a folder cc_presence does not look at")
        names = re.search(r'(?m)^\s*_CC_PM2_NAMES="([^"]+)"', text).group(1).split()
        self.assertEqual(set(names), set(repair._APP_NAMES))


class UpdaterSkip(Consolidated):
    """U26 updater round: the already-converted fast path proves first.

    On main the updater skipped the converter on marker+receipt alone, so
    a box whose board U26 must re-head (shape B: live workspaces headed by
    an inactive card) stayed wrong forever and was recorded consolidated.
    Head: the skip keeps only when --prove-consolidated passes; a fail
    runs the idempotent --apply and the recorded word comes from it."""

    def run_updater(self):
        src = (REPO / "update-skills.sh").read_text(encoding="utf-8").splitlines()

        def extract(name):
            hits = [i for i, l in enumerate(src) if re.match(r"^\s*%s\(\) \{" % re.escape(name), l)]
            self.assertTrue(hits, name + " not found verbatim in update-skills.sh")
            s = hits[0]
            indent = src[s][:len(src[s]) - len(src[s].lstrip())]
            e = next(j for j in range(s + 1, len(src)) if src[j] == indent + "}")
            return "\n".join(src[s:e + 1])

        lib = self.tmp / ("updater-lib-%s.sh" % self._testMethodName)
        body = "set -u\n_OC_CC_STATUS=''; _OC_CC_LIVE=''; _OC_CC_EXPECTED=''\n"
        for fn in ("_oc_bound_pin", "_registry_parity_ocjson", "_oc_root_dir",
                   "_oc_already_converted", "_oc_retired_sweep_due",
                   "_oc_retired_catchup_due", "_oc_catchup_pending_with_retired_marker",
                   "_oc_repair_due", "_oc_run_retired_catchup", "_oc_cc_field",
                   "oc_run_warn", "oc_convert_core_company"):
            body += extract(fn) + "\n"
        body += "_oc_proof_snapshot_before_convert() { return 0; }\n"
        body += "oc_convert_core_company convert\nprintf 'STATUS=%s\\n' \"$_OC_CC_STATUS\"\n"
        lib.write_text(body, encoding="utf-8")
        env = dict(os.environ)
        env.update({"HOME": str(self.root.parent),
                    "PATH": str(self.stub) + os.pathsep + env.get("PATH", ""),
                    "STUB_BOX": str(self.root), "STUB_JOBS": str(self.stub / "jobs.json"),
                    "SKILLS_DIR": str(REPO), "EXTRACTED_DIR": "", "ONBOARDING_DIR": "",
                    "LOG_FILE": str(self.tmp / "updater.log"),
                    "OPENCLAW_ROOT": str(self.root), "OC_ROOT": str(self.root),
                    "OC_CONFIG": str(self.root)})
        for key in ("MC_COMPANY_ID", "DATABASE_PATH", "DASHBOARD_DB_PATH", "CC_APP_DIR"):
            env.pop(key, None)
        return subprocess.run(["bash", str(lib)], capture_output=True, text=True,
                              timeout=600, env=env)

    def test_shape_b_box_is_reheaded_by_the_updater_then_fast_skips(self):
        self.box("upd-shapeb")
        b = self.evidence_board()
        _result, checks = self.prove()
        self.assertFalse(checks[9]["ok"], checks[9]["detail"])  # shape B: wrong heads, old receipt says done
        proc = self.run_updater()
        out = proc.stdout + proc.stderr
        self.assertNotIn("consolidation skipped", out, out)
        self.assertIn("STATUS=consolidated", out, out)
        self.assert_headed(b)
        _result, checks = self.prove()
        self.assertTrue(_result["ok"], _result["checks"])
        settled = b.dump()
        proc = self.run_updater()  # converged: prove passes, fast skip, no writes
        out = proc.stdout + proc.stderr
        self.assertIn("already consolidated", out, out)
        self.assertIn("STATUS=consolidated", out, out)
        self.assertEqual(b.dump(), settled)

    def test_unfixable_box_records_unfinished_not_consolidated(self):
        self.box("upd-unfixable")
        b = self.evidence_board()
        self.apply()
        rc = json.loads((self.root / "workspace" / ".core-company-convert.receipt.json").read_text())
        row = next(r for r in rc["retired"] if r.get("done") and not r.get("restored") and r.get("archived_to"))
        folder = Path(row["archived_to"])
        self.assertTrue(folder.is_dir(), row)
        shutil.move(str(folder), str(self.root / "gone" / folder.name))  # cond3 truly fails now
        proc = self.run_updater()
        out = proc.stdout + proc.stderr
        self.assertNotIn("consolidation skipped", out, out)
        self.assertIn("retire-pending", out, out)
        self.assertIn("3 retired rows archived", out, out)
        self.assertIn("STATUS=failed", out, out)  # recorded word: never consolidated

    def test_no_command_center_box_records_consolidated(self):
        self.box("upd-none")
        shutil.rmtree(self.data)
        (self.root / "skills" / ".command-center-state").write_text(
            "state=absent\ndir=\nhead=\nbranch=\nchecked_utc=2026-12-22T00:00:00Z\n")
        state_path = self.root / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state.pop("commandCenterRoot", None)
        state_path.write_text(json.dumps(state))
        proc = self.run_updater()
        out = proc.stdout + proc.stderr
        self.assertIn("already consolidated", out, out)
        self.assertIn("STATUS=consolidated", out, out)


class CronStoreStrict(unittest.TestCase):
    """Main's rule through _cron_inventory: an empty cron_jobs table is a
    readable store holding zero jobs. CLI jobs against it refuse by name;
    zero jobs on both sides read as zero with or without a
    full-visibility switch. The CLI list and the switch are faked; the
    store read is the real one over a real empty table."""

    def _inventory(self, cli_jobs, flagged):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "state" / "openclaw.sqlite"
            db.parent.mkdir(parents=True)
            con = sqlite3.connect(str(db))
            con.execute("CREATE TABLE cron_jobs (job_json TEXT, sort_order INTEGER)")
            con.commit(); con.close()
            with mock.patch.object(conv, "_cron_list",
                                   return_value=(list(cli_jobs), True)), \
                    mock.patch.object(conv, "_openclaw", return_value="stub"), \
                    mock.patch.object(conv, "_cron_full_visibility_flag",
                                      return_value="--all" if flagged else ""):
                return conv._cron_inventory(conv.Box(str(root)))

    def test_cli_jobs_against_empty_store_refuse_naming_the_job(self):
        _jobs, ok, why = self._inventory([{"id": "j1"}], flagged=True)
        self.assertFalse(ok, why)
        self.assertIn("j1", why)
        self.assertIn("only in the CLI list (store missing it)", why)

    def test_zero_jobs_on_both_sides_read_as_zero_with_switch(self):
        self.assertEqual(self._inventory([], flagged=True), ([], True, ""))

    def test_zero_jobs_on_both_sides_read_as_zero_without_switch(self):
        self.assertEqual(self._inventory([], flagged=False), ([], True, ""))


del Consolidated  # a base class, not a test case
if __name__ == "__main__":
    unittest.main(verbosity=2)
