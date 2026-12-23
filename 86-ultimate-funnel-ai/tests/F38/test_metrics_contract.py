"""F38: the real business metrics module passes the same contract test class its stand-in passes."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Metrics  # noqa: E402
from ufa.measurement.metrics import BusinessMetrics  # noqa: E402


class TestMetricsContract(contract_tests.CONTRACT_TESTS["metrics"], unittest.TestCase):
    """QuestionContract's tests, run against the real module behind the `metrics` interface."""

    def make_ready(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(contract_tests.example("assignment_outcome"))
        reconciliation = stand_ins.ReconciliationStandIn()
        reconciliation.register_source("meta", lambda client_id, run_id, period: contract_tests.shape("source_reading"))
        return BusinessMetrics(ledger, reconciliation, location_id="location-a",
                               now=datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc))

    def test_it_is_whole_for_the_frozen_metrics_interface(self):
        self.assertEqual([], contract_tests.missing_parts(self.make_ready(), Metrics))


if __name__ == "__main__":
    unittest.main()
