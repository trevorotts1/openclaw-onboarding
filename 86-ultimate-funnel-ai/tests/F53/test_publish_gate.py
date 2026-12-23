"""F53-A5 and F53-A7: the publish bridge only copies a verified owner's publish yes into the
record format Skill 6's own gate reads, and never creates or decides an approval."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from _world import OWNER, REPOSITORY, World  # noqa: E402
from test_bridge import ask_ok, make_request  # noqa: E402
from ufa.adapters.approvals import copy_publish_approval  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized, Refusal  # noqa: E402

SKILL6_GATE = REPOSITORY / "06-ghl-install-pages" / "tools" / "ghl_publish_approval.py"


def load_skill6_gate():
    spec = importlib.util.spec_from_file_location("ufa_f53_skill6_publish_gate", str(SKILL6_GATE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PUBLISH = {"kind": "page", "id": "run-a:solo:A", "revision": 1}


class TestPublishBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.skill6 = load_skill6_gate()

    def publish_request(self, obj=None, **more):
        return make_request("publish", "page.publish", obj or PUBLISH, **more)

    def approved_publish(self, w, **more):
        approval_id, _ = ask_ok(w, self.publish_request(**more))
        w.cc.owner_decides(approval_id, via="page")
        return approval_id

    def test_the_copied_record_is_exactly_the_format_skill6s_gate_reads(self):
        with World() as w:
            approval_id = self.approved_publish(w)
            posts_before = len([c for c in w.cc.http_calls if c["method"] == "POST"])
            gate = w.adapter.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"])
            records.check_shape("publish_gate", gate)
            self.assertEqual(approval_id, gate["approval_ref"])
            self.assertEqual(str(Path(w.host.run_folder("client-a", "run-a")) / "publish-approvals"), gate["store_folder"])
            self.assertEqual(posts_before, len([c for c in w.cc.http_calls if c["method"] == "POST"]),
                             "copying a decision never asks Command Center to create anything")
            record = self.skill6.read_record(gate["approval_ref"], gate["store_folder"])
            self.assertIsInstance(record, dict)
            self.assertEqual({
                "approval_ref": approval_id, "allowed_write_target": "approved_live_publication",
                "test_only": False, "revoked": False, "expires_at": "2026-12-29T14:30:00Z",
                "location_id": "location-a", "page_ids": ["page-1"], "kind": "publish",
                "action": "page.publish", "object_key": "run-a:solo:A",
                "approver": "owner-" + hashlib.sha256(OWNER.encode()).hexdigest()[:24],
                "verification_class": "authenticated_platform_record", "request_id": approval_id,
                "decided_in": "command_center", "decided_at": "2026-12-22T14:30:00Z",
            }, {key: record[key] for key in (
                "approval_ref", "allowed_write_target", "test_only", "revoked", "expires_at", "location_id",
                "page_ids", "kind", "action", "object_key", "approver", "verification_class", "request_id",
                "decided_in", "decided_at")})
            now = w.now().timestamp()
            self.assertEqual([], self.skill6.record_refusals(record, gate["approval_ref"], location_id="location-a",
                                                             page_id="page-1", now=now))
            self.assertTrue(any("page_ids" in why for why in self.skill6.record_refusals(
                record, gate["approval_ref"], location_id="location-a", page_id="page-2", now=now)))
            self.assertTrue(any("location_id" in why for why in self.skill6.record_refusals(
                record, gate["approval_ref"], location_id="location-b", page_id="page-1", now=now)))
            self.assertIsNone(self.skill6.read_record("no-such-ref", gate["store_folder"]))
            self.assertIsNone(self.skill6.read_record("../outside", gate["store_folder"]))
            # A second copy writes the same record and creates no approval.
            again = w.adapter.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1", "page-2"])
            self.assertEqual(approval_id, again["approval_ref"])
            self.assertEqual(["page-1", "page-2"], self.skill6.read_record(again["approval_ref"], again["store_folder"])["page_ids"])
            self.assertEqual(1, w.cc.mints)
            self.assertEqual(1, len(w.cc.requests))

    def test_the_bridge_refuses_anything_that_is_not_a_decided_publish_yes(self):
        with World() as w:
            pending, _ = ask_ok(w, self.publish_request())
            with self.assertRaises(NotAuthorized):
                w.adapter.copy_for_publish_gate("client-a", "run-a", pending, ["page-1"])
            folder = Path(w.host.run_folder("client-a", "run-a")) / "publish-approvals"
            self.assertEqual([], list(folder.glob("*.json")), "a pending request makes no gate record")

            w.cc.owner_changes(pending)
            with self.assertRaises(NotAuthorized):
                w.adapter.copy_for_publish_gate("client-a", "run-a", pending, ["page-1"])

            for number, (kind, action, obj) in enumerate((
                    ("report_delivery", "report.send", {"kind": "report", "id": "report-1"}),
                    ("traffic_routing", "split.start", {"kind": "experiment", "id": "experiment-1"}),
                    ("automation_write", "records.write", {"kind": "field", "id": "run-a:audience"}),
                    ("paid_launch", "ads.launch", {"kind": "ad_set", "id": "ads-1"}),
                    ("plan_build", "page_set.build", {"kind": "funnel", "id": "run-a:class"})), 1):
                other, _ = ask_ok(w, make_request(kind, action, obj), command_id=f"other-{number}",
                                  request_key=f"other-key-{number}")
                w.cc.owner_decides(other, via="page")
                with self.assertRaises(NotAuthorized, msg=kind):
                    w.adapter.copy_for_publish_gate("client-a", "run-a", other, ["page-1"])

            approved = self.approved_publish(w, plan="Publish the other page.", obj={"kind": "page", "id": "run-a:creators:A", "revision": 1})
            for client, run, wanted in (("client-b", "run-a", approved), ("client-a", "run-b", approved),
                                        ("client-a", "run-a", "approval-made-up")):
                with self.assertRaises(NotAuthorized):
                    w.adapter.copy_for_publish_gate(client, run, wanted, ["page-1"])
            for pages in ([], ["not a page id"], "page-1"):
                with self.assertRaises(Refusal):
                    w.adapter.copy_for_publish_gate("client-a", "run-a", approved, pages)
            w.cc.expire_launch(w.cc.requests[approved]["approval_id"])
            with self.assertRaises(NotAuthorized):
                w.adapter.copy_for_publish_gate("client-a", "run-a", approved, ["page-1"])

    def test_the_bridge_only_ever_copies_a_yes_the_person_gave_at_their_own_terminal(self):
        """F53-A7 in claude-nine by itself: N02's terminal yes is copied; nothing is ever created."""
        with World() as w:
            approval = contract_tests.shape(
                "approval", approval_id="apr-terminal-1", decided_by={"kind": "owner", "id": "owner-terminal-1"},
                decided_at="2026-12-22T14:30:00Z", decided_in="terminal", status="approved",
                request={**contract_tests.shape("approval_request"), "object": dict(PUBLISH)})
            gate = copy_publish_approval(w.host, approval, client_id="client-a", run_id="run-a",
                                         approval_id="apr-terminal-1", page_ids=["page-1"], now=w.now())
            records.check_shape("publish_gate", gate)
            rec = self.skill6.read_record("apr-terminal-1", gate["store_folder"])
            self.assertEqual([], self.skill6.record_refusals(rec, "apr-terminal-1", location_id="location-a",
                                                             page_id="page-1", now=w.now().timestamp()))
            self.assertEqual(("owner-terminal-1", "terminal"), (rec["approver"], rec["decided_in"]))
            self.assertEqual([], w.cc.http_calls, "the bridge asked Command Center for nothing")
            self.assertEqual(0, w.cc.mints)
            self.assertEqual({}, w.cc.requests)

            pending = contract_tests.shape("approval", approval_id="apr-terminal-1", status="pending",
                                           decided_by=None, decided_at=None, decided_in=None)
            agent_made = contract_tests.shape("approval", approval_id="apr-terminal-1", status="approved",
                                              decided_by={"kind": "agent", "id": "worker-1"}, decided_in="terminal")
            expired = contract_tests.shape("approval", approval_id="apr-terminal-1", status="approved",
                                           decided_by={"kind": "owner", "id": "owner-1"}, decided_in="terminal",
                                           request={**contract_tests.shape("approval_request"),
                                                    "object": dict(PUBLISH), "expires_at": "2026-12-22T14:00:00Z"})
            for bad in (None, pending, agent_made, expired, "yes"):
                with self.assertRaises(NotAuthorized):
                    copy_publish_approval(w.host, bad, client_id="client-a", run_id="run-a",
                                          approval_id="apr-terminal-1", page_ids=["page-1"], now=w.now())
            colon_id = contract_tests.shape("approval", approval_id="apr:terminal:1", decided_by={"kind": "owner", "id": "owner-1"},
                                            decided_at="2026-12-22T14:30:00Z", decided_in="terminal", status="approved",
                                            request={**contract_tests.shape("approval_request"), "object": dict(PUBLISH)})
            with self.assertRaises(NotAuthorized):
                copy_publish_approval(w.host, colon_id, client_id="client-a", run_id="run-a",
                                      approval_id="apr:terminal:1", page_ids=["page-1"], now=w.now())


if __name__ == "__main__":
    unittest.main()
