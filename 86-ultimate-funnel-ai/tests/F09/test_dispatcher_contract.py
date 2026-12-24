"""F09: the real Dispatcher passes the frozen F01 DispatcherContract, the same test its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402


class TestDispatcherContract(contract_tests.CONTRACT_TESTS["dispatcher"], unittest.TestCase):
    def make(self, *, store, now):
        return Dispatcher(store, now)


if __name__ == "__main__":
    unittest.main()
