"""F3: the helper body and the nine kinds are read from contract.json, not restated here.

The December 2 mismatch (helper sent eight fields and nine kinds; Command Center
accepted four fields and three kinds) was not caught because the helper's test
uses a stand-in server that accepts any body. This test reads the shared
contract file and proves the helper matches it in both directions: every field
and kind the contract lists is one the helper sends/accepts, and the helper
offers nothing the contract does not list.

Run: HOME=$(mktemp -d) python3 -m unittest test_owner_approval_contract -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import owner_approval as oa  # noqa: E402

CONTRACT_PATH = Path(__file__).resolve().parent / "contract.json"
CONTRACT = json.loads(CONTRACT_PATH.read_text())

STATE = {"chat": []}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.loads(raw or b"{}")
        if self.path.endswith("/chat-decision"):
            STATE["chat"].append(body)
            return self._send(200, {"status": "approved", "approval_id": "apr_12345678"})
        self._send(201, {"request_id": "req_abc123", "status": "pending",
                         "path": "/approvals/req_abc123", "approval_url": None})

    def do_GET(self):
        self._send(200, {"status": "approved", "approval_id": "apr_12345678", "short_code": "req_ab"})


class ContractT(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ.update(MISSION_CONTROL_URL=f"http://127.0.0.1:{self.srv.server_port}",
                          MC_API_TOKEN="tok_test", OWNER_APPROVAL_STATE_DIR=self.tmp)
        STATE["chat"] = []
        oa._save({"request_id": "req_abc123", "status": "pending", "approval_id": None})

    def test_helper_kinds_are_the_contract_kinds(self):
        self.assertEqual(list(oa.KINDS), CONTRACT["kinds"],
                         "owner_approval.py KINDS and contract.json kinds have drifted")

    def test_helper_decisions_are_the_contract_decisions(self):
        self.assertEqual(list(oa.DECISIONS), CONTRACT["decisions"])

    def test_chat_decision_body_is_exactly_the_contract_fields(self):
        required = CONTRACT["chat_decision"]["required_fields"]
        optional = CONTRACT["chat_decision"]["optional_fields"]
        oa.chat_decision("req_abc123", decision="approve", channel="sms",
                         source_message_ref="sms:chat1:msg1")
        self.assertEqual(sorted(STATE["chat"][0]), sorted(required),
                         "with no optional fields, the helper must send exactly the required set")
        oa._save({"request_id": "req_abc123", "status": "pending", "approval_id": None})  # already_approved short-circuits
        oa.chat_decision("req_abc123", decision="changes", channel="whatsapp",
                         source_message_ref="whatsapp:chat1:msg2", note="shorter",
                         verbatim_text="make it shorter", sender_ref="owner-1")
        self.assertEqual(sorted(STATE["chat"][1]), sorted(required + optional),
                         "with every optional field, the helper must send exactly required plus optional")

    def test_every_contract_kind_is_accepted_before_any_request(self):
        for kind in CONTRACT["kinds"]:
            rec = oa.request_approval(kind=kind, location_id="LOC1", action="a",
                                      object_key="k-" + kind, plan_sha256=kind.encode().hex().ljust(64, "0")[:64],
                                      summary="s")
            self.assertEqual(rec["kind"], kind)

    def test_a_kind_outside_the_contract_is_refused(self):
        with self.assertRaises(oa.ApprovalError):
            oa.request_approval(kind="not_in_contract", location_id="LOC1", action="a", object_key="k",
                                plan_sha256="a" * 64, summary="s")


if __name__ == "__main__":
    unittest.main()
