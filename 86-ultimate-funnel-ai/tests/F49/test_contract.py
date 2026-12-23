"""F49: the real report_delivery module passes the frozen Module contract test its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import delivery_fixtures as fx  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402


class TestReportDeliveryContract(contract_tests.CONTRACT_TESTS["report_delivery"], unittest.TestCase):
    """ReportDeliveryContract = ModuleContract for the module's one action, report.send."""

    def make(self, world):
        answers = {
            "works": [{"status": "sent", "message_id": "message-1"}],
            "refuses": [{"status": "failed", "message_id": None}, {"status": "failed", "message_id": None}],
            "no_answer": [{"status": "timeout", "message_id": None}],
        }
        built = fx.World(self, channel=fx.FakeChannel(*answers[world]))
        built.approve("owner-1", channel="email", delivery_enabled=True)
        built.report("report-1")
        return built.module


if __name__ == "__main__":
    unittest.main()
