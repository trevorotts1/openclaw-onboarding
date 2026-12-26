"""F26FU2: every write this adapter starts, through Skill 44's REAL gate.

`safety_gate.py`, and for a draft PLAN MODE's own check with `approval_record.py`, run in this process as
`caf` runs them before a write, against the fake Command Center of tests/F53. The owner's yes is asked,
decided and read through the real approvals adapter and F03's real Authority. No network, browser,
credential or home folder: the one door out, `urlopen`, answers from the fake.
"""
import ast
import importlib.util
import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[2]
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))

import f26_kit  # noqa: E402
from ufa.adapters.skill44 import Skill44Adapter  # noqa: E402
from ufa.core.authority.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ENGINE44 = REPOSITORY / "44-convert-and-flow-operator" / "tools" / "engine" / "cli_anything" / "gohighlevel"
f53 = _load("f26fu2_f53_world", HERE.parent / "F53" / "_world.py")
safety_gate = _load("f26fu2_safety_gate", ENGINE44 / "utils" / "safety_gate.py")
approval_record = _load("f26fu2_approval_record",
                        REPOSITORY / "shared-utils" / "signature_launch_contract" / "approval_record.py")


def _plan_mode_check():
    """The CLI's own `_plan_mode_refusal`, taken from its source: the CLI imports `click`, a test may not."""
    source = (ENGINE44 / "gohighlevel_cli.py").read_text(encoding="utf-8")
    found = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef) and node.name == "_plan_mode_refusal"]
    names = {"os": os, "json": json, "_approval_record": lambda: approval_record}
    exec(compile(ast.Module(found, []), "gohighlevel_cli.py", "exec"), names)
    return names["_plan_mode_refusal"]


plan_mode_refusal = _plan_mode_check()
# The commands that write, and the request each one asks the gate about; every other command only reads.
WRITES = {("custom-fields", "create"): ("POST", "https://crm.test/custom-fields/"),
          ("contacts", "add-tag"): ("POST", "https://crm.test/contacts/contact-1/tags"),
          ("contacts", "update"): ("PUT", "https://crm.test/contacts/contact-1"),
          ("workflows", "build"): ("POST", "https://crm.test/workflow/"),
          ("workflows", "patch-trigger"): ("PUT", "https://crm.test/workflow/workflow-1"),
          ("workflows", "restore"): ("PUT", "https://crm.test/workflow/workflow-1")}
FIELD = {"kind": "field", "id": "run-a:audience"}
FLOW = {"kind": "workflow", "id": "run-a:solo"}
CLIENT, RUN = f26_kit.CLIENT, f26_kit.RUN


