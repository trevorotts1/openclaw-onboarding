"""F26FU1-A1/A2/A3: Skill 44's REAL safety gate against the fake Command Center of tests/F53.

The fake Skill 44 child runs the repository's own `safety_gate.check_write` with the environment the
engine adapter handed to the child, routing the gate's own fetch to the fake Command Center. At the
base commit this fails: the adapter hands Skill 44 Command Center's request id, which the minted
record route answers with a 404. No network, browser or credential is used.
"""
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
REPOSITORY = ENGINE.parent
F53_DIR = ENGINE / "tests" / "F53"
for path in (str(ENGINE), str(HERE), str(F53_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import f26_kit  # noqa: E402
import _world as f53  # noqa: E402
from ufa.adapters.approvals import Approvals, cc_child  # noqa: E402
from ufa.adapters.skill44 import Skill44Adapter  # noqa: E402
from ufa.core.authority.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, ModuleStandIn, OpenClawHostStandIn, StoreStandIn, WorkOrdersStandIn  # noqa: E402

CLIENT, RUN, LOCATION = f26_kit.CLIENT, f26_kit.RUN, f26_kit.LOCATION
WORKFLOW_OBJ = {"kind": "workflow", "id": "run-a:solo"}
RECORDS_OBJ = {"kind": "field", "id": "run-a:audience"}

_spec = importlib.util.spec_from_file_location(
    "f26fu1_safety_gate",
    str(REPOSITORY / "44-convert-and-flow-operator" / "tools" / "engine" / "cli_anything"
        / "gohighlevel" / "utils" / "safety_gate.py"))
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)
gate._cc_host_header._fn = lambda _url: {}


class _Resp:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def getcode(self):
        return 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _urlopen_to(cc):
    def urlopen(req, timeout=None):
        status, payload = cc.request(req.get_method() or "GET", req.full_url,
                                     dict(req.header_items()), req.data, timeout)
        body = json.dumps(payload).encode("utf-8")
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "error", None, io.BytesIO(body))
        return _Resp(body)
    return urlopen


WRITE_VERBS = {("custom-fields", "create"), ("contacts", "add-tag"), ("contacts", "update"),
               ("workflows", "build"), ("workflows", "patch-trigger"), ("workflows", "restore")}


class RealGateSkill44(f26_kit.FakeSkill44):
    """The scripted Skill 44 child, but every write first passes Skill 44's real gate."""

    def __init__(self, cc):
        super().__init__("works")
        self.cc = cc

    def __call__(self, argv, environment, folder, input_text, timeout_seconds):
        toks = [t for t in argv[3:] if t != "--experimental"] if len(argv) > 3 else []
        verb = (toks[0], toks[1]) if len(toks) > 1 else ("", "")
        if verb in WRITE_VERBS:
            env = {k: environment[k] for k in environment
                   if k.startswith("CAF_") and k != "CAF_DRY_RUN"}
            env.update({"MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN,
                        "CAF_ALLOWED_LOCATION_IDS": LOCATION, "GHL_LOCATION_ID": LOCATION})
            try:
                with mock.patch.dict(os.environ, env), \
                        mock.patch.object(urllib.request, "urlopen", _urlopen_to(self.cc)):
                    gate.check_write("POST", "https://services.example.test/write", {},
                                     location_id=LOCATION)
            except gate.SafetyRefused as exc:
                self.calls.append({"argv": list(argv), "environment": dict(environment or {})})
                return {"exit_code": 1, "output": "", "error_output": str(exc), "timed_out": False}
        return super().__call__(argv, environment, folder, input_text, timeout_seconds)


class _World:
    pass


