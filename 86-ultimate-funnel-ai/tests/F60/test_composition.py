"""F60-A1, A2, A3 and A7: the composition root itself: every handler wired, nothing started, nothing outside the host."""
from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CLIENT, ENGINE, RUN, SENTENCE, World  # noqa: E402

from ufa.adapters.access.access import Access  # noqa: E402
from ufa.adapters.approvals import Approvals  # noqa: E402
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.campaign.composition import Engine  # noqa: E402
from ufa.campaign.composition.own_actions import INPUTS  # noqa: E402
from ufa.core.contracts import tables  # noqa: E402
from ufa.measurement.records import OutcomeLedger  # noqa: E402

COMPOSITION = ENGINE / "ufa" / "campaign" / "composition"
HOST_IMPLEMENTATION = ENGINE / "ufa" / "adapters" / "access" / "host.py"
NAMES_OUTSIDE_THE_HOST = ("~/.openclaw", ".openclaw", "settings.json", "openclaw.json", "Path.home(", "expanduser(",
                          'environ["HOME"]', 'environ.get("HOME"', "Library/Application Support")
# INT1FU8-A3: a fresh interpreter where the host module is unimportable, as in 999's standalone pack (pack.py leaves it out).
HOST_BLOCKED = r'''
import json
import sys
import tempfile
from pathlib import Path

sys.modules["ufa.adapters.access.host"] = None

from ufa.campaign.composition.engine import Engine, compose
from ufa.core.contracts import records, stand_ins
from ufa.core.store import StoreConnector

folder = tempfile.TemporaryDirectory(prefix="ufa-lazy-host-")
try:
    host = stand_ins.OpenClawHostStandIn(folder.name, connect=lambda: StoreConnector().connect(str(Path(folder.name) / "store.db")))
    engine = Engine(host, now=stand_ins.Clock())
    answer = engine.dispatcher.submit(records.new(
        "command", client_id="client-a", workspace_id="workspace-a", location_id="location-a", run_id="run-a",
        command_id="command-1", request_key="request-1", source_channel="chat",
        principal={"kind": "owner", "id": "owner-1"}, binding_id="binding-a", action="campaign.set_mode",
        target={"kind": "campaign", "id": "run-a"}, expected_revision=0,
        inputs={"working_mode": "drive_it_myself"}, approval_refs=[], origin={"door": "chat"}))
    try:
        compose()
        compose_error_type, compose_error = None, None
    except Exception as exc:  # noqa: BLE001 - reported to the parent test as text
        compose_error_type, compose_error = type(exc).__name__, str(exc)
finally:
    folder.cleanup()
print(json.dumps({"engine": type(engine).__name__, "dispatcher": type(engine.dispatcher).__name__,
                  "answer_state": answer["state"], "answer_code": answer.get("failure_code"),
                  "compose_error_type": compose_error_type, "compose_error": compose_error}))
'''


def held_by(thing, seen):
    """Every object of the engine's own modules that `thing` holds, however deep."""
    if id(thing) in seen:
        return
    seen[id(thing)] = thing
    if isinstance(thing, partial):
        inside = [*thing.args, *thing.keywords.values()]
    elif isinstance(thing, dict):
        inside = list(thing.values())
    elif isinstance(thing, (list, tuple, set)):
        inside = list(thing)
    elif isinstance(thing, SimpleNamespace) or type(thing).__module__.startswith(("ufa.", __name__)):
        inside = list(getattr(thing, "__dict__", {}).values())
    else:
        inside = [thing.__self__] if hasattr(thing, "__self__") else []
    for part in inside:
        held_by(part, seen)


class OwnApprovals(Approvals):
    """The yes of a machine that works alone."""


class OwnAccess(Access):
    """The account reader of a machine that works alone."""


class OwnDispatcher(Dispatcher):
    """The dispatcher of a machine that works alone."""


