#!/usr/bin/env python3
"""Dec 22 U2: the CEO id is resolved from the box, never the literal "main".

    python3 -I tests/unit/dec22-u2-ceo-id-not-main.test.py

Boxes whose CEO is dept-master-orchestrator (no "main" agent at all) had cron
jobs owned by the literal "main" that no converter pass re-pointed, and a
Command Center CEO card bound to "main" left flagged as dead-bound.

  U2.1  _repoint_ceo_jobs: jobs whose agentId is the non-live CEO literal
        "main" (or the older "dept-ceo") are re-pointed to the live CEO via
        the converter's own _cron_repoint seam; never deleted, enabled bit
        kept, recorded as [{id, name, from, to}] on receipt["jobs_repointed"].
        A job owned by some OTHER non-live id is NOT touched here (control).
  U2.2  reconcile_cc: a master CEO card bound to the non-live "main" is
        re-pointed to the live CEO (not left dead-bound); a live CEO id on
        several cards ends on one card (the active/company-matching/master one)
        and the others are unbound (``was`` records it) so live_id_on_two_cards
        is empty; board_unresolved is empty. Never deletes a row, never crosses
        a company.
  U2.3  _routing_unresolved: the CEO row is answered by the live CEO card
        (card:dept-master-orchestrator gap is gone once the CEO card is bound
        to the resolved CEO), not by the literal CEO_ID.
  U2.4  prove_consolidated condition 4: a box whose 2 jobs run as the
        non-live "main" fails cond 4 before the converter runs; after one
        --apply they are re-pointed to the live CEO and cond 4 passes. Control:
        a job owned by another absent junk id is NOT re-pointed and cond 4
        still reports it.

Run: python3 -I tests/unit/dec22-u2-ceo-id-not-main.test.py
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
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster = _load("u2_roster", SCRIPTS / "core_roster.py")
repair = _load("u2_repair", SCRIPTS / "core_ceo_repair.py")
conv = _load("u2_conv", SCRIPTS / "core-company-convert.py")

# Boxes whose CEO is dept-master-orchestrator and where "main" is absent entirely.
CEO = "dept-master-orchestrator"
HEADS = sorted(str(d.get("agent") or "dept-%s" % k)
               for k, d in roster.department_table()["departments"].items())
ENTRIES = {h: {"name": "Head Of %s" % h} for h in HEADS}
ENTRIES[CEO] = {"name": roster.CEO_DISPLAY_NAME}
ENTRIES["dept-presentations"] = {"name": roster.KEPT_LABELS["dept-presentations"]}
ENTRIES["dept-podcast"] = {"name": roster.KEPT_LABELS["dept-podcast"]}
ENTRIES["dept-rescue-rangers"] = {"name": "Rescue Rangers"}
ENTRIES["dept-custom-a"] = {"name": "Custom Dept A"}
CFG = {"agents": {"entries": ENTRIES, "ownership": "explicit"},
       "bindings": [{"agentId": CEO, "match": {"channel": "telegram"}}]}


def _make_board(path, extra=""):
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
    """)
    db.executescript(extra)
    db.commit()
    db.close()
    return path


class _TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="u2-ceo-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


