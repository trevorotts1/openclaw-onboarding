"""F04: the real store and the real connector pass the same contract tests F01's stand-ins pass."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ufa.core.contracts import contract_tests  # noqa: E402
from ufa.core.store import Store  # noqa: E402
import store_fixture  # noqa: E402


class TestStore(contract_tests.StoreContract, unittest.TestCase):
    """All five interfaces at once against the real store: records, command_log, emitter, job_queue, leases."""

    def make(self, *, host, now, stage_reporter=None):
        host.connect = store_fixture.connection()
        return Store(host=host, now=now, stage_reporter=stage_reporter)


class TestStoreConnector(contract_tests.StoreConnectorContract, unittest.TestCase):
    def make(self):
        return store_fixture.connector()

    def place(self):
        return store_fixture.new_path()


if __name__ == "__main__":
    unittest.main()
