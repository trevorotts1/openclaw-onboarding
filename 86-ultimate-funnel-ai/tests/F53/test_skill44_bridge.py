"""F26FU1-A1/A2/A4: the Skill 44 gate bridge in `ufa/adapters/approvals/` maps a request id to the
minted launch approval id from the same verified decision, refuses anything else in plain words,
and never creates or decides an approval. The engine's stored id stays the request id."""
from __future__ import annotations

import sys
import unittest

from _world import OWNER, World  # noqa: E402
from test_bridge import ask_ok, make_request  # noqa: E402
from ufa.adapters.approvals import Skill44Gate, Skill44GateStandIn  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized  # noqa: E402

OBJ = {"kind": "field", "id": "run-a:audience"}


def grant_for(approval_id, kind="automation_write", action="records.write"):
    return {"grant_id": f"grant:{approval_id}", "approval_id": approval_id, "client_id": "client-a",
            "location_id": "location-a", "kind": kind, "actor": "owner-1", "action": action,
            "object": dict(OBJ), "amount": None, "expires_at": "2027-01-01T00:00:00Z",
            "recovery": "Put it back."}


def command_for(action="records.write", target=None, **more):
    cmd = contract_tests.command(action, approval_refs=[])
    cmd["target"] = target or {"kind": OBJ["kind"], "id": OBJ["id"]}
    cmd.update(more)
    return cmd


class TestSkill44Bridge(unittest.TestCase):
    def _approved(self, w, kind="automation_write", action="records.write", obj=None, **more):
        self._number = getattr(self, "_number", 0) + 1
        more.setdefault("plan", f"Do the step, number {self._number}.")
        rid, _ = ask_ok(w, make_request(kind, action, obj or OBJ, **more),
                        command_id=f"ask-{kind}-{action}-{self._number}",
                        request_key=f"key-{kind}-{action}-{self._number}")
        w.cc.owner_decides(rid, via="page")
        return rid

    def test_resolve_returns_the_minted_record_fields_from_the_verified_decision(self):
        with World() as w:
            rid = self._approved(w)
            minted = w.cc.requests[rid]["approval_id"]
            resolved = Skill44Gate(w.adapter).resolve(command_for(), grant_for(rid),
                                                      kind="automation_write")
            self.assertNotEqual(rid, minted)
            self.assertEqual((minted, "automation_write", "location-a", "records.write",
                              "run-a:audience", w.cc.launch[minted]["plan_sha256"]),
                             (resolved["approval_id"], resolved["kind"], resolved["location_id"],
                              resolved["action"], resolved["object_key"], resolved["plan_sha256"]))
            self.assertEqual(rid, w.adapter.read("client-a", rid)["approval_id"],
                             "the engine's stored approval id stays the request id")
            self.assertEqual(1, w.cc.mints, "resolving a decision never mints an approval")

    def test_a_covering_yes_resolves_to_the_action_it_names(self):
        with World() as w:
            rid = self._approved(w, action="form.prerequisites")
            resolved = Skill44Gate(w.adapter).resolve(command_for(), grant_for(rid),
                                                      kind="automation_write")
            self.assertEqual("form.prerequisites", resolved["action"])

    def test_undecided_revoked_expired_agent_and_wrong_scope_refuse_in_plain_words(self):
        with World() as w:
            gate = Skill44Gate(w.adapter)
            pending, _ = ask_ok(w, make_request("automation_write", "records.write", OBJ,
                                                plan="A pending yes."),
                                command_id="ask-p", request_key="key-p")
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(), grant_for(pending), kind="automation_write")
            self.assertIn("waiting for the owner", str(raised.exception))

            changed, _ = ask_ok(w, make_request("automation_write", "records.write", OBJ,
                                                plan="A changed yes."),
                                command_id="ask-c", request_key="key-c")
            w.cc.owner_changes(changed)
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(), grant_for(changed), kind="automation_write")
            self.assertIn("changes", str(raised.exception))

            rid = self._approved(w)
            minted = w.cc.requests[rid]["approval_id"]
            w.cc.revoke(minted)
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(), grant_for(rid), kind="automation_write")
            self.assertIn("revoked", str(raised.exception))
            w.cc.launch[minted]["revoked"] = False
            w.cc.expire_launch(minted)
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(), grant_for(rid), kind="automation_write")
            self.assertIn("run out", str(raised.exception))

            agent_rid, _ = ask_ok(w, make_request("automation_write", "records.write", OBJ,
                                                  plan="An agent-decided yes."),
                                  command_id="ask-a", request_key="key-a")
            w.cc.owner_decides(agent_rid, via="page", approver="operator:api")
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(), grant_for(agent_rid), kind="automation_write")
            self.assertIn("agent", str(raised.exception))

            wrong = self._approved(w, plan="A yes for another run.")
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(run_id="run-b"), grant_for(wrong), kind="automation_write")
            self.assertIn("another run", str(raised.exception))

            wrong_kind = self._approved(w, kind="publish")
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(), grant_for(wrong_kind, kind="publish"), kind="automation_write")
            self.assertIn("publish", str(raised.exception))
            self.assertIn("automation_write", str(raised.exception))

            wrong_object = self._approved(w, obj={"kind": "field", "id": "run-a:other"})
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(command_for(), grant_for(wrong_object), kind="automation_write")
            self.assertIn("run-a:other", str(raised.exception))

            with self.assertRaises(NotAuthorized):
                gate.resolve(command_for(), grant_for("approval-made-up"), kind="automation_write")
            self.assertEqual(5, w.cc.mints, "only the five owner decisions above minted approvals")

    def test_scope_answers_the_minted_record_does_not_carry_refuse_by_name(self):
        with World() as w:
            rid = self._approved(w, kind="plan_build", action="follow_up.draft",
                                 obj={"kind": "workflow", "id": "run-a:solo"})
            gate = Skill44Gate(w.adapter)
            cmd = command_for("follow_up.draft", target={"kind": "workflow", "id": "run-a:solo"})
            grant = grant_for(rid, kind="plan_build", action="follow_up.draft")
            with self.assertRaises(NotAuthorized) as raised:
                gate.resolve(cmd, grant, kind="plan_build",
                             scope=("publish:DRAFT", "reentry:ONCE"))
            self.assertIn("publish:DRAFT", str(raised.exception))
            self.assertIn("reentry:ONCE", str(raised.exception))
            resolved = gate.resolve(cmd, grant, kind="plan_build")
            self.assertEqual(w.cc.requests[rid]["approval_id"], resolved["approval_id"])

    def test_the_stand_in_maps_without_any_command_center_call(self):
        with World() as w:
            stand_in = Skill44GateStandIn(now=w.now)
            resolved = stand_in.resolve(command_for(), grant_for("approval-1"),
                                        kind="automation_write", scope=("publish:DRAFT",))
            self.assertEqual(("minted-approval-1", "records.write", "run-a:audience"),
                             (resolved["approval_id"], resolved["action"], resolved["object_key"]))
            self.assertEqual(64, len(resolved["plan_sha256"]))
            with self.assertRaises(NotAuthorized):
                stand_in.resolve(command_for(), grant_for("approval-1", kind="publish"),
                                 kind="automation_write")
            self.assertEqual([], w.cc.http_calls, "the stand-in asked Command Center for nothing")


if __name__ == "__main__":
    unittest.main()
