"""F48: the real composer passes the frozen Reports contract test (interfaces.py, contract_tests.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ufa.core.contracts import contract_tests, stand_ins

from support import make_composer, temp_folder


class TestReports(contract_tests.CONTRACT_TESTS["reports"], unittest.TestCase):
    def make_ready(self):
        folder = temp_folder(self)
        composer, _, _ = make_composer(folder, now=stand_ins.Clock())
        return composer


if __name__ == "__main__":
    unittest.main()
