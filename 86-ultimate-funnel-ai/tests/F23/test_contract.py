"""F23: the real skill49 module passes the same Module contract test class as its stand-in."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402


class TestSkill49Module(contract_tests.CONTRACT_TESTS["skill49"], unittest.TestCase):
    # page_set.build runs local Skill 49 / 56 / 71 scripts only: it never sends anything to a provider.
    offline = ("page_set.build",)

    def make(self, world):
        return rig.Rig(self, world=world).adapter


if __name__ == "__main__":
    unittest.main()
