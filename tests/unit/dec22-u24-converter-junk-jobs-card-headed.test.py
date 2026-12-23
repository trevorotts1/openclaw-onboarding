#!/usr/bin/env python3
"""Dec 22 U24: converter junk retirement, store-only CEO job re-point, live head card.

    python3 -I tests/unit/dec22-u24-converter-junk-jobs-card-headed.test.py

  J1  a junk id (alias-map junk name, e.g. dept-departments / dept-memory) is
      retired to agents-retired with the .moved-at 60-day retention stamp and a
      receipt row (head empty: never folded into a head); its disabled job
      follows the live general head; live == expected and the run consolidates.
      Real departments still fold into their own heads (no blind fold).
  J2  store-only jobs owned by a non-live id (agentId "main", missed by the CLI
      list) are re-pointed by the _reconcile_before_gate -> _repoint_dead_jobs
      path to the live CEO (dept-master-orchestrator); enabled/disabled,
      schedule, payload model and an isolated sessionTarget are unchanged.
  C1  live matching head card beats the alias-map group head (see
      dec22-u18-followup.test.py T2 + control).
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
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"

sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree, write_json  # noqa: E402
from test_canary_convert_finish import STUB  # noqa: E402
from test_r1_retired_folders import make_agent_folder  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _roster():
    return _load("u24_roster", SCRIPTS / "core_roster.py")


class JunkRetire(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="u24-junk-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _box(self):
        write_json(self.stub / "jobs.json", [])
        root = self.tmp / "box" / ".openclaw"
        if root.exists():
            shutil.rmtree(root.parent, ignore_errors=True)
        shutil.copytree(self.base, root)
        cfg = json.loads((root / "openclaw.json").read_text())
        entries = cfg["agents"]["entries"]
        for drop in ("buzz", "dept-zebra"):
            entries.pop(drop, None)
        roster = _roster()
        shipped = roster.shipped_agent_ids()
        keep = {"main", "dept-general-task", "dept-rescue-rangers",
                "dept-presentations", "dept-podcast", "dept-master-orchestrator"}
        for aid in list(entries):
            if aid.startswith("dept-") and aid not in shipped and aid not in keep:
                entries.pop(aid)
        cfg["bindings"] = [b for b in (cfg.get("bindings") or []) if b.get("agentId") in entries]
        for junk in ("dept-departments", "dept-memory"):
            entries[junk] = {"name": junk,
                             "workspace": str(root / "workspace" / "departments" / "general"),
                             "agentDir": str(root / "agents" / junk)}
            make_agent_folder(root, junk)
        (root / "openclaw.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        # Shaped folders for the foldables + the board a real box carries (prove 3/5/9).
        for aid in entries:
            if aid.startswith("dept-") and aid not in keep and aid not in ("dept-departments", "dept-memory"):
                make_agent_folder(root, aid)
        from test_core_ceo_routing import make_cc_db
        make_cc_db(root)
        write_json(self.stub / "jobs.json", [
            {"id": "m1", "name": "memory check", "agent": "dept-memory", "enabled": False}])
        return root

    def _run(self, root, *args):
        env = dict(os.environ)
        env["HOME"] = str(root.parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                    "STUB_FAIL_DELETE", "STUB_SESSIONS", "MC_COMPANY_ID", "DATABASE_PATH"):
            env.pop(key, None)
        return subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root)] + list(args),
                              capture_output=True, text=True, timeout=300, env=env)

    def test_j1_junk_ids_retire_to_agents_retired_and_the_box_consolidates(self):
        root = self._box()
        proc = self._run(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)
        self.assertNotRegex(proc.stdout, r"(?m)fold dept-(departments|memory) ->")
        live = json.loads((root / "openclaw.json").read_text())["agents"]["entries"]
        for junk in ("dept-departments", "dept-memory"):
            self.assertNotIn(junk, live, "a junk id must not stay live")
            self.assertFalse((root / "agents" / junk).exists(), "junk folder must be moved")
            retired = root / "agents-retired" / junk
            self.assertTrue(retired.is_dir(), "junk folder must be archived")
            stamp = retired / ".moved-at"
            self.assertTrue(stamp.is_file(), "retention stamp must exist")
            lines = stamp.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2, "stamp carries ISO time and epoch")
            int(lines[1])  # epoch parses
            row = next((r for r in self._receipt(root).get("retired") or []
                        if r.get("id") == junk), None)
            self.assertIsNotNone(row, "receipt must carry a retired row for %s" % junk)
            self.assertTrue(row.get("done"))
            self.assertFalse(row.get("head"), "junk retirement is not a head fold")
            self.assertTrue(row.get("junk"))
            self.assertEqual(pathlib_norm(row.get("archived_to")), str(retired.resolve()))
            self.assertEqual(row.get("archived_stamp"), lines[0])
        # a real specialty still folds into its department head (no blind fold)
        row = next(r for r in self._receipt(root).get("retired") or []
                   if r.get("id") == "dept-audio")
        self.assertEqual(row.get("head"), "dept-creative-media")
        self.assertTrue(row.get("done"))
        # the junk agent's disabled job followed the live general head, still disabled
        jobs = json.loads((self.stub / "jobs.json").read_text())
        by_id = {j.get("id"): j for j in jobs}
        self.assertEqual(by_id["m1"].get("agent") or by_id["m1"].get("agentId"),
                         "dept-general-task")
        self.assertFalse(by_id["m1"].get("enabled"))
        # live == expected: check agrees and proof condition 1 passes
        chk = self._run(root, "--check", "--json")
        data = json.JSONDecoder().raw_decode(chk.stdout[chk.stdout.index("{"):])[0]
        self.assertEqual(set(data["live"]), set(data["expected"]))
        self.assertEqual(data["would_add"], [])
        self.assertEqual(data["would_retire"], [])
        # 60-day retention floor is untouched
        self.assertGreaterEqual(_load("u24_conv", CONVERTER).RETIRED_RETENTION_MIN_DAYS, 60)

    def _receipt(self, root):
        return json.loads((root / "workspace"
                           / ".core-company-convert.receipt.json").read_text())


def pathlib_norm(value):
    from pathlib import Path
    try:
        return str(Path(str(value)).resolve())
    except OSError:
        return str(value)


STORE_STUB = """#!/bin/sh
if [ "$1" = "cron" ] && [ "$2" = "list" ]; then
  case "$*" in
    *--help*) echo "usage: openclaw cron list --json --all"; exit 0 ;;
    *--json*) echo '{"jobs": []}'; exit 0 ;;
  esac
