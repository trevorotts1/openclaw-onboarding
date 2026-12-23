"""F53-A8: a stand-in approval adapter takes Command Center's place in every engine test, and no
engine file outside `ufa/adapters/approvals/` names an approval route or table."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from _world import ENGINE, World  # noqa: E402
from ufa.adapters.approvals import Approvals, ApprovalsStandIn, copy_publish_approval  # noqa: E402
from ufa.core.authority.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.contract_tests import missing_parts  # noqa: E402
from ufa.core.contracts.interfaces import INTERFACES  # noqa: E402

UFA = ENGINE / "ufa"
APPROVALS = UFA / "adapters" / "approvals"
NEEDLES = (
    "/api/approval-requests", "/api/launch-approvals", "approval_requests", "launch_approvals",
    "funnel_approvals", "chat-decision", "approval-request:",
)


class TestWhereTheApprovalRoutesLive(unittest.TestCase):
    def test_only_the_approvals_adapter_names_an_approval_route_or_table(self):
        outside = {}
        inside = 0
        checked = 0
        for path in sorted(UFA.rglob("*")):
            if not path.is_file() or path.suffix not in (".py", ".json", ".md"):
                continue
            checked += 1
            text = path.read_text(encoding="utf-8", errors="replace")
            found = [needle for needle in NEEDLES if needle in text]
            if not found:
                continue
            if APPROVALS in path.parents:
                inside += len(found)
            else:
                outside[str(path.relative_to(ENGINE))] = found
        self.assertGreater(checked, 100, "the scan walked the engine")
        self.assertEqual({}, outside, "an engine file outside ufa/adapters/approvals/ names an approval route or table")
        self.assertGreaterEqual(inside, 2, "the routes are named inside ufa/adapters/approvals/ where they belong")
        child = (APPROVALS / "cc_child.py").read_text(encoding="utf-8")
        for route in ("/api/approval-requests", "/api/launch-approvals"):
            self.assertIn(route, child)

    def test_the_engine_body_names_no_approval_service_at_all(self):
        machine_roots = ("/" + "Users/", "/" + "Volumes/", "/" + "home/")
        for path in sorted(APPROVALS.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("sqlite3", text, path.name)
            for root in machine_roots:
                self.assertNotIn(root, text, path.name)


class TestStandInTakesCommandCentersPlace(unittest.TestCase):
    def test_the_frozen_stand_in_passes_the_same_contract_and_substitutes_for_command_center(self):
        with World() as w:
            self.assertIs(stand_ins.ApprovalsStandIn, ApprovalsStandIn,
                          "the stand-in beside the real adapter is F01's frozen one")
            stand_in = ApprovalsStandIn(now=w.now)
            self.assertEqual([], missing_parts(stand_in, INTERFACES["approvals"].protocol))
            self.assertEqual([], missing_parts(w.adapter, INTERFACES["approvals"].protocol))
            for name in ("handle", "read", "copy_for_publish_gate"):
                self.assertTrue(callable(getattr(Approvals, name, None)), name)
                self.assertTrue(callable(getattr(stand_ins.ApprovalsStandIn, name, None)), name)
            asked = contract_tests.command("approval.ask")
            answer = stand_in.handle(asked)
            self.assertEqual("done", answer["state"])
            approval_id = answer["details"]["approval_id"]
            self.assertEqual(("pending", None),
                             (stand_in.read("client-a", approval_id)["status"], stand_in.read("client-a", approval_id)["decided_by"]))
            stand_in.owner_decides("client-a", approval_id, "approved")
            authority = Authority(approvals=stand_in, store=w.store, now=w.now)
            page = {"kind": "page", "id": "run-a:solo:A", "revision": 1}
            grant = authority.check(contract_tests.command("page.publish", approval_refs=[approval_id]), "publish", page)
            self.assertEqual(approval_id, grant["approval_id"])
            gate = stand_in.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"])
            records.check_shape("publish_gate", gate)
            copied = copy_publish_approval(w.host, stand_in.read("client-a", approval_id), client_id="client-a",
                                           run_id="run-a", approval_id=approval_id, page_ids=["page-1"], now=w.now())
            records.check_shape("publish_gate", copied)
            self.assertEqual([], w.cc.http_calls, "the stand-in takes Command Center's place with no call")


if __name__ == "__main__":
    unittest.main()
