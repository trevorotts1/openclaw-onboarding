"""F26FU3: making a custom field through Skill 44's REAL gate.

The owner's yes is asked, decided and read through the real approvals adapter (F53's fake Command
Center) and F03's real Authority; `safety_gate.py` runs in this process as `caf` runs it before the
create. At the base this module handed the gate the request id and its own digest, and the gate
answered 404.
"""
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
ENGINE = HERE.parents[1]
REPOSITORY = ENGINE.parent
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(HERE))

import test_forms as f24  # noqa: E402
from ufa.adapters.forms import Forms  # noqa: E402
from ufa.core.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


f53 = _load("f26fu3_f24_f53_world", HERE.parent / "F53" / "_world.py")
safety_gate = _load("f26fu3_f24_safety_gate",
                    REPOSITORY / "44-convert-and-flow-operator" / "tools" / "engine" / "cli_anything" / "gohighlevel" / "utils" / "safety_gate.py")


class GateWorld(f53.World):
    """F53's world with the forms module in it; a field create meets the real gate first."""

    def __init__(self, case):
        super().__init__(now=stand_ins.Clock(datetime.now(timezone.utc).replace(microsecond=0)),
                         settings={"MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN,
                                   "CAF_ALLOWED_LOCATION_IDS": "location-a", "GOHIGHLEVEL_LOCATION_ID": "location-a",
                                   "GOHIGHLEVEL_API_KEY": "made-up-access-value"})
        case.addCleanup(self.close)
        self.host.skills = {44: "skills/44-convert-and-flow-operator"}
        self.fake = f24.FakeCaf()
        self.caf_calls, self.fetched, self.asks = [], [], 0
        self.authority = Authority(self.adapter, self.store, self.now)
        access = stand_ins.ModuleStandIn("access", answers={"binding": contract_tests.example("binding")})
        self.forms = Forms(host=self.host, authority=self.authority, access=access, now=self.now)

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        if Path(argv[1]).name == "cc_child.py":
            return super()._child(argv, environment, folder, input_text, timeout_seconds)
        self.caf_calls.append(list(argv))
        if "custom-fields" in argv and "create" in argv:
            why = self.refusal(argv, environment)
            if why:
                return {"exit_code": 1, "output": "", "error_output": why, "timed_out": False}
        return self.fake(argv, environment, folder, input_text, timeout_seconds)

    def refusal(self, argv, environment):
        location = argv[argv.index("--location-id") + 1]
        env = {**environment, "GHL_LOCATION_ID": location, "CAF_ALLOWED_LOCATION_IDS": location,
               "MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN, "HOME": str(self.folder)}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(urllib.request, "urlopen", self._urlopen), \
                mock.patch.object(safety_gate, "_open_keyed", self._urlopen):
            try:
                safety_gate.check_write("POST", "https://crm.test/custom-fields/", {}, location_id=location)
            except safety_gate.SafetyRefused as exc:
                return f"SAFETY GATE: {exc}"
        return None

    def _urlopen(self, req, timeout=None):
        status, answer = self.cc.request(req.get_method(), req.full_url, dict(req.headers), req.data, timeout)
        self.fetched.append((req.full_url.rsplit("/", 1)[-1], status))
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "refused", {}, io.BytesIO(b""))
        return io.BytesIO(json.dumps(answer).encode("utf-8"))

    def ask(self, kind, action, thing, **scope):
        self.asks += 1
        asked = contract_tests.command("approval.ask", command_id=f"ask-{self.asks}", request_key=f"ask-key-{self.asks}",
                                       **scope)
        asked["inputs"] = {"request": {
            "kind": kind, "action": action, "object": dict(thing), "plan": f"Do {action} for this campaign.",
            "audience": "Solo owners", "amount": None, "undo": "Put it back as it was.",
            "expires_at": records.time_text(self.now() + timedelta(days=2))}}
        result = self.adapter.handle(asked)
        assert result["state"] == "done", result
        return result["details"]["approval_id"]

    def yes(self, kind, action, thing, **scope):
        approval_id = self.ask(kind, action, thing, **scope)
        self.cc.owner_decides(approval_id)
        return approval_id

    def minted(self, approval_id):
        return self.cc.requests[approval_id]["approval_id"]

    def creates(self):
        return [call for call in self.fake.calls if "create" in call]