def build_real_world(test_case):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    clock = Clock(now)
    cc = f53.FakeCommandCenter(clock=clock)
    folder = Path(tempfile.mkdtemp(prefix="f26fu1-"))
    test_case.addCleanup(shutil.rmtree, str(folder), True)
    fake = RealGateSkill44(cc)

    def child(argv, environment, folder_, input_text, timeout_seconds):
        if len(argv) > 1 and str(argv[1]).endswith("cc_child.py"):
            answer = cc_child.execute(input_text, environ=environment, request=cc.request)
            return {"exit_code": 0, "output": json.dumps(answer), "error_output": "", "timed_out": False}
        return fake(argv, environment, folder_, input_text, timeout_seconds)

    settings = dict(f26_kit.SETTINGS, MISSION_CONTROL_URL=f53.BASE, MC_API_TOKEN=f53.TOKEN)
    host = OpenClawHostStandIn(folder, settings=settings, skills=f26_kit.SKILL_DIRS, child=child)
    store = StoreStandIn(host=host, now=clock)
    approvals = Approvals(host, store, now=clock)
    authority = Authority(approvals=approvals, store=store, now=clock)
    gate_module = ModuleStandIn("full_funnel_gate", now=clock,
                                answers={"may_start": {"allowed": True, "missing": []}})
    adapter = Skill44Adapter(host=host, store=store, authority=authority,
                             work_orders=WorkOrdersStandIn(store, now=clock),
                             full_funnel_gate=gate_module, now=clock)
    store.put("campaign", contract_tests.example("campaign"))
    store.put("destination", contract_tests.example("destination"))
    host.keep_file(CLIENT, RUN, "handoff/automation-handoff.json", json.dumps(f26_kit.HANDOFF).encode("utf-8"))
    host.keep_file(CLIENT, RUN, "intake.json", json.dumps(f26_kit.INTAKE).encode("utf-8"))
    host.keep_file(CLIENT, RUN, "emails/1.html", f26_kit.EMAIL_BODY)
    host.keep_file(CLIENT, RUN, "workflows/1.json", json.dumps(f26_kit.SNAPSHOT).encode("utf-8"))
    host.keep_file(CLIENT, RUN, "routing/skill44-handoff.json",
                   json.dumps(f26_kit.SKILL6_HANDOFF).encode("utf-8"))
    export_ws = host.keep_file(CLIENT, RUN, "automation/solo/export.json",
                               json.dumps(f26_kit.DRAFT_EXPORT).encode("utf-8"))
    store.put("automation_wiring", f26_kit._wiring_record(export_ws))
    store.put("automation_review", f26_kit._review_record(f26_kit.REVIEW))
    w = _World()
    w.adapter, w.approvals, w.cc, w.fake = adapter, approvals, cc, fake
    w.host, w.store, w.clock, w.folder = host, store, clock, folder
    w.counter = 0
    return w


def ask(w, kind, action, obj, *, client_id=CLIENT, run_id=RUN, decide=True, approver=f53.OWNER):
    w.counter += 1
    expires = (w.clock() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    request = {"kind": kind, "action": action, "object": dict(obj),
               "plan": "Do this step for the owner.", "audience": "Solo owners", "amount": None,
               "expires_at": expires, "undo": "Put it back as it was."}
    cmd = contract_tests.command("approval.ask", command_id=f"ask-{w.counter}",
                                 request_key=f"ask-key-{w.counter}", client_id=client_id, run_id=run_id)
    cmd["target"] = {"kind": obj["kind"], "id": obj["id"]}
    cmd["inputs"] = {"request": request}
    result = w.approvals.handle(cmd)
    assert result["state"] == "done", result
    rid = result["details"]["approval_id"]
    if decide:
        w.cc.owner_decides(rid, via="page", approver=approver)
    return rid


def minted(w, rid):
    return w.cc.requests[rid]["approval_id"]


def write_call(w, *needle):
    for call in w.fake.calls:
        if all(part in " ".join(call["argv"]) for part in needle):
            return call
    raise AssertionError(f"no Skill 44 call with {needle}: {w.fake.calls}")


class TestRealGateAgreements(unittest.TestCase):
    def test_records_write_passes_the_real_gate_with_the_minted_id(self):
        w = build_real_world(self)
        rid = ask(w, "automation_write", "records.write", RECORDS_OBJ)
        res = w.adapter.handle(f26_kit.command("records.write", approval_refs=[rid]))
        self.assertEqual("done", res["state"], res["message"])
        env = write_call(w, "custom-fields", "create")["environment"]
        launch = w.cc.launch[minted(w, rid)]
        self.assertNotEqual(rid, minted(w, rid))
        self.assertEqual(minted(w, rid), env["CAF_APPROVAL_ID"])
        self.assertEqual(("records.write", "run-a:audience", launch["plan_sha256"]),
                         (env["CAF_WRITE_ACTION"], env["CAF_OBJECT_KEY"], env["CAF_PLAN_SHA256"]))
        self.assertEqual(rid, w.approvals.read(CLIENT, rid)["approval_id"],
                         "the engine's stored approval id stays the request id")

    def test_restore_passes_the_real_gate_with_the_minted_id(self):
        w = build_real_world(self)
        rid = ask(w, "automation_write", "follow_up.restore", WORKFLOW_OBJ)
        res = w.adapter.handle(f26_kit.command("follow_up.restore", target=WORKFLOW_OBJ,
                                               approval_refs=[rid]))
        self.assertEqual("done", res["state"], res["message"])
        env = write_call(w, "workflows", "restore")["environment"]
        self.assertEqual((minted(w, rid), "follow_up.restore", "run-a:solo"),
                         (env["CAF_APPROVAL_ID"], env["CAF_WRITE_ACTION"], env["CAF_OBJECT_KEY"]))

    def test_turn_on_passes_with_a_second_automation_write_yes(self):
        w = build_real_world(self)
        publish_rid = ask(w, "publish", "follow_up.turn_on", WORKFLOW_OBJ)
        write_rid = ask(w, "automation_write", "follow_up.turn_on", WORKFLOW_OBJ)
        res = w.adapter.handle(f26_kit.command("follow_up.turn_on", target=WORKFLOW_OBJ,
                                               approval_refs=[publish_rid, write_rid]))
        self.assertEqual("done", res["state"], res["message"])
        env = write_call(w, "patch-trigger")["environment"]
        launch = w.cc.launch[minted(w, write_rid)]
        self.assertEqual((minted(w, write_rid), "follow_up.turn_on", "run-a:solo",
                          launch["plan_sha256"]),
                         (env["CAF_APPROVAL_ID"], env["CAF_WRITE_ACTION"], env["CAF_OBJECT_KEY"],
                          env["CAF_PLAN_SHA256"]))

    def test_turn_on_with_only_the_publish_yes_is_refused_before_any_child(self):
        w = build_real_world(self)
        publish_rid = ask(w, "publish", "follow_up.turn_on", WORKFLOW_OBJ)
        res = w.adapter.handle(f26_kit.command("follow_up.turn_on", target=WORKFLOW_OBJ,
                                               approval_refs=[publish_rid]))
        self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]), res["message"])
        self.assertIn("automation_write", res["message"])
        self.assertEqual([], w.fake.calls)

    def test_draft_without_a_plan_build_yes_is_refused_before_any_child(self):
        w = build_real_world(self)
        rid = ask(w, "automation_write", "follow_up.draft", WORKFLOW_OBJ)
        res = w.adapter.handle(f26_kit.command("follow_up.draft", target=WORKFLOW_OBJ,
                                               inputs=f26_kit.DRAFT_INPUTS, approval_refs=[rid]))
        self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]), res["message"])
        self.assertIn("plan_build", res["message"])
        self.assertEqual([], w.fake.calls)
        self.assertFalse((w.folder / "runs" / CLIENT / RUN / "automation" / "solo" / "plan-mode.json").exists())

    def test_draft_plan_build_yes_without_the_answers_is_refused_before_any_child(self):
        w = build_real_world(self)
        rid = ask(w, "automation_write", "follow_up.draft", WORKFLOW_OBJ)
        plan_rid = ask(w, "plan_build", "follow_up.draft", WORKFLOW_OBJ)
        res = w.adapter.handle(f26_kit.command("follow_up.draft", target=WORKFLOW_OBJ,
                                               inputs=f26_kit.DRAFT_INPUTS,
                                               approval_refs=[rid, plan_rid]))
        self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]), res["message"])
        self.assertIn("publish:DRAFT", res["message"])
        self.assertEqual([], w.fake.calls)


