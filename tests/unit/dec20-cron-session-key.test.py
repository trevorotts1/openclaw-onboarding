#!/usr/bin/env python3
"""Dec 20 cron repoint: a retired agent's job always moves agent AND session together.

Real failure (a client's Mac, 'Proactive check (dept-anthology)'): the gateway refused the converter's
edit: The agent-scoped session key belongs to "dept-anthology", not "dept-marketing-growth".
'Proactive check (<agent>)' jobs carry BOTH sessionKey "agent:<agent>:main" AND sessionTarget
"session:agent:<agent>:main" (shape read from OpenClaw 2026.12.16 `cron list --json` and the
cron_jobs store). The gateway resolves the session from sessionTarget first, so moving only
--agent and --session-key left the target on the old agent and the edit was refused.

Fake gateway: refuses an agent change while the job's session key OR session target is on
another agent; FAKE_REFUSE=<text> refuses every edit with that text; FAKE_PARTIAL=1 accepts
the edit but drops --session (the post-move proof must catch it).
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
    print(os.environ.get("FAKE_HELP", "  --agent <id>  Agent id\n  --clear-session-key  Unset\n"
          "  --session <target>  Session target\n  --session-key <key>  Session key")); sys.exit(0)
if a[:2] == ["cron", "list"]:
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None})); sys.exit(0)
if a[:2] == ["cron", "edit"]:
    open(J + ".edits", "a").write(json.dumps(a) + "\n")
    job = next(j for j in jobs if j["id"] == a[2])
    agent = a[a.index("--agent") + 1]
    key = a[a.index("--session-key") + 1] if "--session-key" in a else job.get("sessionKey")
    tgt = a[a.index("--session") + 1] if "--session" in a else job.get("sessionTarget")
    if os.environ.get("FAKE_REFUSE"):
        print(os.environ["FAKE_REFUSE"]); sys.exit(1)
    if os.environ.get("FAKE_PARTIAL"):
        tgt = job.get("sessionTarget")
    else:
        for k in (key or "", (tgt or "")[8:] if (tgt or "").startswith("session:") else ""):
            if k.startswith("agent:") and k.split(":")[1] != agent:
                print('The agent-scoped session key belongs to "%s", not "%s".' % (k.split(":")[1], agent))
                sys.exit(1)
    job["agentId"] = agent
    if key: job["sessionKey"] = key
    if tgt: job["sessionTarget"] = tgt
    json.dump(jobs, open(J, "w")); print("edited"); sys.exit(0)
sys.exit(2)
'''

PROACTIVE = {"id": "pc", "name": "Proactive check (dept-old)", "agentId": "dept-old",
             "sessionTarget": "session:agent:dept-old:main", "sessionKey": "agent:dept-old:main",
             "enabled": False, "schedule": {"kind": "cron", "expr": "0 */4 * * *"}}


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
        self.write([PROACTIVE, {"id": "m", "name": "main job", "agentId": "dept-old",
                                "sessionTarget": "main", "enabled": True}])
        self.env = mock.patch.dict(os.environ, {"PATH": str(d / "bin") + os.pathsep + os.environ["PATH"],
                                               "FAKE_JOBS": str(self.jobs)})
        self.env.start()
        self.m = load_module()

    def tearDown(self):
        self.env.stop()
        self.t.cleanup()

    def write(self, jobs):
        self.jobs.write_text(json.dumps(jobs))

    def read(self, jid):
        return next(j for j in json.loads(self.jobs.read_text()) if j["id"] == jid)

    def edits(self):
        p = Path(str(self.jobs) + ".edits")
        return p.read_text().splitlines() if p.exists() else []

    def test_proactive_check_moves_agent_key_and_target_together(self):
        ok, detail = self.m._cron_repoint("pc", "dept-new")
        self.assertTrue(ok, detail)
        j = self.read("pc")
        self.assertEqual((j["agentId"], j["sessionKey"], j["sessionTarget"]),
                         ("dept-new", "agent:dept-new:main", "session:agent:dept-new:main"))
        self.assertIs(j["enabled"], False)
        self.assertEqual(j["schedule"], PROACTIVE["schedule"])

    def test_main_session_job_moves_without_an_invented_key(self):
        ok, detail = self.m._cron_repoint("m", "dept-new")
        self.assertTrue(ok, detail)
        j = self.read("m")
        self.assertEqual((j["agentId"], j["sessionTarget"]), ("dept-new", "main"))
        self.assertNotIn("sessionKey", j)

    def test_build_without_session_flag_never_splits_agent_from_session(self):
        with mock.patch.dict(os.environ, {"FAKE_HELP": "  --agent <id>\n  --session-key <key>"}):
            ok, detail = self.m._cron_repoint("pc", "dept-new")
        self.assertFalse(ok)
        self.assertIn("--session", detail)
        self.assertEqual(self.edits(), [])
        self.assertEqual(self.read("pc")["agentId"], "dept-old")

    def test_job_row_from_caller_is_used_when_relist_misses_it(self):
        with mock.patch.object(self.m, "_cron_list", return_value=([], True)):
            ok, detail = self.m._cron_repoint("pc", "dept-new", job=dict(PROACTIVE))
        self.assertTrue(ok, detail)
        self.assertEqual(self.read("pc")["sessionTarget"], "session:agent:dept-new:main")

    def _move(self, failed):
        real = sqlite3.connect

        def ro_only(target, *a, **k):
            if "mode=ro" not in str(target):
                raise AssertionError("direct DB write")
            return real(target, *a, **k)

        box = mock.Mock(root=self.t.name)
        with mock.patch.object(sqlite3, "connect", side_effect=ro_only), \
                mock.patch.object(self.m, "_cron_inventory",
                                  side_effect=lambda b: (json.loads(self.jobs.read_text()), True, "")):
            return self.m._move_jobs(box, "dept-old", "dept-new", failed=failed)

    def test_gateway_refusal_is_recorded_with_its_error_and_no_db_write(self):
        self.write([PROACTIVE])
        refusal = 'The agent-scoped session key belongs to "dept-old", not "dept-new".'
        failed = []
        with mock.patch.dict(os.environ, {"FAKE_REFUSE": refusal}):
            ok, detail, moved = self._move(failed)
        self.assertFalse(ok)
        self.assertEqual(moved, [])
        self.assertIn(refusal, detail)
        self.assertEqual([(f["id"], f["from"], f["to"], f["error"]) for f in failed],
                         [("pc", "dept-old", "dept-new", refusal)])
        self.assertEqual(self.read("pc"), PROACTIVE)

    def test_accepted_edit_that_left_the_session_behind_is_not_proven(self):
        self.write([PROACTIVE])
        with mock.patch.dict(os.environ, {"FAKE_PARTIAL": "1"}):
            ok, detail, _moved = self._move([])
        self.assertFalse(ok)
        self.assertIn("not proven", detail)


if __name__ == "__main__":
    unittest.main()
