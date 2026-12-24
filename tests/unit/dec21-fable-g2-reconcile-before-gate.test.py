#!/usr/bin/env python3
"""Fable G2: reconcile before the consistency gate; active head cards; check == proof;
kept-three settings proof.

    python3 -I tests/unit/dec21-fable-g2-reconcile-before-gate.test.py

  1  the converter's own --apply re-points before the routing walk is judged:
     on a consolidated box with open tasks on dead/inactive cards and a job
     owned by a non-live id, one --apply moves the tasks onto active same-company
     head cards and re-points the job via the alias map / live CEO, records
     cc_tasks_moved / jobs_moved, and finishes consolidated (never deletes).
  2  reconcile_cc targets the ACTIVE head card: when the head's only card is
     is_active=0 it is reactivated (the Command Center's own activation), so a
     moved task never lands on an inactive card and cc_stale_refs is 0; two
     companies never cross; a no-group da-agent card is left and counted.
  3  --check and --prove-consolidated agree: a consolidated-looking box whose
     receipt is finished_phase=retire + settings_proof_failure makes --check
     print STATUS=work (reason receipt-not-finished), matching prove cond 6.
  4  the settings proof: dept-podcast just registered/repaired by this run (kept
     label off a shipped placeholder, memory.search.enabled guard toggle) ->
     _prove_settings passes; real tamper (another name, a changed model) fails.
  5  U35: a binding left on an id that is already gone follows its owner on the
     next --apply (retired id -> its recorded head, legacy main -> the live CEO),
     an undo puts it back, a second run changes nothing; a binding nobody has a
     successor on record for, or one naming a client's own agent, stays and fails.

Every fixture is a throwaway tree; the gateway is the shared fake; nothing live
is read.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"

sys.path.insert(0, str(SCRIPTS))
from test_canary_convert_finish import STUB  # noqa: E402
from test_wfc_core09_convert import build_tree, write_json  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_board(path, company="co"):
    db = sqlite3.connect(str(path))
    db.executescript("""
        CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT, company_id TEXT,
            head_agent_id TEXT, department_group TEXT, archived_at TEXT);
        CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT DEFAULT 'default', name TEXT,
            role TEXT, is_master INTEGER DEFAULT 0, openclaw_agent_id TEXT,
            is_active INTEGER DEFAULT 1);
        CREATE TABLE tasks (id TEXT PRIMARY KEY, workspace_id TEXT, title TEXT, status TEXT,
            assigned_agent_id TEXT, assignment_version INTEGER DEFAULT 0, archived_at TEXT,
            updated_at TEXT);
    """)
    db.execute("INSERT INTO workspaces VALUES ('default','Default','default',?,'','',NULL)", (company,))
    db.commit()
    db.close()
    return path


def _rows(db, sql, args=()):
    con = sqlite3.connect(str(db))
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _clean_board(root, live_ids, company="co", path=None):
    """A clean Command Center board: one active card per live agent, every row headed by one."""
    db = _make_board(Path(path) if path else Path(root).parent / "mission-control.db", company)
    con = sqlite3.connect(str(db))
    for aid in sorted(live_ids):
        ws = "ws-" + aid[5:] if aid.startswith("dept-") else "default"
        if ws != "default":
            con.execute("INSERT INTO workspaces VALUES (?,?,?,?,?,?,NULL)",
                        (ws, aid, aid[5:], company, "card-" + aid, aid[5:]))
        con.execute("INSERT INTO agents (id, workspace_id, name, role, is_master, "
                    "openclaw_agent_id, is_active) VALUES (?,?,?,?,0,?,1)",
                    ("card-" + aid, ws, aid, "Head", aid))
    con.execute("UPDATE workspaces SET head_agent_id='card-main' WHERE id='default'")
    con.commit()
    con.close()
    return db


class _BoxCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fable-g2-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", [])
        dst = self.tmp / name / ".openclaw"
        if dst.exists():
            shutil.rmtree(dst.parent, ignore_errors=True)
        shutil.copytree(self.base, dst)
        return dst

    def clean_box(self, name):
        root = self.fresh(name)
        cfg = json.loads((root / "openclaw.json").read_text())
        entries = cfg["agents"]["entries"]
        for drop in ("buzz", "dept-zebra"):
            entries.pop(drop, None)
        keep = {"main", "dept-general-task", "dept-rescue-rangers",
                "dept-presentations", "dept-podcast", "dept-master-orchestrator"}
        shipped = _roster().shipped_agent_ids()
        for aid in list(entries):
            if aid.startswith("dept-") and aid not in shipped and aid not in keep:
                entries.pop(aid)
        cfg["bindings"] = [b for b in (cfg.get("bindings") or []) if b.get("agentId") in entries]
        write_json(root / "openclaw.json", cfg)
        mo = root / "workspace" / "departments" / "leadership-planning" / "master-orchestrator"
        mo.mkdir(parents=True, exist_ok=True)
        (mo / "MEMORY.md").write_text("# m\n", encoding="utf-8")
        return root

    def run_conv(self, root, *args, env_extra=None):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                    "STUB_FAIL_DELETE", "STUB_SESSIONS", "MC_COMPANY_ID", "DATABASE_PATH",
                    "DASHBOARD_DB_PATH", "CC_APP_DIR", "BLACKCEO_COMMAND_CENTER_ROOT", "PM2_HOME"):
            env.pop(key, None)
        env.update(env_extra or {})
        argv = [sys.executable, "-I", str(CONVERTER), "--root", str(root)]
        argv += list(args) if args else ["--apply", "--phase", "convert"]
        return subprocess.run(argv, capture_output=True, text=True, timeout=600, env=env)

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def status_line(self, out):
        lines = [l for l in out.splitlines() if l.startswith("core-convert: STATUS=")]
        return lines[-1] if lines else ""

    def converted(self, name):
        from test_r1_retired_folders import make_agent_folder
        root = self.clean_box(name)
        cfg = json.loads((root / "openclaw.json").read_text())
        for aid in list(cfg["agents"]["entries"]):
            if aid.startswith("dept-") and aid not in _roster().KEPT_THREE \
                    and aid != "dept-rescue-rangers":
                make_agent_folder(root, aid)
        proc = self.run_conv(root)
        # The tree's own records name a Command Center (updater marker, build
        # state) and no board is there yet: conditions 5/9 are unproven, so the word
        # is retire-pending even though the conversion itself finished. A real
        # converted box carries a board matching its roster; add that clean
        # board and run once more to the consolidated word.
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("5 command center clean", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("9 command center matches roster", proc.stdout, proc.stdout + proc.stderr)
        live = sorted(json.loads((root / "openclaw.json").read_text())["agents"]["entries"])
        (root / "data").mkdir(parents=True, exist_ok=True)
        _clean_board(root, live, "co", root / "data" / "mission-control.db")
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        return root


class G2ReconcileBeforeGate(_BoxCase):
    """1: --apply re-points dead-card tasks and non-live jobs before the gate."""

    def test_apply_repoints_tasks_and_jobs_then_finishes_consolidated(self):
        root = self.converted("g2-tasks")
        # Keep the box looking consolidated only by state; the receipt is the
        # per-agent retire shape + a dead-card task + a non-live job owner.
        rc = self.receipt(root)
        rc["finished_phase"] = "retire"
        rc["completed"] = True
        write_json(root / "workspace" / ".core-company-convert.receipt.json", rc)
        live = sorted(json.loads((root / "openclaw.json").read_text())["agents"]["entries"])
        db = _clean_board(root, live, "co")
        con = sqlite3.connect(str(db))
        # deactivate the creative-media head card: the only head card is inactive
        con.execute("UPDATE agents SET is_active=0 WHERE id='card-dept-creative-media'")
        con.execute("INSERT INTO agents (id, workspace_id, name, role, is_master, "
                    "openclaw_agent_id, is_active) VALUES "
                    "('card-dead','ws-creative-media','Old','r',0,'dept-graphics',0)")
        con.execute("INSERT INTO tasks (id, workspace_id, title, status, assigned_agent_id, "
                    "assignment_version, archived_at, updated_at) VALUES "
                    "('t-dead','ws-creative-media','x','review','card-dead',0,NULL,NULL)")
        con.commit()
        con.close()
        # a job owned by a non-live id (dept-video folds into dept-creative-media)
        write_json(self.stub / "jobs.json",
                   [{"id": "j-dead", "name": "video-digest", "agent": "dept-video"}])
        proc = self.run_conv(root, env_extra={"DATABASE_PATH": str(db), "MC_COMPANY_ID": "co"})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)
        # the task moved to the ACTIVE head card (reactivated), never deleted
        got = _rows(db, "SELECT assigned_agent_id FROM tasks WHERE id='t-dead'")
        self.assertEqual(got, [("card-dept-creative-media",)])
        self.assertEqual(_rows(db, "SELECT is_active FROM agents WHERE id='card-dept-creative-media'"),
                         [(1,)])
        self.assertEqual(_rows(db, "SELECT COUNT(*) FROM tasks"), [(1,)])
        # the job re-pointed off the dead id, recorded
        jobs = json.loads((self.stub / "jobs.json").read_text())
        self.assertEqual([j.get("agent") for j in jobs], ["dept-creative-media"])
        rc = self.receipt(root)
        self.assertEqual(rc.get("finished_phase"), "convert")
        self.assertTrue(any(m.get("task") == "t-dead" for m in rc.get("cc_tasks_moved") or []))
        self.assertTrue(any(m.get("id") == "j-dead" and m.get("to") == "dept-creative-media"
                            for m in rc.get("jobs_moved") or []))
        # prove-consolidated agrees: all nine pass
        proc = self.run_conv(root, "--prove-consolidated",
                             env_extra={"DATABASE_PATH": str(db), "MC_COMPANY_ID": "co"})
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("PROVE-CONSOLIDATED: PASS (9/9)", proc.stdout)

    def test_real_dead_card_with_no_live_head_still_fails(self):
        # no tamper-weakening: a task on a card with no group and no live head
        # is left and counted, and the walk still fails.
        root = self.converted("g2-nogroup")
        live = sorted(json.loads((root / "openclaw.json").read_text())["agents"]["entries"])
        db = _clean_board(root, live, "co")
        con = sqlite3.connect(str(db))
        con.execute("INSERT INTO workspaces VALUES ('ws-role','Role','role-card','co',NULL,NULL,NULL)")
        con.execute("INSERT INTO agents VALUES ('da-agent-role','ws-role','DA','da',0,NULL,0)")
        con.execute("INSERT INTO tasks (id, workspace_id, title, status, assigned_agent_id, "
                    "assignment_version, archived_at, updated_at) VALUES "
                    "('tr','ws-role','x','review','da-agent-role',0,NULL,NULL)")
        con.commit()
        con.close()
        rc = self.receipt(root)
        rc["finished_phase"] = "retire"
        write_json(root / "workspace" / ".core-company-convert.receipt.json", rc)
        proc = self.run_conv(root, env_extra={"DATABASE_PATH": str(db), "MC_COMPANY_ID": "co"})
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)  # retire-pending
        self.assertIn("STATUS=retire-pending", proc.stdout)
        self.assertEqual(_rows(db, "SELECT assigned_agent_id FROM tasks WHERE id='tr'"),
                         [("da-agent-role",)])


class G2ActiveHeadCard(_BoxCase):
    """2: reconcile_cc targets the active card; companies never cross."""

    def _repair(self):
        return _load("g2_repair_" + str(id(self)), SCRIPTS / "core_ceo_repair.py")

    def test_inactive_only_head_card_is_reactivated_and_stale_refs_zero(self):
        repair = self._repair()
        tmp = Path(tempfile.mkdtemp(prefix="g2-active-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = _make_board(tmp / "m.db", "co")
        con = sqlite3.connect(str(db))
        con.execute("INSERT INTO workspaces VALUES ('ws-cm','Creative','creative-media','co',"
                    "'head-agent-dept-creative-media','creative-media',NULL)")
        con.execute("INSERT INTO agents VALUES ('head-agent-dept-creative-media','ws-cm','H','Head',0,"
                    "'dept-creative-media',0)")  # the ONLY matching head card is inactive
        con.execute("INSERT INTO agents VALUES ('card-old','ws-cm','Old','r',0,'dept-graphics',0)")
        con.execute("INSERT INTO tasks (id, workspace_id, title, status, assigned_agent_id, assignment_version, archived_at, updated_at) VALUES ('t1','ws-cm','x','review','card-old',0,NULL,NULL)")
        con.commit()
        con.close()
        cfg = {"agents": {"entries": {"main": {"name": "main"},
                                      "dept-creative-media": {"name": "Head"},
                                      "dept-general-task": {"name": "General"}}}}
        res = repair.reconcile_cc(db, cfg, {"companyId": "co"})
        self.assertEqual(res["tasks_moved"], [{"task": "t1", "from": "card-old",
                                                "to": "head-agent-dept-creative-media"}])
        stale = repair.cc_stale_refs(db, cfg, state={"companyId": "co"})
        self.assertEqual(stale["tasks_on_dead_cards"], [])
        self.assertEqual(_rows(db, "SELECT is_active FROM agents WHERE id='head-agent-dept-creative-media'"),
                         [(1,)])

    def test_two_companies_never_cross(self):
        repair = self._repair()
        tmp = Path(tempfile.mkdtemp(prefix="g2-co-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = _make_board(tmp / "m.db", "co-a")
        con = sqlite3.connect(str(db))
        con.execute("INSERT INTO workspaces VALUES ('ws-a','A','creative-media','co-a','head-a','creative-media',NULL)")
        con.execute("INSERT INTO workspaces VALUES ('ws-b','B','creative-media','co-b','head-b','creative-media',NULL)")
        con.execute("INSERT INTO agents VALUES ('head-a','ws-a','HA','Head',0,'dept-creative-media',1)")
        con.execute("INSERT INTO agents VALUES ('head-b','ws-b','HB','Head',0,'dept-creative-media',1)")
        con.execute("INSERT INTO agents VALUES ('card-a','ws-a','OldA','r',0,'dept-graphics',0)")
        con.execute("INSERT INTO agents VALUES ('card-b','ws-b','OldB','r',0,'dept-graphics',0)")
        con.execute("INSERT INTO tasks (id, workspace_id, title, status, assigned_agent_id, assignment_version, archived_at, updated_at) VALUES ('ta','ws-a','x','review','card-a',0,NULL,NULL)")
        con.execute("INSERT INTO tasks (id, workspace_id, title, status, assigned_agent_id, assignment_version, archived_at, updated_at) VALUES ('tb','ws-b','x','review','card-b',0,NULL,NULL)")
        con.commit()
        con.close()
        os.environ["MC_COMPANY_ID"] = "co-a"
        self.addCleanup(lambda: os.environ.pop("MC_COMPANY_ID", None))
        cfg = {"agents": {"entries": {"main": {"name": "main"},
                                      "dept-creative-media": {"name": "Head"}}}}
        res = repair.reconcile_cc(db, cfg, {})
        self.assertEqual([m["task"] for m in res["tasks_moved"]], ["ta"])
        self.assertEqual(res["tasks_moved"][0]["to"], "head-a")
        got = dict(_rows(db, "SELECT id, assigned_agent_id FROM tasks"))
        self.assertEqual(got, {"ta": "head-a", "tb": "card-b"})

    def test_da_agent_no_group_task_left_and_counted(self):
        repair = self._repair()
        tmp = Path(tempfile.mkdtemp(prefix="g2-da-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db = _make_board(tmp / "m.db", "co")
        con = sqlite3.connect(str(db))
        con.execute("INSERT INTO workspaces VALUES ('ws-creative-media','C','creative-media','co',"
                    "'head-agent-dept-creative-media','creative-media',NULL)")
        con.execute("INSERT INTO workspaces VALUES ('ws-role','Role','role-card','co',NULL,NULL,NULL)")
        con.execute("INSERT INTO agents VALUES ('head-agent-dept-creative-media','ws-creative-media','H','Head',0,""'dept-creative-media',1)")
        con.execute("INSERT INTO agents VALUES ('da-agent-role','ws-role','DA','da',0,NULL,0)")
        con.execute("INSERT INTO tasks (id, workspace_id, title, status, assigned_agent_id, "
                    "assignment_version, archived_at, updated_at) VALUES "
                    "('tr','ws-role','x','review','da-agent-role',0,NULL,NULL)")
        con.commit()
        con.close()
        res = repair.reconcile_cc(db, {"agents": {"entries": {"main": {"name": "main"}}}}, {"companyId": "co"})
        self.assertEqual(res["tasks_moved"], [])
        self.assertEqual(res["tasks_left"], 1)
        self.assertEqual(_rows(db, "SELECT assigned_agent_id FROM tasks WHERE id='tr'"),
                         [("da-agent-role",)])


class G2CheckProofAgree(_BoxCase):
    """3: --check STATUS word and --prove-consolidated agree."""

    def test_unfinished_receipt_is_work_for_check_and_fail_for_proof(self):
        root = self.converted("g2-agree")
        rc = self.receipt(root)
        rc["finished_phase"] = "retire"
        rc["settings_proof_failure"] = "settings changed an agent outside the plan: dept-podcast"
        write_json(root / "workspace" / ".core-company-convert.receipt.json", rc)
        chk = self.run_conv(root, "--check")
        proof = self.run_conv(root, "--prove-consolidated")
        self.assertNotIn("STATUS=consolidated", chk.stdout, chk.stdout)
        self.assertIn("STATUS=work", self.status_line(chk.stdout), chk.stdout)
        self.assertIn("receipt-not-finished", chk.stdout)
        self.assertNotEqual(proof.returncode, 0, proof.stdout)
        self.assertRegex(proof.stdout, r"(?m)^6\. FAIL ")

    def test_check_consolidated_when_receipt_finished(self):
        root = self.converted("g2-agree-ok")
        live = sorted(json.loads((root / "openclaw.json").read_text())["agents"]["entries"])
        db = _clean_board(root, live)
        env = {"DATABASE_PATH": str(db), "MC_COMPANY_ID": "co"}
        chk = self.run_conv(root, "--check", env_extra=env)
        self.assertIn("STATUS=consolidated", self.status_line(chk.stdout), chk.stdout)
        proof = self.run_conv(root, "--prove-consolidated", env_extra=env)
        self.assertEqual(proof.returncode, 0, proof.stdout)


class U35DeadBindings(_BoxCase):
    """5: a binding on a non-live id, on a converted box whose CEO is not ``main``."""

    CEO = "dept-master-orchestrator"

    def converted(self, name):
        from test_core_ceo_routing import make_cc_db
        from test_r1_retired_folders import make_agent_folder
        root = self.clean_box(name)
        cfg = self.cfg(root)
        entries = cfg["agents"]["entries"]
        entries[self.CEO] = dict(entries.pop("main"), name="", default=False)
        for b in cfg["bindings"]:
            if b["agentId"] == "main":
                b["agentId"] = self.CEO
        write_json(root / "openclaw.json", cfg)
        for aid in entries:
            if aid.startswith("dept-") and aid not in _roster().KEPT_THREE and aid != "dept-rescue-rangers":
                make_agent_folder(root, aid)
        make_cc_db(root)
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return root

    def cfg(self, root):
        return json.loads((root / "openclaw.json").read_text())

    def bind(self, root, *owners):
        """One extra binding per owner, each on its own account; the bindings as written."""
        cfg = self.cfg(root)
        cfg["bindings"] += [{"agentId": o, "match": {"channel": "telegram", "accountId": "extra-%d" % n}}
                            for n, o in enumerate(owners)]
        write_json(root / "openclaw.json", cfg)
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertRegex(proc.stdout, r"(?m)^4\. FAIL .*bad=%d .*binding names a non-live id" % len(owners))
        return cfg["bindings"]

    def owners(self, root):
        return {(b["match"] or {}).get("accountId"): b["agentId"] for b in self.cfg(root)["bindings"]
                if str((b["match"] or {}).get("accountId") or "").startswith("extra-")}

    def test_dead_bindings_follow_their_owner_and_an_undo_puts_them_back(self):
        root = self.converted("u35-bind")
        before = self.bind(root, "main", "dept-video")
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)
        self.assertEqual(self.owners(root), {"extra-0": self.CEO, "extra-1": "dept-creative-media"})
        strip = lambda rows: [{k: v for k, v in b.items() if k != "agentId"} for b in rows]
        self.assertEqual(strip(self.cfg(root)["bindings"]), strip(before), "only agentId may change")
        rc = self.receipt(root)
        self.assertEqual([(m["from"], m["to"]) for m in rc.get("bindings_repointed") or []], [("main", self.CEO)])
        row = next(r for r in rc["retired"] if r["id"] == "dept-video")
        self.assertIn("extra-1", [m["match"].get("accountId") for m in row["bindings_moved"]])
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertIn("PROVE-CONSOLIDATED: PASS (9/9)", proc.stdout)
        # a second run changes nothing
        files = [root / "openclaw.json", root / "workspace" / ".core-company-convert.receipt.json"]
        held = [f.read_bytes() for f in files]
        self.assertEqual(self.run_conv(root).returncode, 0)
        self.assertEqual([f.read_bytes() for f in files], held)
        # undo: one agent takes back its own binding, a full undo takes back the rest
        self.run_conv(root, "--rollback", "--only", "dept-video")
        self.assertEqual(self.owners(root), {"extra-0": self.CEO, "extra-1": "dept-video"})
        self.run_conv(root, "--rollback")
        self.assertEqual(self.owners(root), {"extra-0": "main", "extra-1": "dept-video"})
        self.assertNotIn("bindings_repointed", self.receipt(root))

    def test_binding_with_no_successor_or_a_client_agent_stays_and_still_fails(self):
        root = self.converted("u35-bind-real")
        state = root / "workspace" / ".workforce-build-state.json"
        st = json.loads(state.read_text())
        st["keptAgents"] = [{"id": "dept-billing", "reason": "the client's own"}]
        write_json(state, st)
        self.bind(root, "main", "client-helper", "dept-billing")
        proc = self.run_conv(root)
        self.assertEqual(self.owners(root), {"extra-0": self.CEO, "extra-1": "client-helper",
                                             "extra-2": "dept-billing"})
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout)
        self.assertRegex(proc.stdout, r"4 bindings and jobs live: jobs=\d+ bad=2 ")


class G2KeptThreeSettingsProof(unittest.TestCase):
    """4: the kept-three's own repair is not 'outside the plan'; tamper still fails."""

    @classmethod
    def setUpClass(cls):
        cls.conv = _load("g2_conv_settings", CONVERTER)

    def _before(self):
        return {"agents": {"entries": {
            "main": {"name": "main"},
            "dept-podcast": {"name": "Podcast",
                             "memory": {"search": {"extraPaths": [],
                                                   "multimodal": {"enabled": False, "modalities": []},
                                                   "fallback": "openai"}}},
        }, "ownership": "explicit"}, "bindings": []}

    def _after(self):
        a = json.loads(json.dumps(self._before()))
        e = a["agents"]["entries"]["dept-podcast"]
        e["name"] = "Podcast Specialist (Creative & Media)"
        e["memory"]["search"]["enabled"] = False
        return a

    def test_kept_podcast_register_repair_passes_the_proof(self):
        ok, why = self.conv._prove_settings(self._before(), self._after(), set())
        self.assertTrue(ok, why)

    def test_real_tamper_on_kept_podcast_still_fails(self):
        a = self._after()
        a["agents"]["entries"]["dept-podcast"]["name"] = "Client's Own Name"
        ok, why = self.conv._prove_settings(self._before(), a, set())
        self.assertFalse(ok)
        self.assertIn("dept-podcast", why)

    def test_other_agent_tamper_still_fails(self):
        a = self._before()
        a["agents"]["entries"]["prompt-writer"] = {"name": "Tamper"}
        ok, why = self.conv._prove_settings(self._before(), a, set())
        self.assertFalse(ok)
        self.assertIn("prompt-writer", why)


def _roster():
    return _load("g2_roster", SCRIPTS / "core_roster.py")


if __name__ == "__main__":
    unittest.main(verbosity=2)