class TestRealGateRefusalsStartNoChild(unittest.TestCase):
    def _records_case(self, mutate, phrase):
        w = build_real_world(self)
        rid = mutate(w)
        res = w.adapter.handle(f26_kit.command("records.write", approval_refs=[rid]))
        self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]), res["message"])
        self.assertIn(phrase, res["message"].lower())
        self.assertEqual([], w.fake.calls, "no Skill 44 child started")

    def test_undecided_changed_revoked_superseded_expired_and_agent_start_no_child(self):
        def pending(w):
            return ask(w, "automation_write", "records.write", RECORDS_OBJ, decide=False)
        def changed(w):
            rid = ask(w, "automation_write", "records.write", RECORDS_OBJ, decide=False)
            w.cc.owner_changes(rid)
            return rid
        def revoked(w):
            rid = ask(w, "automation_write", "records.write", RECORDS_OBJ)
            w.cc.revoke(minted(w, rid))
            return rid
        def superseded(w):
            rid = ask(w, "automation_write", "records.write", RECORDS_OBJ)
            w.cc.supersede(rid)
            return rid
        def expired(w):
            rid = ask(w, "automation_write", "records.write", RECORDS_OBJ)
            w.cc.expire_launch(minted(w, rid))
            return rid
        def agent(w):
            return ask(w, "automation_write", "records.write", RECORDS_OBJ, approver="operator:api")
        for name, mutate, phrase in (
                ("pending", pending, "pending"), ("changes", changed, "changes"),
                ("revoked", revoked, "revoked"), ("superseded", superseded, "superseded"),
                ("expired", expired, "expired"), ("agent", agent, "agent")):
            with self.subTest(case=name):
                self._records_case(mutate, phrase)

    def test_wrong_client_run_kind_action_or_object_starts_no_child(self):
        def other_client(w):
            return ask(w, "automation_write", "records.write", RECORDS_OBJ, client_id="client-b")
        def other_run(w):
            return ask(w, "automation_write", "records.write", RECORDS_OBJ, run_id="run-b")
        def other_kind(w):
            return ask(w, "publish", "records.write", RECORDS_OBJ)
        def other_action(w):
            return ask(w, "automation_write", "follow_up.restore", RECORDS_OBJ)
        def other_object(w):
            return ask(w, "automation_write", "records.write", {"kind": "field", "id": "run-a:other"})
        for name, mutate, phrase in (("client", other_client, "client"), ("run", other_run, "another"),
                                     ("kind", other_kind, "another kind"),
                                     ("action", other_action, "another action"),
                                     ("object", other_object, "another")):
            with self.subTest(case=name):
                self._records_case(mutate, phrase)


if __name__ == "__main__":
    unittest.main()