class GateWorld(f53.World):
    """tests/F53's world with the skill44 module in it; a `caf` child meets the real gate before it writes."""

    def __init__(self, case, *, machine_location=f26_kit.LOCATION):
        # The real gate reads the machine's own clock, so the owner's yes is dated from it.
        super().__init__(now=stand_ins.Clock(datetime.now(timezone.utc).replace(microsecond=0)),
                         settings={**f26_kit.SETTINGS, "MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN,
                                   "GOHIGHLEVEL_LOCATION_ID": machine_location, "COMPANY_SLUG": f53.TENANT})
        case.addCleanup(self.close)
        self.host.skills = dict(f26_kit.SKILL_DIRS)
        f26_kit.seed_run(self.host, self.store)
        self.skill44, self.caf, self.fetched, self.asks = f26_kit.FakeSkill44(), [], [], 0
        self.authority = Authority(approvals=self.adapter, store=self.store, now=self.now)
        gate = stand_ins.ModuleStandIn("full_funnel_gate", now=self.now,
                                       answers={"may_start": {"allowed": True, "missing": []}})
        self.module = Skill44Adapter(host=self.host, store=self.store, authority=self.authority, work_orders=None,
                                     full_funnel_gate=gate, now=self.now)

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        if Path(argv[1]).name == "cc_child.py":
            return super()._child(argv, environment, folder, input_text, timeout_seconds)
        words = [word for word in argv[3:] if word != "--experimental"]
        self.caf.append(words)
        why = self.refusal(words, environment, folder) if tuple(words[:2]) in WRITES else None
        if why:
            return {"exit_code": 1, "output": "", "error_output": why, "timed_out": False}
        return self.skill44(argv, environment, folder, input_text, timeout_seconds)

    def refusal(self, words, environment, folder):
        """What Skill 44 says before this write, or None. The `caf` wrapper names the location so."""
        location = environment.get("CAF_LOCATION_ID") or environment["GOHIGHLEVEL_LOCATION_ID"]
        env = {**environment, "GHL_LOCATION_ID": location, "CAF_ALLOWED_LOCATION_IDS": location,
               "HOME": str(self.folder)}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(urllib.request, "urlopen", self._urlopen), \
                mock.patch.object(safety_gate, "_open_keyed", self._urlopen), \
                mock.patch.object(approval_record, "_open_keyed", self._urlopen):
            if words[1] == "build":
                why = plan_mode_refusal(os.path.join(folder, words[words.index("--plan-mode-file") + 1]))
                if why:
                    return f"PLAN MODE: {why}"
            try:
                method, url = WRITES[tuple(words[:2])]
                safety_gate.check_write(method, url, {}, location_id=location)
            except safety_gate.SafetyRefused as exc:
                return f"SAFETY GATE: {exc}"
        return None

    def _urlopen(self, req, timeout=None):
        status, answer = self.cc.request(req.get_method(), req.full_url, dict(req.headers), req.data, timeout)
        self.fetched.append((req.full_url.rsplit("/", 1)[-1], status))
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "refused", {}, io.BytesIO(b""))
        return io.BytesIO(json.dumps(answer).encode("utf-8"))

    # ---- the owner, and the command that carries the owner's yes ----------------------------------------
    def ask(self, kind, action, thing, *, plan_answers=None, **scope):
        """Ask through the engine's one door; the id that comes back is the one the engine keeps."""
        self.asks += 1
        ask = contract_tests.command("approval.ask", command_id=f"ask-{self.asks}", request_key=f"ask-key-{self.asks}",
                                     **scope)
        request = {
            "kind": kind, "action": action, "object": dict(thing), "plan": f"Do {action} for this campaign.",
            "audience": "Solo owners", "amount": None, "undo": "Put it back as it was.",
            "expires_at": records.time_text(self.now() + timedelta(days=2))}
        if plan_answers is not None:
            request["plan_answers"] = dict(plan_answers)
        ask["inputs"] = {"request": request}
        result = self.adapter.handle(ask)
        assert result["state"] == "done", result
        return result["details"]["approval_id"]

    def yes(self, kind, action, thing, **scope):
        approval_id = self.ask(kind, action, thing, **scope)
        self.cc.owner_decides(approval_id)
        return approval_id

    def minted(self, approval_id):
        return self.cc.requests[approval_id]["approval_id"]

    def send(self, action, refs, target, **changes):
        return self.module.handle(f26_kit.command(action, approval_refs=list(refs), target=dict(target), **changes))


def record_write(what, values):
    return {"inputs": {"what": what, "values": values}}


