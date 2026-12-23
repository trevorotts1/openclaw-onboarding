"""F28 skill38: the frozen contract test class for the conversation entry module."""
import unittest

from f28_kit import build
from ufa.core.contracts import contract_tests


class TestSkill38(contract_tests.CONTRACT_TESTS["skill38"], unittest.TestCase):
    """F01's frozen contract for the skill38 module, run against the real module."""

    def make(self, world):
        return build(self, world=world)


if __name__ == "__main__":
    unittest.main()
