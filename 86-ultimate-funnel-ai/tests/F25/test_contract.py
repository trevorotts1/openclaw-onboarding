"""The frozen skill06 module contract, run against the real Skill06 adapter."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ufa.core.contracts import contract_tests  # noqa: E402
from _world import World  # noqa: E402

CODE = '<style>.hero{color:#112233}</style>\n<section id="hero"><h1>Evening class for solo owners</h1><p>Outline your book in one evening.</p></section>'


class TestSkill06(contract_tests.CONTRACT_TESTS["skill06"], unittest.TestCase):
    def make(self, world):
        w = World(world=world)
        self.addCleanup(w.close)
        w.seed_page_revision(CODE)
        w.seed_installed(CODE, page_id="page-1")
        w.approve_publish("approval-1")
        return w.module


if __name__ == "__main__":
    unittest.main()
