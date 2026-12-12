#!/usr/bin/env python3
"""C13: /data cron store — retry line on stderr must not poison the JSON read.

Guard against main c7c5bd69 (M1 #4396): ``_run`` keeps its 2-tuple
``(rc, text)`` contract — stdout verbatim, stderr appended only on
failure/empty stdout. The /data CLI's ``Retrying with ... (cached
OpenClaw runtime)`` line on stderr therefore never reaches
``json.loads`` in ``_cron_list``; a genuinely missing store (CLI dead,
no readable DB) still fails honestly.

Duplicate 3-tuple ``_run``/``_run_text`` from PR 4410 round 1 dropped:
main M1 already carries the identical stderr separation for cron.

Run: python3 -I tests/unit/final-c13-cron-path.test.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONVERTER = REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py"
RETRY = 'openclaw: Retrying with "/x/node" (cached OpenClaw runtime; recommended security patch).\n'

JOBS = [{"id": "job-%03d" % i, "name": "job-%03d" % i, "agentId": "main"} for i in range(30)]


def load_converter():
    spec = importlib.util.spec_from_file_location("c13_converter", CONVERTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_stub(tmp: Path, payload_jobs, with_retry=True, fail=False):
    stub = tmp / "openclaw"
    body = (
        "#!%s\n"
        "import json,sys\n"
        "if %r:\n"
        "    sys.stderr.write(%r)\n"
        "if %r:\n"
        "    sys.stderr.write('cron store not found\\n'); sys.exit(3)\n"
        "off=int(sys.argv[sys.argv.index('--offset')+1]) if '--offset' in sys.argv else 0\n"
        "page=%r[off:off+22]\n"
        "nxt=off+len(page)\n"
        "print(json.dumps({'jobs':page,'hasMore':nxt<len(%r),'nextOffset':nxt}))\n"
        % (sys.executable, with_retry, RETRY if with_retry else "", fail, payload_jobs, payload_jobs)
    )
    stub.write_text(body)
    stub.chmod(0o755)
    return stub


def seed_db(root: Path, jobs):
    db = root / "state" / "openclaw.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    con.execute("create table cron_jobs (job_id text, job_json text, sort_order integer)")
    for i, job in enumerate(jobs):
        con.execute("insert into cron_jobs values (?,?,?)", (job["id"], json.dumps(job), i))
    con.commit()
    con.close()


class CronPathTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_converter()
        self.tmp = Path(tempfile.mkdtemp(prefix="c13-"))
        self.root = self.tmp / ".openclaw"
        self.root.mkdir(parents=True)
        (self.root / "openclaw.json").write_text("{}")
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def run_list(self, stub):
        os.environ.pop("OPENCLAW_STATE_DIR", None)
        os.environ.pop("OPENCLAW_HOME", None)
        os.environ.pop("OPENCLAW_CONFIG_PATH", None)
        os.environ["PATH"] = str(stub.parent) + os.pathsep + self._env.get("PATH", "")
        return self.mod._cron_list(self.mod.Box(str(self.root)))

    def test_retry_stderr_reads_paged_cli_store(self):
        """Before fix: unread/DB-fallback. After: 30 CLI jobs, paged."""
        self.run_list(write_stub(self.tmp, JOBS))  # warm nothing; real assert below
        jobs, ok = self.run_list(write_stub(Path(self.tmp) / "s1", JOBS) if False else write_stub(self.tmp, JOBS))
        self.assertTrue(ok)
        self.assertEqual(len(jobs), 30)
        self.assertEqual({j["id"] for j in jobs}, {j["id"] for j in JOBS})

    def test_mac_clean_stdout_still_reads(self):
        """Control: no retry line (Mac shape) reads the same."""
        sub = self.tmp / "mac"
        sub.mkdir()
        jobs, ok = self.run_list(write_stub(sub, JOBS, with_retry=False))
        self.assertTrue(ok)
        self.assertEqual(len(jobs), 30)

    def test_cli_count_matches_db_count(self):
        sub = self.tmp / "both"
        sub.mkdir()
        seed_db(self.root, JOBS)
        cli_jobs, ok = self.run_list(write_stub(sub, JOBS))
        self.assertTrue(ok)
        self.assertEqual(len(cli_jobs), 30)
        db_jobs, db_ok = self.mod._cron_jobs_from_db(self.root)
        self.assertTrue(db_ok)
        self.assertEqual(len(db_jobs), 30)

    def test_genuinely_missing_store_fails_honestly(self):
        """CLI dead + no DB = (False) unread, never a fake empty read."""
        sub = self.tmp / "dead"
        sub.mkdir()
        jobs, ok = self.run_list(write_stub(sub, JOBS, fail=True))
        self.assertFalse(ok)
        self.assertEqual(jobs, [])

    def test_db_fallback_when_cli_dead(self):
        sub = self.tmp / "dbfb"
        sub.mkdir()
        seed_db(self.root, JOBS)
        jobs, ok = self.run_list(write_stub(sub, JOBS, fail=True))
        self.assertTrue(ok)
        self.assertEqual(len(jobs), 30)

    def test_run_2tuple_stdout_clean_on_retry(self):
        """Main M1 contract: _run is 2-tuple; retry stderr absent on success."""
        sub = self.tmp / "prose"
        sub.mkdir()
        stub = write_stub(sub, [], with_retry=True)
        result = self.mod._run([str(stub), "cron", "list", "--json"])
        self.assertEqual(len(result), 2)
        code, out = result
        self.assertEqual(code, 0)
        self.assertNotIn("Retrying", out)
        json.loads(out)
        self.assertFalse(hasattr(self.mod, "_run_text"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
