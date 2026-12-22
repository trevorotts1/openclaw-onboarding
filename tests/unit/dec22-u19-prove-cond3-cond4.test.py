#!/usr/bin/env python3
"""Dec 22 U19: prove-consolidated condition 3 detail and condition 4 disabled jobs.

    python3 -I tests/unit/dec22-u19-prove-cond3-cond4.test.py

Condition 4 -- no enabled scheduled job runs as a non-live id:
  U19.1  a disabled job in the state store (job_json enabled:false, DB enabled
         column 1) on a non-live agent is not bad; disabled string flags
         ("false", "0") too; a disabled job on a live agent is ok; an enabled
         job on a non-live agent still fails.
Condition 3 -- every receipted retired folder is present or recorded as swept:
  U19.2  a folder present on disk -> ok; a folder gone but recorded in the
         retired-folders receipt sweep.deleted -> ok; a folder gone with no
         sweep record -> bad, and the detail says the folder is missing and
         the sweep receipt holds no record.

Run: python3 -I tests/unit/dec22-u19-prove-cond3-cond4.test.py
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
REPO = HERE.parents[1]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"

def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

conv = _load("u19_conv", SCRIPTS / "core-company-convert.py")

STUB = """#!/bin/sh
if [ "$1" = "cron" ] && [ "$2" = "list" ]; then
  case "$*" in
    *--help*) echo "Usage: openclaw cron list"; exit 0 ;;
    *--json*) echo '{"jobs": []}'; exit 0 ;;
  esac
fi
exit 0
"""

class _TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="u19-prove-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _keep_path(self):
        old = os.environ.get("PATH", "")
        def restore():
            if old:
                os.environ["PATH"] = old
            else:
                os.environ.pop("PATH", None)
        self.addCleanup(restore)
        return old

    def _box(self, live=("dept-master-orchestrator",), store_jobs=None):
        root = self.tmp / ".openclaw"
        (root / "workspace").mkdir(parents=True, exist_ok=True)
        (root / "openclaw.json").write_text(json.dumps({
            "agents": {"entries": {aid: {"name": aid} for aid in live}},
            "bindings": [],
        }), encoding="utf-8")
        if store_jobs is not None:
            binp = self.tmp / "bin"
            binp.mkdir()
            exe = binp / "openclaw"
            exe.write_text(STUB, encoding="utf-8")
            exe.chmod(0o755)
            old_path = self._keep_path()
            os.environ["PATH"] = str(binp) + os.pathsep + old_path
            (root / "state").mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(root / "state" / "openclaw.sqlite"))
            con.execute("CREATE TABLE cron_jobs (job_id TEXT, store_key TEXT, "
                        "enabled INTEGER, name TEXT, agent_id TEXT, job_json TEXT, "
                        "sort_order INTEGER)")
            for i, spec in enumerate(store_jobs):
                job = dict(spec)
                store_key = job.pop("_store_key", "main")
                db_enabled = int(job.pop("_db_enabled", 1))
                con.execute("INSERT INTO cron_jobs VALUES (?,?,?,?,?,?,?)", (
                    job.get("id", ""), store_key, db_enabled, job.get("name", ""),
                    job.get("agentId", ""), json.dumps(job), i))
            con.commit()
            con.close()
        return conv.Box(root)

    def _job(self, agent, enabled, job_id=None):
        return {"id": job_id or "job-%s-%s" % (agent, enabled),
                "name": "Proactive check (%s)" % agent,
                "agentId": agent,
                "enabled": enabled,
                "schedule": {"kind": "every", "everyMs": 3600000},
                "sessionTarget": "session:agent:%s:main" % agent}

class Cond4DisabledJobs(_TmpCase):
    def test_disabled_store_job_on_non_live_agent_is_not_bad(self):
        # Operator shape: store_key 'main', DB enabled column 1, job_json enabled false.
        box = self._box(store_jobs=[self._job("master-orchestrator", False)])
        bad, total = conv._prove_bindings_and_jobs(box)
        self.assertEqual(total, 1)
        self.assertEqual(bad, [])

    def test_disabled_string_flags_on_non_live_agent_are_not_bad(self):
        box = self._box(store_jobs=[
            self._job("master-orchestrator", "false", "j-str-false"),
            self._job("master-orchestrator", "0", "j-str-zero"),
        ])
        bad, total = conv._prove_bindings_and_jobs(box)
        self.assertEqual(total, 2)
        self.assertEqual(bad, [])

    def test_enabled_store_job_on_non_live_agent_is_bad(self):
        box = self._box(store_jobs=[self._job("master-orchestrator", True)])
        bad, total = conv._prove_bindings_and_jobs(box)
        self.assertEqual(total, 1)
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["kind"], "job")
        self.assertEqual(bad[0]["agent"], "master-orchestrator")
        self.assertIn("non-live", bad[0]["why"])

    def test_disabled_store_job_on_live_agent_is_ok(self):
        box = self._box(store_jobs=[self._job("dept-master-orchestrator", False)])
        bad, total = conv._prove_bindings_and_jobs(box)
        self.assertEqual(total, 1)
        self.assertEqual(bad, [])

class Cond3RetiredArchive(_TmpCase):
    def _retired_box(self, folder, sweep=()):
        box = self._box()
        aid = "dept-audio"
        arch = box.agents_retired / aid
        if folder:
            arch.mkdir(parents=True)
            (arch / ".moved-at").write_text("2026-12-13T05:42:12Z", encoding="utf-8")
        rc = {"retired": [{"id": aid, "done": True, "archived_to": str(arch),
                           "archived": str(arch)}], "completed": True}
        (box.root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps(rc), encoding="utf-8")
        if sweep:
            (box.root / "workspace" / ".agents-retired-folders.receipt.json").write_text(
                json.dumps({"version": 1, "sweep": {
                    "deleted": [{"id": x} for x in sweep]}}), encoding="utf-8")
        return box, aid, arch

    def test_folder_present_is_ok(self):
        box, _aid, _arch = self._retired_box(folder=True)
        bad, total = conv._prove_retired_rows(box)
        self.assertEqual((total, bad), (1, []))

    def test_folder_gone_but_sweep_receipt_records_it_is_ok(self):
        box, _aid, _arch = self._retired_box(folder=False, sweep=("dept-audio",))
        bad, total = conv._prove_retired_rows(box)
        self.assertEqual((total, bad), (1, []))

    def test_folder_gone_without_sweep_record_fails_and_names_both(self):
        box, aid, arch = self._retired_box(folder=False)
        bad, total = conv._prove_retired_rows(box)
        self.assertEqual(total, 1)
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["id"], aid)
        why = bad[0]["why"]
        self.assertIn("missing", why)
        self.assertIn("sweep receipt", why)
        self.assertIn("no record", why)
        self.assertIn(str(arch), why)

if __name__ == "__main__":
    unittest.main(verbosity=2)
