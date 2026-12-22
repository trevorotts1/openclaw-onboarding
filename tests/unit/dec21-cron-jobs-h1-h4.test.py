#!/usr/bin/env python3
"""Dec 21 H1-H4: scheduled job moves keep session owner, account, and one heartbeat.

H1  a job whose session key is agent-scoped but whose session target is empty/missing
    passes --session session:agent:<head>:<rest> (recorded argv for the four shapes:
    no key; key only; target-only; key+target). A re-point keeps an
    ``isolated``/``current`` sessionTarget as-is: only the agent id inside the
    session key moves, ``--session`` is never passed for those shapes.
H2  a job whose account the head cannot use retries ONCE with the job's OWN
    inferenceBinding as --model <provider>/<model>@<profileId>, then --clear-model
    when payload.model was empty; binding profile and payload model are proven
    identical and the owner is the head. Head without the profile: no retry, job
    left, agent held, one operator question naming job and profile. No binding:
    no retry.
H3  after a move, identical enabled duplicate jobs on the head (schedule + payload,
    agent id and name masked) are reduced to one: the rest disabled through
    `openclaw cron disable` and recorded as {id, name} under the row's
    jobs_disabled_duplicates. Three identical moved heartbeats end with one enabled;
    a different payload stays enabled; never deleted.
H4  a move that flips a job's enabled bit is re-applied to its before value and
    re-proven; enabled stays enabled after a move.

Fake gateway below: a real file store (jobs.json) plus the state DB fallback is not
used; FAKE_REFUSE=<text> refuses every edit with that text; FAKE_HEAD_PROFILES is
the JSON `models auth list --agent <head> --json` answer; every `cron edit`/
`cron disable`/`cron enable` call is appended to jobs.json.edits.

Run: python3 -I tests/unit/dec21-cron-jobs-h1-h4.test.py
"""
import importlib.util
import json
import os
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

def save():
    json.dump(jobs, open(J, "w"))

def record():
    open(J + ".edits", "a").write(json.dumps(a) + "\n")

def arg(flag):
    return a[a.index(flag) + 1] if flag in a else None

if a[:3] == ["cron", "edit", "--help"]:
    print(os.environ.get("FAKE_HELP", "  --agent <id>  Agent id\n  --session <target>  Session target\n"
          "  --session-key <key>  Session key\n  --model <model>  Model\n  --clear-model  Clear\n"
          "  --enable  Enable\n  --disable  Disable")); sys.exit(0)
if a[:3] == ["models", "auth", "list", "--help"]:
    print("--agent <id> --json"); sys.exit(0)
if a[:2] == ["models", "auth"]:
    agent = arg("--agent")
    profs = json.loads(os.environ.get("FAKE_HEAD_PROFILES") or "{}")
    if agent in profs and profs[agent] is None:
        print("models auth list failed"); sys.exit(1)
    print(json.dumps({"agentId": agent, "profiles": [{"id": p} for p in profs.get(agent, [])]})); sys.exit(0)
if a[:2] == ["cron", "list"]:
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None})); sys.exit(0)
if a[:2] == ["cron", "edit"]:
    record()
    job = next(j for j in jobs if j["id"] == a[2])
    edit_id = a[2]
    if "--clear-model" in a:
        job.setdefault("payload", {}).pop("model", None); save(); print("edited"); sys.exit(0)
    if os.environ.get("FAKE_REFUSE"):
        print(os.environ["FAKE_REFUSE"]); sys.exit(1)
    if os.environ.get("FAKE_REFUSE_ONCE"):
        marker = J + ".refused-once"
        if not os.path.exists(marker):
            open(marker, "w").write("1")
            print(os.environ["FAKE_REFUSE_ONCE"]); sys.exit(1)
    if os.environ.get("FAKE_FLIP_ENABLED"):
        job["enabled"] = not job.get("enabled", True)
    agent = arg("--agent") or job.get("agentId")
    key = arg("--session-key") or job.get("sessionKey")
    tgt = arg("--session") or job.get("sessionTarget")
    model = arg("--model")
    if model:
        job.setdefault("payload", {})["model"] = model
    for k in (key or "", (tgt or "")[8:] if (tgt or "").startswith("session:") else ""):
        if k.startswith("agent:") and k.split(":")[1] != agent:
            print('The agent-scoped session key belongs to "%s", not "%s".' % (k.split(":")[1], agent))
            sys.exit(1)
    job["agentId"] = agent
    if key: job["sessionKey"] = key
    if tgt: job["sessionTarget"] = tgt
    save(); print("edited"); sys.exit(0)
