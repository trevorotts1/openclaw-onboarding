#!/usr/bin/env python3
"""Dec 22 U18: reconcile_cc routes stale tasks on no-group kept / custom-head cards.

    python3 -I tests/unit/dec22-u18-followup.test.py

A client board after the combined fix still held two open tasks on cards
whose workspace has no department_group:
  - da-agent-frontdoor-a on workspace frontdoor-a (the card of the KEPT front
    door dept-frontdoor-a, recorded in build-state keptAgents);
  - head-agent-custom-services on workspace custom-services (a custom head whose
    department name "Client Acquisition" the alias map folds into sales).
routing walk then refused retire-pending on task:<id> gaps.

  T1  kept front door: a stale task on the da-agent-<kept> alias moves to the
      live kept agent's active card; tasks_left=0 and cc_stale_refs is empty.
  T2  custom head: a stale task on head-agent-custom-services moves to the
      LIVE matching head's active card (dept-custom-services) before the alias
      map is consulted; control: with no live matching head the task resolves
      through department-aliases.json (client-acquisition -> sales ->
      sales-partnerships) to the live group head's active card; tasks_left=0.
  T3  controls: an alias-less no-group card stays in tasks_left; another-company
      card is untouched; an active bound card is untouched.
  T4  an inactive kept card is reactivated (is_active=1) the way _head_card_for
      does and the task lands on it.
  T5  the routing walk no longer lists task:<id> gaps for either stale task.
"""
from __future__ import annotations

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
REPO = HERE.parents[1]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


repair = _load("u18_repair", SCRIPTS / "core_ceo_repair.py")
conv = _load("u18_conv", SCRIPTS / "core-company-convert.py")

LIVE = ["main", "dept-frontdoor-a", "dept-custom-services", "dept-sales-partnerships"]
CFG = {"agents": {"entries": {a: {"name": a} for a in LIVE}, "ownership": "explicit"},
       "bindings": [{"agentId": "main", "match": {"channel": "telegram"}}]}

STATE = {
    "companyId": "co",
    "keptAgents": [{"id": "dept-frontdoor-a", "reason": "owner front door keep"}],
    "customDepartments": [{"slug": "custom-services", "name": "Client Acquisition"}],
}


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


def shape(tmp, kept_active=1, extra=""):
    """Combined shape: kept front door + custom head (alias-mapped) + live sales head."""
    inserts = [
        "INSERT INTO workspaces VALUES ('default','Default','default','co','head-agent-default','',NULL);",
        "INSERT INTO workspaces VALUES ('frontdoor-a','Front Door A','frontdoor-a','co',"
        "'da-agent-frontdoor-a','',NULL);",
        "INSERT INTO workspaces VALUES ('custom-services','Client Acquisition','custom-services','co',"
        "'head-agent-custom-services','',NULL);",
        "INSERT INTO workspaces VALUES ('dept-sales-partnerships','Sales & Partnerships','dept-sales-partnerships',"
        "'co','head-agent-dept-sales-partnerships','sales-partnerships',NULL);",
        "INSERT INTO workspaces VALUES ('ws-b','Default B','ws-b','co-b','','',NULL);",
        "INSERT INTO agents VALUES ('dept-frontdoor-a','default','Front Door A','Head',0,"
        "'dept-frontdoor-a',%d);" % kept_active,
        "INSERT INTO agents VALUES ('dept-custom-services','default','Custom Services','Head',0,"
        "'dept-custom-services',1);",
        "INSERT INTO agents VALUES ('da-agent-frontdoor-a','frontdoor-a','DA Exec','da',0,'',1);",
        "INSERT INTO agents VALUES ('head-agent-custom-services','custom-services','Custom Head','Head',0,'',1);",
        "INSERT INTO agents VALUES ('head-agent-dept-sales-partnerships','dept-sales-partnerships',"
        "'Sales Head','Head',0,'dept-sales-partnerships',1);",
        "INSERT INTO agents VALUES ('card-exec-b','ws-b','Exec B','Head',0,'dept-frontdoor-a',1);",
        "INSERT INTO agents VALUES ('card-other-b','ws-b','Old B','r',0,'',1);",
        "INSERT INTO tasks VALUES ('t-kept','frontdoor-a','Client report','review',"
        "'da-agent-frontdoor-a',0,NULL,NULL,NULL,NULL,NULL);",
        "INSERT INTO tasks VALUES ('t-custom','custom-services','Landing page','review',"
        "'head-agent-custom-services',0,NULL,NULL,NULL,NULL,NULL);",
        "INSERT INTO tasks VALUES ('t-other-b','ws-b','Other company','review','card-other-b',0,"
        "NULL,NULL,NULL,NULL,NULL);",
        "INSERT INTO tasks VALUES ('t-bound','dept-sales-partnerships','Already routed','review',"
        "'head-agent-dept-sales-partnerships',0,NULL,NULL,NULL,NULL,NULL);",
    ]
    return make_board(tmp / "mission-control.db", "\n".join(inserts) + "\n" + extra)


