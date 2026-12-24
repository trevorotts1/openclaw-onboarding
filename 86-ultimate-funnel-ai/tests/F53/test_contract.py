"""F53b: the frozen approvals contract, run against the real onboarding adapter."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from _world import World  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402


class TestApprovals(contract_tests.CONTRACT_TESTS["approvals"], unittest.TestCase):
    """The same contract tests F01's ApprovalsStandIn passes."""

    def make(self, world):
        w = World(world=world)
        self.addCleanup(w.close)
        self._world = w
        return w.adapter

    def decide(self, module, approval_id, status):
        cc = self._world.cc
        if status == "approved":
            cc.owner_decides(approval_id, via="page")
        elif status == "changes_requested":
            cc.owner_changes(approval_id)
        else:
            cc.set_request_status(approval_id, status)


if __name__ == "__main__":
    unittest.main()