# ── U2.1: the job re-point pass ────────────────────────────────────────────
class JobRepoint(_TmpCase):
    def _box(self, cfg=None):
        root = self.tmp / ".openclaw"
        (root / "workspace").mkdir(parents=True, exist_ok=True)
        (root / "openclaw.json").write_text(json.dumps(cfg or CFG), encoding="utf-8")
        (root / "workspace" / ".workforce-build-state.json").write_text("{}")
        return conv.Box(root)

    def _run(self, box, jobs, repoint_seam=None):
        """Drive _repoint_ceo_jobs with _cron_inventory and _cron_repoint faked."""
        state = {"jobs": [dict(j) for j in jobs]}
        calls, enabled_calls = [], []

        def fake_inv(_box):
            return [dict(j) for j in state["jobs"]], True, ""

        def fake_repoint(job_id, head_id, _box=None, job=None, info=None):
            calls.append({"id": job_id, "head": head_id})
            if repoint_seam:
                return repoint_seam(job_id, head_id, state)
            for j in state["jobs"]:
                if j["id"] == job_id:
                    j["agentId"] = head_id
            return True, "edited"

        def fake_store(_box, job_id):
            return next((dict(j) for j in state["jobs"] if j["id"] == job_id), None)

        def fake_set_enabled(job_id, want, _box=None):
            enabled_calls.append((job_id, want))
            for j in state["jobs"]:
                if j["id"] == job_id:
                    j["enabled"] = want
            return True, "ok"

        with mock.patch.object(conv, "_cron_inventory", side_effect=fake_inv), \
                mock.patch.object(conv, "_cron_repoint", side_effect=fake_repoint), \
                mock.patch.object(conv, "_cron_store_job", side_effect=fake_store), \
                mock.patch.object(conv, "_cron_set_enabled", side_effect=fake_set_enabled):
            moved, failed = conv._repoint_ceo_jobs(box)
        return moved, failed, calls, enabled_calls, state["jobs"]

    def test_main_owned_jobs_are_repointed_to_the_live_ceo_and_kept_enabled_bit(self):
        box = self._box()
        jobs = [
            {"id": "j1", "name": "onboarding-resume", "agentId": "main", "enabled": False},
            {"id": "j2", "name": "notify", "agentId": "main", "enabled": True},
            {"id": "j3", "name": "healthy", "agentId": CEO, "enabled": True},
            {"id": "j4", "name": "old-ceo", "agentId": "dept-ceo", "enabled": False},
        ]
        moved, failed, calls, _en, after = self._run(box, jobs)
        self.assertEqual(failed, [])
        self.assertEqual({m["id"] for m in moved}, {"j1", "j2", "j4"})
        self.assertTrue(all(m["to"] == CEO for m in moved))
        self.assertEqual({m["from"] for m in moved}, {"main", "dept-ceo"})
        self.assertEqual(len(after), 4, "never deleted")
        by = {j["id"]: j for j in after}
        self.assertEqual(by["j1"]["agentId"], CEO)
        self.assertFalse(by["j1"]["enabled"], "disabled stays disabled")
        self.assertTrue(by["j2"]["enabled"], "enabled stays enabled")
        self.assertEqual(by["j3"]["agentId"], CEO, "a healthy job is not touched")
        self.assertEqual(by["j4"]["agentId"], CEO)
        self.assertEqual({c["id"] for c in calls}, {"j1", "j2", "j4"})

    def test_a_job_on_another_absent_id_is_not_touched(self):
        box = self._box()
        jobs = [
            {"id": "j1", "name": "main job", "agentId": "main", "enabled": False},
            {"id": "jx", "name": "junk job", "agentId": "dept-some-junk", "enabled": True},
        ]
        moved, failed, calls, _en, after = self._run(box, jobs)
        self.assertEqual([m["id"] for m in moved], ["j1"])
        self.assertEqual(failed, [])
        by = {j["id"]: j for j in after}
        self.assertEqual(by["jx"]["agentId"], "dept-some-junk", "another absent id is left alone")
        self.assertEqual([c["id"] for c in calls], ["j1"])

    def test_no_live_ceo_means_no_repoint(self):
        # the box has no CEO id live at all: nothing is re-pointed to a dead id
        cfg = {"agents": {"entries": {"dept-general-task": {"name": "General"}}, "ownership": "explicit"},
               "bindings": []}
        box = self._box(cfg)
        jobs = [{"id": "j1", "name": "main job", "agentId": "main", "enabled": True}]
        # resolve_ceo_id would fall back to "main", which is NOT live -> no repoint target
        moved, failed, calls, _en, after = self._run(box, jobs)
        self.assertEqual(moved, [])
        self.assertEqual(calls, [])

    def test_idempotent_second_pass_finds_nothing(self):
        box = self._box()
        jobs = [{"id": "j1", "name": "main job", "agentId": "main", "enabled": False}]
        moved, _failed, _calls, _en, after = self._run(box, jobs)
        self.assertEqual(len(moved), 1)
        moved2, failed2, calls2, _en2, _after2 = self._run(box, after)
        self.assertEqual(moved2, [])
        self.assertEqual(failed2, [])
        self.assertEqual(calls2, [])

    def test_a_refused_repoint_is_reported_not_fatal(self):
        box = self._box()
        jobs = [{"id": "j1", "name": "main job", "agentId": "main", "enabled": False},
                {"id": "j2", "name": "second", "agentId": "main", "enabled": False}]

        def refuse(job_id, head_id, state):
            if job_id == "j1":
                return False, "gateway said no"
            for j in state["jobs"]:
                if j["id"] == job_id:
                    j["agentId"] = head_id
            return True, "edited"

        moved, failed, _calls, _en, _after = self._run(box, jobs, repoint_seam=refuse)
        self.assertEqual([m["id"] for m in moved], ["j2"], "the other job is still tried")
        self.assertEqual([f["id"] for f in failed], ["j1"])
        self.assertIn("gateway said no", failed[0]["error"])

    def test_enabled_bit_is_reapplied_when_the_move_flipped_it(self):
        box = self._box()
        jobs = [{"id": "j1", "name": "main job", "agentId": "main", "enabled": True}]

        def flip(job_id, head_id, state):
            for j in state["jobs"]:
                if j["id"] == job_id:
                    j["agentId"] = head_id
                    j["enabled"] = False  # the build flipped it on edit
            return True, "edited"

        moved, failed, _calls, enabled_calls, after = self._run(box, jobs, repoint_seam=flip)
        self.assertEqual(len(moved), 1)
        self.assertEqual(failed, [])
        self.assertEqual(enabled_calls, [("j1", True)], "H4: the before enabled bit is re-applied")
        self.assertTrue(after[0]["enabled"])

    def test_a_job_inheriting_the_legacy_main_default_is_a_ceo_job(self):
        # no agentId field and no session key on a box whose default agent is the old main:
        # _job_runs_as falls to the default; the literal main is still the CEO literal
        box = self._box()
        jobs = [{"id": "j1", "name": "agentless", "enabled": False}]
        with mock.patch.object(conv, "_box_default_agent", return_value="main"):
            moved, failed, _calls, _en, after = self._run(box, jobs)
        self.assertEqual([m["id"] for m in moved], ["j1"])
        self.assertEqual(failed, [])
        self.assertEqual(after[0]["agentId"], CEO)

    def test_a_full_rollback_repoints_jobs_back_to_their_recorded_owner(self):
        # the receipt keeps jobs_repointed for rollback; do_rollback puts each job
        # back on the owner it recorded and clears the list (full rollback only).
        root = self.tmp / ".openclaw"
        (root / "workspace").mkdir(parents=True, exist_ok=True)
        (root / "openclaw.json").write_text(json.dumps(CFG), encoding="utf-8")
        receipt = {"retired": [], "added": [],
                   "jobs_repointed": [{"id": "j1", "name": "xm", "from": "main", "to": CEO}]}
        rc_path = root / "workspace" / ".core-company-convert.receipt.json"
        rc_path.write_text(json.dumps(receipt), encoding="utf-8")
        box = conv.Box(root)
        calls = []

        def fake_repoint(job_id, head_id, _box=None, job=None, info=None):
            calls.append((job_id, head_id))
            return True, "edited"

        saved = (conv._prove_rollback, conv._plan_for, conv.consolidated_now, conv._state_update,
                 conv._restore_cc_tasks, conv._openclaw)
        try:
            conv._prove_rollback = lambda _b, _r, _only=None: (True, "ok")
            conv._plan_for = lambda _b: {}
            conv.consolidated_now = lambda _b, _plan: False
            conv._state_update = lambda _b, _fn: True
            conv._restore_cc_tasks = lambda _b, _r, _ids: 0
            conv._openclaw = lambda: "openclaw"
            with mock.patch.object(conv, "_cron_repoint", side_effect=fake_repoint):
                conv.do_rollback(box)
        finally:
            (conv._prove_rollback, conv._plan_for, conv.consolidated_now, conv._state_update,
             conv._restore_cc_tasks, conv._openclaw) = saved
        self.assertEqual(calls, [("j1", "main")])
        after = json.loads(rc_path.read_text())
        self.assertNotIn("jobs_repointed", after)
        self.assertTrue(after.get("rolledBackAt"))

    def test_an_only_rollback_leaves_jobs_repointed_alone(self):
        root = self.tmp / ".openclaw"
        (root / "workspace").mkdir(parents=True, exist_ok=True)
        (root / "openclaw.json").write_text(json.dumps(CFG), encoding="utf-8")
        receipt = {"retired": [], "added": [],
                   "jobs_repointed": [{"id": "j1", "name": "xm", "from": "main", "to": CEO}]}
        rc_path = root / "workspace" / ".core-company-convert.receipt.json"
        rc_path.write_text(json.dumps(receipt), encoding="utf-8")
        box = conv.Box(root)
        calls = []

        def fake_repoint(job_id, head_id, _box=None, job=None, info=None):
            calls.append((job_id, head_id))
            return True, "edited"

        saved = (conv._prove_rollback, conv._plan_for, conv.consolidated_now, conv._state_update,
                 conv._restore_cc_tasks, conv._openclaw)
        try:
            conv._prove_rollback = lambda _b, _r, _only=None: (True, "ok")
            conv._plan_for = lambda _b: {}
            conv.consolidated_now = lambda _b, _plan: False
            conv._state_update = lambda _b, _fn: True
            conv._restore_cc_tasks = lambda _b, _r, _ids: 0
            conv._openclaw = lambda: "openclaw"
            with mock.patch.object(conv, "_cron_repoint", side_effect=fake_repoint):
                conv.do_rollback(box, only="dept-video")
        finally:
            (conv._prove_rollback, conv._plan_for, conv.consolidated_now, conv._state_update,
             conv._restore_cc_tasks, conv._openclaw) = saved
        self.assertEqual(calls, [], "--only does not undo CEO job re-points")
        self.assertIn("jobs_repointed", json.loads(rc_path.read_text()))