class TestTheCompositionRoot(World):
    def test_the_yes_the_dispatcher_and_the_account_reader_can_be_handed_in(self):
        """INT1FU4-A1: left out they are today's three; a given one is the only one of its kind in the whole engine."""
        def kinds(engine):
            seen = {}
            held_by(engine, seen)
            return [[thing for thing in seen.values() if isinstance(thing, kind)] for kind in (Approvals, Access, Dispatcher)]

        asked = inspect.signature(Engine.__init__).parameters
        self.assertEqual([None] * 3, [asked[name].default for name in ("approvals", "dispatcher_class", "access")])
        self.assertEqual([[Approvals], [Access], [Dispatcher]], [[type(thing) for thing in found] for found in kinds(self.engine)])
        yes, reader = OwnApprovals(self.host, self.store, now=self.now), OwnAccess(self.store, host=self.host, now=self.now)
        alone = Engine(self.host, now=self.now, store=self.store, approvals=yes, dispatcher_class=OwnDispatcher, access=reader)
        self.assertEqual([[yes], [reader], [alone.dispatcher]], kinds(alone))
        self.assertIs(OwnDispatcher, type(alone.dispatcher))
        self.assertEqual(set(self.engine.dispatcher._handlers), set(alone.dispatcher._handlers))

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

    def test_a5_every_public_method_of_counting_is_reached_from_a_registered_command_the_count_script_or_a_scheduled_job(self):
        """INT1FU4-A5: no join of joins.Counting is left with no real caller: each has a registered command, the count script or the daily import job."""
        from ufa.campaign.composition import joins
        public = sorted(name for name, member in vars(joins.Counting).items() if not name.startswith("_") and callable(member))
        self.assertEqual(["arms", "attendance", "booking", "payment", "sign_up", "sign_ups"], public)
        my = ENGINE / "ufa" / "campaign"
        sources = {"a registered command": my / "composition" / "own_actions.py",
                   "the count script or a scheduled job": my / "composition" / "joins.py",
                   "the count script": my / "commands" / "count.py"}
        reached = {}
        for channel, path in sources.items():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in public:
                    base = node.func.value
                    owner = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
                    if "counting" in owner.lower():
                        reached.setdefault(node.func.attr, set()).add(channel)
        self.assertEqual(public, sorted(reached), "every public method of joins.Counting has a caller outside tests")
        self.assertIn("a registered command", reached["arms"])  # test.decide reads the split's counts through arms
        self.assertIn("the count script or a scheduled job", reached["sign_ups"])  # the daily import job says the sign-ups by version
        for kind in ("sign_up", "payment", "booking", "attendance"):
            self.assertIn("the count script or a scheduled job", reached[kind], kind)  # count_record, for the count script and the daily import
        count_text = sources["the count script"].read_text(encoding="utf-8")
        self.assertIn("count_record", count_text)
        joins_text = sources["the count script or a scheduled job"].read_text(encoding="utf-8")
        self.assertIn("class DailyImport(Scheduler)", joins_text)
        self.assertIn('HANDED_OVER = "convert_and_flow_records"', joins_text)  # the host's own handed-over method
        self.assertIs(joins.DailyImport, type(self.engine.scheduler))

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


class TestTheLazyHostImport(unittest.TestCase):
    """INT1FU8-A3: 999's standalone pack leaves ufa/adapters/access/host.py out on purpose (pack.py)."""

    def test_int1fu8_a3_engine_imports_and_answers_without_the_openclaw_host_module_and_compose_asks_for_it(self):
        done = subprocess.run([sys.executable, "-c", HOST_BLOCKED], cwd=str(ENGINE), capture_output=True, text=True, timeout=120)
        self.assertEqual(0, done.returncode, done.stderr)
        found = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(("Engine", "Dispatcher"), (found["engine"], found["dispatcher"]))
        self.assertEqual(("refused", "invalid_input"), (found["answer_state"], found["answer_code"]))  # the dispatcher answered
        self.assertEqual("ModuleNotFoundError", found["compose_error_type"])
        self.assertIn("ufa.adapters.access.host", found["compose_error"])  # compose() asks for it, after import


if __name__ == "__main__":
    unittest.main()