if a[:2] == ["cron", "disable"] or a[:2] == ["cron", "enable"]:
    record()
    job = next(j for j in jobs if j["id"] == a[2])
    job["enabled"] = a[1] == "enable"
    save(); print(a[1] + "d"); sys.exit(0)
sys.exit(2)
'''


def load_module():
    name = "ccc21h_%d" % (len(sys.modules) + id(object()))
    spec = importlib.util.spec_from_file_location(name, CONVERTER)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        d = Path(self.t.name)
        (d / "bin").mkdir()
        exe = d / "bin" / "openclaw"
        exe.write_text(FAKE)
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.jobs = d / "jobs.json"
        self.write([self.key_only()])
        self.env = mock.patch.dict(os.environ, {"PATH": str(d / "bin") + os.pathsep + os.environ["PATH"],
                                               "FAKE_JOBS": str(self.jobs),
                                               "FAKE_HEAD_PROFILES": json.dumps({"dept-new": ["ollama-cloud:default"]}),
                                               "HOME": str(d)})
        self.env.start()
        self.m = load_module()

    def tearDown(self):
        self.env.stop()
        self.t.cleanup()

    def key_only(self):
        return {"id": "k", "name": "key only", "agentId": "dept-old", "enabled": True,
                "sessionKey": "agent:dept-old:cron:k", "sessionTarget": "main"}

    def write(self, jobs):
        self.jobs.write_text(json.dumps(jobs))

    def all_jobs(self):
        return json.loads(self.jobs.read_text())

    def read(self, jid):
        return next(j for j in self.all_jobs() if j["id"] == jid)

    def edits(self):
        p = Path(str(self.jobs) + ".edits")
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


class H1SessionShapes(Base):
    """Recorded argv for the four shapes of session key/target."""

    def _edit_for(self, job):
        self.write([job])
        ok, detail = self.m._cron_repoint(job["id"], "dept-new", job=dict(job))
        self.assertTrue(ok, detail)
        return self.edits()[-1]

    def test_shape_no_key_no_target_passes_no_session_flags(self):
        e = self._edit_for({"id": "a", "name": "a", "agentId": "dept-old", "enabled": True})
        self.assertNotIn("--session-key", e)
        self.assertNotIn("--session", e)

    def test_shape_key_only_empty_target_also_passes_session(self):
        e = self._edit_for({"id": "b", "name": "b", "agentId": "dept-old", "enabled": True,
                            "sessionKey": "agent:dept-old:cron:b", "sessionTarget": ""})
        self.assertEqual(e[e.index("--session-key") + 1], "agent:dept-new:cron:b")
        self.assertEqual(e[e.index("--session") + 1], "session:agent:dept-new:cron:b")

    def test_shape_main_target_with_agent_key_passes_session(self):
        e = self._edit_for(self.key_only())
        self.assertEqual(e[e.index("--session-key") + 1], "agent:dept-new:cron:k")
        self.assertEqual(e[e.index("--session") + 1], "session:agent:dept-new:cron:k")

    def test_shape_isolated_target_with_agent_key_keeps_target(self):
        # TEDCO shape (Aurelia Gardner, 2026-12-22): isolated stays isolated;
        # only the agent id inside the session key moves.
        e = self._edit_for({"id": "i", "name": "i", "agentId": "dept-old", "enabled": False,
                            "sessionKey": "agent:dept-old:main", "sessionTarget": "isolated"})
        self.assertEqual(e[e.index("--session-key") + 1], "agent:dept-new:main")
        self.assertNotIn("--session", e)
        now = self.read("i")
        self.assertEqual(now["agentId"], "dept-new")
        self.assertEqual(now["sessionKey"], "agent:dept-new:main")
        self.assertEqual(now["sessionTarget"], "isolated")
        self.assertEqual(self.m._cron_session_agents(now), {"dept-new"})

    def test_shape_isolated_target_on_build_without_session_flag_uses_key_only(self):
        with mock.patch.dict(os.environ, {"FAKE_HELP": "  --agent <id>  Agent id\n"
                                      "  --session-key <key>  Session key\n"}):
            e = self._edit_for({"id": "i", "name": "i", "agentId": "dept-old", "enabled": True,
                                "sessionKey": "agent:dept-old:cron:i",
                                "sessionTarget": "isolated"})
        self.assertEqual(e[e.index("--session-key") + 1], "agent:dept-new:cron:i")
        self.assertNotIn("--session", e)
        self.assertEqual(self.read("i")["sessionTarget"], "isolated")

    def test_shape_agent_scoped_target_passes_both(self):
        e = self._edit_for({"id": "pc", "name": "pc", "agentId": "dept-old", "enabled": True,
                            "sessionKey": "agent:dept-old:main",
                            "sessionTarget": "session:agent:dept-old:main"})
        self.assertEqual(e[e.index("--session-key") + 1], "agent:dept-new:main")
        self.assertEqual(e[e.index("--session") + 1], "session:agent:dept-new:main")


class H2AccountBindings(Base):
    def _bound(self, payload_model=None):
        job = {"id": "acct", "name": "KIT job", "agentId": "dept-old", "enabled": False,
               "sessionTarget": "isolated",
               "payload": {"kind": "agentTurn", "message": "m"},
               "inferenceBinding": {"provider": "ollama-cloud", "model": "glm-5.3-flash:cloud",
                                    "profileId": "ollama-cloud:default", "source": "auto"}}
        if payload_model:
            job["payload"]["model"] = payload_model
        return job

    def test_retry_uses_own_binding_then_clear_model_and_proves_owner(self):
        self.write([self._bound()])
        with mock.patch.dict(os.environ, {"FAKE_REFUSE_ONCE": "invalid cron.update params: The new agent "
                                          "cannot use this automation's account. Select an account "
                                          "with --model <provider/model>@<profileId>"}):
            ok, detail = self.m._cron_repoint("acct", "dept-new", job=dict(self._bound()))
        self.assertTrue(ok, detail)
        edits = self.edits()
        self.assertEqual(len(edits), 3, edits)
        retry = edits[1]
        self.assertEqual(retry[retry.index("--model") + 1],
                         "ollama-cloud/glm-5.3-flash:cloud@ollama-cloud:default")
        self.assertEqual(edits[2][:3], ["cron", "edit", "acct"])
        self.assertIn("--clear-model", edits[2])
        job = self.read("acct")
        self.assertEqual(job["agentId"], "dept-new")
        self.assertEqual(job["inferenceBinding"]["profileId"], "ollama-cloud:default")
        self.assertEqual(job["inferenceBinding"]["provider"], "ollama-cloud")
        self.assertNotIn("model", job.get("payload") or {})

    def test_head_without_profile_no_retry_operator_question_names_job_and_profile(self):
        self.write([self._bound()])
        os.environ["FAKE_HEAD_PROFILES"] = json.dumps({"dept-new": ["other:default"]})
        with mock.patch.dict(os.environ, {"FAKE_REFUSE": "invalid cron.update params: The new agent "
                                          "cannot use this automation's account. Select an account "
                                          "with --model <provider/model>@<profileId>"}):
            info = {}
            ok, detail = self.m._cron_repoint("acct", "dept-new", job=dict(self._bound()), info=info)
        self.assertFalse(ok)
        self.assertEqual(len(self.edits()), 1, "no retry when the head lacks the profile")
        q = info.get("operator_question") or ""
        self.assertIn("KIT job", q)
        self.assertIn("ollama-cloud:default", q)
        self.assertEqual(self.read("acct")["agentId"], "dept-old")
        self.assertEqual(self.read("acct")["inferenceBinding"]["profileId"], "ollama-cloud:default")

    def test_no_binding_no_retry_and_job_left(self):
        job = {"id": "nb", "name": "no binding", "agentId": "dept-old", "enabled": False}
        self.write([job])
        with mock.patch.dict(os.environ, {"FAKE_REFUSE": "The new agent cannot use this automation's account"}):
            ok, detail = self.m._cron_repoint("nb", "dept-new", job=dict(job))
        self.assertFalse(ok)
        self.assertEqual(len(self.edits()), 1)
        self.assertEqual(self.read("nb")["agentId"], "dept-old")

    def test_payload_model_kept_when_job_had_one(self):
        same = "ollama-cloud/glm-5.3-flash:cloud"
        self.write([self._bound(payload_model=same)])
        with mock.patch.dict(os.environ, {"FAKE_REFUSE_ONCE": "The new agent cannot use this automation's account"}):
            ok, detail = self.m._cron_repoint(
                "acct", "dept-new", job=dict(self._bound(payload_model=same)))
        self.assertTrue(ok, detail)
        edits = self.edits()
        self.assertEqual(len(edits), 2, "no --clear-model when payload.model existed")
        self.assertEqual(self.m._cron_model_core(self.read("acct")["payload"]["model"]), same)


class H3Duplicates(Base):
    def test_three_identical_moved_heartbeats_end_with_one_enabled(self):
        hb = {"kind": "agentTurn", "message": "Review your automation scratch checklist.",
              "skipIfScratchEmpty": True, "timeoutSeconds": 600, "model": "m/x"}
        sched = {"kind": "every", "everyMs": 3600000, "anchorMs": 111}
        jobs = [
            {"id": "h1", "name": "heartbeat-dept-a", "agentId": "dept-old", "enabled": True,
             "sessionKey": "agent:dept-old:main", "sessionTarget": "session:agent:dept-old:main",
             "schedule": dict(sched, anchorMs=222), "payload": dict(hb)},
            {"id": "h2", "name": "heartbeat-dept-b", "agentId": "dept-old", "enabled": True,
             "sessionKey": "agent:dept-old:main", "sessionTarget": "session:agent:dept-old:main",
             "schedule": dict(sched, anchorMs=333), "payload": dict(hb)},
            {"id": "h3", "name": "heartbeat-dept-c", "agentId": "dept-old", "enabled": True,
             "sessionKey": "agent:dept-old:main", "sessionTarget": "session:agent:dept-old:main",
             "schedule": dict(sched, anchorMs=444), "payload": dict(hb)},
            {"id": "x1", "name": "heartbeat-zuri", "agentId": "dept-old", "enabled": True,
             "schedule": {"kind": "every", "everyMs": 3600000, "anchorMs": 555},
             "payload": {"kind": "agentTurn", "message": "Read ZURI-TASK-NOW.md and do the check."}},
            {"id": "other", "name": "keep me", "agentId": "dept-other", "enabled": True,
             "schedule": sched, "payload": hb},
        ]
        self.write(jobs)
        box = mock.Mock(root=self.t.name)
        dup = []
        with mock.patch.object(self.m, "_cron_inventory",
                               side_effect=lambda b: (self.all_jobs(), True, "")), \
                mock.patch.object(self.m, "_cron_store_job", return_value=None):
            ok, detail, moved = self.m._move_jobs(box, "dept-old", "dept-new", disabled_duplicates=dup)
        self.assertTrue(ok, detail)
        self.assertEqual(len(moved), 4)
        hb_jobs = [j for j in self.all_jobs() if j["id"] in ("h1", "h2", "h3", "x1")]
        self.assertEqual(len(hb_jobs), 4, "never deleted")
        enabled_hb = [j for j in (self.read("h1"), self.read("h2"), self.read("h3")) if j["enabled"]]
        self.assertEqual(len(enabled_hb), 1, "three identical heartbeats end with one enabled")
        self.assertTrue(self.read("x1")["enabled"], "a different payload stays enabled")
        self.assertTrue(self.read("other")["enabled"], "a job of another agent is untouched")
        self.assertEqual(len(dup), 2)
        self.assertEqual({d["name"] for d in dup} - {"heartbeat-dept-a", "heartbeat-dept-b", "heartbeat-dept-c"}, set())
        self.assertTrue(all(d["id"] for d in dup))

    def test_moved_duplicate_against_existing_head_job_keeps_the_existing_one(self):
        hb = {"kind": "agentTurn", "message": "Review your automation scratch checklist."}
        sched = {"kind": "every", "everyMs": 3600000, "anchorMs": 1}
        jobs = [
            {"id": "headhb", "name": "heartbeat-head", "agentId": "dept-new", "enabled": True,
             "schedule": sched, "payload": dict(hb)},
            {"id": "movedhb", "name": "heartbeat-dept-old", "agentId": "dept-old", "enabled": True,
             "schedule": dict(sched, anchorMs=9), "payload": dict(hb)},
        ]
        self.write(jobs)
        box = mock.Mock(root=self.t.name)
        dup = []
        with mock.patch.object(self.m, "_cron_inventory",
                               side_effect=lambda b: (self.all_jobs(), True, "")), \
                mock.patch.object(self.m, "_cron_store_job", return_value=None):
            ok, detail, moved = self.m._move_jobs(box, "dept-old", "dept-new", disabled_duplicates=dup)
        self.assertTrue(ok, detail)
        self.assertTrue(self.read("headhb")["enabled"], "the head's own job is kept")
        self.assertFalse(self.read("movedhb")["enabled"])
        self.assertEqual(dup, [{"id": "movedhb", "name": "heartbeat-dept-old"}])


class H4EnabledState(Base):
    def test_enabled_stays_enabled_after_a_move(self):
        self.write([{"id": "e1", "name": "enabled job", "agentId": "dept-old", "enabled": True,
                     "sessionKey": "agent:dept-old:main",
                     "sessionTarget": "session:agent:dept-old:main",
                     "payload": {"kind": "agentTurn", "message": "unique"}}])
        box = mock.Mock(root=self.t.name)
        with mock.patch.dict(os.environ, {"FAKE_FLIP_ENABLED": "1"}), \
                mock.patch.object(self.m, "_cron_inventory",
                                  side_effect=lambda b: (self.all_jobs(), True, "")), \
                mock.patch.object(self.m, "_cron_store_job", return_value=None):
            ok, detail, moved = self.m._move_jobs(box, "dept-old", "dept-new")
        self.assertTrue(ok, detail)
        self.assertTrue(self.read("e1")["enabled"], "enabled stays enabled after the move")
        verbs = [e[1] for e in self.edits() if e[:2] == ["cron", "enable"] or e[:2] == ["cron", "disable"]]
        self.assertEqual(verbs, ["enable"], "the before value was re-applied")

    def test_disabled_stays_disabled_after_a_move(self):
        self.write([{"id": "d1", "name": "disabled job", "agentId": "dept-old", "enabled": False,
                     "payload": {"kind": "agentTurn", "message": "unique"}}])
        box = mock.Mock(root=self.t.name)
        with mock.patch.dict(os.environ, {"FAKE_FLIP_ENABLED": "1"}), \
                mock.patch.object(self.m, "_cron_inventory",
                                  side_effect=lambda b: (self.all_jobs(), True, "")), \
                mock.patch.object(self.m, "_cron_store_job", return_value=None):
            ok, detail, moved = self.m._move_jobs(box, "dept-old", "dept-new")
        self.assertTrue(ok, detail)
        self.assertFalse(self.read("d1")["enabled"])
        verbs = [e[1] for e in self.edits() if e[:2] == ["cron", "enable"] or e[:2] == ["cron", "disable"]]
        self.assertEqual(verbs, ["disable"], "the before value was re-applied")


if __name__ == "__main__":
    unittest.main()