class TestAnApprovedWritePassesTheRealGate(unittest.TestCase):
    """F26FU2-A1 and the agreeing lines of A3."""

    def passes(self, w, action, refs, target, *, gate_yes, **changes):
        result = w.send(action, refs, target, **changes)
        self.assertEqual("done", result["state"], (result["message"], w.fetched))
        self.assertEqual([(w.minted(gate_yes), 200)], w.fetched, "the gate asked for the minted id, once, and got it")
        return result

    def test_every_records_write_is_let_through(self):
        for what, values, target in (
                ("custom_field", {"name": "Audience"}, FIELD),
                ("contact_tag", {"contact_id": "contact-1", "tags": ["ufa-solo-a"]}, {"kind": "tag", "id": "run-a:solo"}),
                ("contact_field", {"contact_id": "contact-1", "first_name": "Sam"},
                 {"kind": "contact_record", "id": "contact-1"})):
            for action in tables.approved_as("records.write"):  # its own yes, and each larger one that covers it
                with self.subTest(what=what, under=action):
                    w = GateWorld(self)
                    approval_id = w.yes("automation_write", action, target)
                    self.passes(w, "records.write", [approval_id], target, gate_yes=approval_id,
                                **record_write(what, values))

    def test_a_restore_is_let_through_and_the_engine_keeps_the_request_id(self):
        w = GateWorld(self)
        approval_id = w.yes("automation_write", "follow_up.restore", FLOW)
        result = self.passes(w, "follow_up.restore", [approval_id], FLOW, gate_yes=approval_id)
        kept = w.store.find(CLIENT, "automation_wiring")
        self.assertEqual(approval_id, kept[0]["body"]["grant"]["approval_id"])
        receipt = w.host.fetch_file(CLIENT, RUN, result["evidence"]).decode("utf-8")
        for text in (json.dumps(kept), receipt, json.dumps(result)):
            self.assertNotIn(w.minted(approval_id), text, "the minted id is handed to Skill 44 and kept nowhere")

    def test_a_switch_on_is_let_through_under_its_two_yeses(self):
        w = GateWorld(self)
        publish = w.yes("publish", "follow_up.turn_on", FLOW)
        write = w.yes("automation_write", "follow_up.turn_on", FLOW)
        self.passes(w, "follow_up.turn_on", [publish, write], FLOW, gate_yes=write)
        body = w.store.find(CLIENT, "automation_wiring")[0]["body"]
        self.assertEqual(("turned_on", "publish", publish),
                         (body["state"], body["grant"]["kind"], body["grant"]["approval_id"]))

    def test_the_real_gate_answers_404_to_the_request_id_and_refuses_another_location(self):
        w = GateWorld(self)
        approval_id = w.yes("automation_write", "records.write", FIELD)
        environment = {**f26_kit.SETTINGS, "MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN,
                       "CAF_WRITE_ACTION": "records.write", "CAF_OBJECT_KEY": FIELD["id"],
                       "CAF_PLAN_SHA256": w.cc.requests[approval_id]["plan_sha256"]}
        for given, status in ((approval_id, 404), (w.minted(approval_id), 200)):
            why = w.refusal(["custom-fields", "create"], {**environment, "CAF_APPROVAL_ID": given}, str(w.folder))
            self.assertEqual((given, status), w.fetched[-1])
            self.assertEqual(status == 200, why is None, why)

        elsewhere = GateWorld(self, machine_location="location-b")
        approval_id = elsewhere.yes("automation_write", "records.write", FIELD)
        result = elsewhere.send("records.write", [approval_id], FIELD, **record_write("custom_field", {"name": "Audience"}))
        self.assertEqual("failed", result["state"])
        self.assertIn("mismatched: location_id.", result["message"])


