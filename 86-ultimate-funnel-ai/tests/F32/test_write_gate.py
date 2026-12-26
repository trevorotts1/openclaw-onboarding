"""F26FU3: making a pipeline through Skill 44's REAL gate.

The plan is F32's own; the owner's yes is asked, decided and read through the real approvals adapter
(F53's fake Command Center) and F03's real Authority; `safety_gate.py` runs in this process as `caf`
runs it before the pipeline create. At the base this module handed the gate the request id, and the
gate answered 404.
"""
import importlib.util
import io
import json
import os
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
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(HERE))

import test_bindings as f32  # noqa: E402
from ufa.adapters.access.access import Access  # noqa: E402
from ufa.adapters.approvals import Approvals, cc_child  # noqa: E402
from ufa.core.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.store import Store, StoreConnector  # noqa: E402
from ufa.installation import snapshot  # noqa: E402
from ufa.installation.bindings import SnapshotBindings  # noqa: E402
from ufa.installation.bindings.bindings import GIVEN_BY_OWNER  # noqa: E402

PIPELINE = f32.PIPELINE


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


f53 = _load("f26fu3_f32_f53_world", HERE.parent / "F53" / "_world.py")
safety_gate = _load("f26fu3_f32_safety_gate",
                    REPOSITORY / "44-convert-and-flow-operator" / "tools" / "engine" / "cli_anything" / "gohighlevel" / "utils" / "safety_gate.py")


class GateWorld:
    """F32's world with the real approvals adapter and the real gate in front of the pipeline write."""

    def __init__(self, case):
        self._folder = tempfile.TemporaryDirectory()
        case.addCleanup(self._folder.cleanup)
        self.folder = Path(self._folder.name)
        self.now = stand_ins.Clock(datetime.now(timezone.utc).replace(microsecond=0))
        self.cc = f53.FakeCommandCenter(clock=self.now)
        self.location = f32.Location()
        self.fetched, self.asks, self.number = [], 0, 0
        settings = {"GOHIGHLEVEL_API_KEY": "made-up-access-value", "GOHIGHLEVEL_LOCATION_ID": "location-a",
                    "MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN, "COMPANY_SLUG": f53.TENANT}
        self.host = stand_ins.OpenClawHostStandIn(self.folder / "workspace", settings=settings, child=self._child,
                                                  skills={44: "skills/44"},
                                                  connect=lambda: StoreConnector().connect(str(self.folder / "store.db")))
        self.store = Store(host=self.host, now=self.now)
        case.addCleanup(self.store._conn.close)
        for name in ("binding", "campaign"):
            self.store.put(name, contract_tests.example(name))
        self.approvals_store = stand_ins.StoreStandIn(host=self.host, now=self.now)
        self.adapter = Approvals(self.host, self.approvals_store, now=self.now)
        self.authority = Authority(self.adapter, self.store, self.now)
        self.module = self._module()

    def _module(self, manifest=None):
        return SnapshotBindings(host=self.host, store=self.store, authority=self.authority, now=self.now,
                                manifest=manifest, access=Access(self.store, host=self.host, now=self.now))

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        if Path(argv[1]).name == "cc_child.py":
            answer = cc_child.execute(input_text, environ=environment, request=self.cc.request)
            return {"exit_code": 0, "output": json.dumps(answer), "error_output": "", "timed_out": False}
        words = argv[5:]
        if words[:2] == ["pipelines", "create"]:
            why = self.refusal(argv[4], environment)
            if why:
                self.location.calls.append(words)
                return {"exit_code": 1, "output": "", "error_output": why, "timed_out": False}
        return self.location(argv, environment, folder, input_text, timeout_seconds)

    def refusal(self, location_id, environment):
        env = {**environment, "GHL_LOCATION_ID": location_id, "CAF_ALLOWED_LOCATION_IDS": location_id,
               "MISSION_CONTROL_URL": f53.BASE, "MC_API_TOKEN": f53.TOKEN, "HOME": str(self.folder)}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(urllib.request, "urlopen", self._urlopen), \
                mock.patch.object(safety_gate, "_open_keyed", self._urlopen):
            try:
                safety_gate.check_write("POST", "https://crm.test/opportunity/pipelines/", {}, location_id=location_id)
            except safety_gate.SafetyRefused as exc:
                return f"SAFETY GATE: {exc}"
        return None

    def _urlopen(self, req, timeout=None):
        status, answer = self.cc.request(req.get_method(), req.full_url, dict(req.headers), req.data, timeout)
        self.fetched.append((req.full_url.rsplit("/", 1)[-1], status))
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "refused", {}, io.BytesIO(b""))
        return io.BytesIO(json.dumps(answer).encode("utf-8"))

    # ---- commands, the plan, and the owner's yes --------------------------------------------------------
    def command(self, action, target="binding-a", inputs=None, **changes):
        self.number += 1
        return records.new("command", **{**{name: value for name, value in contract_tests.example("command").items() if name != "schema_version"},
                                         "command_id": f"command-{self.number}", "request_key": f"request-{self.number}", "action": action,
                                         "target": target if isinstance(target, dict) else {"kind": "binding", "id": target}, "expected_revision": 0, "inputs": inputs or {}, **changes})

    def handle(self, action, *args, **more):
        return records.check("result", self.module.handle(self.command(action, *args, **more)))

    def plan(self):
        result = self.handle("snapshot.plan", inputs={"given": {name: [] for name in GIVEN_BY_OWNER}})
        assert result["state"] == "done", result
        return result["details"]

    def ask_raw(self, request, **scope):
        self.asks += 1
        asked = contract_tests.command("approval.ask", command_id=f"ask-{self.asks}", request_key=f"ask-key-{self.asks}",
                                       **scope)
        asked["inputs"] = {"request": request}
        result = self.adapter.handle(asked)
        assert result["state"] == "done", result
        return result["details"]["approval_id"]

    def yes(self, request, **scope):
        approval_id = self.ask_raw(request, **scope)
        self.cc.owner_decides(approval_id)
        return approval_id

    def minted(self, approval_id):
        return self.cc.requests[approval_id]["approval_id"]

    def install(self, planned, refs):
        return self.handle("snapshot.install", planned["plan_id"], approval_refs=list(refs))


