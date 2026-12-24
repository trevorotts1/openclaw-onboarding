"""F22: the real skill71 module passes the same Module contract test class as its stand-in."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402


class TestSkill71Module(contract_tests.CONTRACT_TESTS["skill71"], unittest.TestCase):
    def make(self, world):
        r = rig.Rig(self, world=world)
        r.host.keep_file(rig.CLIENT, rig.RUN, "page/solo/version-b-changes.json",
                         b'{"form_headline": "Save your place."}')
        r.host.keep_file(rig.CLIENT, rig.RUN, "page/solo/version-b-approved-copy.md", b"Save your place.\n")
        return r.adapter


if __name__ == "__main__":
    unittest.main()
