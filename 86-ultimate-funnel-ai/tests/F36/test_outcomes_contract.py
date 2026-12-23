"""F36: the real outcome ledger passes the same contract test class its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests  # noqa: E402
from ufa.measurement.records import OutcomeLedger  # noqa: E402


class TestOutcomesContract(contract_tests.OutcomesContract, unittest.TestCase):
    """OutcomesContract's tests, run against the real module behind the `outcomes` interface."""

    def make(self):
        return OutcomeLedger()


if __name__ == "__main__":
    unittest.main()
