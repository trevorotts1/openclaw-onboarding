#!/usr/bin/env python3
"""Dec 22 U6: the routing walk re-points a job on a retired junk id, never restores the agent.

    python3 -I tests/unit/dec22-u6-routing-walk-repoint.test.py

Reproduces a Dec 22 client box: a cron job "Proactive check (dept-departments)"
still ran as the retired junk id dept-departments; the routing walk restored the retired
junk agent from archive (live 21, archives 46 -> 45) instead of re-pointing the job to the
live head dept-general-task.

  T1  a live head + a retired junk row + a job on the junk id: the walk re-points the job to
      the head (enabled bit kept), dept-departments is NOT restored, the receipt records
      jobs_repointed, and the walk gap is empty.
  T2  a disabled job stays disabled after the re-point; a job on another agent is untouched.
  T3  the task:<uuid> label whose digits matched the junk pattern (the real trail):
      _fix_routing_link never restores a row for a task:/card: label.
  T4  control: an old department (dept-audio, kind old) whose head dept-creative-media is NOT
      live still follows rule 6 -- its old agent comes back (existing behaviour unchanged).
"""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"

sys.path.insert(0, str(SCRIPTS))
roster_mod = importlib.util.module_from_spec(importlib.util.spec_from_file_location("u6_roster", SCRIPTS / "core_roster.py"))
importlib.util.spec_from_file_location("u6_roster", SCRIPTS / "core_roster.py").loader.exec_module(roster_mod)

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
J = os.environ["FAKE_JOBS"]
a = sys.argv[1:]
jobs = json.load(open(J))

def save():
    json.dump(jobs, open(J, "w"))

def arg(flag):
    return a[a.index(flag) + 1] if flag in a else None

if a[:3] == ["cron", "edit", "--help"]:
    print("  --agent <id>  Agent id\n  --session <target>  Session target\n"
          "  --session-key <key>  Session key\n  --enable  Enable\n  --disable  Disable")
    sys.exit(0)
if a[:2] == ["cron", "list"] and "--help" in a:
    print("usage: openclaw cron list --json --all")
    sys.exit(0)
if a[:2] == ["cron", "list"]:
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None}))
    sys.exit(0)
if a[:2] == ["cron", "edit"]:
    job = next(j for j in jobs if str(j.get("id") or j.get("name")) == a[2])
    if os.environ.get("FAKE_FLIP_ENABLED"):
        job["enabled"] = not job.get("enabled", True)
    agent = arg("--agent")
    key = arg("--session-key")
    tgt = arg("--session")
    for k in (key or "", (tgt or "")[8:] if (tgt or "").startswith("session:") else ""):
        if k.startswith("agent:") and k.split(":")[1] != agent:
            print('The agent-scoped session key belongs to "%s", not "%s".' % (k.split(":")[1], agent))
            sys.exit(1)
    if agent:
        job["agentId"] = agent
        job.pop("agent", None)
    if key:
        job["sessionKey"] = key
    if tgt:
        job["sessionTarget"] = tgt
    save(); print("edited"); sys.exit(0)
if a[:2] in (["cron", "disable"], ["cron", "enable"]):
    job = next(j for j in jobs if str(j.get("id") or j.get("name")) == a[2])
    job["enabled"] = a[1] == "enable"
    save(); print(a[1] + "d"); sys.exit(0)