class TestAFieldCreateThroughTheRealGate(unittest.TestCase):

    def test_a_field_create_passes_the_real_gate_with_the_minted_yes(self):
        w = GateWorld(self)
        cmd = f24.ask(approval_refs=[])
        request_id = w.yes("automation_write", "form.prerequisites", cmd["target"])
        cmd["approval_refs"] = [request_id]
        result = records.check("result", w.forms.handle(cmd))
        self.assertEqual("done", result["state"], (result["message"], w.fetched))
        creates = w.creates()
        self.assertEqual(1, len(creates))
        env = w.fake.environments[w.fake.calls.index(creates[0])]
        self.assertEqual(w.minted(request_id), env["CAF_APPROVAL_ID"])
        self.assertEqual("form.prerequisites", env["CAF_WRITE_ACTION"])
        self.assertEqual(cmd["target"]["id"], env["CAF_OBJECT_KEY"])
        self.assertEqual(w.cc.requests[request_id]["plan_sha256"], env["CAF_PLAN_SHA256"])
        self.assertEqual([(w.minted(request_id), 200)], w.fetched)
        plan_text = w.host.fetch_file("client-a", "run-a", result["details"]["plan_file"]).decode("utf-8")
        self.assertNotIn(w.minted(request_id), plan_text + json.dumps(result), "the engine keeps the request id")

    def test_the_real_gate_answers_404_to_the_request_id(self):
        w = GateWorld(self)
        cmd = f24.ask(approval_refs=[])
        request_id = w.yes("automation_write", "form.prerequisites", cmd["target"])
        base = {"CAF_WRITE_ACTION": "form.prerequisites", "CAF_OBJECT_KEY": cmd["target"]["id"],
                "CAF_PLAN_SHA256": w.cc.requests[request_id]["plan_sha256"]}
        argv = ["caf", "--location-id", "location-a", "--json", "custom-fields", "create"]
        for given, status in ((request_id, 404), (w.minted(request_id), 200)):
            why = w.refusal(argv, {**base, "CAF_APPROVAL_ID": given})
            self.assertEqual((given, status), w.fetched[-1])
            self.assertEqual(status == 200, why is None, why)


class TestNoYesStartsNoCreate(unittest.TestCase):
    """F26FU3-A3 for custom fields."""

    def test_each_reason_is_said_and_nothing_is_started(self):
        own = ("automation_write", "form.prerequisites")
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
            ("another kind", ("publish", "form.prerequisites"), {}, lambda w, i: w.cc.owner_decides(i),
             "another kind of approval"),
            ("another action", ("automation_write", "records.write"), {}, lambda w, i: w.cc.owner_decides(i),
             "another action"),
            ("another object", own, {}, lambda w, i: w.cc.owner_decides(i), "another version or another thing"),
        )
        for name, (kind, action), scope, then, words in cases:
            with self.subTest(name):
                w = GateWorld(self)
                cmd = f24.ask(approval_refs=[])
                thing = {"kind": "form", "id": "run-a:other"} if name == "another object" else cmd["target"]
                approval_id = w.ask(kind, action, thing, **scope)
                if then:
                    then(w, approval_id)
                cmd["approval_refs"] = [approval_id]
                result = records.check("result", w.forms.handle(cmd))
                self.assertEqual(("refused", "not_authorized", "after_owner"),
                                 (result["state"], result["failure_code"], result["retry"]), result["message"])
                self.assertIn(words, result["message"])
                self.assertTrue(result["recovery_action"])
                self.assertEqual([], w.fake.calls, "no Skill 44 child was started")
                self.assertEqual([], w.fetched)

    def test_a_yes_taken_back_after_the_check_stops_the_create(self):
        w = GateWorld(self)
        cmd = f24.ask(approval_refs=[])
        request_id = w.yes("automation_write", "form.prerequisites", cmd["target"])
        cmd["approval_refs"] = [request_id]
        check = w.authority.check

        def then_taken_back(command, kind, object_ref, **more):
            grant = check(command, kind, object_ref, **more)
            w.cc.revoke(w.minted(request_id))
            return grant

        w.authority.check = then_taken_back
        result = records.check("result", w.forms.handle(cmd))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), result["message"])
        self.assertIn("revoked", result["message"])
        self.assertEqual([], w.creates(), "the write child never started")
        self.assertEqual([], w.fetched)

    def test_the_yes_is_read_again_before_each_field(self):
        w = GateWorld(self)
        fields = [{"key": "ufa_audience", "label": "Audience", "type": "text"},
                  {"key": "ufa_topic", "label": "Topic", "type": "text"}]
        cmd = f24.ask(approval_refs=[], fields=fields, tags=[])
        request_id = w.yes("automation_write", "form.prerequisites", cmd["target"])
        cmd["approval_refs"] = [request_id]
        original, seen = w.adapter.read_for_write_gate, []

        def counting(client_id, run_id, approval_id):
            seen.append(approval_id)
            return original(client_id, run_id, approval_id)

        w.adapter.read_for_write_gate = counting
        result = records.check("result", w.forms.handle(cmd))
        self.assertEqual("done", result["state"], (result["message"], w.fetched))
        self.assertEqual(3, len(w.creates()), "the two fields and the visit reference")
        self.assertEqual([request_id] * 3, seen, "read again before each create")
        self.assertEqual([(w.minted(request_id), 200)] * 3, w.fetched)

    def test_a_yes_taken_back_between_fields_stops_the_rest(self):
        w = GateWorld(self)
        fields = [{"key": "ufa_audience", "label": "Audience", "type": "text"},
                  {"key": "ufa_topic", "label": "Topic", "type": "text"}]
        cmd = f24.ask(approval_refs=[], fields=fields, tags=[])
        request_id = w.yes("automation_write", "form.prerequisites", cmd["target"])
        cmd["approval_refs"] = [request_id]
        original, state = w.adapter.read_for_write_gate, {"reads": 0}

        def revoking(client_id, run_id, approval_id):
            state["reads"] += 1
            if state["reads"] == 2:
                w.cc.revoke(w.minted(approval_id))
            return original(client_id, run_id, approval_id)

        w.adapter.read_for_write_gate = revoking
        result = records.check("result", w.forms.handle(cmd))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), result["message"])
        self.assertIn("revoked", result["message"])
        self.assertEqual(1, len(w.creates()), "only the first field was made before the yes was taken back")


if __name__ == "__main__":
    unittest.main()
