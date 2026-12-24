"""Asking for the same thing twice, a moment apart, is never refused by the real store: a read card is stored
again under its own id, and a stage or section Skill 71 already reported is not reported a second time."""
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


CHATS = ({"door": "app", "ref": "studio:chat-1"}, {"door": "app", "ref": "studio:chat-2"})


class TestTheSameReadTwice(unittest.TestCase):
    def ask(self, world, handle, command, kind):
        """The same question three times: again a moment later, then in the same moment from another chat."""
        answers = [handle(command(1, CHATS[0]))]
        world.clock.forward(1)
        answers.append(handle(command(2, CHATS[0])))
        answers.append(handle(command(3, CHATS[1])))
        self.assertEqual(["done"] * 3, [answer["state"] for answer in answers], answers[-1]["message"])
        self.assertEqual(answers[0]["details"], answers[1]["details"])
        cards = [e for e in world.store.events("client-a", "run-a") if e.get("card_kind") == kind]
        self.assertEqual([CHATS[0], CHATS[0], CHATS[1]], [card["origin"] for card in cards])
        self.assertEqual(3, len({card["event_id"] for card in cards}))
        handle(command(4, CHATS[1]))  # the very same card is still stored once
        self.assertEqual(cards, [e for e in world.store.events("client-a", "run-a") if e.get("card_kind") == kind])

    def test_numbers(self):
        fx = fixtures("F71", "test_tiles")
        for action, inputs in (("tile.data", fx.tile_inputs()), ("tile.request", fx.request_inputs())):
            with self.subTest(action):
                world = fx.World(store=real_store(now=stand_ins.Clock(fx.NOW)), recon=fx.FixedReconciliation(None))
                world.record(fx.assignment(1), fx.outcome(2, outcome_key="reg-1"))
                self.ask(world, world.tiles.handle, lambda number, origin: fx.make_command(
                    action, inputs, origin=origin, command_id=f"c{number}", request_key=f"r{number}"), action.replace(".", "_"))

    def test_page_history_and_versions(self):
        fx = fixtures("F69", "history_fixtures")
        for action, kind in (("page.history", "history_list"), ("page.versions", "versions_list")):
            with self.subTest(action), mock.patch.object(fx, "StudioStore", real_store):
                world = fx.World(self)
                fx.add_revision(world, fx.SAVED_PAGE)
                fx.emit_page_card(world, "run-a:solo:A", 1)
                self.ask(world, world.handle, lambda number, origin: fx.read_command(
                    action, origin=origin, command_id=f"c{number}", request_key=f"r{number}"), kind)

    def test_the_map(self):
        fx = fixtures("F70", "map_fixtures")
        with mock.patch.object(fx, "StudioStore", real_store):
            world, _quiz = fx.quiz_world(self)
        self.ask(world, world.handle, lambda number, origin: fx.map_command(
            "quiz", "run-a:quiz", origin=origin, command_id=f"c{number}", request_key=f"r{number}"), "map")

    def test_quiz_step_pages(self):
        fx = fixtures("F72", "fixtures")
        with mock.patch.object(fx, "StoreStandIn", real_store):
            world = fx.World(self)
        self.ask(world, world.quizview.handle, lambda number, origin: world.step_pages_command(
            origin=origin, command_id=f"c{number}", request_key=f"r{number}"), "quiz_steps")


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
