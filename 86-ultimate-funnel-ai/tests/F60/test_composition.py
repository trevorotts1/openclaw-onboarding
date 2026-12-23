"""F60-A1, A2, A3 and A7: the composition root itself: every handler wired, nothing started, nothing outside the host."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CLIENT, ENGINE, RUN, SENTENCE, World  # noqa: E402

from ufa.campaign.composition.own_actions import INPUTS  # noqa: E402
from ufa.core.contracts import tables  # noqa: E402
from ufa.measurement.records import OutcomeLedger  # noqa: E402

COMPOSITION = ENGINE / "ufa" / "campaign" / "composition"
HOST_IMPLEMENTATION = ENGINE / "ufa" / "adapters" / "access" / "host.py"
NAMES_OUTSIDE_THE_HOST = ("~/.openclaw", ".openclaw", "settings.json", "openclaw.json", "Path.home(", "expanduser(",
                          'environ["HOME"]', 'environ.get("HOME"', "Library/Application Support")


class TestTheCompositionRoot(World):
    def test_a2_every_action_has_one_live_handler_and_the_composition_is_only_glue(self):
        actions = tables.actions()
        handlers = self.engine.dispatcher._handlers
        self.assertEqual(set(actions), set(actions) & set(handlers))  # no action of the engine is left unwired
        modules = {spec["module"] for spec in actions.values()} - {"dispatcher"}
        self.assertEqual(set(), modules - set(self.engine.dispatcher.modules))
        self.assertNotIn("dispatcher", modules)
        self.assertTrue(all(callable(handler) for handler in handlers.values()))
        own = set(handlers) - set(actions)
        self.assertTrue(set(INPUTS) <= own)  # every one of the composition's own commands is live
        self.assertEqual([], [action for action, handler in handlers.items() if handler is None])
        self.assertIsInstance(self.engine.outcomes, OutcomeLedger)
        self.assertIs(self.engine.outcomes.store, self.store)  # F36's ledger on the engine's own store
        # no placeholder and no hidden grant in the composition's own code
        sources = {path.name: path.read_text(encoding="utf-8") for path in COMPOSITION.glob("*.py")}
        self.assertIn("engine.py", sources)
        for name, text in sources.items():
            for word in ("TODO", "FIXME", "XXX", "NotImplemented", "owner_decides", "decided_by", "force_approved"):
                self.assertNotIn(word, text, f"{word} in {name}")
        # the composition imports only the standard library and the engine's own modules
        for name, text in sources.items():
            for line in text.splitlines():
                if line.startswith(("from ", "import ")) and "ufa" not in line:
                    self.assertNotIn("requests", line, name)
                    self.assertNotIn("subprocess", line, name)

    def test_a3_putting_the_engine_together_runs_nothing(self):
        self.assertEqual([], self.host.children)
        self.assertEqual([], self.host.workers)
        self.assertEqual({}, self.host.messages)
        self.assertEqual([], self.host.sent)
        self.assertEqual([], self.store.jobs(CLIENT, RUN))
        self.assertEqual([], self.store.events(CLIENT, RUN))
        self.assertEqual([], self.host.inbox.http_calls)
        self.assertEqual([], self.host.board)
        self.assertIs(self.engine.scheduler.store, self.store)  # the clock is built on the same store; nothing ran
        self.assertEqual([], self.store.events(CLIENT, RUN))

    def test_a7_both_stand_in_hosts_give_the_same_campaign(self):
        from world import Machine, NineMachine
        records = []
        for machine in (Machine, NineMachine):
            self.new_box(machine=machine)
            self.start()
            self.audiences()
            self.ask("pages.plan", {"promise_id": "promise-1"})
            self.look_at("main")
            records.append((self.store.get(CLIENT, "campaign", RUN), len(self.store.find(CLIENT, "page_revision", run_id=RUN)),
                            len(self.store.find(CLIENT, "experiment", run_id=RUN)), self.engine.suppression.store is self.store))
        (open_campaign, open_pages, open_tests, open_store), (nine_campaign, nine_pages, nine_tests, nine_store) = records
        self.assertEqual(open_campaign, nine_campaign)
        self.assertEqual((open_pages, open_tests), (nine_pages, nine_tests))
        self.assertTrue(open_store and nine_store)
        self.assertEqual((7, 3), (open_pages, open_tests))  # main and three audience pages in two versions; three tests

    def test_a7_outside_the_openclaw_host_nothing_names_a_home_openclaw_folder_or_settings_file(self):
        named = []
        for path in sorted((ENGINE / "ufa").rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if any(name in text for name in NAMES_OUTSIDE_THE_HOST):
                named.append(str(path.relative_to(ENGINE)))
            if path != HOST_IMPLEMENTATION:
                for word in ("openclaw.json", "openclaw/", "openclaw\\", ".openclaw"):
                    self.assertNotIn(word, text, f"{word} in {path.relative_to(ENGINE)}")
        self.assertEqual(["ufa/adapters/access/host.py"], named)  # F02's one host implementation
        host_text = HOST_IMPLEMENTATION.read_text(encoding="utf-8")
        self.assertIn(".openclaw", host_text)


if __name__ == "__main__":
    unittest.main()