class TestAPipelineThroughTheRealGate(unittest.TestCase):

    def test_the_pipeline_is_made_under_the_minted_yes(self):
        w = GateWorld(self)
        planned = w.plan()
        request_id = w.yes(planned["approval_request"])
        result = w.install(planned, [request_id])
        self.assertEqual("waiting_on_owner", result["state"], (result["message"], w.fetched))
        self.assertEqual([PIPELINE], result["details"]["made"])
        self.assertEqual(1, len(w.location.writes))
        self.assertEqual(1, len(w.location.lists["pipelines"]))
        env = w.location.writes[0]["environment"]
        self.assertEqual(w.minted(request_id), env["CAF_APPROVAL_ID"])
        self.assertEqual("snapshot.install", env["CAF_WRITE_ACTION"])
        self.assertEqual(planned["plan_id"], env["CAF_OBJECT_KEY"])
        self.assertEqual(w.cc.requests[request_id]["plan_sha256"], env["CAF_PLAN_SHA256"])
        self.assertEqual("true", env["CAF_DRAFT_ONLY"])
        self.assertEqual([(w.minted(request_id), 200)], w.fetched)

    def test_the_real_gate_answers_404_to_the_request_id(self):
        w = GateWorld(self)
        planned = w.plan()
        request_id = w.yes(planned["approval_request"])
        base = {"CAF_WRITE_ACTION": "snapshot.install", "CAF_OBJECT_KEY": planned["plan_id"],
                "CAF_PLAN_SHA256": w.cc.requests[request_id]["plan_sha256"]}
        for given, status in ((request_id, 404), (w.minted(request_id), 200)):
            why = w.refusal("location-a", {**base, "CAF_APPROVAL_ID": given})
            self.assertEqual((given, status), w.fetched[-1])
            self.assertEqual(status == 200, why is None, why)


