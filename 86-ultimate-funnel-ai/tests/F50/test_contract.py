"""The real scheduler passes the contract test its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f50_fixtures as fx  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402


class TestScheduler(contract_tests.CONTRACT_TESTS["scheduler"], unittest.TestCase):
    def make_ready(self):
        return fx.World(self).scheduler


if __name__ == "__main__":
    unittest.main()
