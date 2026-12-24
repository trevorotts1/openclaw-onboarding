"""F08: the frozen contract tests of `full_funnel` and `full_funnel_gate`, run against the real module.

`full_funnel.start` sends nothing out that defines its Result (cards go through K06's stand-in), so
it is marked offline. The gate has its own question contract.
"""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE))

import support  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
from ufa.campaign.handoffs.module import FullFunnel, FullFunnelGate  # noqa: E402


class TestFullFunnelContract(contract_tests.CONTRACT_TESTS["full_funnel"], unittest.TestCase):
    offline = ("full_funnel.start",)

    def make(self, world):
        return support.World(self).module

    def test_the_module_names_itself_and_the_action_makes_a_checked_result(self):
        module = self.make("works")
        self.assertIsInstance(module, FullFunnel)
        self.assertEqual("full_funnel", module.module)
        result = records.check("result", module.handle(support.start_command()))
        self.assertEqual("done", result["state"], result["message"])
        records.check_shape("gate_answer", support.World(self).gate.may_start("client-a", "run-a", "P5"))


class TestFullFunnelGateContract(contract_tests.CONTRACT_TESTS["full_funnel_gate"], unittest.TestCase):
    def make_ready(self):
        return support.World(self).gate

    def test_the_gate_answers_for_a_known_run_and_never_for_an_unknown_one(self):
        gate = self.make_ready()
        self.assertIsInstance(gate, FullFunnelGate)
        self.assertEqual({"allowed": True, "missing": []}, gate.may_start("client-a", "run-a", "P5"))
        self.assertIsNone(gate.may_start("client-a", "run-not-known", "P5"))
        self.assertIsNone(gate.may_start("client-b", "run-a", "P5"))


if __name__ == "__main__":
    unittest.main()
