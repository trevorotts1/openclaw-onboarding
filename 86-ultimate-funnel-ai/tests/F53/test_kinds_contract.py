"""F53-A5 and the onboarding half of A1, A2, A3 and A4: the shared contract file is the Command
Center fixture byte for byte, the helper's KINDS tuple agrees with it, and the helper only asks,
relays a real inbound owner message and fails closed on statuses that are not a yes."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from _world import REPOSITORY  # noqa: E402

CONTRACT = REPOSITORY / "shared-utils" / "owner_approval" / "contract.json"
HELPER = REPOSITORY / "shared-utils" / "owner_approval" / "owner_approval.py"
# The Command Center fixture (tests/fixtures/owner-approval-contract.json), byte for byte.
FIXTURE_SHA256 = "b45b0885fec015799a3142e5ad237eb129f7211935e09be8b2b4da9d2b9b98c8"
KINDS = [
    "plan_build", "paid_asset_budget", "publish", "automation_write", "design_board",
    "pin_rotation", "stub_render", "email_deploy", "qc_session",
    "traffic_routing", "paid_launch", "report_delivery", "copy",
]
OLD_NINE = KINDS[:9]


def load_helper():
    spec = importlib.util.spec_from_file_location("ufa_f53_owner_approval", str(HELPER))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestKindsContract(unittest.TestCase):
    def test_contract_json_is_the_command_center_fixture_byte_for_byte(self):
        raw = CONTRACT.read_bytes()
        self.assertEqual(FIXTURE_SHA256, hashlib.sha256(raw).hexdigest(),
                         "contract.json no longer matches the Command Center fixture bytes")
        self.assertTrue(raw.endswith(b"}\n"))
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(KINDS, data["kinds"])
        self.assertEqual(13, len(data["kinds"]))
        self.assertEqual(len(KINDS), len(set(KINDS)))
        self.assertEqual(["approve", "changes"], data["decisions"])
        self.assertEqual(["decision", "channel", "source_message_ref", "verification_class", "received_at"],
                         data["chat_decision"]["required_fields"])
        self.assertEqual(["note", "verbatim_text", "sender_ref"], data["chat_decision"]["optional_fields"])
        for kind in ("traffic_routing", "paid_launch", "report_delivery"):
            self.assertIn(kind, KINDS)
        for kind in OLD_NINE:
            self.assertIn(kind, KINDS, "the nine existing kinds are kept")

    def test_the_helper_kinds_are_the_contract_kinds(self):
        oa = load_helper()
        data = json.loads(CONTRACT.read_text(encoding="utf-8"))
        self.assertEqual(tuple(KINDS), oa.KINDS)
        self.assertEqual(data["kinds"], list(oa.KINDS))
        self.assertEqual(tuple(data["decisions"]), oa.DECISIONS)

    def test_the_helper_asks_every_frozen_kind_with_no_cap_outside_a_budget(self):
        oa = load_helper()
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.environ.get("OWNER_APPROVAL_STATE_DIR")
            os.environ["OWNER_APPROVAL_STATE_DIR"] = tmp
            calls, original_call = [], oa._call

            def fake_call(method, path, body=None):
                calls.append((method, path, body))
                rid = "req_%04d" % len(calls)
                return {"request_id": rid, "path": "/approvals/" + rid,
                        "approval_url": "https://cc.example.test/approvals/" + rid}

            oa._call = fake_call
            try:
                for kind in ("traffic_routing", "paid_launch", "report_delivery", "publish", "automation_write"):
                    rec = oa.request_approval(kind=kind, location_id="loc-1", action="a.b", object_key="obj-" + kind,
                                              plan_sha256="a" * 64, summary="s")
                    self.assertEqual(kind, rec["kind"])
                    method, path, body = calls[-1]
                    self.assertEqual(("POST", "/api/approval-requests", kind), (method, path, body["kind"]))
                    self.assertNotIn("cap_minor", body)
                    self.assertNotIn("currency", body)
                budget = oa.request_approval(kind="paid_asset_budget", location_id="loc-1", action="a.b",
                                             object_key="obj-budget", plan_sha256="b" * 64, summary="s",
                                             cap_minor=2500, currency="USD")
                self.assertEqual(("paid_asset_budget", 2500, "USD"),
                                 (budget["kind"], calls[-1][2]["cap_minor"], calls[-1][2]["currency"]))
                with self.assertRaises(oa.ApprovalError):
                    oa.request_approval(kind="not_a_kind", location_id="loc-1", action="a.b", object_key="k",
                                        plan_sha256="c" * 64, summary="s")
            finally:
                oa._call = original_call
                if old_dir is None:
                    os.environ.pop("OWNER_APPROVAL_STATE_DIR", None)
                else:
                    os.environ["OWNER_APPROVAL_STATE_DIR"] = old_dir

    def test_the_helper_only_relays_a_real_inbound_owner_message_and_never_decides(self):
        oa = load_helper()
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.environ.get("OWNER_APPROVAL_STATE_DIR")
            os.environ["OWNER_APPROVAL_STATE_DIR"] = tmp
            calls = []
            original_call = oa._call

            def fake_call(method, path, body=None):
                calls.append((method, path, body))
                if method == "POST":
                    return {"status": "approved", "approval_id": "apr_12345678"}
                return {"status": "approved", "approval_id": "apr_12345678", "short_code": "req_ab"}

            oa._call = fake_call
            try:
                for bad in ("approve yes", "telegram:only:2:parts:x", "sms:chat1:msg1", ""):
                    with self.assertRaises(oa.ApprovalError):
                        oa.chat_decision("req_abc123", decision="approve", channel="telegram", source_message_ref=bad)
                self.assertEqual([], calls, "a made-up reference never reaches Command Center")
                with self.assertRaises(oa.ApprovalError):
                    oa.chat_decision("req_abc123", decision="maybe", channel="telegram", source_message_ref="telegram:chat:1")
                oa._save({"request_id": "req_abc123", "status": "pending", "approval_id": None})
                rec = oa.chat_decision("req_abc123", decision="approve", channel="sms",
                                       source_message_ref="sms:chat1:msg1", verbatim_text="yes", sender_ref="owner+1")
                self.assertEqual(("approved", "apr_12345678"), (rec["status"], rec["approval_id"]))
                method, path, body = calls[0]
                self.assertEqual(("POST", "/api/approval-requests/req_abc123/chat-decision"), (method, path))
                self.assertEqual(("decision", "approve"), ("decision", body["decision"]))
                self.assertEqual("sms:chat1:msg1", body["source_message_ref"])
                self.assertEqual("recorded_consent_not_cryptographically_sealed", body["verification_class"])
                self.assertEqual([("GET", "/api/approval-requests/req_abc123"),
                                  ("GET", "/api/launch-approvals/apr_12345678")], [c[:2] for c in calls[1:]],
                                 "an approved chat answer is read back from Command Center's own record")

                calls.clear()
                oa._call = lambda method, path, body=None: {"status": "approved", "approval_id": ""}
                oa._save({"request_id": "req_abc123", "status": "pending", "approval_id": None})
                with self.assertRaises(oa.ApprovalError):
                    oa.chat_decision("req_abc123", decision="approve", channel="telegram",
                                     source_message_ref="telegram:chat:2")
                oa._call = lambda method, path, body=None: {"status": "maybe"}
                with self.assertRaises(oa.ApprovalError):
                    oa.check_status("req_abc123")
            finally:
                oa._call = original_call
                if old_dir is None:
                    os.environ.pop("OWNER_APPROVAL_STATE_DIR", None)
                else:
                    os.environ["OWNER_APPROVAL_STATE_DIR"] = old_dir

    def test_revoked_and_superseded_answers_fail_closed(self):
        oa = load_helper()
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.environ.get("OWNER_APPROVAL_STATE_DIR")
            os.environ["OWNER_APPROVAL_STATE_DIR"] = tmp
            try:
                self.assertEqual("expired", oa._absorb({}, "req_0001", {"status": "revoked"})["status"])
                for status, body in (("superseded", {"status": "superseded"}), ("maybe", {"status": "maybe"}),
                                     ("approved without an id", {"status": "approved"})):
                    with self.assertRaises(oa.ApprovalError, msg=status):
                        oa._absorb({}, "req_0001", body)
                approved = oa._absorb({}, "req_0001", {"status": "approved", "approval_id": "apr_12345678"})
                self.assertEqual(("approved", "apr_12345678"), (approved["status"], approved["approval_id"]))
                self.assertNotIn("decided_by", approved)
            finally:
                if old_dir is None:
                    os.environ.pop("OWNER_APPROVAL_STATE_DIR", None)
                else:
                    os.environ["OWNER_APPROVAL_STATE_DIR"] = old_dir


if __name__ == "__main__":
    unittest.main()
