#!/usr/bin/env python3
"""Fable PR F: the planner blind spot, honest expected_agents, proof command.

    python3 -I tests/unit/dec21-fable-f-planner-blind-spot.test.py

  F1  bare ids and old shapes (marketing, cc-sales, healer-graphics,
      brainstorming-buddy-video, dept-legal-dept, dept-finance-ops, dept-webdev,
      dept-client-success) fold into their heads; a declared custom department
      and a kept person line stay; a -dept twin of a custom department folds
      into that custom head.
  F2  expected_agents is built from the roster, never "every live id not
      folded": a live bare marketing with the job list unread is an extra
      (consolidated_now False, STATUS work); a live bare andrea with no keep
      row is consolidated and prints unknown=1.
  F3  the kept three (dept-podcast, dept-presentations,
      dept-master-orchestrator) are registered when absent and their department
      folder exists: --apply adds 3 and ends 16/16; with no folder the box ends
      13/13 and prints three "no folder" lines.
  F4  --prove-consolidated: nine conditions, one failing fixture each, and
      --prove-consolidated --selftest (bare marketing added; one head removed
      must both fail, else PROOF INSTRUMENT BROKEN and exit 4).
  F5  --check prints "unknown <id> <reason>" and "extra <id> <reason>" lines
      and includes both lists in --json.

Hermetic: every fixture is a throwaway tree; the gateway is the shared fake.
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


roster_mod = _load("f_roster", SCRIPTS / "core_roster.py")


def _entries(ids):
    return {i: {"name": i} for i in ids}


def _config(entries, jobs=None, bindings=None):
    return {"agents": {"entries": {k: dict(v) for k, v in entries.items()}},
            "cron": {"jobs": list(jobs or [])}, "bindings": list(bindings or [])}


def _std_entries():
    """main + the 11 standard heads + the kept three."""
    out = {"main": {}}
    for dept_id, dept in roster_mod.department_table()["departments"].items():
        out[str(dept.get("agent") or "dept-%s" % dept_id)] = {}
    for kept in roster_mod.KEPT_THREE:
        out[kept] = {}
    return out


def _make_cc_db(path, live_ids, company="co"):
    """A clean Command Center board: one active card per live agent, every row headed by one."""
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
    for aid in sorted(live_ids):
        ws = "ws-" + aid[5:] if aid.startswith("dept-") else "default"
        if ws != "default":
            db.execute("INSERT INTO workspaces VALUES (?,?,?,?,?,?,NULL)",
                       (ws, aid, aid[5:], company, "card-" + aid, aid[5:]))
        db.execute("INSERT INTO agents (id, workspace_id, name, role, is_master, openclaw_agent_id, is_active) "
                   "VALUES (?,?,?,?,0,?,1)", ("card-" + aid, ws, aid, "Head", aid))
    db.execute("UPDATE workspaces SET head_agent_id='card-main' WHERE id='default'")
    db.commit()
    db.close()
    return path


class _BoxCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fable-f-"))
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
        shutil.copytree(self.base, dst)
        return dst

    def run_conv(self, root, *args, jobs=True):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json") if jobs else str(self.stub / "no-such-jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root), *args],
            capture_output=True, text=True, timeout=600, env=env)

    def _boarded(self, root):
        """A real converted box carries a board matching its roster: add the
        clean board for the current live set and re-run --apply to the
        consolidated word (the first run, boardless, proves 5/9 unproven)."""
        live = sorted(json.loads((root / "openclaw.json").read_text())["agents"]["entries"])
        (root / "data").mkdir(parents=True, exist_ok=True)
        _make_cc_db(root / "data" / "mission-control.db", live)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        return proc

    def clean_box(self, name, drop_kept=False, with_kept_folders=False):
        """A client-shaped box: only the standard set (12: main + 11 heads) and
        the desk; the kept three dropped unless asked for."""
        root = self.fresh(name)
        cfg = json.loads((root / "openclaw.json").read_text())
        entries = cfg["agents"]["entries"]
        for drop in ("buzz", "dept-zebra"):
            entries.pop(drop, None)
        keep = {"main", "dept-general-task", "dept-rescue-rangers"}
        if not drop_kept:
            keep |= set(roster_mod.KEPT_THREE)
        shipped = roster_mod.shipped_agent_ids()
        for aid in list(entries):
            if aid.startswith("dept-") and aid not in shipped and aid not in keep:
                entries.pop(aid)
        for kept in roster_mod.KEPT_THREE:
            if drop_kept:
                entries.pop(kept, None)
        cfg["bindings"] = [b for b in (cfg.get("bindings") or [])
                           if b.get("agentId") in entries]
        write_json(root / "openclaw.json", cfg)
        # Every real agent has a folder; a folderless fold can never archive
        # one (prove condition 3). The kept three are excepted: their folder
        # is the department workspace below, which with_kept_folders governs.
        from test_r1_retired_folders import make_agent_folder
        for aid in entries:
            if aid.startswith("dept-") and aid not in roster_mod.KEPT_THREE \
                    and aid != "dept-rescue-rangers":
                make_agent_folder(root, aid)
        if with_kept_folders:
            mo = root / "workspace" / "departments" / "leadership-planning" / "master-orchestrator"
            mo.mkdir(parents=True, exist_ok=True)
            (mo / "MEMORY.md").write_text("# m\n", encoding="utf-8")
        else:
            shutil.rmtree(root / "workspace" / "departments" / "creative-media" / "podcast",
                          ignore_errors=True)
            shutil.rmtree(root / "workspace" / "departments" / "creative-media" / "presentations",
                          ignore_errors=True)
        return root

    def status_line(self, out):
        lines = [l for l in out.splitlines() if l.startswith("core-convert: STATUS=")]
        return lines[-1] if lines else ""


class F1PlannerBlindSpot(unittest.TestCase):
    """F1: bare ids, cc-/healer-/brainstorming-buddy-, -dept twins and junk fold."""

    def _roster(self, entries, state=None, jobs=None):
        state = state or {"company": {"agentNames": {}},
                          "canonicalReconciliation": {"decisions": {}},
                          "departments": []}
        return roster_mod.roster(state, config=_config(entries, jobs=jobs),
                                 jobs=[] if jobs is None else jobs)

    def test_f1_eight_old_shapes_fold_custom_and_person_stay(self):
        state = {"company": {"agentNames": {}},
                 "canonicalReconciliation": {"decisions": {}},
                 "departments": [],
                 "customDepartments": [{"slug": "grant-writing", "name": "Grant Writing"}],
                 "keptAgents": [{"id": "andrea", "reason": "person line"}]}
        entries = _std_entries()
        old_eight = ("marketing", "cc-sales", "healer-graphics", "brainstorming-buddy-video",
                     "dept-legal-dept", "dept-finance-ops", "dept-webdev", "dept-client-success")
        expected_heads = {
            "marketing": "dept-marketing-growth",
            "cc-sales": "dept-sales-partnerships",
            "healer-graphics": "dept-creative-media",
            "brainstorming-buddy-video": "dept-creative-media",
            "dept-legal-dept": "dept-finance-legal",
            "dept-finance-ops": "dept-finance-legal",
            "dept-webdev": "dept-technology-automation",
            "dept-client-success": "dept-customer-success",
        }
        for aid in old_eight:
            entries[aid] = {"name": aid}
        entries["dept-grant-writing"] = {"name": "Head Of Grant Writing"}
        entries["andrea"] = {"name": "Andrea"}
        out = self._roster(entries, state=state, jobs=[])
        allow = set(out["retire_allow_list"])
        heads = {r["id"]: r["head"] for r in out["fold"]}
        for aid, head in expected_heads.items():
            self.assertIn(aid, allow, "F1: %s must fold" % aid)
            self.assertEqual(heads.get(aid), head, aid)
        # the declared custom department and the kept person line stay
        self.assertNotIn("dept-grant-writing", allow)
        self.assertIn("grant-writing", [h["department"] for h in out["custom_heads"]])
        self.assertNotIn("andrea", allow)
        self.assertIn("andrea", out["client_owned"])

    def test_f1_dept_twin_of_custom_department_folds_into_custom_head(self):
        state = {"company": {"agentNames": {}},
                 "canonicalReconciliation": {"decisions": {}},
                 "departments": [],
                 "customDepartments": [{"slug": "trading-operations",
                                        "name": "Trading Operations"}]}
        entries = _std_entries()
        entries["dept-trading-operations"] = {"name": "Trading Operations"}
        entries["dept-trading-operations-dept"] = {"name": "Trading Ops twin"}
        out = self._roster(entries, state=state, jobs=[])
        self.assertNotIn("dept-trading-operations", out["retire_allow_list"])
        self.assertIn("dept-trading-operations-dept", out["retire_allow_list"])
        row = next(r for r in out["fold"] if r["id"] == "dept-trading-operations-dept")
        self.assertEqual(row["head"], "dept-trading-operations")

    def test_f1_junk_id_folds_with_junk_reason(self):
        entries = _std_entries()
        entries["dept-audio-bak-20261101"] = {"name": "backup"}
        out = self._roster(entries, jobs=[])
        row = next((r for r in out["fold"] if r["id"] == "dept-audio-bak-20261101"), None)
        self.assertIsNotNone(row, "F1: a junk id must fold")
        self.assertEqual(row["reason"], "junk id")
        self.assertEqual(row["head"], "dept-general-task")

    def test_f1_client_evidence_hold_unchanged(self):
        entries = _std_entries()
        entries["dept-video"] = {"workspace": "/x/video", "createdBy": "client"}
        out = self._roster(entries, jobs=[])
        held = {r["id"]: r for r in out["held"]}
        self.assertIn("dept-video", held)
        self.assertEqual(held["dept-video"]["reason"], "shipped and client evidence")
        self.assertNotIn("dept-video", out["retire_allow_list"])


class F2ExpectedAgents(_BoxCase):
    """F2: expected is built from the roster; extras block, unknowns are listed."""

    def test_f2_bare_marketing_with_fold_held_is_not_consolidated(self):
        root = self.clean_box("f2-market", drop_kept=True, with_kept_folders=True)
        # (no kept three: the base is 13 live, main + 11 heads + desk)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)  # boardless: 5/9 unproven, conversion done
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["marketing"] = {"name": "marketing"}
        write_json(root / "openclaw.json", cfg)
        # jobs unreadable -> the fold is held -> marketing is an extra
        proc = self.run_conv(root, "--status", jobs=False)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("STATUS=work", self.status_line(proc.stdout))
        self.assertIn("extra marketing", proc.stdout)
        # the converted box's own plan carries extras; consolidated_now is False
        mod = _load("f_conv_f2", CONVERTER)
        saved = dict(os.environ)
        os.environ.update(HOME=str(root.parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "no-such-jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            box = mod.Box(root)
            plan = mod._plan_for(box, box.st(), jobs=None)
            self.assertTrue(plan.get("extras"), "F2: held fold must be an extra")
            self.assertFalse(mod.consolidated_now(box, plan))
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_f2_live_unknown_agent_is_consolidated_and_prints_unknown(self):
        root = self.clean_box("f2-andrea", drop_kept=True, with_kept_folders=True)
        self.run_conv(root, "--apply", "--phase", "convert")
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["andrea"] = {"name": "Andrea"}
        write_json(root / "openclaw.json", cfg)
        self._boarded(root)
        proc = self.run_conv(root, "--status")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", self.status_line(proc.stdout))
        self.assertIn("unknown=1", proc.stdout)
        self.assertIn("unknown andrea", proc.stdout)

    def test_f2_kept_agent_andrea_moves_to_client_owned_expected(self):
        root = self.clean_box("f2-kept", drop_kept=True, with_kept_folders=True)
        self.run_conv(root, "--apply", "--phase", "convert")
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["andrea"] = {"name": "Andrea"}
        write_json(root / "openclaw.json", cfg)
        self._boarded(root)
        proc = self.run_conv(root, "--keep", "andrea", "--reason", "person line")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = self.run_conv(root, "--status")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", self.status_line(proc.stdout))
        self.assertIn("unknown=0", proc.stdout)


class F3KeptThree(_BoxCase):
    """F3: the kept three are registered when absent and their folder exists."""

    def test_f3_apply_adds_three_with_folders_16_16(self):
        root = self.clean_box("f3-with", drop_kept=True, with_kept_folders=True)
        self.run_conv(root, "--apply", "--phase", "convert")
        proc = self._boarded(root)
        line = self.status_line(proc.stdout)
        self.assertIn("STATUS=consolidated", line)
        self.assertIn("live=16 expected=16", line)
        entries = json.loads((root / "openclaw.json").read_text())["agents"]["entries"]
        for kept in roster_mod.KEPT_THREE:
            self.assertIn(kept, entries, kept)
            self.assertNotEqual(str(entries[kept].get("workspace") or "").lower(), "none")
        # the head-path files are written for the kept three (no folder is invented)
        self.assertTrue(Path(entries["dept-podcast"]["workspace"]).is_dir())

    def test_f3_without_folders_drops_them_and_says_why(self):
        root = self.clean_box("f3-nofold", drop_kept=True, with_kept_folders=False)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        # boardless first run says why (and retire-pending); the boarded re-run
        # is the consolidated word this test asserts below.
        no_folder = [l for l in proc.stdout.splitlines() if "no folder" in l]
        proc = self._boarded(root)
        line = self.status_line(proc.stdout)
        self.assertIn("STATUS=consolidated", line)
        self.assertIn("live=13 expected=13", line)
        self.assertEqual(len(no_folder), 3, no_folder)
        for kept in roster_mod.KEPT_THREE:
            self.assertTrue(any(kept in l for l in no_folder), kept)
        entries = json.loads((root / "openclaw.json").read_text())["agents"]["entries"]
        for kept in roster_mod.KEPT_THREE:
            self.assertNotIn(kept, entries, kept)

    def test_f3_check_names_the_kept_three_it_would_add(self):
        root = self.clean_box("f3-check", drop_kept=True, with_kept_folders=True)
        proc = self.run_conv(root, "--check")
        self.assertIn("would add", proc.stdout)
        for kept in roster_mod.KEPT_THREE:
            self.assertIn(kept, proc.stdout)
        proc = self.run_conv(root, "--check", "--json")
        data = json.loads(proc.stdout[proc.stdout.find("{"):proc.stdout.rfind("}") + 1])
        for kept in roster_mod.KEPT_THREE:
            self.assertIn(kept, data["would_add"])


class F4ProveConsolidated(_BoxCase):
    """F4: --prove-consolidated prints 8 conditions; exit 0 only when all hold."""

    def _converted(self, name):
        root = self.clean_box(name, drop_kept=True, with_kept_folders=True)
        # seed a shaped folder for every dept- agent so the archive is real
        from test_r1_retired_folders import make_agent_folder
        cfg = json.loads((root / "openclaw.json").read_text())
        for aid in list(cfg["agents"]["entries"]):
            if aid.startswith("dept-") and aid not in roster_mod.KEPT_THREE \
                    and aid != "dept-rescue-rangers":
                make_agent_folder(root, aid)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)  # no board yet: 5/9 unproven
        self._boarded(root)
        return root

    def test_f4_all_nine_pass_on_a_consolidated_box(self):
        root = self._converted("f4-good")
        live = sorted(json.loads((root / "openclaw.json").read_text())["agents"]["entries"])
        db = _make_cc_db(Path(root).parent / "mission-control.db", live)
        saved = os.environ.get("DATABASE_PATH")
        os.environ["DATABASE_PATH"] = str(db)
        try:
            proc = self.run_conv(root, "--prove-consolidated")
        finally:
            if saved is None:
                os.environ.pop("DATABASE_PATH", None)
            else:
                os.environ["DATABASE_PATH"] = saved
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for n in range(1, 10):
            self.assertRegex(proc.stdout, r"(?m)^%d\. PASS " % n)
        self.assertIn("PROVE-CONSOLIDATED: PASS (9/9)", proc.stdout)

    def test_f4_condition_1_fails_when_live_ne_expected(self):
        root = self._converted("f4-c1")
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["marketing"] = {"name": "marketing"}
        write_json(root / "openclaw.json", cfg)
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r"(?m)^1\. FAIL ")

    def test_f4_condition_2_fails_when_extras_nonempty(self):
        root = self._converted("f4-c2")
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["marketing"] = {"name": "marketing"}  # a held fold: an extra
        write_json(root / "openclaw.json", cfg)
        proc = self.run_conv(root, "--prove-consolidated", "--json", jobs=False)  # unreadable jobs hold the fold
        data = json.loads(proc.stdout)
        # conditions list present, numbers 1..9 in order
        self.assertEqual([c["n"] for c in data["checks"]], list(range(1, 10)))
        self.assertFalse(data["ok"])
        self.assertFalse(data["checks"][1]["ok"], data["checks"][1])

    def test_f4_condition_3_fails_when_a_retired_row_has_no_folder(self):
        root = self._converted("f4-c3")
        rc_path = root / "workspace" / ".core-company-convert.receipt.json"
        rc = json.loads(rc_path.read_text())
        victim = next(r for r in rc["retired"] if r.get("done") and not r.get("restored"))
        arc = Path(victim.get("archived_to") or "")
        if arc.exists():
            shutil.rmtree(arc)
        write_json(rc_path, rc)
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r"(?m)^3\. FAIL ")

    def test_f4_condition_4_fails_on_a_binding_to_a_non_live_id(self):
        root = self._converted("f4-c4")
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["bindings"].append({"agentId": "dept-ghost", "match": {"channel": "x"}})
        write_json(root / "openclaw.json", cfg)
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r"(?m)^4\. FAIL ")

    def test_f4_condition_4_fails_on_a_job_running_as_a_non_live_id(self):
        root = self._converted("f4-c4j")
        write_json(self.stub / "jobs.json",
                   [{"id": "j9", "name": "ghost-job", "agent": "dept-ghost"}])
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r"(?m)^4\. FAIL ")
        write_json(self.stub / "jobs.json", [])

    def test_f4_condition_5_fails_on_a_dead_bound_card(self):
        root = self._converted("f4-c5")
        live = sorted(json.loads((root / "openclaw.json").read_text())["agents"]["entries"])
        db = _make_cc_db(Path(root).parent / "mission-control.db", live)
        con = sqlite3.connect(str(db))
        con.execute("UPDATE agents SET openclaw_agent_id='dept-graphics' WHERE id='card-dept-general-task'")
        con.commit()
        con.close()
        saved = os.environ.get("DATABASE_PATH")
        os.environ["DATABASE_PATH"] = str(db)
        try:
            proc = self.run_conv(root, "--prove-consolidated")
        finally:
            if saved is None:
                os.environ.pop("DATABASE_PATH", None)
            else:
                os.environ["DATABASE_PATH"] = saved
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r"(?m)^5\. FAIL ")

    def test_f4_condition_6_fails_on_a_retire_phase_receipt(self):
        root = self._converted("f4-c6")
        rc_path = root / "workspace" / ".core-company-convert.receipt.json"
        rc = json.loads(rc_path.read_text())
        rc["finished_phase"] = "retire"
        rc["pending"] = {"x": "y"}
        rc["rolledBackAt"] = True
        write_json(rc_path, rc)
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r"(?m)^6\. FAIL ")

    def test_f4_condition_7_fails_when_check_would_add_or_fold(self):
        root = self._converted("f4-c7")
        # remove one kept agent: check would add it back -> condition 7 fails
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"].pop("dept-podcast", None)
        write_json(root / "openclaw.json", cfg)
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r"(?m)^7\. FAIL ")

    def test_f4_condition_8_lists_unknown_without_failing(self):
        root = self._converted("f4-c8")
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["andrea"] = {"name": "Andrea"}
        write_json(root / "openclaw.json", cfg)
        proc = self.run_conv(root, "--prove-consolidated")
        self.assertRegex(proc.stdout, r"(?m)^8\. PASS unknown agents listed: unknown=1 andrea")
        self.assertIn("unknown_agents", json.loads(self.run_conv(root, "--prove-consolidated", "--json").stdout))

    def test_f4_selftest_passes(self):
        root = self._converted("f4-selftest")
        proc = self.run_conv(root, "--prove-consolidated", "--selftest")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("PROOF INSTRUMENT OK", proc.stdout)

    def test_f4_json_reports_each_check(self):
        root = self._converted("f4-json")
        proc = self.run_conv(root, "--prove-consolidated", "--json")
        data = json.loads(proc.stdout)
        self.assertEqual([c["n"] for c in data["checks"]], list(range(1, 10)))
        self.assertEqual(data["mode"], "prove-consolidated")


class F5CheckOutput(_BoxCase):
    """F5: --check prints unknown/extra lines and includes both lists in --json."""

    def test_f5_check_prints_unknown_and_extra_lines_and_json(self):
        root = self.clean_box("f5", drop_kept=True, with_kept_folders=True)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)  # boardless: 5/9 unproven
        cfg = json.loads((root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["andrea"] = {"name": "Andrea"}
        cfg["agents"]["entries"]["marketing"] = {"name": "marketing"}
        write_json(root / "openclaw.json", cfg)
        (root / "data").mkdir(parents=True, exist_ok=True)
        _make_cc_db(root / "data" / "mission-control.db", sorted(cfg["agents"]["entries"]))
        proc = self.run_conv(root, "--check", jobs=False)
        self.assertIn("unknown andrea", proc.stdout)
        self.assertIn("extra marketing", proc.stdout)
        proc = self.run_conv(root, "--check", "--json", jobs=False)
        data = json.loads(proc.stdout[proc.stdout.find("{"):proc.stdout.rfind("}") + 1])
        self.assertEqual([r["id"] for r in data["unknown_agents"]], ["andrea"])
        self.assertEqual([r["id"] for r in data["extras"]], ["marketing"])
        self.assertEqual(data["unknown"], 1)

    def test_f5_check_fold_list_has_bare_ids(self):
        entries = _std_entries()
        for aid in ("marketing", "sales", "graphics", "quality-control"):
            entries[aid] = {}
        state = {"company": {"agentNames": {}},
                 "canonicalReconciliation": {"decisions": {}}, "departments": []}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        for aid in ("marketing", "sales", "graphics", "quality-control"):
            self.assertIn(aid, out["retire_allow_list"], aid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
