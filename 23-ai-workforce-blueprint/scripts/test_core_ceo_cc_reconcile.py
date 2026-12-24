#!/usr/bin/env python3
"""Command Center reconcile after a fold (plan unit G, G1-G5).

    python3 -I test_core_ceo_cc_reconcile.py

Every fixture is a throwaway sqlite database in a temp dir; nothing here opens a
real box database. Each test fails on 538d95fb8 and passes with the fix.
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster = _load("g_roster", "core_roster.py")
repair = _load("g_repair", "core_ceo_repair.py")
conv = _load("g_conv", "core-company-convert.py")

LIVE = ["main", "remote-rescue", "dept-presentations", "dept-podcast", "dept-master-orchestrator",
        "dept-rescue-rangers", "dept-general-task"] + \
       sorted(str(d.get("agent") or "dept-%s" % k) for k, d in roster.department_table()["departments"].items()
              if k != "general")
CFG = {"agents": {"entries": {a: {"name": a} for a in LIVE}, "ownership": "explicit"},
       "bindings": [{"agentId": "main", "match": {"channel": "telegram"}}]}


def make_board(path, extra=""):
    db = sqlite3.connect(str(path))
    db.executescript("""
        CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT, company_id TEXT,
            head_agent_id TEXT, department_group TEXT, archived_at TEXT);
        CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT DEFAULT 'default', name TEXT,
            role TEXT, is_master INTEGER DEFAULT 0, openclaw_agent_id TEXT,
            is_active INTEGER DEFAULT 1);
        CREATE TABLE tasks (id TEXT PRIMARY KEY, workspace_id TEXT, title TEXT, status TEXT,
            assigned_agent_id TEXT, assignment_version INTEGER DEFAULT 0, archived_at TEXT,
            routing_wait_owner TEXT, next_routing_eligible_at TEXT, routing_reason TEXT,
            updated_at TEXT);
        CREATE TRIGGER tasks_assignment_revision AFTER UPDATE OF assigned_agent_id ON tasks
          WHEN NEW.assignment_version = OLD.assignment_version
            AND NEW.assigned_agent_id IS NOT OLD.assigned_agent_id
          BEGIN UPDATE tasks SET assignment_version = OLD.assignment_version + 1 WHERE id = NEW.id; END;
    """)
    db.executescript(extra)
    db.commit()
    db.close()
    return path


class BoardCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="G-cc-reconcile-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "mission-control.db"
        self.env = {k: os.environ.pop(k, None) for k in ("MC_COMPANY_ID", "CC_APP_DIR")}
        self.addCleanup(self._restore_env)
        for k in self.env:
            os.environ.pop(k, None)

    def _restore_env(self):
        for k, v in self.env.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def rows(self, sql, args=()):
        c = sqlite3.connect(str(self.db))
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()


class G1DeadBound(unittest.TestCase):
    def test_a_card_bound_to_a_retired_id_with_no_alias_ends_empty(self):
        tmp = Path(tempfile.mkdtemp(prefix="G1-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-x','X','x','co','','creative-media',NULL);
            INSERT INTO agents VALUES ('card-dead','ws-x','Dead','r',0,'dept-retired-ghost',1);
            INSERT INTO agents VALUES ('card-ok','ws-x','Live','r',0,'remote-rescue',1);
        """)
        res = repair.reconcile_cc(db, CFG, {"companyId": "co"}, receipt={"retired": [{"id": "dept-retired-ghost", "done": True}]})
        self.assertEqual(res["was"].get("card-dead"), "dept-retired-ghost")
        c = sqlite3.connect(str(db))
        got = dict(c.execute("SELECT id, openclaw_agent_id FROM agents").fetchall())
        c.close()
        self.assertEqual(got["card-dead"], "")       # unbound, NOT rebound to the head
        self.assertEqual(got["card-ok"], "remote-rescue")  # a live binding is untouched


