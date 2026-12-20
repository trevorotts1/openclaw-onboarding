#!/usr/bin/env python3
"""Dec 20 cron repoint: a retired agent's job always moves agent AND session together.

Real failure (a client's Mac, 'Proactive check (dept-anthology)'): the gateway refused the converter's
edit: The agent-scoped session key belongs to "dept-anthology", not "dept-marketing-growth".
The converter had passed only --agent: the job's key was not in the row it read.

Fake gateway: the key is HIDDEN in the store (never listed); an edit is refused unless the key
sent (or the hidden one) is on the new agent.
Run: python3 -I tests/unit/dec20-cron-session-key.test.py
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
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
CONVERTER = REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py"

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
J = os.environ["FAKE_JOBS"]
a = sys.argv[1:]
jobs = json.load(open(J))
if a[:3] == ["cron", "edit", "--help"]:
    print("usage: openclaw cron edit <id> --agent <id> --session-key <key>"); sys.exit(0)
if a[:2] == ["cron", "list"]:
    print(json.dumps({"jobs": [{k: v for k, v in j.items() if k != "hidden"} for j in jobs],
                      "hasMore": False, "nextOffset": None})); sys.exit(0)
if a[:2] == ["cron", "edit"]:
    job = next(j for j in jobs if j["id"] == a[2])
    agent = a[a.index("--agent") + 1]
    key = a[a.index("--session-key") + 1] if "--session-key" in a else job.get("hidden")
    if key and not key.startswith("agent:%s:" % agent):
        print('The agent-scoped session key belongs to "%s", not "%s"' % (key.split(":")[1], agent)); sys.exit(1)
    job["agent"] = agent
    if "--session-key" in a: job["hidden"] = key
    json.dump(jobs, open(J, "w")); print("edited"); sys.exit(0)
sys.exit(2)
'''


def load_module():
    spec = importlib.util.spec_from_file_location("ccc20", CONVERTER)
    m = importlib.util.module_from_spec(spec)
    sys.modules["ccc20"] = m
    spec.loader.exec_module(m)
    return m


class SessionKey(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        d = Path(self.t.name)
        (d / "bin").mkdir()
        exe = d / "bin" / "openclaw"
        exe.write_text(FAKE)
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.jobs = d / "jobs.json"
        self.jobs.write_text(json.dumps([
            # main-session job: key never listed, only implied by sessionTarget
            {"id": "pc", "name": "Proactive check", "agent": "dept-old", "sessionTarget": "main",
             "hidden": "agent:dept-old:main", "enabled": False},
            # key only under session.key
            {"id": "nested", "name": "n", "agent": "dept-old", "session": {"key": "agent:dept-old:cron:n"},
             "hidden": "agent:dept-old:cron:n"},
            # nothing visible at all
            {"id": "blind", "name": "b", "agent": "dept-old", "hidden": "agent:dept-old:main"},
        ]))
        self.env = mock.patch.dict(os.environ, {"PATH": str(d / "bin") + os.pathsep + os.environ["PATH"],
                                               "FAKE_JOBS": str(self.jobs)})
        self.env.start()
        self.m = load_module()

    def tearDown(self):
        self.env.stop()
        self.t.cleanup()

    def read(self, jid):
        return next(j for j in json.loads(self.jobs.read_text()) if j["id"] == jid)

    def test_main_session_job_without_listed_key_moves_with_its_session(self):
        ok, detail = self.m._cron_repoint("pc", "dept-new")
        self.assertTrue(ok, detail)
        self.assertEqual(self.read("pc")["hidden"], "agent:dept-new:main")
        self.assertIs(self.read("pc")["enabled"], False)

    def test_key_under_session_object_moves(self):
        ok, detail = self.m._cron_repoint("nested", "dept-new")
        self.assertTrue(ok, detail)
        self.assertEqual(self.read("nested")["hidden"], "agent:dept-new:cron:n")

    def test_job_row_from_caller_is_used_when_relist_misses_it(self):
        row = {"id": "ghost", "agent": "dept-old", "sessionKey": "agent:dept-old:main"}
        data = json.loads(self.jobs.read_text())
        data.append({"id": "ghost", "agent": "dept-old", "hidden": "agent:dept-old:main"})
        self.jobs.write_text(json.dumps(data))
        with mock.patch.object(self.m, "_cron_list", return_value=([], True)):
            ok, detail = self.m._cron_repoint("ghost", "dept-new", job=row)
        self.assertTrue(ok, detail)
        self.assertEqual(self.read("ghost")["hidden"], "agent:dept-new:main")

    def test_invisible_key_refusal_retries_with_default_main_key(self):
        ok, detail = self.m._cron_repoint("blind", "dept-new")
        self.assertTrue(ok, detail)
        self.assertEqual(self.read("blind")["hidden"], "agent:dept-new:main")

    def test_final_refusal_is_recorded_with_gateway_error_and_no_db_write(self):
        # isolated job, key invisible: the converter never guesses its session; the gateway refuses
        self.jobs.write_text(json.dumps([
            {"id": "odd", "name": "Odd", "agent": "dept-old", "sessionTarget": "isolated",
             "hidden": "agent:dept-old:cron:odd"}]))
        real = sqlite3.connect

        def ro_only(target, *a, **k):
            if "mode=ro" not in str(target):
                raise AssertionError("direct DB write")
            return real(target, *a, **k)

        box = mock.Mock(root=self.t.name)
        failed = []
        with mock.patch.object(sqlite3, "connect", side_effect=ro_only), \
                mock.patch.object(self.m, "_cron_inventory",
                                  return_value=(json.loads(self.jobs.read_text()), True, "")):
            ok, detail, moved = self.m._move_jobs(box, "dept-old", "dept-new", failed=failed)
        self.assertFalse(ok)
        self.assertEqual(moved, [])
        self.assertIn("session key belongs to", detail)
        self.assertEqual(len(failed), 1)
        self.assertIn("belongs to", failed[0]["error"])
        self.assertEqual(self.read("odd")["agent"], "dept-old")


if __name__ == "__main__":
    unittest.main()
