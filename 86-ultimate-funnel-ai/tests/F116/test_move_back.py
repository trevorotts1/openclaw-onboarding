"""MOVEBACK: the same move the other way (Design 7), and the run script's way to the cloud door after a move (F115).

The run script, the composition, both stores and both Move engines are the real ones; Command Center and the app's
door between them are played, with the app naming the company by another id as it does."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import move_fixtures as fx  # noqa: E402

from ufa.adapters.access.host import OpenClawHost  # noqa: E402
from ufa.campaign.commands import run  # noqa: E402
from ufa.campaign.composition import compose  # noqa: E402
from ufa.campaign.composition import engine as composition  # noqa: E402
from ufa.campaign.move.move import COMPANY_MARK, move_digest  # noqa: E402
from ufa.core.contracts import tables  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.doors.cloud import DOOR_PATH, RUN_BY_APP, UNREACHABLE  # noqa: E402

CLIENT, COMPANY = "client-a", "company-in-the-app"


class Box(OpenClawHost):
    """A box whose Command Center and app answer as the real ones do; `cut` breaks the line at one kind of call."""

    def __init__(self, home, app):
        super().__init__(home=home, settings={}, http=None)
        self.app, self.calls, self.cut, self.stays, self.before_hand_over = app, [], {}, {"pages": 0, "quizzes": 0}, None

    def cc_request(self, method, path, body=None):
        kind = ("door" if path == DOOR_PATH else "ask" if method == "GET" else
                "back" if body["move_file"]["from"] == "app" else "in")
        self.calls.append((kind, path, body))
        cut = self.cut.get(kind)
        if cut == "before":
            raise OSError("no route")
        answer = getattr(self, f"_{kind}")(path, body)
        if cut == "after":
            raise TimeoutError("no answer")
        return answer

    def _ask(self, path, _body):
        if not path.endswith("&back=1"):
            return 200, {"ok": True}
        move = self.app.move
        return 200, {"ok": True, "stays": self.stays,
                     "move_file": move._build_file(COMPANY, "box", move.campaigns(COMPANY), move._at())}

    def _in(self, _path, body):
        given = body["move_file"]
        file = {**given, "company_id": COMPANY, "campaigns": [
            {**found, "client_id": COMPANY, "workspace_id": COMPANY} for found in given["campaigns"]]}
        self.app.move.import_move({**file, "digest": move_digest(file)})
        return 200, {"ok": True, "digest": given["digest"]}

    def _back(self, _path, body):
        if self.before_hand_over:
            self.before_hand_over()
        try:
            self.app.move.hand_over(body["move_file"])
        except Refusal as why:
            return 409, {"ok": False, "refusal": "door_move_back_refused", "message": str(why)}
        return 200, {"ok": True, "digest": body["move_file"]["digest"]}

    def _door(self, _path, body):
        return 200, {"ok": True, "call": body["call"], "request_key": body["request_key"], "chat_id": "chat-1", "job_id": "job-1"}


class World(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.app = fx.Side(self, "app", fx.Clock())
        self.host = Box(self.folder / "box", self.app)
        self.engine = compose(self.host)
        self.engine.store.put("campaign", fx.campaign("run-a"))

    def run_script(self, *words, code=0):
        with contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()) as said:
            found = run.main([*words], compose=lambda: self.engine)
        self.assertEqual(code, found, printed.getvalue() + said.getvalue())
        return json.loads(printed.getvalue()) if printed.getvalue() else said.getvalue()

    def move(self, *more, code=0):
        # commands/move.py composes for itself when the run script hands it the word
        from ufa.campaign.commands import move as command
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            found = command.main(["move", "--client", CLIENT, *more], compose=lambda: self.engine)
        self.assertEqual(code, found, printed.getvalue())
        return json.loads(printed.getvalue())

    def in_the_app(self, run_id, revision, **more):
        """The app works on a campaign, or starts one."""
        self.app.move.save_campaign({**fx.campaign(run_id, client_id=COMPANY, revision=revision, **more), "workspace_id": COMPANY})

    def writers(self, run_id="run-a"):
        return [name for name, side, company in (("box", self.engine, CLIENT), ("app", self.app, COMPANY))
                if side.move.is_writable(company, run_id)]


class TestMoveBack(World):
    def test_there_and_back_and_there_again_loses_nothing_and_leaves_one_writer(self):
        self.assertEqual(["box"], self.writers())
        self.move()
        self.assertEqual(["app"], self.writers())
        self.in_the_app("run-a", 2, goal="Changed in the app")
        self.in_the_app("run-b", 1, goal="Started in the app")

        said = self.move("--back")

        self.assertEqual(("done", ["run-a", "run-b"]), (said["state"], said["run_ids"]))
        self.assertEqual((["box"], ["box"]), (self.writers("run-a"), self.writers("run-b")))
        self.assertEqual([("run-a", 2, "Changed in the app", "workspace-a"), ("run-b", 1, "Started in the app", CLIENT)],
                         [(c["run_id"], c["revision"], c["goal"], c["workspace_id"]) for c in self.engine.move.campaigns(CLIENT)])
        self.engine.move.require_writable(CLIENT, "run-new")
        with self.assertRaisesRegex(Refusal, "moved to the box. The app no longer writes it"):
            self.app.move.require_writable(COMPANY, "run-new")
        calls = len(self.host.calls)
        self.assertIn("already", self.move("--back")["message"])
        self.assertEqual(calls, len(self.host.calls), "a finished move asks nobody")

        self.engine.move.save_campaign(dict(self.engine.move.get_campaign(CLIENT, "run-a"), revision=3, goal="Changed on the box"))
        self.assertEqual("done", self.move()["state"])
        self.assertEqual((["app"], ["app"]), (self.writers("run-a"), self.writers("run-b")))
        self.assertEqual("Changed on the box", self.app.move.get_campaign(COMPANY, "run-a")["goal"])
        self.app.move.require_writable(COMPANY, "run-new")

    def test_a_company_with_no_campaign_goes_back_too(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.host = Box(Path(folder.name), self.app)
        self.engine = compose(self.host)
        self.move()
        self.assertEqual([], self.move("--back")["run_ids"])
        self.engine.move.require_writable(CLIENT, "run-new")
        with self.assertRaises(Refusal):
            self.app.move.require_writable(COMPANY, "run-new")

    def test_a_cut_line_never_leaves_two_writers_and_the_same_command_finishes(self):
        for call, when, still, words in (("ask", "before", ["app"], "Nothing was changed"), ("back", "before", ["app"], "not known"),
                                         ("back", "after", [], "not known")):
            with self.subTest(call=call, when=when):
                self.setUp()
                self.move()
                self.in_the_app("run-a", 2, goal="Changed in the app")
                self.host.cut = {call: when}
                self.assertIn(words, self.move("--back", code=4)["message"])
                self.assertEqual(still, self.writers())
                self.assertEqual(1, self.engine.move.get_campaign(CLIENT, "run-a")["revision"], "nothing half stored")
                self.host.cut = {}
                self.assertEqual("done", self.move("--back")["state"])
                self.assertEqual(["box"], self.writers())
                self.assertEqual("Changed in the app", self.engine.move.get_campaign(CLIENT, "run-a")["goal"])

    def test_the_app_keeps_a_campaign_that_changed_meanwhile_or_has_a_job_running(self):
        self.move()
        self.host.before_hand_over = lambda: self.in_the_app("run-a", 2)
        self.assertIn("changed since", self.move("--back", code=3)["message"])
        self.assertEqual(["app"], self.writers())
        self.host.before_hand_over = None
        self.app.store.add_job({**fx.job(client_id=COMPANY), "workspace_id": COMPANY})
        self.assertIn("has a job running", self.move("--back", code=3)["message"])
        self.assertEqual(["app"], self.writers())

    def test_what_would_be_left_behind_is_said_first(self):
        self.move()
        self.host.stays = {"pages": 2, "quizzes": 1}
        self.assertIn("2 page(s) and 1 quiz", self.move("--back", code=3)["message"])
        self.assertEqual(["app"], self.writers())
        self.assertEqual("done", self.move("--back", "--campaigns-only")["state"])

    def test_an_app_that_lost_a_campaign_gives_nothing_back(self):
        self.move()
        self.host.app = fx.Side(self, "app", fx.Clock())
        self.assertIn("does not hold campaign run-a", self.move("--back", code=3)["message"])
        self.assertEqual(["ask"], [kind for kind, *_ in self.host.calls][-1:])

    def test_a_cut_move_in_is_finished_first(self):
        self.host.cut = {"in": "after"}
        self.move(code=4)
        self.assertIn("without --back", self.move("--back", code=3)["message"])
        self.assertEqual("done", (self.host.cut.clear(), self.move())[1]["state"])


class TestRunScriptAfterTheMove(World):
    def ask(self, *more, action="campaign.stop", inputs=None, code=0):
        file = self.folder / "inputs.json"
        file.write_text(json.dumps(inputs or {}), encoding="utf-8")
        return self.run_script("--client", CLIENT, "--action", action, "--inputs-file", str(file), *more, code=code)

    def door_calls(self):
        return [body for kind, _, body in self.host.calls if kind == "door"]

    def test_a_command_goes_to_the_app_once_and_the_box_stores_nothing(self):
        self.move()
        before = self.engine.store.find(CLIENT, "campaign"), self.engine.store.events(CLIENT, "run-a")
        answer = self.ask("--run", "run-a")
        self.assertEqual((True, "chat-1"), (answer["ok"], answer["chat_id"]))
        self.assertEqual(["stop"], [call["words"] for call in self.door_calls()])
        self.assertEqual(("start_chat", "run-a", answer["request_key"]),
                         tuple(self.door_calls()[0][key] for key in ("call", "page_ref", "request_key")))
        self.assertEqual(before, (self.engine.store.find(CLIENT, "campaign"), self.engine.store.events(CLIENT, "run-a")))
        self.assertIsNone(self.engine.store.result_of(CLIENT, answer["request_key"]))

        self.ask("--run", "started-in-the-app")
        self.assertEqual("started-in-the-app", self.door_calls()[1]["page_ref"], "a campaign this box never had")
        self.ask("--run", "run-a", action="page.undo", inputs=tables.actions()["page.undo"]["example"]["inputs"])
        self.assertEqual("run-a:solo:A", self.door_calls()[2]["page_ref"])
        self.ask(action="campaign.start", inputs={"goal": "Fill the class."})
        self.assertIsNone(self.door_calls()[3]["page_ref"])

    def test_before_the_move_and_after_the_way_back_the_box_answers(self):
        self.ask("--run", "run-a", code=3)  # refused by the box's own engine: no account is connected here
        self.move()
        self.move("--back")
        self.ask("--run", "run-a", code=3)
        self.assertEqual([], self.door_calls())

    def test_a_lost_answer_is_read_and_never_sent_again_and_an_unreachable_app_is_said(self):
        self.move()
        self.host.cut = {"door": "after"}
        self.assertEqual("unknown", self.ask("--run", "run-a", code=4)["state"])
        self.assertEqual(["start_chat", "read_events"], [call["call"] for call in self.door_calls()])
        self.host.cut = {"door": "before"}
        self.assertEqual(UNREACHABLE, self.ask("--run", "run-a", code=4)["message"])
        self.host.cut = {}
        self.host._door = lambda _path, _body: (429, {"ok": False, "refusal": "slow_down", "message": "Slow down."})
        self.assertEqual("Slow down.", self.ask("--run", "run-a", code=3)["message"])

    def test_the_boxs_timed_job_is_the_apps_after_the_move(self):
        real, composition.compose = composition.compose, lambda: self.engine
        self.addCleanup(setattr, composition, "compose", real)
        self.assertIsNone(composition.scheduler().tick(CLIENT), "no account, no schedule: the box's own answer")
        self.move()
        calls = len(self.host.calls)
        self.assertEqual([RUN_BY_APP], composition.scheduler().tick(CLIENT)["ran"])
        self.assertEqual(calls, len(self.host.calls))


if __name__ == "__main__":
    unittest.main()