class G2OpenTasks(unittest.TestCase):
    def _fixture(self, tmp, extra):
        return make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-creative-media','Creative','creative-media','co',
                'head-agent-dept-creative-media','creative-media',NULL);
            INSERT INTO workspaces VALUES ('ws-role','Role','role-card','co',NULL,NULL,NULL);
        """ + extra)

    def test_one_task_on_a_retired_card_moves_to_the_same_company_head(self):
        tmp = Path(tempfile.mkdtemp(prefix="G2a-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = self._fixture(tmp, """
            INSERT INTO agents VALUES ('head-agent-dept-creative-media','ws-creative-media','H','Head',0,'dept-creative-media',1);
            INSERT INTO agents VALUES ('card-old','ws-creative-media','Old','r',0,'dept-graphics',0);
            INSERT INTO tasks VALUES ('t1','ws-creative-media','x','review','card-old',0,NULL,NULL,NULL,NULL,NULL);
        """)
        res = repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self.assertEqual(res["tasks_moved"], [{"task": "t1", "from": "card-old", "to": "head-agent-dept-creative-media"}])
        c = sqlite3.connect(str(db))
        row = c.execute("SELECT assigned_agent_id, assignment_version FROM tasks WHERE id='t1'").fetchone()
        c.close()
        self.assertEqual(row[0], "head-agent-dept-creative-media")
        self.assertEqual(row[1], 1)  # bumped once, the way the table's trigger expects

    def test_a_two_company_fixture_never_crosses_companies(self):
        tmp = Path(tempfile.mkdtemp(prefix="G2b-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-a','A','creative-media','co-a','head-a','creative-media',NULL);
            INSERT INTO workspaces VALUES ('ws-b','B','creative-media','co-b','head-b','creative-media',NULL);
            INSERT INTO agents VALUES ('head-a','ws-a','HA','Head',0,'dept-creative-media',1);
            INSERT INTO agents VALUES ('head-b','ws-b','HB','Head',0,'dept-creative-media',1);
            INSERT INTO agents VALUES ('card-a','ws-a','OldA','r',0,'dept-graphics',0);
            INSERT INTO agents VALUES ('card-b','ws-b','OldB','r',0,'dept-graphics',0);
            INSERT INTO tasks VALUES ('ta','ws-a','x','review','card-a',0,NULL,NULL,NULL,NULL,NULL);
            INSERT INTO tasks VALUES ('tb','ws-b','x','review','card-b',0,NULL,NULL,NULL,NULL,NULL);
        """)
        saved = os.environ.get("MC_COMPANY_ID")
        os.environ["MC_COMPANY_ID"] = "co-a"   # tenant is co-a; co-b is reported, never changed
        self.addCleanup(lambda: os.environ.pop("MC_COMPANY_ID", None) if saved is None
                        else os.environ.__setitem__("MC_COMPANY_ID", saved))
        res = repair.reconcile_cc(db, CFG, {})
        self.assertEqual([m["task"] for m in res["tasks_moved"]], ["ta"])
        self.assertEqual(res["tasks_moved"][0]["to"], "head-a")
        c = sqlite3.connect(str(db))
        got = dict(c.execute("SELECT id, assigned_agent_id FROM tasks").fetchall())
        c.close()
        self.assertEqual(got, {"ta": "head-a", "tb": "card-b"})  # never crossed into co-b

    def test_a_da_agent_card_with_no_group_is_left_and_counted(self):
        tmp = Path(tempfile.mkdtemp(prefix="G2c-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = self._fixture(tmp, """
            INSERT INTO agents VALUES ('da-agent-role','ws-role','DA','da',0,NULL,0);
            INSERT INTO tasks VALUES ('tr','ws-role','x','review','da-agent-role',0,NULL,NULL,NULL,NULL,NULL);
        """)
        res = repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self.assertEqual(res["tasks_moved"], [])
        self.assertEqual(res["tasks_left"], 1)
        self.assertEqual(self.rows_task(db, "tr"), "da-agent-role")

    def rows_task(self, db, tid):
        c = sqlite3.connect(str(db))
        try:
            return c.execute("SELECT assigned_agent_id FROM tasks WHERE id=?", (tid,)).fetchone()[0]
        finally:
            c.close()


class G3Grouping(unittest.TestCase):
    def test_workspace_tech_gets_quality_reliability_and_custom_stays_empty(self):
        tmp = Path(tempfile.mkdtemp(prefix="G3-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-tech','Tech','tech','co',NULL,'',NULL);
            INSERT INTO workspaces VALUES ('ws-custom','Custom','my-team','co',NULL,'',NULL);
        """)
        state = {"companyId": "co", "customDepartments": [{"name": "My Team"}]}
        res = repair.reconcile_cc(db, CFG, state)
        c = sqlite3.connect(str(db))
        got = dict(c.execute("SELECT slug, department_group FROM workspaces").fetchall())
        c.close()
        self.assertEqual(got["tech"], "quality-reliability")
        self.assertEqual(got["my-team"], "")
        self.assertEqual(res["grouped"], 1)


class G4LegacyHeadAndStaleRefs(unittest.TestCase):
    def _ambiguous_fixture(self, tmp):
        """The 11-group ambiguous board (a client Mac 2:41 PM evidence): every group has
        its own head card bound to the live head id, AND a legacy specialty card (the head of
        that specialty's workspace, e.g. head-agent-audio for audio) still bound to the same
        live id: rank 1 answers twice."""
        lines = []
        for k, d in sorted(roster.department_table()["departments"].items()):
            if k == "general":
                continue
            aid = d.get("agent") or "dept-%s" % k
            spec = (d.get("specialties") or [k])[0]
            lines.append("INSERT INTO workspaces VALUES ('dept-%s','%s','%s','co','head-agent-dept-%s','%s',NULL);"
                         % (k, k, k, k, k))
            lines.append("INSERT INTO agents VALUES ('head-agent-dept-%s','dept-%s','H','Head',0,'%s',1);"
                         % (k, k, aid))
            # a legacy specialty workspace named by its own legacy head card, still bound to the live id
            lines.append("INSERT INTO workspaces VALUES ('%s','%s','%s','co','head-agent-%s','%s',NULL);"
                         % (spec, spec, spec, spec, k))
            lines.append("INSERT INTO agents VALUES ('head-agent-%s','%s','L','Head',0,'%s',0);"
                         % (spec, spec, aid))
        return make_board(tmp / "m.db", "\n".join(lines))

    def test_the_11_group_ambiguous_fixture_ends_empty_after_one_reconcile(self):
        tmp = Path(tempfile.mkdtemp(prefix="G4a-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = self._ambiguous_fixture(tmp)
        self.assertNotEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self.assertEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])

    def test_a_dead_bound_card_makes_the_walk_non_empty(self):
        tmp = Path(tempfile.mkdtemp(prefix="G4b-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-x','X','x','co',NULL,'creative-media',NULL);
            INSERT INTO agents VALUES ('card-dead','ws-x','Dead','r',0,'dept-audio',0);
            INSERT INTO tasks VALUES ('t-dead','ws-x','x','blocked','card-dead',0,NULL,NULL,NULL,NULL,NULL);
        """)
        stale = repair.cc_stale_refs(db, CFG, state={"companyId": "co"})
        self.assertEqual(stale["dead_bound"], [["co", "card-dead", "dept-audio"]])
        self.assertEqual(stale["tasks_on_dead_cards"], [["co", "t-dead", "card-dead"]])
        self.assertEqual(stale["live_id_on_two_cards"], [])
        # G4c: the converter's routing walk adds card:<id> and task:<id>
        box = conv.Box(tmp / ".openclaw")
        real = conv.repair.find_cc_db
        conv.repair.find_cc_db = lambda *a, **k: db
        try:
            os.environ.update(HOME=str(tmp), STUB_BOX=str(box.root), STUB_JOBS=str(tmp / "jobs.json"))
            (box.root / "workspace").mkdir(parents=True, exist_ok=True)
            (box.root / "openclaw.json").write_text(json.dumps(CFG), encoding="utf-8")
            gap = conv._routing_unresolved(box)
        finally:
            conv.repair.find_cc_db = real
        self.assertIn("card:card-dead", gap)
        self.assertIn("task:t-dead", gap)


class G4aHeadLink(unittest.TestCase):
    def test_a_retired_workspace_head_link_is_dropped_before_the_card_id(self):
        tmp = Path(tempfile.mkdtemp(prefix="G4a-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-a','A','audio','co','legacy-card','creative-media',NULL);
            INSERT INTO workspaces VALUES ('dept-creative-media','C','creative-media','co','head-agent-dept-creative-media','creative-media',NULL);
            INSERT INTO agents VALUES ('legacy-card','ws-a','L','Head',0,'dept-audio',0);
            INSERT INTO agents VALUES ('head-agent-dept-creative-media','dept-creative-media','H','Head',0,'dept-creative-media',1);
        """)
        res = repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self.assertEqual(res["was"].get("legacy-card"), "dept-audio")
        c = sqlite3.connect(str(db))
        got = c.execute("SELECT a.openclaw_agent_id, w.head_agent_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                        "WHERE a.id='legacy-card'").fetchone()
        c.close()
        self.assertEqual(got, ("", "head-agent-dept-creative-media"))  # U26: the link then goes to the live head
        self.assertEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])


class G6ArchivedHead(unittest.TestCase):
    """Dec 22: reconcile_cc picked ARCHIVED workspace 'anthology' (department_group
    marketing-growth, id sorts first) as the marketing-growth head: re-bound head-agent-anthology
    to dept-marketing-growth, unbound head-agent-marketing, and cleared head_agent_id on the five
    live marketing-growth workspaces (board_unresolved=5)."""

    LIVE_WS = ("marketing", "communications", "community-management", "paid-advertisement", "social-media")

    def _fixture(self, tmp, anthology_bound=False):
        cards = "'head-agent-anthology'" if anthology_bound else "NULL"
        lines = ["INSERT INTO workspaces VALUES ('anthology','Anthology','anthology','co',%s,'marketing-growth','2026-09-06');"
                 % cards]
        for slug in self.LIVE_WS:
            lines.append("INSERT INTO workspaces VALUES ('%s','%s','%s','co','head-agent-marketing','marketing-growth',NULL);"
                         % (slug, slug.title(), slug))
        lines.append("INSERT INTO agents VALUES ('head-agent-marketing','marketing','Marketing','Head',0,'dept-marketing-growth',1);")
        lines.append("INSERT INTO agents VALUES ('head-agent-anthology','anthology','Anthology','Head',0,%s,1);"
                     % ("'dept-marketing-growth'" if anthology_bound else "NULL"))
        return make_board(tmp / "m.db", "\n".join(lines))

    def _assert_kept(self, db):
        c = sqlite3.connect(str(db))
        bound = dict(c.execute("SELECT id, COALESCE(openclaw_agent_id,'') FROM agents WHERE id IN "
                               "('head-agent-marketing','head-agent-anthology')").fetchall())
        heads = dict(c.execute("SELECT slug, COALESCE(head_agent_id,'') FROM workspaces WHERE archived_at IS NULL "
                               "AND slug IN ('marketing','communications','community-management','paid-advertisement','social-media')").fetchall())
        arch = c.execute("SELECT archived_at, COALESCE(head_agent_id,'') FROM workspaces WHERE id='anthology'").fetchone()
        c.close()
        self.assertEqual(bound["head-agent-marketing"], "dept-marketing-growth")   # live head binding kept
        self.assertNotEqual(bound["head-agent-anthology"], "dept-marketing-growth")  # archived card never rebound
        for slug in self.LIVE_WS:
            self.assertEqual(heads[slug], "head-agent-marketing", slug)  # live workspaces keep their head
        self.assertEqual(arch[0], "2026-09-06")                        # archived row stays archived
        self.assertEqual(arch[1], "")                                  # and gets no head from the reconcile
        stale = repair.cc_stale_refs(db, CFG, state={"companyId": "co"})
        self.assertEqual(stale["tasks_on_dead_cards"], [])
        self.assertEqual(stale["dead_bound"], [])
        self.assertEqual(stale["live_id_on_two_cards"], [])
        self.assertEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])

    def test_archived_alias_workspace_is_never_the_head_and_live_bindings_survive(self):
        tmp = Path(tempfile.mkdtemp(prefix="G6a-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = self._fixture(tmp, anthology_bound=False)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self._assert_kept(db)

    def test_archived_card_bound_elsewhere_is_unbound_not_kept_as_head(self):
        tmp = Path(tempfile.mkdtemp(prefix="G6b-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = self._fixture(tmp, anthology_bound=True)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self._assert_kept(db)

    def test_a_live_group_workspace_with_no_prior_head_binding_still_gets_its_head_card(self):
        tmp = Path(tempfile.mkdtemp(prefix="G6c-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('dept-marketing-growth','Marketing & Growth','marketing-growth','co',NULL,'marketing-growth',NULL);
        """)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        c = sqlite3.connect(str(db))
        card = c.execute("SELECT id, workspace_id, openclaw_agent_id FROM agents WHERE lower(openclaw_agent_id)='dept-marketing-growth'").fetchall()
        head = c.execute("SELECT head_agent_id FROM workspaces WHERE id='dept-marketing-growth'").fetchone()
        c.close()
        self.assertEqual(card, [("head-agent-dept-marketing-growth", "dept-marketing-growth", "dept-marketing-growth")])
        self.assertEqual(head[0], "head-agent-dept-marketing-growth")
        self.assertEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])


class RollbackTasks(unittest.TestCase):
    def test_restore_cc_tasks_puts_the_moved_task_back_for_a_restored_agent(self):
        tmp = Path(tempfile.mkdtemp(prefix="G4roll-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-x','X','x','co',NULL,'creative-media',NULL);
            INSERT INTO agents VALUES ('card-old','ws-x','Old','r',0,'dept-audio',0);
            INSERT INTO tasks VALUES ('t1','ws-x','x','review','card-old',0,NULL,NULL,NULL,NULL,NULL);
        """)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        receipt = {"cc_tasks_moved": [{"task": "t1", "from": "card-old", "to": "head-agent-dept-creative-media"}]}
        real = conv.repair.find_cc_db
        conv.repair.find_cc_db = lambda *a, **k: db
        try:
            box = conv.Box(tmp / ".openclaw")
            n = conv._restore_cc_tasks(box, receipt, ["card-old"])
        finally:
            conv.repair.find_cc_db = real
        self.assertEqual(n, 1)
        c = sqlite3.connect(str(db))
        row = c.execute("SELECT assigned_agent_id, assignment_version FROM tasks WHERE id='t1'").fetchone()
        c.close()
        self.assertEqual(row[0], "card-old")
        self.assertEqual(receipt["cc_tasks_moved"], [])


class G5Tenant(unittest.TestCase):
    def test_a_second_companys_cards_are_byte_identical_after_a_reconcile(self):
        tmp = Path(tempfile.mkdtemp(prefix="G5-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = make_board(tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-a','A','a','co-a','','creative-media',NULL);
            INSERT INTO workspaces VALUES ('ws-b','B','b','co-b','','creative-media',NULL);
            INSERT INTO agents VALUES ('card-a','ws-a','A','r',0,'dept-retired-a',0);
            INSERT INTO agents VALUES ('card-b','ws-b','B','r',0,'dept-retired-b',0);
            INSERT INTO tasks VALUES ('t-b','ws-b','x','review','card-b',0,NULL,NULL,NULL,NULL,NULL);
        """)
        before = sqlite3.connect(str(db))
        snap = before.execute("SELECT id, workspace_id, openclaw_agent_id, is_active FROM agents WHERE id='card-b'").fetchall()
        snap += before.execute("SELECT * FROM tasks WHERE id='t-b'").fetchall()
        snap += before.execute("SELECT * FROM workspaces WHERE id='ws-b'").fetchall()
        before.close()
        res = repair.reconcile_cc(db, CFG, {"companyId": "co-a"})
        after = sqlite3.connect(str(db))
        got = after.execute("SELECT id, workspace_id, openclaw_agent_id, is_active FROM agents WHERE id='card-b'").fetchall()
        got += after.execute("SELECT * FROM tasks WHERE id='t-b'").fetchall()
        got += after.execute("SELECT * FROM workspaces WHERE id='ws-b'").fetchall()
        after.close()
        self.assertEqual(got, snap)
        self.assertEqual(res["tenant"], "co-a")


if __name__ == "__main__":
    unittest.main(verbosity=2)
