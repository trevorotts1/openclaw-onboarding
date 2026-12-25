"""MOVEIN: one command moves a box's campaigns into the app from start to finish (Design 7, F116-A1 to A4).

The run script, the composition, the store and both Move engines are the real ones; Command Center and the app
behind it are played by the app side's own store."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import move_fixtures as fx  # noqa: E402

from ufa.adapters.access.host import OpenClawHost  # noqa: E402
from ufa.campaign.commands import move as move_command  # noqa: E402
from ufa.campaign.commands import count, run  # noqa: E402
from ufa.campaign.composition import compose  # noqa: E402
from ufa.campaign.move.move import COMPANY_MARK  # noqa: E402
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402

CLIENT = "client-a"
NO = {"ok": False, "refusal": "not_paired", "message": "This box is not paired with the app."}
LATER = {"ok": False, "refusal": "door_unavailable", "message": "The app is getting its records ready. Try again in a minute."}


class Box(OpenClawHost):
    """A box whose Command Center hands every move file to the app side of the test."""

    def __init__(self, home, app):
        super().__init__(home=home, settings={}, http=None)
        self.app, self.calls, self.answers = app, [], {}

    def cc_request(self, method, path, body=None):
        self.calls.append((method, path))
        played = self.answers.get(method)
        if played == "cut before":
            raise OSError("no route")
        if played not in (None, "cut after"):
            return played
        if method == "GET":
            return 200, {"ok": True}
        done = self.app.move.import_move(body["move_file"])
        if played == "cut after":
            return 504, None
        return 200, {"ok": True, "digest": done["digest"]}


class TestMoveCommand(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.app = fx.Side(self, "app", fx.Clock())
        self.host = Box(self.folder / "box", self.app)
        self.engine = compose(self.host)

    def ask(self, *more, code=0):
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            found = move_command.main(["move", "--client", CLIENT, *more], compose=lambda: self.engine)
        self.assertEqual((code, 1), (found, len(printed.getvalue().splitlines())), printed.getvalue())
        return json.loads(printed.getvalue())

    def seed(self, run_id="run-a", **more):
        self.engine.store.put("campaign", fx.campaign(run_id, **more))

    def start(self, run_id="run-new"):
        """What the one dispatcher of this box answers to a new campaign."""
        return self.engine.dispatcher.submit(dict(
            fx.command(command_id=f"command-{run_id}", request_key=f"request-{run_id}"), run_id=run_id, action="campaign.start",
            target={"kind": "campaign", "id": run_id}, expected_revision=0, inputs={"goal": "Fill the class."}))

    def writes(self, run_id="run-a"):
        return self.engine.move.is_writable(CLIENT, run_id)

    def test_a_box_whose_one_company_is_called_default_moves_in(self):
        """Command Center calls its one company `default` unless MC_COMPANY_ID is set."""
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = move_command.main(["move", "--client", "default"], compose=lambda: self.engine)
        self.assertEqual(0, code, printed.getvalue())
        self.assertEqual(("moved", "app"), tuple(self.engine.move.stamp("default", COMPANY_MARK)[key] for key in ("state", "to")))

    def test_the_run_script_knows_the_word(self):
        self.assertEqual("move", run.WORDS["move"])
        self.assertTrue(any(" move --client <id>" in form for form in run.FORMS))

    def test_the_whole_move_and_the_same_command_again(self):
        self.seed()
        self.seed("run-b")
        before = [self.engine.store.get(CLIENT, "campaign", run_id) for run_id in ("run-a", "run-b")]
        said = self.ask()
        self.assertEqual(("done", ["run-a", "run-b"]), (said["state"], said["run_ids"]))
        self.assertEqual(before, self.app.move.campaigns(CLIENT), "copied unchanged")
        self.assertEqual(before, self.engine.move.campaigns(CLIENT), "nothing is deleted on the box")
        self.assertFalse(self.writes("run-a") or self.writes("run-b"))
        self.assertTrue(self.app.move.is_writable(CLIENT, "run-a"))
        refused = self.engine.dispatcher.submit(fx.command())
        self.assertEqual(("refused", "conflict"), (refused["state"], refused["failure_code"]))
        self.assertIn("moved to the app", self.start()["message"])
        calls = list(self.host.calls)
        self.assertIn("already moved", self.ask()["message"])
        self.assertEqual(calls, self.host.calls, "a finished move asks nobody")

    def test_the_clock_and_the_count_script_leave_a_moved_campaign_alone(self):
        self.seed()
        self.ask()
        self.assertIs(self.engine.move, self.engine.scheduler.move)
        records_file = self.folder / "sign-ups.json"
        records_file.write_text('[{"source_record_id": "signup-1"}]', encoding="utf-8")
        real, count.composition.compose = count.composition.compose, lambda: self.engine
        self.addCleanup(setattr, count.composition, "compose", real)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = count.main(["count", "--client", CLIENT, "--run", "run-a", "--kind", "sign_up", "--file", str(records_file)])
        self.assertEqual(3, code)
        self.assertIn("moved to the app", json.loads(printed.getvalue())["why"])

    def weekly(self):
        """The same box with a clock the test sets, its weekly report on, and an owner the test answers for."""
        self.clock = fx.Clock(datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc))
        self.engine = compose(self.host, now=self.clock)
        self.engine.store.put("binding", tables.examples()["contracts"]["binding"])
        self.seed()
        self.approvals = self.engine.scheduler.approvals = stand_ins.ApprovalsStandIn(now=self.clock)
        self.engine.scheduler.configure(CLIENT)

    def monday(self, day=28, hour=15):
        self.clock.time = datetime(2026, 12, day, hour, tzinfo=timezone.utc)
        return " ".join(self.engine.scheduler.tick(CLIENT)["ran"])

    def reports(self):
        return [report["run_ids"] for report in self.engine.store.find(CLIENT, "report")]

    def awaiting(self):
        return self.engine.scheduler.schedule(CLIENT)["body"]["awaiting_yes"]

    def test_the_weekly_report_writes_and_asks_nothing_for_a_moved_campaign(self):
        self.weekly()
        self.ask()
        self.assertIn("weekly_report: there is nothing to report on.", self.monday())
        self.assertEqual(([], [], {}), (self.reports(), self.awaiting(), self.approvals._approvals))

    def test_the_weekly_report_leaves_out_the_moved_campaign_and_keeps_the_one_that_stayed(self):
        self.weekly()
        move_file = self.engine.move.export_move(CLIENT, to="app")
        self.app.move.import_move(move_file)
        self.engine.move.finish_move(move_file)
        self.seed("run-b")
        self.assertEqual((False, True), (self.writes("run-a"), self.writes("run-b")))
        self.assertIn("the owner is asked for a yes", self.monday())
        self.assertEqual([["run-b"]], self.reports())
        self.assertEqual(["run-b"], [request["run_id"] for request in self.approvals._approvals.values()])

    def test_a_report_that_waits_for_its_yes_is_not_sent_once_its_campaign_has_moved(self):
        self.weekly()
        self.assertIn("the owner is asked for a yes", self.monday())
        [entry], before = self.awaiting(), self.engine.store.find(CLIENT, "report")
        self.assertEqual([["run-a"]], self.reports())
        self.ask()
        self.approvals.owner_decides(CLIENT, entry["approval_id"], "approved")
        self.engine.scheduler.report_delivery = None  # nothing may reach the sender
        self.assertIn("a campaign in it has left this side, so it was not sent.", self.monday(hour=16))
        self.assertEqual(([], before), (self.awaiting(), self.engine.store.find(CLIENT, "report")))

    def test_a_box_with_no_campaign_is_moved_too_and_starts_none_afterwards(self):
        self.assertEqual([], self.ask()["run_ids"])
        self.assertEqual("conflict", self.start()["failure_code"])
        self.assertIsNone(self.engine.move.stamp("client-b", COMPANY_MARK), "another company on this box is not touched")
        self.engine.move.require_writable("client-b", "run-new")

    def test_nothing_is_locked_until_command_center_says_yes(self):
        self.seed()
        for answer, code, words in (((409, NO), 3, NO["message"]), ("cut before", 4, "Nothing was changed"),
                                    ((503, LATER), 4, "in a minute. Nothing was changed"),
                                    ((401, None), 4, "Nothing was changed"), ((404, {"error": "Not found"}), 4, "Nothing was changed")):
            self.host.answers = {"GET": answer}
            self.assertIn(words, self.ask(code=code)["message"])
            self.assertTrue(self.writes())
            self.assertIsNone(self.engine.move.stamp(CLIENT, COMPANY_MARK))
        self.assertNotIn("POST", [method for method, _ in self.host.calls])

    def test_a_cut_before_or_after_the_import_keeps_one_writer_and_the_same_command_finishes(self):
        for cut in ("cut before", "cut after"):
            with self.subTest(cut):
                self.setUp()
                self.seed()
                self.host.answers = {"POST": cut}
                self.assertIn("stay locked", self.ask(code=4)["message"])
                self.assertFalse(self.writes())
                self.assertEqual("conflict", self.start()["failure_code"])
                self.host.answers = {"POST": (409, NO)}
                self.assertIn("stay locked", self.ask(code=3)["message"], "a later no does not undo a move that may have landed")
                self.assertFalse(self.writes())
                self.host.answers = {"POST": (503, LATER)}
                self.assertIn("getting its records ready", self.ask(code=4)["message"])
                self.assertFalse(self.writes())
                self.host.answers = {}
                self.assertEqual("done", self.ask()["state"])
                self.assertFalse(self.writes())
                self.assertTrue(self.app.move.is_writable(CLIENT, "run-a"))

    def test_a_plain_no_to_the_file_gives_the_campaigns_back_to_the_box(self):
        self.seed()
        self.host.answers = {"POST": (409, NO)}
        self.assertIn("as before", self.ask(code=3)["message"])
        self.assertTrue(self.writes())
        self.engine.move.require_writable(CLIENT, "run-new")
        self.host.answers = {}
        self.assertEqual("done", self.ask()["state"])

    def test_pages_and_quizzes_that_would_stay_behind_are_said_first(self):
        self.seed()
        quiz = records.new("stored_record", client_id=CLIENT, workspace_id="workspace-a", location_id="location-a",
                           run_id="run-a", kind="quiz", record_id="quiz-1", revision=1, body={})
        self.engine.store.put("quiz", quiz)
        self.assertIn("1 quiz", self.ask(code=3)["message"])
        self.assertTrue(self.writes())
        self.assertEqual([], self.host.calls)
        self.assertEqual("done", self.ask("--campaigns-only")["state"])
        self.assertEqual(quiz, self.engine.store.get(CLIENT, "quiz", "quiz-1"))

    def test_a_look_says_what_the_box_holds_and_changes_nothing(self):
        def look():
            return [self.ask("--look")[key] for key in ("campaigns", "pages", "quizzes", "moved")]
        self.assertEqual([0, 0, 0, False], look())
        self.seed()
        self.engine.store.put("quiz", records.new(
            "stored_record", client_id=CLIENT, workspace_id="workspace-a", location_id="location-a",
            run_id="run-a", kind="quiz", record_id="quiz-1", revision=1, body={}))
        self.assertEqual([1, 0, 1, False], look())
        self.assertEqual([], self.host.calls)
        self.assertTrue(self.writes())
        self.assertIsNone(self.engine.move.stamp(CLIENT, COMPANY_MARK))
        self.ask("--campaigns-only")
        self.assertEqual([1, 0, 1, True], look())

    def test_a_running_job_stops_the_move_and_locks_nothing(self):
        self.seed()
        self.engine.store.add_job(fx.job())
        self.assertIn("has a job running", self.ask(code=3)["message"])
        self.assertTrue(self.writes())
        self.assertIsNone(self.engine.move.stamp(CLIENT, COMPANY_MARK))

    def test_the_company_mark_follows_the_company_back_to_the_box(self):
        self.seed()
        self.ask()
        back = self.app.move.export_move(CLIENT, to="box")
        self.engine.move.import_move(back)
        self.app.move.finish_move(back)
        self.assertTrue(self.writes())
        self.engine.move.require_writable(CLIENT, "run-new")

    def test_the_apps_own_engine_does_not_run_it(self):
        self.engine.move.side = "app"
        self.assertIn("Run it on the client's box", self.ask(code=3)["message"])


if __name__ == "__main__":
    unittest.main()
