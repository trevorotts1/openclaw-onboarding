"""F92-A1 and A5 at the box's own two doors: the run script and the pending-commands script, each building the
engine it builds on a box. Only the box's host is a stand-in; no composition is handed in."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402
from test_instructions import APP_COMMANDS  # noqa: E402
from test_three_doors import FILTERS, PAGE_TARGET, PERIOD, SECTION_STORY  # noqa: E402

from ufa.campaign.commands import pending, run  # noqa: E402
from ufa.studio.composition import parse_header_line  # noqa: E402

TAG = fx.APP_ORIGIN["ref"]
MOVE = {"page": fx.PAGE_ID, "revision": 1, "block_id": SECTION_STORY}


class BoxDoors(unittest.TestCase):
    def world(self, **more):
        world = fx.World(self, **more)
        self.enterContext(mock.patch("ufa.adapters.access.host.OpenClawHost", lambda: world.host))
        return world

    def ask(self, world, action, inputs, *more, code=0):
        """What the run script prints when an agent starts it with these options."""
        file = Path(world.folder) / "inputs.json"
        file.write_text(json.dumps(inputs), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()) as said:
            found = run.main(["--client", fx.CLIENT, "--run", fx.RUN, "--action", action, "--inputs-file", str(file), *more])
        self.assertEqual(code, found, said.getvalue() + printed.getvalue())
        return json.loads(printed.getvalue()) if printed.getvalue() else said.getvalue()

    def test_the_run_script_changes_a_page_and_its_events_carry_the_apps_origin(self):
        world = self.world()
        mark = len(world.events())
        result = self.ask(world, "page.move_section_down", MOVE, "--origin", TAG)
        self.assertEqual(("done", 2), (result["state"], world.page()["revision"]))
        events = world.events(mark)
        self.assertTrue(events)
        self.assertEqual([fx.APP_ORIGIN] * len(events), [event["origin"] for event in events])

    def test_a_queued_app_command_is_carried_out_by_the_pending_script(self):
        world = self.world()
        command = world.command("page.move_section_down", MOVE, target=PAGE_TARGET, expected_revision=1,
                                source_channel="command_center")
        view = {**fx.tables.examples()["shapes"]["run_view"], "mode": None, "pending_actions": [command], "app": False,
                "open_path": None, "events": []}
        with mock.patch("ufa.adapters.access.access.Access.run_view", lambda *_, **__: view), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(0, pending.main(["--client", fx.CLIENT, "--run", fx.RUN]))
        self.assertEqual("f92-command page.move_section_down done\n", printed.getvalue())
        self.assertEqual(2, world.page()["revision"])

    def test_every_app_command_is_known_at_both_doors(self):
        world = self.world()
        from ufa.studio.composition import dispatcher_for
        self.assertEqual(set(), set(APP_COMMANDS) - set(dispatcher_for(fx.CLIENT).no_model_commands()))
        for action in APP_COMMANDS:
            with contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()):
                file = Path(world.folder) / "empty.json"
                file.write_text("{}", encoding="utf-8")
                run.main(["--client", fx.CLIENT, "--run", fx.RUN, "--action", action, "--inputs-file", str(file)])
            self.assertNotIn('"unsupported"', printed.getvalue(), action)

    def test_the_agents_turn_from_the_header_line_through_the_run_script(self):
        world = self.world(seed=False)
        world.store.put("binding", fx.new_record("binding"))
        header = parse_header_line(f"origin={TAG} | campaign=no campaign yet | mode=do_it_for_me | Use Skill 86 for this campaign.")
        origin = ("--origin", header["origin_tag"])
        self.assertEqual("done", self.ask(world, "campaign.start", {"goal": "Start my first campaign"}, *origin)["state"])
        self.assertEqual("done", self.ask(world, "tile.request", {"title": "Visitors by funnel", "measure": "visitors",
                         "grouping": "funnel", "period": PERIOD, "filters": FILTERS}, *origin)["state"])
        self.assertEqual(fx.APP_ORIGIN, world.campaign()["origin"])
        self.assertIn("tile_request", [event.get("card_kind") for event in world.events()])
        self.assertTrue(all(event["origin"] == fx.APP_ORIGIN for event in world.events()))

    def test_a_tag_that_is_not_the_apps_is_refused_without_quoting_it(self):
        world = self.world()
        self.assertEqual("Refused: --origin is not the origin tag of the app's header line\n",
                         self.ask(world, "page.history", {"page": fx.PAGE_ID}, "--origin", "my words", code=3))


if __name__ == "__main__":
    unittest.main()