class TestWhatIsNotAnOwnersYesStartsNoChild(unittest.TestCase):
    """F26FU2-A2."""

    def refused(self, w, result, words):
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]), result["message"])
        self.assertIn(words, result["message"])
        self.assertTrue(result["recovery_action"])
        self.assertEqual([], w.caf, "no Skill 44 child was started")

    def test_each_reason_is_said_and_nothing_is_started(self):
        own = ("automation_write", "records.write", FIELD)
        cases = (
            ("undecided", own, {}, None, "pending"),
            ("changes asked", own, {}, lambda w, i: w.cc.owner_changes(i), "changes_requested"),
            ("request ran out", own, {}, lambda w, i: w.cc.expire_request(i), "expired"),
            ("revoked", own, {}, lambda w, i: (w.cc.owner_decides(i), w.cc.revoke(w.minted(i))), "revoked"),
            ("superseded", own, {}, lambda w, i: (w.cc.owner_decides(i), w.cc.supersede(i)), "superseded"),
            ("yes ran out", own, {}, lambda w, i: (w.cc.owner_decides(i), w.cc.expire_launch(w.minted(i))), "expired"),
            ("decided by an agent", own, {}, lambda w, i: w.cc.owner_decides(i, approver="operator:api"),
             "the owner did not decide it"),
            ("another client", own, {"client_id": "client-b"}, lambda w, i: w.cc.owner_decides(i),
             "no such approval for this client"),
            ("another run", own, {"run_id": "run-b"}, lambda w, i: w.cc.owner_decides(i),
             "another location or campaign"),
            ("another kind", ("publish", "records.write", FIELD), {}, lambda w, i: w.cc.owner_decides(i),
             "another kind of approval"),
            ("another object", ("automation_write", "records.write", {"kind": "field", "id": "run-a:other"}), {},
             lambda w, i: w.cc.owner_decides(i), "another version or another thing"),
            ("another action", ("automation_write", "follow_up.restore", FIELD), {},
             lambda w, i: w.cc.owner_decides(i), "another action"))
        for name, asked, scope, then, words in cases:
            with self.subTest(name):
                w = GateWorld(self)
                approval_id = w.ask(*asked, **scope)
                if then:
                    then(w, approval_id)
                self.refused(w, w.send("records.write", [approval_id], FIELD,
                                       **record_write("custom_field", {"name": "Audience"})), words)

    def test_a_yes_taken_back_after_the_check_stops_the_write_at_the_moment_of_action(self):
        for action, target, kinds in (("records.write", FIELD, ("automation_write",)),
                                      ("follow_up.restore", FLOW, ("automation_write",)),
                                      ("follow_up.turn_on", FLOW, ("publish", "automation_write"))):
            with self.subTest(action):
                w = GateWorld(self)
                refs = [w.yes(kind, action, target) for kind in kinds]
                check = w.authority.check

                def then_taken_back(command, kind, object_ref, **more):
                    grant = check(command, kind, object_ref, **more)
                    if kind == "automation_write":
                        w.cc.revoke(w.minted(refs[-1]))
                    return grant

                w.authority.check = then_taken_back
                self.refused(w, w.send(action, refs, target), "revoked")


