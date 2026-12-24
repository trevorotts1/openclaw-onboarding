"""F13: the real graphics module against the frozen Module contract tests of F01."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ufa.core.contracts import contract_tests  # noqa: E402
import support  # noqa: E402


class TestGraphicsContract(contract_tests.CONTRACT_TESTS["graphics"], unittest.TestCase):
    """The `graphics` module answers the same contract tests its stand-in passes."""

    def make(self, world):
        built = support.World(world)
        self.addCleanup(built.close)
        return built.module


if __name__ == "__main__":
    unittest.main()
