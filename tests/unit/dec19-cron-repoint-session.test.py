#!/usr/bin/env python3
"""Dec 19 cron repoint: agent AND session move in ONE gateway edit; no direct DB write.

Real failure (Beverly Sanders' box, jobs ec5b6af3 3e7b1bab fb9cef90): _cron_repoint passed
only --agent, the gateway answered INVALID_REQUEST (session key still on the old agent), then
the DB fallback wrote the store directly and the gateway view disagreed with the store.

Fake gateway below refuses an agent change whose session key is not on the new agent.
Run: python3 -I tests/unit/dec19-cron-repoint-session.test.py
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
    print("usage: openclaw cron edit <id> --agent <id> --session-key <key> --enable --disable"); sys.exit(0)
if a[:2] == ["cron", "list"]:
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None})); sys.exit(0)
if a[:2] == ["cron", "edit"]:
    job = next(j for j in jobs if j["id"] == a[2])
    agent = a[a.index("--agent") + 1]
    key = a[a.index("--session-key") + 1] if "--session-key" in a else job.get("sessionKey")
    if key and not key.startswith("agent:%s:" % agent):
        print("INVALID_REQUEST: sessionKey %s does not belong to agent %s" % (key, agent)); sys.exit(1)
    job["agent"] = agent
    if key: job["sessionKey"] = key
    json.dump(jobs, open(J, "w")); print("edited"); sys.exit(0)
sys.exit(2)
'''


def load_module():
    spec = importlib.util.spec_from_file_location("ccc", CONVERTER)
    m = importlib.util.module_from_spec(spec)
    sys.modules["ccc"] = m
    spec.loader.exec_module(m)
    return m


class Repoint(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        d = Path(self.t.name)
        (d / "bin").mkdir()
        exe = d / "bin" / "openclaw"
        exe.write_text(FAKE)
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.jobs = d / "jobs.json"
        self.jobs.write_text(json.dumps([
            {"id": "ec5b6af3", "name": "a", "agent": "dept-old", "sessionKey": "agent:dept-old:cron:ec5b6af3",
             "enabled": False, "schedule": {"expr": "0 9 * * *"}},
            {"id": "nokey", "name": "b", "agent": "dept-old", "enabled": True, "schedule": {"expr": "5 * * * *"}},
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

    def test_agent_and_session_move_together_state_kept(self):
        ok, detail = self.m._cron_repoint("ec5b6af3", "dept-new")
        self.assertTrue(ok, detail)
        j = self.read("ec5b6af3")
        self.assertEqual((j["agent"], j["sessionKey"]), ("dept-new", "agent:dept-new:cron:ec5b6af3"))
        self.assertIs(j["enabled"], False)
        self.assertEqual(j["schedule"], {"expr": "0 9 * * *"})

    def test_job_without_session_key_still_moves(self):
        ok, _ = self.m._cron_repoint("nokey", "dept-new")
        self.assertTrue(ok)
        self.assertEqual(self.read("nokey")["agent"], "dept-new")

    def test_gateway_refusal_is_reported_and_nothing_else_written(self):
        # a key the converter cannot re-home: gateway refuses; no DB fallback may run
        self.jobs.write_text(json.dumps([{"id": "odd", "name": "c", "agent": "dept-old", "sessionKey": "custom-key"}]))
        real = sqlite3.connect

        def ro_only(target, *a, **k):  # the store may be READ (list); any write open fails the test
            if "mode=ro" not in str(target):
                raise AssertionError("direct DB write")
            return real(target, *a, **k)

        with mock.patch.object(sqlite3, "connect", side_effect=ro_only):
            ok, detail = self.m._cron_repoint("odd", "dept-new")
        self.assertFalse(ok)
        self.assertIn("INVALID_REQUEST", detail)
        self.assertEqual(self.read("odd")["agent"], "dept-old")
        self.assertFalse(hasattr(self.m, "_cron_repoint_db"))


if __name__ == "__main__":
    unittest.main()
