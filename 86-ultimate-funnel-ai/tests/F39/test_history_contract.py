"""F39: the real history module passes the frozen History contract test its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history_fixtures as fx  # noqa: E402
from ufa.core.contracts import contract_tests, stand_ins  # noqa: E402
from ufa.releases.history.history import History  # noqa: E402


def seeded(case):
    world = fx.World(case)
    fx.add_revision(world, fx.SAVED_PAGE, revision=1)
    fx.add_revision(world, fx.SAVED_PAGE.replace("Start today with your outline", "Join Thursday night with your outline"),
                    revision=2, undo_point=1)
    return world


class TestHistoryContract(contract_tests.CONTRACT_TESTS["history"], unittest.TestCase):
    """HistoryContract = ModuleContract (page.change_text, page.undo) + QuestionContract (page_revision, undo_points)."""
    offline = ("page.change_text", "page.undo")

    def make(self, world):
        world_now = seeded(self)
        return History(world_now.store, world_now.host, world_now.clock, skill71=stand_ins.ModuleStandIn("skill71"))

    def make_ready(self):
        return self.make("works")


if __name__ == "__main__":
    unittest.main()
