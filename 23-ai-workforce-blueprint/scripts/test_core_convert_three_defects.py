#!/usr/bin/env python3
"""Three converter defects found on a client Mac Mini canary (main 94bfe8afa).

    python3 -I test_core_convert_three_defects.py

D1  the CLI cron list showed 39 of the 65 jobs in the store: the inventory read
    "disagrees with the store (list incomplete)" and retire-pending never cleared.
D2  an older Command Center board has no workspaces.department_group: the routing
    walk raised "no such column" and the CEO row never reached a live agent.
D3  adding a head with no model key tripped "settings section changed: models"
    and stopped the run after 1 of 10 heads.
Each fixture fails on main 94bfe8afa and passes with the fix.
"""
import importlib.util
import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


repair = _load("td_repair", "core_ceo_repair.py")
conv = _load("td_conv", "core-company-convert.py")


def job(i):
    return {"id": "job-%03d" % i, "agentId": "main", "enabled": i % 5 != 0,
            "schedule": {"expr": "0 %d * * *" % (i % 24)}, "payload": {"message": "m%d" % i}}


class PaginatedCron(unittest.TestCase):
    def test_d1_short_cli_list_is_completed_from_the_store(self):
        tmp = Path(tempfile.mkdtemp(prefix="d1-"))
        root = tmp / ".openclaw"
        (root / "state").mkdir(parents=True)
        store = [job(i) for i in range(65)]
        con = sqlite3.connect(str(root / "state" / "openclaw.sqlite"))
        con.execute("create table cron_jobs (job_id text, sort_order int, job_json text)")
        con.executemany("insert into cron_jobs values (?,?,?)",
                        [(j["id"], n, json.dumps(j)) for n, j in enumerate(store)])
        con.commit(); con.close()
        shown = [j for j in store if j["enabled"]][:39]  # the CLI hides disabled jobs, no more pages
        (tmp / "shown.json").write_text(json.dumps({"jobs": shown, "hasMore": False}))
        exe = tmp / "bin" / "openclaw"
        exe.parent.mkdir()
        exe.write_text("#!%s\nimport sys\nif '--help' in sys.argv: print('Usage: cron list --json')\n"
                       "else: print(open(%r).read())\n" % (sys.executable, str(tmp / "shown.json")))
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = str(exe.parent) + os.pathsep + saved
        try:
            jobs, ok, why = conv._cron_inventory(conv.Box(root))
        finally:
            os.environ["PATH"] = saved
        self.assertTrue(ok, why)
        self.assertEqual(len(jobs), 65)


class LegacyBoard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="d2-"))
        self.db = self.tmp / "mission-control.db"
        con = sqlite3.connect(str(self.db))  # no department_group, no head_agent_id
        con.executescript("""
            CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE);
            CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT, name TEXT, role TEXT,
                is_master INTEGER DEFAULT 0, openclaw_agent_id TEXT);
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo');
            INSERT INTO agents VALUES ('a-ceo','ws-ceo','Boss','CEO',1,'main');
        """)
        con.commit(); con.close()
        self.cfg = {"agents": {"entries": {"main": {"name": "CEO / Master Orchestrator"}}}}

    def test_d2_ceo_row_resolves_on_the_older_schema(self):
        self.assertEqual(repair.board_unresolved(self.db, self.cfg), [])

    def test_d2_barrett_board_without_a_bound_ceo_row_is_unresolved_then_minted(self):
        con = sqlite3.connect(str(self.db))
        con.execute("DELETE FROM agents")  # Barrett: no agents row carries 'main', none is_master
        con.commit(); con.close()
        self.assertEqual(repair.board_unresolved(self.db, self.cfg), ["ceo"])
        repair.reconcile_cc(self.db, self.cfg, {})
        self.assertEqual(repair.board_unresolved(self.db, self.cfg), [])

    def test_d2_fixing_a_board_row_does_not_raise_on_the_older_schema(self):
        box = SimpleNamespace(root=self.tmp, st=lambda: {}, cfg=lambda: self.cfg)
        real = conv.repair.find_cc_db
        conv.repair.find_cc_db = lambda *a, **k: self.db
        try:
            conv._fix_board_link(box, {}, "ceo")
        finally:
            conv.repair.find_cc_db = real


    def test_d2_legacy_specialty_row_reaches_its_folded_head(self):
        con = sqlite3.connect(str(self.db))
        con.execute("INSERT INTO workspaces VALUES ('ws-eng','Engineering','engineering')")
        con.commit(); con.close()
        cfg = {"agents": {"entries": {"main": {}, "dept-technology-automation": {}}}}
        self.assertEqual(repair.board_unresolved(self.db, cfg), [])
        cfg["agents"]["entries"].pop("dept-technology-automation")
        self.assertEqual(repair.board_unresolved(self.db, cfg), ["engineering"])