def rows(db, sql, args=()):
    c = sqlite3.connect(str(db))
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="u18-followup-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        saved = os.environ.pop("MC_COMPANY_ID", None)
        self.addCleanup(lambda: os.environ.pop("MC_COMPANY_ID", None) if saved is None
                        else os.environ.__setitem__("MC_COMPANY_ID", saved))

    def task(self, db, tid):
        return rows(db, "SELECT assigned_agent_id, assignment_version FROM tasks WHERE id=?", (tid,))[0]


class KeptFrontDoor(_Case):
    def test_t1_kept_front_door_task_moves_to_live_kept_card(self):
        db = shape(self.tmp)
        res = repair.reconcile_cc(db, CFG, STATE)
        self.assertIn({"task": "t-kept", "from": "da-agent-frontdoor-a", "to": "dept-frontdoor-a"},
                      res["tasks_moved"])
        self.assertEqual(self.task(db, "t-kept"), ("dept-frontdoor-a", 1))
        # tenant scope: co-b's card bound to the same live id never wins
        self.assertEqual(rows(db, "SELECT assigned_agent_id FROM tasks WHERE id='t-other-b'")[0][0], "card-other-b")
        # active bound card untouched
        self.assertEqual(self.task(db, "t-bound"), ("head-agent-dept-sales-partnerships", 0))
        self.assertNotIn("t-bound", [m["task"] for m in res["tasks_moved"]])

    def test_t4_inactive_kept_card_is_left_for_the_app_pass(self):
        # D2 (U26 fixer): no column of a kept front door's own card is ever
        # written by the converter. The task still lands on it; the app's own
        # roster pass (roster-reconcile.ts:268-286) reactivates the first card
        # claiming a live id, after which the stale check is clean.
        db = shape(self.tmp, kept_active=0)
        res = repair.reconcile_cc(db, CFG, STATE)
        self.assertIn({"task": "t-kept", "from": "da-agent-frontdoor-a", "to": "dept-frontdoor-a"},
                      res["tasks_moved"])
        self.assertEqual(rows(db, "SELECT is_active FROM agents WHERE id='dept-frontdoor-a'")[0][0], 0)
        stale = repair.cc_stale_refs(db, CFG, state=STATE)
        self.assertEqual([t[1] for t in stale["tasks_on_dead_cards"]], ["t-kept"])
        con = sqlite3.connect(str(db))  # the app pass's effect on this card
        with con:
            con.execute("UPDATE agents SET is_active=1 WHERE id='dept-frontdoor-a'")
        con.close()
        stale = repair.cc_stale_refs(db, CFG, state=STATE)
        self.assertEqual(stale["tasks_on_dead_cards"], [])