class TestAYesSkill44WouldNotTakeIsNamedBeforeTheChild(unittest.TestCase):
    """The other lines of F26FU2-A3."""

    def names(self, w, result, mismatch, *words):
        retry = "after_owner" if mismatch == "kind" else "never"  # no new yes can carry the scope today
        self.assertEqual(("refused", "not_authorized", retry, [mismatch]),
                         (result["state"], result["failure_code"], result["retry"],
                          result["details"].get("gate_mismatch")), result["message"])
        for word in words:
            self.assertIn(word, result["message"])
        self.assertEqual([], w.caf, "no Skill 44 child was started")

    def test_a_switch_on_with_only_the_publish_yes(self):
        w = GateWorld(self)
        publish = w.yes("publish", "follow_up.turn_on", FLOW)
        self.names(w, w.send("follow_up.turn_on", [publish], FLOW), "kind", "automation_write", "publish")
        # and why: the real gate, given that publish yes
        why = w.refusal(["workflows", "patch-trigger"], {
            **f26_kit.SETTINGS, "MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN,
            "CAF_APPROVAL_ID": w.minted(publish), "CAF_WRITE_ACTION": "follow_up.turn_on",
            "CAF_OBJECT_KEY": FLOW["id"], "CAF_PLAN_SHA256": w.cc.requests[publish]["plan_sha256"]}, str(w.folder))
        self.assertIn("mismatched: kind.", why)

    def draft(self, w, *refs):
        return w.send("follow_up.draft", refs, FLOW, inputs=f26_kit.DRAFT_INPUTS)

    def plan_mode(self, w, approval_id):
        path = Path(w.folder) / "plan-mode.json"
        path.write_text(json.dumps({"approval_id": w.minted(approval_id), "publish_intent": "DRAFT", "re_entry": "ONCE",
                                    "plan_hash": w.cc.requests[approval_id]["plan_sha256"]}), encoding="utf-8")
        return w.refusal(["workflows", "build", "--plan-mode-file", path.name],
                         {**f26_kit.SETTINGS, "MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN,
                          "COMPANY_SLUG": f53.TENANT}, str(w.folder))

    def test_a_draft_is_refused_for_its_kind_and_then_for_its_scope(self):
        w = GateWorld(self)
        write = w.yes("automation_write", "follow_up.draft", FLOW)
        self.names(w, self.draft(w, write), "kind", "plan_build", "publish:DRAFT", "reentry:ONCE")
        self.assertEqual("PLAN MODE: approval_not_verified APPROVAL-KIND", self.plan_mode(w, write))

        plan = w.yes("plan_build", "follow_up.draft", FLOW)
        self.names(w, self.draft(w, write, plan), "scope", "publish:DRAFT", "reentry:ONCE")
        self.assertEqual("PLAN MODE: approval_not_verified APPROVAL-SCOPE", self.plan_mode(w, plan))

    def test_answers_an_agent_relayed_inside_the_scope_text_are_not_the_owners(self):
        """Command Center repeats an agent's relayed words in the text scope; neither side takes them for an answer."""
        w = GateWorld(self)
        write = w.yes("automation_write", "follow_up.draft", FLOW)
        plan = w.yes("plan_build", "follow_up.draft", FLOW,
                     plan_answers={"publish": "DRAFT", "reentry": "ONCE"})
        w.cc.corrupt_launch(w.minted(plan), scope="yes, publish:DRAFT, reentry:ONCE, please")
        self.assertEqual("PLAN MODE: approval_not_verified APPROVAL-SCOPE", self.plan_mode(w, plan))
        w.fetched.clear()
        self.names(w, self.draft(w, write, plan), "scope", "publish:DRAFT", "reentry:ONCE")

    def test_a_draft_passes_both_real_gates_with_the_owners_answers_on_the_request(self):
        """F26FU4-A4: the plan_build yes carries plan_answers; Command Center answers them as the record's scope list."""
        for reentry, inputs in (("ONCE", f26_kit.DRAFT_INPUTS),
                                ("ALLOW-MULTIPLE", {**f26_kit.DRAFT_INPUTS, "re_entry": "multiple"})):
            with self.subTest(reentry):
                w = GateWorld(self)
                write = w.yes("automation_write", "follow_up.draft", FLOW)
                plan = w.yes("plan_build", "follow_up.draft", FLOW,
                             plan_answers={"publish": "DRAFT", "reentry": reentry})
                self.assertEqual({"publish": "DRAFT", "reentry": reentry}, w.cc.requests[plan]["plan_answers"])
                self.assertEqual(["publish:DRAFT", f"reentry:{reentry}"],
                                 w.cc.launch[w.minted(plan)]["scope"])
                result = w.send("follow_up.draft", [write, plan], FLOW, inputs=inputs)
                self.assertEqual("done", result["state"], (result["message"], w.fetched))
                self.assertEqual([(w.minted(plan), 200), (w.minted(write), 200)], w.fetched)
                body = w.store.find(CLIENT, "automation_wiring")[0]["body"]
                self.assertEqual((inputs["re_entry"], "draft"), (body["re_entry"], body["publish_intent"]))

    def test_the_built_reentry_must_be_the_reentry_the_owner_answered(self):
        """F26FU4-A4: when the owner's answer and the draft differ, nothing is built and the Result says so."""
        for answered, asked in (("ALLOW-MULTIPLE", "once"), ("ONCE", "multiple")):
            with self.subTest(answered=answered, asked=asked):
                w = GateWorld(self)
                write = w.yes("automation_write", "follow_up.draft", FLOW)
                plan = w.yes("plan_build", "follow_up.draft", FLOW,
                             plan_answers={"publish": "DRAFT", "reentry": answered})
                wanted = "ONCE" if asked == "once" else "ALLOW-MULTIPLE"
                result = w.send("follow_up.draft", [write, plan], FLOW,
                                inputs={**f26_kit.DRAFT_INPUTS, "re_entry": asked})
                self.names(w, result, "scope", f"reentry:{wanted}")
                self.assertNotIn(answered, result["message"].replace(f"reentry:{wanted}", ""))


if __name__ == "__main__":
    unittest.main()
