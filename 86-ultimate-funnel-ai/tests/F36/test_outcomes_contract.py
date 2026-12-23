"""F36: the real outcome ledger passes the same contract test class its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.append(str(Path(__file__).resolve().parents[1] / "F04"))
import store_fixture  # noqa: E402
from ufa.core.contracts import contract_tests, stand_ins  # noqa: E402
from ufa.core.store import Store  # noqa: E402
from ufa.measurement.records import OutcomeLedger  # noqa: E402


class TestOutcomesContract(contract_tests.OutcomesContract, unittest.TestCase):
    """OutcomesContract's tests, run against the real module behind the `outcomes` interface."""

    def make(self):
        return OutcomeLedger(Store(host=store_fixture.host(), now=stand_ins.Clock()))


if __name__ == "__main__":
    unittest.main()
