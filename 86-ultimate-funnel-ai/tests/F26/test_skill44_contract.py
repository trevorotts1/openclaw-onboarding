"""F26: the real skill44 module passes the frozen contract test for its six actions."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import f26_kit  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402


class TestSkill44(contract_tests.CONTRACT_TESTS["skill44"], unittest.TestCase):
    def make(self, world):
        return f26_kit.build_world(world, test_case=self).adapter


if __name__ == "__main__":
    unittest.main()