# ── U2.2: the CEO card in reconcile_cc ─────────────────────────────────────
class CeoCard(_TmpCase):
    def test_master_card_bound_to_non_live_main_is_repointed_to_the_live_ceo(self):
        # Shape A: the master CEO card is bound to the non-live "main" and a
        # second card already carries the live CEO id -> re-point the master card and
        # leave ONE card per live id (live_id_on_two_cards empty), nothing dead-bound.
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-cm','Creative','creative-media','co','card-cm','creative-media',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co','card-gen','general',NULL);
            INSERT INTO agents VALUES ('dept-master-orchestrator','ws-ceo','CEO / Master Orchestrator',
                'CEO',1,'main',1);
            INSERT INTO agents VALUES ('4b2b69cdbf91bfb8','ws-cm','Creative Dup','r',0,'dept-master-orchestrator',0);
            INSERT INTO agents VALUES ('card-cm','ws-cm','Creative Head','Head',0,'dept-creative-media',1);
            INSERT INTO agents VALUES ('card-gen','ws-gen','General','Head',0,'dept-general-task',1);
        """)
        stale_before = repair.cc_stale_refs(db, CFG, state={"companyId": "co"})
        self.assertEqual(stale_before["dead_bound"], [["co", "dept-master-orchestrator", "main"]])
        res = repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self.assertEqual(res["was"].get("dept-master-orchestrator"), "main")
        con = sqlite3.connect(str(db))
        bound = dict(con.execute("SELECT id, openclaw_agent_id FROM agents").fetchall())
        con.close()
        self.assertEqual(bound["dept-master-orchestrator"], CEO)
        self.assertEqual(sum(1 for v in bound.values() if v == CEO), 1, bound)
        stale = repair.cc_stale_refs(db, CFG, state={"companyId": "co"})
        self.assertEqual(stale["dead_bound"], [])
        self.assertEqual(stale["live_id_on_two_cards"], [])
        self.assertEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])

    def test_master_card_bound_to_non_live_main_with_no_other_ceo_card_ends_bound(self):
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co','','general',NULL);
            INSERT INTO agents VALUES ('dept-master-orchestrator','ws-ceo','CEO / Master Orchestrator',
                'CEO',1,'main',1);
            INSERT INTO agents VALUES ('card-gen','ws-gen','General','Head',0,'dept-general-task',1);
        """)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        con = sqlite3.connect(str(db))
        bound = dict(con.execute("SELECT id, openclaw_agent_id FROM agents").fetchall())
        con.close()
        self.assertEqual(bound["dept-master-orchestrator"], CEO)
        stale = repair.cc_stale_refs(db, CFG, state={"companyId": "co"})
        self.assertEqual(stale["dead_bound"], [])
        self.assertEqual(stale["live_id_on_two_cards"], [])
        self.assertEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])

    def test_live_ceo_id_on_three_cards_ends_on_one_card(self):
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-cm','Creative','creative-media','co','','creative-media',NULL);
            INSERT INTO workspaces VALUES ('ws-cm2','Creative old','creative-media-old','co','','creative-media',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co','','general',NULL);
            INSERT INTO agents VALUES ('4b2b69cdbf91bfb8','ws-cm','Creative','r',0,'dept-master-orchestrator',1);
            INSERT INTO agents VALUES ('82ff4b30f1ad429b','ws-cm2','Old','r',0,'dept-master-orchestrator',0);
            INSERT INTO agents VALUES ('dept-master-orchestrator','ws-ceo','CEO','CEO',0,
                'dept-master-orchestrator',0);
            INSERT INTO agents VALUES ('card-gen','ws-gen','General','Head',1,'dept-general-task',1);
            INSERT INTO agents VALUES ('card-cm','ws-cm','Creative','Head',0,'dept-creative-media',1);
        """)
        stale_before = repair.cc_stale_refs(db, CFG, state={"companyId": "co"})
        self.assertEqual(len(stale_before["live_id_on_two_cards"]), 1)
        self.assertEqual(len(stale_before["live_id_on_two_cards"][0][2]), 3)
        res = repair.reconcile_cc(db, CFG, {"companyId": "co"})
        con = sqlite3.connect(str(db))
        bound = {r[0]: r[1] for r in con.execute("SELECT id, openclaw_agent_id FROM agents").fetchall()}
        con.close()
        self.assertEqual(bound["4b2b69cdbf91bfb8"], CEO, "the active card keeps the id")
        self.assertEqual(bound["82ff4b30f1ad429b"], "")
        self.assertEqual(bound["dept-master-orchestrator"], "")
        self.assertEqual(res["was"].get("82ff4b30f1ad429b"), CEO)
        self.assertEqual(res["was"].get("dept-master-orchestrator"), CEO)
        stale = repair.cc_stale_refs(db, CFG, state={"companyId": "co"})
        self.assertEqual(stale["dead_bound"], [])
        self.assertEqual(stale["live_id_on_two_cards"], [])
        self.assertEqual(repair.board_unresolved(db, CFG, state={"companyId": "co"}), [])

    def test_a_dead_bound_ceo_duplicate_on_a_second_company_is_never_touched(self):
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co-a','','',NULL);
            INSERT INTO workspaces VALUES ('ws-ceo2','CEO','ceo','co-b','','',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co-a','','general',NULL);
            INSERT INTO workspaces VALUES ('ws-gen2','General','general-task','co-b','','general',NULL);
            INSERT INTO agents VALUES ('a-ceo','ws-ceo','CEO','CEO',1,'main',1);
            INSERT INTO agents VALUES ('b-ceo','ws-ceo2','CEO','CEO',1,'main',1);
            INSERT INTO agents VALUES ('a-gen','ws-gen','G','Head',0,'dept-general-task',1);
            INSERT INTO agents VALUES ('b-gen','ws-gen2','G','Head',0,'dept-general-task',1);
        """)
        repair.reconcile_cc(db, CFG, {"companyId": "co-a"})
        con = sqlite3.connect(str(db))
        got = dict(con.execute("SELECT id, openclaw_agent_id FROM agents WHERE id IN ('a-ceo','b-ceo')").fetchall())
        con.close()
        self.assertEqual(got["a-ceo"], CEO)
        self.assertEqual(got["b-ceo"], "main", "another company's card is byte-identical")

    def test_reconcile_once_is_idempotent(self):
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-nex','Nexora','nexora','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co','','general',NULL);
            INSERT INTO agents VALUES ('4b2b69cdbf91bfb8','ws-nex','Nexora','r',0,'dept-master-orchestrator',1);
            INSERT INTO agents VALUES ('dept-master-orchestrator','ws-ceo','CEO','CEO',1,'main',1);
            INSERT INTO agents VALUES ('card-gen','ws-gen','General','Head',1,'dept-general-task',1);
        """)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        res2 = repair.reconcile_cc(db, CFG, {"companyId": "co"})
        self.assertEqual(res2["rebound"], 0)
        self.assertEqual(res2["ceo_card"], 0)
        self.assertEqual(res2["was"], {})
        self.assertEqual(repair.cc_stale_refs(db, CFG, state={"companyId": "co"})["dead_bound"], [])


# ── U2.3: the routing walk ceases to flag the CEO row ─────────────────────
class RoutingWalk(_TmpCase):
    def _walk(self, db, cfg=None):
        root = self.tmp / ".openclaw"
        (root / "workspace").mkdir(parents=True, exist_ok=True)
        (root / "openclaw.json").write_text(json.dumps(cfg or CFG), encoding="utf-8")
        (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps({"companyId": "co"}))
        box = conv.Box(root)
        real = conv.repair.find_cc_db
        conv.repair.find_cc_db = lambda *a, **k: db
        try:
            return conv._routing_unresolved(box)
        finally:
            conv.repair.find_cc_db = real

    def test_the_ceo_card_gap_clears_after_the_reconcile_binds_it_to_the_live_ceo(self):
        # The only CEO card is the master card bound to the non-live "main" -> the walk
        # reports board:ceo (the ceo row answers no live agent) and the dead-bound card.
        # After the reconcile the CEO card is bound to the resolved CEO: no CEO gap, and
        # the walk is empty.
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co','card-gen','general',NULL);
            INSERT INTO agents VALUES ('dept-master-orchestrator','ws-ceo','CEO / Master Orchestrator',
                'CEO',1,'main',1);
            INSERT INTO agents VALUES ('card-gen','ws-gen','General','Head',0,'dept-general-task',1);
        """)
        gap_before = self._walk(db)
        self.assertIn("board:ceo", gap_before)
        self.assertIn("card:dept-master-orchestrator", gap_before)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        gap_after = self._walk(db)
        self.assertEqual(gap_after, [])

    def test_a_master_card_bound_to_the_wrong_id_clears_too(self):
        # Shape B: master card bound to non-live "main" plus a second card on
        # the live CEO id -> the walk reports the dead-bound card; the reconcile leaves
        # one card on the live CEO and the walk has no CEO gap at all.
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-cm','Creative','creative-media','co','card-cm','creative-media',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co','card-gen','general',NULL);
            INSERT INTO agents VALUES ('dept-master-orchestrator','ws-ceo','CEO / Master Orchestrator',
                'CEO',1,'main',1);
            INSERT INTO agents VALUES ('4b2b69cdbf91bfb8','ws-cm','Creative Dup','r',0,'dept-master-orchestrator',0);
            INSERT INTO agents VALUES ('card-cm','ws-cm','Creative Head','Head',0,'dept-creative-media',1);
            INSERT INTO agents VALUES ('card-gen','ws-gen','General','Head',0,'dept-general-task',1);
        """)
        gap_before = self._walk(db)
        self.assertIn("card:dept-master-orchestrator", gap_before)
        repair.reconcile_cc(db, CFG, {"companyId": "co"})
        gap_after = self._walk(db)
        self.assertEqual([g for g in gap_after if g.startswith(("board:", "card:"))], [])

    def test_the_ceo_check_is_the_resolved_id_never_the_literal_main(self):
        # a board whose CEO card is bound to the live resolved CEO is unanswered for no
        # reason, even though no "main" exists and the module global CEO_ID is still the
        # literal "main" (the walk ran without main()'s _bind_ceo).
        db = _make_board(self.tmp / "m.db", """
            INSERT INTO workspaces VALUES ('ws-ceo','CEO','ceo','co','','',NULL);
            INSERT INTO workspaces VALUES ('ws-gen','General','general-task','co','','general',NULL);
            INSERT INTO agents VALUES ('dept-master-orchestrator','ws-ceo','CEO / Master Orchestrator',
                'CEO',1,'dept-master-orchestrator',1);
            INSERT INTO agents VALUES ('card-gen','ws-gen','General','Head',0,'dept-general-task',1);
        """)
        with mock.patch.object(conv, "CEO_ID", "main"):
            gap = self._walk(db)
        self.assertNotIn("board:ceo", gap)
        self.assertNotIn("card:dept-master-orchestrator", gap)


# ── U2.4: prove_consolidated condition 4, end to end ──────────────────────
class Cond4EndToEnd(_TmpCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(SCRIPTS))
        from test_wfc_core09_convert import build_tree
        from test_canary_convert_finish import STUB
        from test_r1_retired_folders import make_agent_folder
        cls._build_tree = staticmethod(build_tree)
        cls._make_agent_folder = staticmethod(make_agent_folder)
        cls.tmp = Path(tempfile.mkdtemp(prefix="u2-cond4-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _no_main_box(self, name):
        """A clean client-shaped box whose CEO is dept-master-orchestrator (no main)."""
        import subprocess
        dst = self.tmp / name / ".openclaw"
        write_json = lambda p, v: (p.parent.mkdir(parents=True, exist_ok=True),
                                   p.write_text(json.dumps(v, indent=2), encoding="utf-8"))
        write_json(self.stub / "jobs.json", [])
        shutil.copytree(self.base, dst)
        cfg = json.loads((dst / "openclaw.json").read_text())
        entries = cfg["agents"]["entries"]
        main = entries.pop("main")
        main.update({"name": "", "default": False})
        entries["dept-master-orchestrator"] = main
        for b in cfg.get("bindings") or []:
            if b.get("agentId") == "main":
                b["agentId"] = "dept-master-orchestrator"
        # drop the 11 specialty heads + buzz/zebra so the box is a clean client shape
        keep = {"dept-master-orchestrator", "dept-general-task", "dept-rescue-rangers",
                "dept-presentations", "dept-podcast"}
        for aid in list(entries):
            if aid.startswith("dept-") and aid not in keep:
                entries.pop(aid)
        cfg["bindings"] = [b for b in cfg.get("bindings") or [] if b.get("agentId") in entries]
        (dst / "openclaw.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        from test_core_ceo_routing import make_cc_db  # lazy: routing imports build_tree from core09
        make_cc_db(dst)  # the board a real box carries (prove 5/9)
        return dst

    def _run(self, root, *extra):
        import subprocess
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE", "STUB_FAIL_DELETE",
                    "STUB_FAIL_LOG"):
            env.pop(key, None)
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "core-company-convert.py"),
                               "--root", str(root)] + list(extra),
                              capture_output=True, text=True, timeout=600, env=env)

    def test_two_main_jobs_are_repointed_by_the_converter_and_cond_4_passes(self):
        root = self._no_main_box("u2-main-jobs")
        # two jobs run as the non-live literal "main"
        (self.stub / "jobs.json").write_text(json.dumps([
            {"id": "j-main-1", "name": "onboarding-resume", "agentId": "main", "enabled": False},
            {"id": "j-main-2", "name": "notify", "agentId": "main", "enabled": False},
        ], indent=2), encoding="utf-8")
        self.assertEqual(
            roster.resolve_ceo_id(json.loads((root / "openclaw.json").read_text())),
            "dept-master-orchestrator")
        proc = self._run(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        jobs = json.loads((self.stub / "jobs.json").read_text())
        # the STUB writes the re-pointed owner as job["agent"]; either key is the owner
        owners = [j.get("agent") or j.get("agentId") for j in jobs]
        self.assertEqual(owners, ["dept-master-orchestrator"] * 2)
        rc = json.loads((root / "workspace" / ".core-company-convert.receipt.json").read_text())
        self.assertTrue(rc.get("jobs_repointed"))
        self.assertEqual({r["id"] for r in rc["jobs_repointed"]}, {"j-main-1", "j-main-2"})
        proof = self._run(root, "--prove-consolidated")
        self.assertRegex(proof.stdout, r"(?m)^4\. PASS ")

    def test_control_a_job_on_another_absent_id_is_not_repointed_and_cond_4_still_fails(self):
        root = self._no_main_box("u2-junk-job")
        (self.stub / "jobs.json").write_text(json.dumps([
            {"id": "j-junk", "name": "orphan", "agentId": "dept-not-live-anywhere", "enabled": True},
        ], indent=2), encoding="utf-8")
        proc = self._run(root, "--apply", "--phase", "convert")
        # the converter does not touch a job on some other absent id
        jobs = json.loads((self.stub / "jobs.json").read_text())
        self.assertEqual(jobs[0].get("agent") or jobs[0].get("agentId"), "dept-not-live-anywhere")
        proof = self._run(root, "--prove-consolidated")
        self.assertRegex(proof.stdout, r"(?m)^4\. FAIL ")
        self.assertIn("job runs as a non-live id", proof.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
