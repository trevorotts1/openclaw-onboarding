"""A page build that stopped can be asked for again: a stage Skill 71 already reported is not reported a second time."""
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

import store_fixture
from ufa.core.contracts import stand_ins
from ufa.core.store import Store

TESTS = Path(__file__).resolve().parents[1]


def fixtures(folder, name):
    """Another feature's saved world. Loaded by path, because two folders name theirs `fixtures`."""
    spec = importlib.util.spec_from_file_location(f"{folder}_{name}", TESTS / folder / f"{name}.py")
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


def real_store(host=None, **more):
    return Store(host=store_fixture.host(), **more)


class TestTheSamePageBuildTwice(unittest.TestCase):
    def test_a_build_that_stopped_can_be_asked_for_again_and_reports_each_stage_once(self):
        rig = fixtures("F22", "rig")
        reported = {"event_id": "event-1", "event_type": "stage_closed", "stage": "copy"}
        with mock.patch.object(stand_ins, "StoreStandIn", real_store):
            world = rig.Rig(self, run_events=[reported], check_failures={"assemble_page.py": (1, "REFUSED: layout refused")})
        states = []
        for number in (1, 2, 3):
            if number == 3:
                world.host.check_failures.clear()
            states.append(world.adapter.handle(rig.fresh_command(
                "page.build", command_id=f"c{number}", request_key=f"r{number}"))["state"])
            world.clock.forward(1)
        self.assertEqual(["failed", "failed", "done"], states)
        self.assertEqual(1, len([e for e in world.step_events() if e["step"] == "page.words"]))


if __name__ == "__main__":
    unittest.main()