fi
if [ "$1" = "cron" ] && [ "$2" = "edit" ] && [ "$3" = "--help" ]; then
  echo "  --agent <id>  Agent id"
  echo "  --session <target>  Session target"
  echo "  --session-key <key>  Session key"
  echo "  --enable  --disable"
  exit 0
fi
if [ "$1" = "cron" ] && [ "$2" = "edit" ]; then
  echo "job not found"
  exit 1
fi
exit 2
"""


class StoreOnlyJobs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="u24-jobs-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        exe = self.bin / "openclaw"
        exe.write_text(STORE_STUB, encoding="utf-8")
        exe.chmod(0o755)
        self.root = self.tmp / ".openclaw"
        (self.root / "workspace").mkdir(parents=True)
        cfg = {"agents": {"entries": {
                   "dept-master-orchestrator": {"name": "CEO"},
                   "dept-executive-office": {"name": "Front door"}},
                   "ownership": "explicit"},
               "bindings": [{"agentId": "dept-master-orchestrator",
                             "match": {"channel": "telegram"}}]}
        (self.root / "openclaw.json").write_text(json.dumps(cfg), encoding="utf-8")
        (self.root / "workspace" / ".workforce-build-state.json").write_text("{}")
        self.db = self.root / "state" / "openclaw.sqlite"
        self.db.parent.mkdir(parents=True)
        self.jobs = [
            {"id": "j-isolated", "name": "isolated job", "agentId": "main", "enabled": True,
             "schedule": {"kind": "cron", "expr": "0 7 * * *", "tz": "America/New_York"},
             "sessionTarget": "isolated",
             "payload": {"kind": "agentTurn", "message": "brief",
                         "model": "ollama/glm-5.3-flash:cloud"}},
            {"id": "j-session", "name": "session job", "agentId": "main", "enabled": False,
             "schedule": {"kind": "every", "everyMs": 3600000},
             "sessionTarget": "session:agent:main:main",
             "sessionKey": "agent:main:main",
             "payload": {"kind": "agentTurn", "message": "check"}},
            {"id": "j-main", "name": "main target", "agentId": "main", "enabled": True,
             "schedule": {"kind": "cron", "expr": "30 6 * * 1-5"},
             "sessionTarget": "main",
             "payload": {"kind": "agentTurn", "message": "hello"}},
        ]
        con = sqlite3.connect(str(self.db))
        con.execute("CREATE TABLE cron_jobs (store_key TEXT, job_id TEXT, enabled INTEGER, "
                    "name TEXT, agent_id TEXT, job_json TEXT, sort_order INTEGER)")
        for i, j in enumerate(self.jobs):
            con.execute("INSERT INTO cron_jobs VALUES (?,?,?,?,?,?,?)",
                        ("main", j["id"], int(j["enabled"]), j["name"], j["agentId"],
                         json.dumps(j), i))
        con.commit()
        con.close()
        old_path = os.environ.get("PATH", "")
        self.addCleanup(lambda: os.environ.__setitem__("PATH", old_path))
        os.environ["PATH"] = str(self.bin) + os.pathsep + old_path
        self.conv = _load("u24_conv_jobs_%d" % id(self), CONVERTER)

    def _rows(self):
        con = sqlite3.connect(str(self.db))
        try:
            rows = con.execute("SELECT job_id, agent_id, job_json FROM cron_jobs "
                               "ORDER BY sort_order").fetchall()
        finally:
            con.close()
        return {jid: (aid, json.loads(blob)) for jid, aid, blob in rows}

    def test_j2_store_only_main_jobs_repoint_to_live_ceo_with_fields_unchanged(self):
        box = self.conv.Box(self.root)
        receipt = {}
        with mock.patch.object(self.conv.repair, "find_cc_db", return_value=None):
            res = self.conv._reconcile_before_gate(box, receipt)
        self.assertEqual(res["error"], "")
        self.assertEqual(res["jobs_moved"], 3, res)
        self.assertEqual({r["id"] for r in receipt.get("jobs_moved") or []},
                         {"j-isolated", "j-session", "j-main"})
        self.assertTrue(all(r["to"] == "dept-master-orchestrator"
                            for r in receipt["jobs_moved"]))
        rows = self._rows()
        for jid, (_col, job) in rows.items():
            self.assertEqual(job.get("agentId"), "dept-master-orchestrator", jid)
        iso = rows["j-isolated"][1]
        self.assertIs(iso.get("enabled"), True)
        self.assertEqual(iso.get("schedule"), self.jobs[0]["schedule"])
        self.assertEqual(iso.get("sessionTarget"), "isolated")
        self.assertEqual(iso["payload"]["model"], "ollama/glm-5.3-flash:cloud")
        self.assertNotIn("sessionKey", iso)
        off = rows["j-session"][1]
        self.assertIs(off.get("enabled"), False)
        self.assertEqual(off.get("schedule"), self.jobs[1]["schedule"])
        self.assertEqual(off.get("sessionKey"), "agent:dept-master-orchestrator:main")
        self.assertEqual(off.get("sessionTarget"),
                         "session:agent:dept-master-orchestrator:main")
        main_target = rows["j-main"][1]
        self.assertEqual(main_target.get("sessionTarget"), "main")
        self.assertEqual(main_target.get("schedule"), self.jobs[2]["schedule"])
        self.assertEqual(main_target.get("enabled"), True)
        self.assertEqual(rows["j-isolated"][0], "dept-master-orchestrator")
        bad, total = self.conv._prove_bindings_and_jobs(box)
        self.assertEqual((bad, total), ([], 3))


if __name__ == "__main__":
    unittest.main(verbosity=2)