sys.exit(2)
'''


def _load_converter(name):
    spec = importlib.util.spec_from_file_location(name, str(CONVERTER))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class U6RoutingWalkRepoint(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="u6-routing-walk-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        exe = self.bin / "openclaw"
        exe.write_text(FAKE, encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.root = self.tmp / ".openclaw"
        (self.root / "workspace").mkdir(parents=True)
        self.jobs_path = self.tmp / "jobs.json"
        self._env = dict(os.environ)
        os.environ.update({
            "HOME": str(self.tmp),
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_JOBS": str(self.jobs_path),
            "FAKE_FLIP_ENABLED": "",
        })
        self.conv = _load_converter("u6_conv_%d" % id(self))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _box(self, entries, retired, jobs):
        cfg = {"agents": {"entries": entries}, "bindings": []}
        (self.root / "openclaw.json").write_text(json.dumps(cfg), encoding="utf-8")
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps({"retired": retired}), encoding="utf-8")
        (self.root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"companyId": "c1"}), encoding="utf-8")
        self.jobs_path.write_text(json.dumps(jobs), encoding="utf-8")
        return self.conv.Box(self.root)

    def _jobs(self):
        return json.loads(self.jobs_path.read_text(encoding="utf-8"))

    def _junk_row(self):
        return {"id": "dept-departments", "done": True, "head": "dept-general-task",
                "entry": {"name": "Departments", "workspace": "/x/departments"},
                "jobs_moved": []}

    def _job(self, jid, name, agent, enabled=True):
        return {"id": jid, "name": name, "agentId": agent, "enabled": enabled,
                "sessionKey": "agent:%s:main" % agent,
                "sessionTarget": "session:agent:%s:main" % agent}

    def test_t1_retired_junk_job_is_repointed_to_live_head_and_agent_not_restored(self):
        box = self._box(
            {"dept-general-task": {"name": "Head Of General"}, "dept-creative-media": {"name": "Creative"}},
            [self._junk_row()],
            [self._job("j-dep", "Proactive check (dept-departments)", "dept-departments")])
        self.assertIn("dept-departments", self.conv._routing_unresolved(box))
        out = self.conv._fix_routing_link(box, box.rc(), "dept-departments")
        self.assertEqual(out, "repointed")
        job = self._jobs()[0]
        self.assertEqual(job["agentId"], "dept-general-task")
        self.assertTrue(job["enabled"], "enabled state must be kept by the re-point")
        self.assertEqual(job["sessionKey"], "agent:dept-general-task:main")
        self.assertNotIn("dept-departments", self.conv._live_ids(box.cfg()),
                         "the retired junk agent must never be restored")
        self.assertEqual(self.conv._routing_unresolved(box), [], "walk gap closes after re-point")
        row = box.rc()["retired"][0]
        self.assertEqual([m["id"] for m in row.get("jobs_repointed") or []], ["j-dep"])
        self.assertEqual(row["jobs_repointed"][0]["to"], "dept-general-task")

    def test_t2_disabled_job_stays_disabled_and_other_jobs_untouched(self):
        box = self._box(
            {"dept-general-task": {}, "dept-creative-media": {}},
            [self._junk_row()],
            [self._job("j-off", "check off", "dept-departments", enabled=False),
             self._job("j-keep", "other", "dept-creative-media", enabled=True)])
        # even a gateway that flips the enabled bit must end back at the before value (H4)
        os.environ["FAKE_FLIP_ENABLED"] = "1"
        out = self.conv._fix_routing_link(box, box.rc(), "dept-departments")
        self.assertEqual(out, "repointed")
        by_id = {j["id"]: j for j in self._jobs()}
        self.assertEqual(by_id["j-off"]["agentId"], "dept-general-task")
        self.assertFalse(by_id["j-off"]["enabled"], "disabled stays disabled after the move")
        self.assertEqual(by_id["j-keep"]["agentId"], "dept-creative-media")
        self.assertTrue(by_id["j-keep"]["enabled"])

    def test_t3_task_label_never_restores_a_row(self):
        # the 12-digit task UUID used to match the junk date pattern and land on
        # dept-general-task, and the head match then restored a retired junk row.
        self.assertEqual(roster_mod.resolve_ours("task:c7042ee1-1457-47cb-9ae3-568576699241")["kind"], "junk")
        box = self._box(
            {"dept-general-task": {"name": "Head Of General"}},
            [self._junk_row(),
             {"id": "dept-audio", "done": True, "head": "dept-creative-media",
              "entry": {"name": "Audio", "workspace": "/x/audio"}}],
            [self._job("j-dep", "Proactive check (dept-departments)", "dept-departments")])
        out = self.conv._fix_routing_link(box, box.rc(), "task:c7042ee1-1457-47cb-9ae3-568576699241")
        self.assertIsNone(out)
        self.assertNotIn("dept-departments", self.conv._live_ids(box.cfg()))
        self.assertNotIn("dept-audio", self.conv._live_ids(box.cfg()))

    def test_t4_old_department_with_no_live_head_still_restores(self):
        # control: rule 6 intent unchanged -- no live head for the department, the old agent answers
        box = self._box(
            {"dept-general-task": {"name": "Head Of General"}},
            [{"id": "dept-audio", "done": True, "head": "dept-creative-media",
              "entry": {"name": "Audio", "workspace": "/x/audio"}}],
            [])
        out = self.conv._fix_routing_link(box, box.rc(), "dept-audio")
        self.assertEqual(out, "restored")
        self.assertIn("dept-audio", self.conv._live_ids(box.cfg()))


if __name__ == "__main__":
    unittest.main()
