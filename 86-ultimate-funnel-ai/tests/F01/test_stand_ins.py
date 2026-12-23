"""F01-A4, F01-A5, F01-A9, F01-A10: every stand-in passes the contract tests its real module must pass."""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import EIGHT_QUESTIONS, INTERFACES, Host  # noqa: E402

S = stand_ins


def _store(self, *, host, now, stage_reporter=None):
    return S.StoreStandIn(host=host, now=now, stage_reporter=stage_reporter)


def _module(self, world):
    return S.ModuleStandIn(self.interface, world=world)


MAKE = {
    "store_connector": lambda self: S.StoreConnectorStandIn(),
    "authority": lambda self, *, approvals, store, now: S.AuthorityStandIn(approvals, store=store, now=now),
    "approvals": lambda self, world: S.ApprovalsStandIn(world=world),
    "models": lambda self, *, host, local_only: S.ModelsStandIn(host, local_only=local_only),
    "stage_reporter": lambda self: S.StageReporterStandIn(),
    "work_orders": lambda self, *, store, stage_reporter, now, board: S.WorkOrdersStandIn(store, stage_reporter=stage_reporter, now=now, board=board),
    "dispatcher": lambda self, *, store, now: S.DispatcherStandIn(store, now=now),
    "routes": lambda self, world, destination=None: S.RoutesStandIn([destination] if destination else None, world=world),
    "chooser": lambda self: S.ChooserStandIn(),
    "outcomes": lambda self: S.OutcomesStandIn(),
    "reconciliation": lambda self: S.ReconciliationStandIn(),
    "decisions": lambda self: S.DecisionsStandIn(),
    "learning_ledger": lambda self: S.LearningLedgerStandIn(),
    **{name: _store for name in ("records", "command_log", "emitter", "job_queue", "leases")},
}


class HostStandIn:
    def make(self, *, settings, view):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        return self.host_class(folder, settings=settings, view=view, connect=lambda: sqlite3.connect(":memory:"))

    def said(self, host):
        return list(host.messages.values())

    def test_no_stand_in_takes_a_setting_from_this_machine(self):
        name = "UFA_TEST_SETTING"
        os.environ[name] = "from-the-machine-9912"
        self.addCleanup(os.environ.pop, name, None)
        host = self.host(settings={})
        self.assertTrue(self.child(host, f"import os; print(os.environ.get('{name}'))")["output"].startswith("None"))


class TestOpenClawHost(HostStandIn, contract_tests.HostContract, unittest.TestCase):
    host_class = S.OpenClawHostStandIn


class TestClaudeNineHost(HostStandIn, contract_tests.HostContract, unittest.TestCase):
    host_class = S.ClaudeNineHostStandIn

    def test_a_machine_with_only_claude_nine_has_no_view(self):
        self.assertEqual("absent", S.ClaudeNineHostStandIn(".").send_event(contract_tests.example("step_event"))["state"])


for _name, _contract in contract_tests.CONTRACT_TESTS.items():
    if _name != "host":
        _case = "Test" + _contract.__name__
        globals()[_case] = type(_case, (_contract, unittest.TestCase), {
            "make": MAKE.get(_name, _module), "place": lambda self: "store/engine.db", "make_ready": lambda self: S.ModuleStandIn(self.interface),
            "decide": lambda self, module, approval_id, status: module.owner_decides("client-a", approval_id, status)}
            if _name != "decisions" else {"make": MAKE[_name]})


class TestWholeStore(contract_tests.StoreContract, unittest.TestCase):
    """The class F04 uses for the real store, all five parts at once."""
    make = _store


class TestCoverage(unittest.TestCase):
    def test_every_interface_has_a_stand_in_and_a_contract_test(self):
        self.assertEqual(set(INTERFACES), set(S.STAND_INS))
        self.assertEqual(set(INTERFACES), set(contract_tests.CONTRACT_TESTS))
        self.assertEqual(set(), set(MAKE) - set(INTERFACES))
        for name, contract in contract_tests.CONTRACT_TESTS.items():
            tests = [m for m in dir(contract) if m.startswith("test_")]
            self.assertTrue(tests, name)

    def test_a_stand_in_that_lacks_a_part_is_caught(self):
        class NoWay(S.ModelsStandIn):
            connection = None

        class ShortWay(S.ModelsStandIn):
            def connection(self, role):
                return super().connection(role)
        host = S.OpenClawHostStandIn(".")
        for broken in (NoWay(host), ShortWay(host)):
            self.assertTrue(contract_tests.missing_parts(broken, INTERFACES["models"].protocol))

    def test_the_host_answers_eight_questions_and_no_more(self):
        self.assertEqual(8, len(EIGHT_QUESTIONS))
        asked = {method for methods in EIGHT_QUESTIONS.values() for method in methods}
        self.assertEqual(asked, {m for m in vars(Host) if not m.startswith("_") and callable(getattr(Host, m))})
        self.assertEqual((S.OpenClawHostStandIn, S.ClaudeNineHostStandIn), S.STAND_INS["host"])

    def test_the_skill71_adapter_carries_the_design_facts(self):
        """The design system value, the visitor temperature, the ad match brief, the look receipt, the
        design record and the Version B record all travel through the one adapter interface."""
        adapter = S.ModuleStandIn("skill71")
        asked = contract_tests.command("page.build")
        self.assertEqual((2, "cold"), (asked["inputs"]["design_system"], asked["inputs"]["visitor_temperature"]))
        records.check_shape("ad_match_brief", asked["inputs"]["ad_match_brief"])
        built = adapter.handle(asked)["details"]
        records.check_shape("look_receipt", built["look_receipt"])
        records.check_shape("design_record", built["design_record"])
        self.assertIsNone(built["version_b"])
        second = adapter.handle(contract_tests.command("page.build_version_b"))["details"]
        self.assertEqual("B0", records.check_shape("version_b_record", second["version_b"])["idea"])
        for field, wrong in (("design_system", 3), ("visitor_temperature", "boiling"), ("ad_match_brief", {"promise": "x"})):
            broken = contract_tests.command("page.build")
            broken["inputs"][field] = wrong
            with self.assertRaises(records.ContractError, msg=field):
                adapter.handle(broken)
        for action, field in (("page.build", "look_receipt"), ("page.build", "design_record"), ("page.build_version_b", "version_b")):
            for wrong in ({"status": "passed"}, "passed", 1):
                careless = S.ModuleStandIn("skill71", outputs={action: {**tables.actions()[action]["example"]["outputs"], field: wrong}})
                with self.assertRaises(records.ContractError, msg=field):
                    careless.handle(contract_tests.command(action))


if __name__ == "__main__":
    unittest.main()
