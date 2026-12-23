"""F06: the real intake module passes the same contract tests its F01 stand-in passes."""
import unittest
from datetime import datetime, timedelta, timezone

from support import SavedSites, answer_core, command, intake_module
from ufa.core.contracts import contract_tests, interfaces, records, stand_ins, tables


class TestIntakeContract(contract_tests.CONTRACT_TESTS["intake"], unittest.TestCase):
    """ModuleContract and QuestionContract, on the real Intake with saved pages and a stand-in store and host."""

    interface = "intake"
    # Both actions are reads: each has a failure path of its own (reported in `refused`, or refused), and
    # neither leaves a provider write behind for a later reconciliation.
    offline = ("offer.read_profile", "offer.scan_page")

    def setUp(self):
        import shutil
        import tempfile
        self.now = stand_ins.Clock()
        self.folder = tempfile.mkdtemp(prefix="f06-contract-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.host = stand_ins.OpenClawHostStandIn(self.folder)
        self.sites = SavedSites()

    def make(self, world):
        return intake_module.Intake(self.store, self.host, now=self.now, fetch=self.sites)

    def make_ready(self):
        self.store.put("campaign", contract_tests.example("campaign"))
        module = self.make("works")
        answer_core(module)
        return module


class TestIntakeIsWhole(unittest.TestCase):
    def test_the_module_has_the_interface_and_its_two_actions(self):
        module = intake_module.Intake(stand_ins.StoreStandIn(), None)
        self.assertEqual("intake", module.module)
        self.assertEqual([], contract_tests.missing_parts(module, interfaces.INTERFACES["intake"].protocol))
        self.assertEqual(["offer.read_profile", "offer.scan_page"],
                         [name for name, action in tables.actions().items() if action["module"] == "intake"])

    def test_a_command_with_broken_inputs_is_refused_before_anything_is_stored(self):
        store, sites = stand_ins.StoreStandIn(), SavedSites()
        module = intake_module.Intake(store, None, fetch=sites)
        for inputs in ({"address": "http://www.example.com/class", "own_site": True},
                       {"address": "https://www.example.com/class"}, {"address": "https://www.example.com/class", "own_site": "yes"}):
            asked = command("offer.scan_page", inputs=inputs)
            with self.assertRaises(records.ContractError, msg=str(inputs)):
                module.handle(asked)
        self.assertEqual([], sites.calls)
        self.assertIsNone(store.get("client-a", "offer", "run-a:offer"))

    def test_an_unknown_field_in_the_inputs_is_refused(self):
        module = intake_module.Intake(stand_ins.StoreStandIn(), None, fetch=SavedSites())
        asked = command("offer.scan_page")
        asked["inputs"]["something_else"] = 1
        with self.assertRaises(records.ContractError):
            module.handle(asked)

    def test_another_modules_action_is_refused_and_says_so(self):
        module = intake_module.Intake(stand_ins.StoreStandIn(), None, fetch=SavedSites())
        result = records.check("result", module.handle(command("report.send", approval_refs=["approval-1"])))
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))

    def test_the_clock_only_moves_when_told(self):
        self.assertEqual(datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc) + timedelta(seconds=5),
                         stand_ins.Clock()() + timedelta(seconds=5))


if __name__ == "__main__":
    unittest.main()
