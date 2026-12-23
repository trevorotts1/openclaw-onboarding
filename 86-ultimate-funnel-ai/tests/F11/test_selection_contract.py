"""F11: the real skill48_selection module passes the frozen contract test its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import f11_kit  # noqa: E402
from ufa.core.contracts import contract_tests, interfaces, stand_ins, tables  # noqa: E402


class TestSkill48Selection(contract_tests.CONTRACT_TESTS["skill48_selection"], unittest.TestCase):
    """ModuleContract (ads.propose, ads.choose). Both actions are offline: nothing is sent out."""
    offline = ("ads.propose", "ads.choose")

    def make(self, world):
        return f11_kit.build_world(world, test_case=self).adapter


class TestSkill48SelectionIsWhole(unittest.TestCase):
    def test_it_is_the_module_of_the_two_actions_and_has_the_interface(self):
        module = f11_kit.build_world(test_case=self, propose=False, seed_choice=False).adapter
        self.assertEqual("skill48_selection", module.module)
        self.assertEqual([], contract_tests.missing_parts(
            module, interfaces.INTERFACES["skill48_selection"].protocol))
        self.assertEqual(["ads.propose", "ads.choose"],
                         [name for name, action in tables.actions().items()
                          if action["module"] == "skill48_selection"])

    def test_the_stand_in_of_this_interface_answers_the_same_contract(self):
        stand_in = stand_ins.ModuleStandIn("skill48_selection")
        self.assertEqual([], contract_tests.missing_parts(
            stand_in, interfaces.INTERFACES["skill48_selection"].protocol))


if __name__ == "__main__":
    unittest.main()