class TestNoYesStartsNoPipeline(unittest.TestCase):
    """F26FU3-A3 for pipelines."""

    def test_each_reason_is_said_and_nothing_is_started(self):
        cases = (
            ("undecided", {}, lambda w, i: None, "pending"),
            ("changes asked", {}, lambda w, i: w.cc.owner_changes(i), "changes_requested"),
            ("request ran out", {}, lambda w, i: w.cc.expire_request(i), "expired"),
            ("revoked", {}, lambda w, i: (w.cc.owner_decides(i), w.cc.revoke(w.minted(i))), "revoked"),
            ("superseded", {}, lambda w, i: (w.cc.owner_decides(i), w.cc.supersede(i)), "superseded"),
            ("yes ran out", {}, lambda w, i: (w.cc.owner_decides(i), w.cc.expire_launch(w.minted(i))), "expired"),
            ("decided by an agent", {}, lambda w, i: w.cc.owner_decides(i, approver="operator:api"),
             "the owner did not decide it"),
            ("another client", {"client_id": "client-b"}, lambda w, i: w.cc.owner_decides(i),
             "no such approval for this client"),
            ("another run", {"run_id": "run-b"}, lambda w, i: w.cc.owner_decides(i),
             "another location or campaign"),
            ("another kind", {}, lambda w, i: w.cc.owner_decides(i), "another kind of approval"),
            ("another action", {}, lambda w, i: w.cc.owner_decides(i), "another action"),
            ("another object", {}, lambda w, i: w.cc.owner_decides(i), "another version or another thing"),
        )
        for name, scope, then, words in cases:
            with self.subTest(name):
                w = GateWorld(self)
                planned = w.plan()
                calls_after_plan = len(w.location.calls)
                request = dict(planned["approval_request"])
                if name == "another kind":
                    request["kind"] = "publish"
                elif name == "another action":
                    request["action"] = "snapshot.retire"
                elif name == "another object":
                    request["object"] = {"kind": "binding", "id": "snapshot-plan:another"}
                if name == "undecided":
                    approval_id = w.ask_raw(request, **scope)
                elif name in ("another kind", "another action", "another object", "another client", "another run"):
                    approval_id = w.yes(request, **scope)
                else:
                    approval_id = w.ask_raw(request, **scope)
                    then(w, approval_id)
                result = w.install(planned, [approval_id])
                self.assertEqual(("refused", "not_authorized", "after_owner"),
                                 (result["state"], result["failure_code"], result["retry"]), result["message"])
                self.assertIn(words, result["message"])
                self.assertEqual([], w.location.writes)
                self.assertEqual(calls_after_plan, len(w.location.calls), "no Skill 44 child was started")
                self.assertEqual([], w.fetched)

    def test_a_yes_taken_back_after_the_check_stops_the_write(self):
        w = GateWorld(self)
        planned = w.plan()
        request_id = w.yes(planned["approval_request"])
        check, count = w.authority.check, [0]

        def taken_back(command, kind, object_ref, **more):
            grant = check(command, kind, object_ref, **more)
            count[0] += 1
            if count[0] == 2:
                w.cc.revoke(w.minted(request_id))
            return grant

        w.authority.check = taken_back
        result = w.install(planned, [request_id])
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), result["message"])
        self.assertIn("revoked", result["message"])
        self.assertEqual([], w.location.writes, "the write child never started")

    def two_pipelines(self, w):
        manifest = snapshot.build_manifest()
        next(entry for entry in manifest["entries"] if entry["class"] == "crm_pipeline")["items"].append("second-pipeline")
        w.module = w._module(manifest)
        return w.plan()

    def test_the_yes_is_read_again_before_each_pipeline(self):
        w = GateWorld(self)
        planned = self.two_pipelines(w)
        request_id = w.yes(planned["approval_request"])
        original, seen = w.adapter.read_for_write_gate, []

        def counting(client_id, run_id, approval_id):
            seen.append(approval_id)
            return original(client_id, run_id, approval_id)

        w.adapter.read_for_write_gate = counting
        result = w.install(planned, [request_id])
        self.assertEqual("waiting_on_owner", result["state"], (result["message"], w.fetched))
        self.assertEqual(2, len(w.location.writes))
        self.assertEqual([request_id] * 2, seen, "read again before each create")
        self.assertEqual([(w.minted(request_id), 200)] * 2, w.fetched)

    def test_a_yes_taken_back_between_pipelines_stops_the_rest(self):
        w = GateWorld(self)
        planned = self.two_pipelines(w)
        request_id = w.yes(planned["approval_request"])
        original, state = w.adapter.read_for_write_gate, {"reads": 0}

        def revoking(client_id, run_id, approval_id):
            state["reads"] += 1
            if state["reads"] == 2:
                w.cc.revoke(w.minted(approval_id))
            return original(client_id, run_id, approval_id)

        w.adapter.read_for_write_gate = revoking
        result = w.install(planned, [request_id])
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), result["message"])
        self.assertIn("revoked", result["message"])
        self.assertEqual(1, len(w.location.writes), "only the first pipeline was made before the yes was taken back")


if __name__ == "__main__":
    unittest.main()