class CustomHead(_Case):
    def test_t2_custom_head_task_moves_to_live_matching_head_card(self):
        db = shape(self.tmp)
        res = repair.reconcile_cc(db, CFG, STATE)
        self.assertIn({"task": "t-custom", "from": "head-agent-custom-services",
                       "to": "dept-custom-services"}, res["tasks_moved"])
        self.assertEqual(self.task(db, "t-custom"), ("dept-custom-services", 1))

    def test_t2_control_no_live_matching_head_falls_back_to_alias_map_group_head(self):
        # control: with dept-custom-services absent from the live roster the alias
        # map still folds client-acquisition -> sales -> sales-partnerships
        cfg = json.loads(json.dumps(CFG))
        cfg["agents"]["entries"].pop("dept-custom-services")
        db = shape(self.tmp)
        res = repair.reconcile_cc(db, cfg, STATE)
        self.assertIn({"task": "t-custom", "from": "head-agent-custom-services",
                       "to": "head-agent-dept-sales-partnerships"}, res["tasks_moved"])
        self.assertEqual(self.task(db, "t-custom"), ("head-agent-dept-sales-partnerships", 1))


class CombinedShape(_Case):
    def test_t2b_stale_refs_zero_after_reconcile(self):
        db = shape(self.tmp)
        res = repair.reconcile_cc(db, CFG, STATE)
        self.assertEqual(res["tasks_left"], 0)
        self.assertEqual(len(res["tasks_moved"]), 2)
        stale = repair.cc_stale_refs(db, CFG, state=STATE)
        self.assertEqual(stale, {"dead_bound": [], "tasks_on_dead_cards": [], "live_id_on_two_cards": []})
        self.assertEqual(repair.board_unresolved(db, CFG, state=STATE), [])

    def test_t3_controls_no_alias_left_other_company_and_bound_untouched(self):
        extra = """
            INSERT INTO workspaces VALUES ('ws-role','Role','role-card','co',NULL,'',NULL);
            INSERT INTO agents VALUES ('da-agent-role','ws-role','DA Role','da',0,'',1);
            INSERT INTO tasks VALUES ('t-none','ws-role','No alias','review','da-agent-role',0,
                NULL,NULL,NULL,NULL,NULL);
        """
        db = shape(self.tmp, extra=extra)
        res = repair.reconcile_cc(db, CFG, STATE)
        self.assertEqual(res["tasks_left"], 1)
        self.assertEqual(rows(db, "SELECT assigned_agent_id FROM tasks WHERE id='t-none'")[0][0], "da-agent-role")
        self.assertEqual(rows(db, "SELECT assigned_agent_id FROM tasks WHERE id='t-other-b'")[0][0], "card-other-b")
        self.assertEqual(self.task(db, "t-bound"), ("head-agent-dept-sales-partnerships", 0))
        moved = {m["task"] for m in res["tasks_moved"]}
        self.assertEqual(moved, {"t-kept", "t-custom"})

    def test_t5_routing_walk_has_no_task_gaps_for_the_two_stale_tasks(self):
        db = shape(self.tmp)
        repair.reconcile_cc(db, CFG, STATE)
        box = conv.Box(self.tmp / ".openclaw")
        (box.root / "workspace").mkdir(parents=True, exist_ok=True)
        (box.root / "openclaw.json").write_text(json.dumps(CFG), encoding="utf-8")
        (box.root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(STATE), encoding="utf-8")
        real = conv.repair.find_cc_db
        conv.repair.find_cc_db = lambda *a, **k: db
        try:
            gap = conv._routing_unresolved(box)
        finally:
            conv.repair.find_cc_db = real
        self.assertEqual([g for g in gap if g.startswith("task:")], [])
        self.assertNotIn("card:da-agent-frontdoor-a", gap)
        self.assertNotIn("card:head-agent-custom-services", gap)


if __name__ == "__main__":
    unittest.main(verbosity=2)
