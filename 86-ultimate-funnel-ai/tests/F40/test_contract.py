"""F40: the frozen contract test of the `experiments` interface, run against the real module.

The F01 stand-ins pass `contract_tests.CONTRACT_TESTS["experiments"]`; so does the module F40 builds.
`test.register` writes only to this machine's store and sends nothing out, so it is marked offline.
"""
import copy
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE))

import support  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
from ufa.experiments.plan import Experiments  # noqa: E402


class TestExperimentsContract(contract_tests.CONTRACT_TESTS["experiments"], unittest.TestCase):
    offline = ("test.register",)

    def make(self, world):
        return support.World().module()

    def make_ready(self):
        fixture = support.World(page_revisions=[])
        fixture.store.put("experiment", copy.deepcopy(contract_tests.example("experiment")))
        return fixture.module()

    def test_the_module_names_itself_and_its_questions_are_checked(self):
        module = self.make("works")
        self.assertIsInstance(module, Experiments)
        self.assertEqual("experiments", module.module)
        records.check("experiment", self.make_ready().active_test("client-a", "run-a", "solo"))


if __name__ == "__main__":
    unittest.main()