class CeoRoutingWithoutBlock(unittest.TestCase):
    def test_routing_table_older_than_the_marker_block_is_rewritten_and_seen_when_stale(self):
        tmp = Path(tempfile.mkdtemp(prefix="rt-"))
        (tmp / "AGENTS.md").write_text('intro `graphics` stays\n| When | Route |\n|---|---|\n'
                                       '| "match this brand style" | `graphics` |\n')
        cfg = {"agents": {"entries": {"main": {"name": "CEO / Master Orchestrator", "workspace": str(tmp)}}}}
        self.assertEqual(repair.routing_text(cfg, dry=True), ["graphics"])  # the walk sees it as a gap
        self.assertEqual(repair.routing_text(cfg), ["graphics"])
        text = (tmp / "AGENTS.md").read_text()
        self.assertIn("| `Creative & Media` (graphics) |", text)
        self.assertIn("intro `graphics` stays", text)
        self.assertEqual(repair.routing_text(cfg, dry=True), [])


class MovedJobStore(unittest.TestCase):
    def test_d1_cli_edit_that_leaves_the_store_row_is_not_proven_and_not_written(self):
        tmp = Path(tempfile.mkdtemp(prefix="d1m-"))
        root = tmp / ".openclaw"
        (root / "state").mkdir(parents=True)
        j = dict(job(1), agentId="dept-funnels")
        con = sqlite3.connect(str(root / "state" / "openclaw.sqlite"))
        con.execute("create table cron_jobs (job_id text, sort_order int, agent_id text, job_json text)")
        con.execute("insert into cron_jobs values (?,?,?,?)", (j["id"], 0, "dept-funnels", json.dumps(j)))
        con.commit(); con.close()
        exe = tmp / "bin" / "openclaw"  # the edit succeeds but never touches the store row
        exe.parent.mkdir()
        exe.write_text("#!%s\nimport sys\nif '--help' in sys.argv: print('--agent')\n"
                       "else: print('{\"jobs\": [], \"hasMore\": false}')\n" % sys.executable)
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = str(exe.parent) + os.pathsep + saved
        try:
            ok, why, moved = conv._move_jobs(conv.Box(root), "dept-funnels", "dept-web")
        finally:
            os.environ["PATH"] = saved
        # dec19 cron fix: the gateway is the only writer. An edit it accepted but
        # that left the job on the old agent is NOT proven, and the store row is
        # never repointed behind the gateway's back.
        self.assertFalse(ok)
        self.assertIn("scheduled job", why)
        con = sqlite3.connect(str(root / "state" / "openclaw.sqlite"))
        self.assertEqual(con.execute("select agent_id from cron_jobs").fetchone()[0], "dept-funnels")
        con.close()


class ModelsProof(unittest.TestCase):
    BEFORE = {"models": {"providers": {"p": {"x": 1}}},
              "agents": {"entries": {"main": {"model": "m1"}, "dept-a": {"model": "m2"}}}}

    def after(self):
        a = json.loads(json.dumps(self.BEFORE))
        a["agents"]["entries"]["dept-creative-media"] = {"name": "Head Of Creative & Media"}  # no model key
        a["models"]["providers"]["q"] = {"y": 2}
        return a

    def test_d3_a_head_added_without_a_model_key_is_expected(self):
        ok, why = conv._prove_settings(self.BEFORE, self.after(), {"dept-creative-media"})
        self.assertTrue(ok, why)

    def test_d3_a_changed_model_on_an_existing_agent_still_fails(self):
        a = self.after()
        a["agents"]["entries"]["dept-a"]["model"] = "other"
        ok, why = conv._prove_settings(self.BEFORE, a, {"dept-creative-media", "dept-a"})
        self.assertFalse(ok)
        self.assertIn("models", why)

    def test_d3_a_changed_existing_models_value_still_fails(self):
        a = self.after()
        a["models"]["providers"]["p"]["x"] = 9
        ok, why = conv._prove_settings(self.BEFORE, a, {"dept-creative-media"})
        self.assertFalse(ok)
        self.assertIn("models", why)


if __name__ == "__main__":
    unittest.main()
