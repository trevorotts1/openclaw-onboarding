"""F116-A1 to F116-A4: moving a company's campaigns between the box and the app."""
import copy
import inspect
import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import move_fixtures as fx  # noqa: E402
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.campaign.commands.pending import run_pending  # noqa: E402
from ufa.campaign.move import Move, check_move_file, move_digest  # noqa: E402
from ufa.core.contracts import stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.operations.scheduler import Scheduler  # noqa: E402

BOX_MOVED_TO_APP = "This campaign moved to the app. The box no longer writes it."
BOX_MOVING_TO_APP = "This campaign is moving to the app. The box no longer writes it."
APP_MOVED_TO_BOX = "This campaign moved to the box. The app no longer writes it."


def _takes_move(cls):
    """The F116 guard reaches the real engine writers only once F66F's dispatcher/scheduler change is in."""
    return "move" in inspect.signature(cls.__init__).parameters


class MoveCase(unittest.TestCase):
    def assertOnlyWritable(self, world, side, run_id="run-a"):
        self.assertEqual((side == "box", side == "app"),
                         (world.box.move.is_writable("client-a", run_id), world.app.move.is_writable("client-a", run_id)))

    def assertNeverBoth(self, world, run_id="run-a"):
        self.assertFalse(world.box.move.is_writable("client-a", run_id) and world.app.move.is_writable("client-a", run_id))

    def assertRefused(self, message, action):
        with self.assertRaises(Refusal) as caught:
            action()
        self.assertEqual(message, str(caught.exception))


class TestF116FileShape(MoveCase):
    """The F64 move-file shape and its digest rule, checked against the contract sample."""

    def test_the_contract_sample_digest_is_computed_the_same_way(self):
        self.assertEqual(fx.FIXTURE_DIGEST, move_digest(fx.FIXTURE_FILE))
        file = check_move_file(fx.FIXTURE_FILE)
        self.assertEqual(fx.FIXTURE_FILE, file)
        self.assertIsNot(file, fx.FIXTURE_FILE)

    def test_a_file_that_breaks_the_shape_or_digest_is_refused(self):
        cases = []
        extra = copy.deepcopy(fx.FIXTURE_FILE)
        extra["note"] = "extra"
        cases.append((extra, "A move file has the wrong fields: unknown note."))
        missing = copy.deepcopy(fx.FIXTURE_FILE)
        del missing["exported_at"]
        cases.append((missing, "A move file has the wrong fields: missing exported_at."))
        version = copy.deepcopy(fx.FIXTURE_FILE)
        version["version"] = 2
        cases.append((version, "A move file is version 1."))
        same = copy.deepcopy(fx.FIXTURE_FILE)
        same["to"] = "box"
        cases.append((same, "A move file names the two different sides: box and app."))
        company = copy.deepcopy(fx.FIXTURE_FILE)
        company["company_id"] = "not an id!"
        cases.append((company, "A move file names one company id."))
        when = copy.deepcopy(fx.FIXTURE_FILE)
        when["exported_at"] = "2026-12-22 14:30:00"
        cases.append((when, "exported_at is UTC time YYYY-MM-DDTHH:MM:SSZ."))
        broken = copy.deepcopy(fx.FIXTURE_FILE)
        del broken["campaigns"][0]["offer_revision"]
        cases.append((broken, None))
        other = copy.deepcopy(fx.FIXTURE_FILE)
        other["campaigns"][0]["client_id"] = "client-b"
        cases.append((other, "Every campaign in a move file belongs to the file's company."))
        twice = copy.deepcopy(fx.FIXTURE_FILE)
        twice["campaigns"] = [copy.deepcopy(fx.FIXTURE_CAMPAIGN), copy.deepcopy(fx.FIXTURE_CAMPAIGN)]
        cases.append((twice, "The move file names campaign run-a twice."))
        shape = copy.deepcopy(fx.FIXTURE_FILE)
        shape["digest"] = "abc"
        cases.append((shape, "A move file's digest is a lowercase SHA-256 hex digest."))
        changed = copy.deepcopy(fx.FIXTURE_FILE)
        changed["campaigns"][0]["goal"] = "Changed after export"
        cases.append((changed, "The move file's digest does not match its records; it was changed on the way."))
        for file, message in cases:
            with self.assertRaises(Refusal) as caught:
                check_move_file(file)
            if message is not None:
                self.assertEqual(message, str(caught.exception))
            else:
                self.assertIn("does not keep its contract", str(caught.exception))


class TestF116A1ExportImportExport(MoveCase):
    """F116-A1: export then import then export again gives the same records."""

    def test_export_matches_the_f64_move_file_sample_and_digest(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        move_file = world.box.move.export_move("client-a", to="app")
        self.assertEqual(fx.FIXTURE_FILE, move_file)
        self.assertEqual(fx.FIXTURE_DIGEST, move_file["digest"])
        self.assertEqual(world.box.move.stamp("client-a", "run-a")["state"], "moving")

    def test_export_then_import_then_export_again_gives_the_same_records_and_is_safe_twice(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        move_file = world.box.move.export_move("client-a", to="app")
        self.assertEqual([c["run_id"] for c in move_file["campaigns"]], ["run-a", "run-b"])
        self.assertEqual(move_file["campaigns"], fx.two_campaigns())
        self.assertEqual(move_file["exported_at"], "2026-12-22T14:30:00Z")
        self.assertEqual(move_file["digest"], move_digest(move_file))
        self.assertEqual(move_file, check_move_file(move_file))

        imported = world.app.move.import_move(move_file)
        self.assertEqual((2, 0, "done"), (imported["imported"], imported["already"], imported["state"]))
        self.assertEqual(move_file["campaigns"], world.app.move.campaigns("client-a"))
        self.assertEqual(move_file["campaigns"], world.box.move.campaigns("client-a"))
        self.assertEqual(world.app.move.stamp("client-a", "run-a"),
                         {"state": "moved", "from": "box", "to": "app", "digest": move_file["digest"],
                          "exported_at": move_file["exported_at"], "at": move_file["exported_at"]})
        self.assertOnlyWritable(world, "app")

        # Running the same move again before finishing returns the same file and changes nothing.
        again = world.box.move.export_move("client-a", to="app")
        self.assertEqual(move_file, again)
        self.assertEqual(1, world.box.store.get("client-a", "campaign_move", "run-a")["revision"])
        second = world.app.move.import_move(again)
        self.assertEqual((0, 2), (second["imported"], second["already"]))
        self.assertEqual(1, world.app.store.get("client-a", "campaign_move", "run-a")["revision"])
        finished = world.box.move.finish_move(again)
        self.assertEqual((2, 0), (finished["finished"], finished["already"]))
        self.assertEqual(2, world.box.store.get("client-a", "campaign_move", "run-a")["revision"])
        self.assertOnlyWritable(world, "app")
        self.assertEqual("moved", world.box.move.stamp("client-a", "run-a")["state"])

        # The whole move repeated after it finished is a read-only no-op on both sides.
        repeat = world.box.move.export_move("client-a", to="app")
        self.assertEqual(move_file, repeat)
        self.assertEqual(2, world.box.store.get("client-a", "campaign_move", "run-a")["revision"])
        repeated_import = world.app.move.import_move(repeat)
        self.assertEqual((0, 2), (repeated_import["imported"], repeated_import["already"]))
        repeated_finish = world.box.move.finish_move(repeat)
        self.assertEqual((0, 2), (repeated_finish["finished"], repeated_finish["already"]))
        self.assertEqual(2, world.box.store.get("client-a", "campaign_move", "run-a")["revision"])
        self.assertEqual(1, world.app.store.get("client-a", "campaign_move", "run-a")["revision"])

        # Exporting from the side that now holds them gives the same records again.
        world.clock.forward(60)
        back = world.app.move.export_move("client-a", to="box")
        self.assertEqual(("app", "box", "2026-12-22T14:31:00Z"),
                         (back["from"], back["to"], back["exported_at"]))
        self.assertEqual(move_file["campaigns"], back["campaigns"])
        self.assertNotEqual(move_file["digest"], back["digest"])
        world.box.move.import_move(back)
        world.app.move.finish_move(back)
        self.assertEqual(move_file["campaigns"], world.box.move.campaigns("client-a"))
        self.assertEqual(move_file["campaigns"], world.app.move.campaigns("client-a"))
        self.assertOnlyWritable(world, "box")

    def test_an_updated_campaign_travels_unchanged_to_an_empty_side_and_comes_back(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        second = dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2, goal="Progress on the offer")
        world.box.move.save_campaign(second)
        move_file = world.box.move.export_move("client-a", to="app")
        self.assertEqual([second], move_file["campaigns"])
        world.app.move.import_move(move_file)
        world.box.move.finish_move(move_file)
        self.assertEqual([second], world.app.move.campaigns("client-a"))
        self.assertEqual(1, world.app.store.get("client-a", "campaign", "run-a", revision=1)["revision"])
        world.clock.forward(60)
        back = world.app.move.export_move("client-a", to="box")
        self.assertEqual([second], back["campaigns"])
        world.box.move.import_move(back)
        world.app.move.finish_move(back)
        self.assertOnlyWritable(world, "box")
        self.assertEqual([second], world.box.move.campaigns("client-a"))
        self.assertEqual([second], world.app.move.campaigns("client-a"))

    def test_edits_made_on_the_app_travel_back_on_the_reverse_move(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.move_to_app()
        world.clock.forward(60)
        edited = dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2, goal="Edited in the app")
        world.app.move.save_campaign(edited)
        back = world.move_to_box()
        self.assertEqual([edited], back["campaigns"])
        self.assertEqual([edited], world.box.move.campaigns("client-a"))
        self.assertEqual([edited], world.app.move.campaigns("client-a"))
        self.assertOnlyWritable(world, "box")
        self.assertEqual(3, world.box.move.save_campaign(dict(edited, revision=3, goal="Edited in the box"))["revision"])

    def test_import_refuses_the_wrong_side_and_finish_refuses_the_wrong_side(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        move_file = world.box.move.export_move("client-a", to="app")
        self.assertRefused("This move goes from the box to the app; the box cannot import it.",
                           lambda: world.box.move.import_move(move_file))
        self.assertRefused("This move started on the box; the app cannot finish it.",
                           lambda: world.app.move.finish_move(move_file))
        self.assertEqual([], world.app.move.campaigns("client-a"))
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])


class TestF116A2MovedSideRefusesWrites(MoveCase):
    """F116-A2: a moved campaign refuses every write on the side it left, with the plain reason."""

    def test_box_reads_the_moved_campaign_and_every_write_is_refused_with_the_plain_reason(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        world.move_to_app()
        self.assertOnlyWritable(world, "app")
        self.assertEqual(fx.two_campaigns(), world.box.move.campaigns("client-a"))
        self.assertEqual(fx.FIXTURE_CAMPAIGN, world.box.move.get_campaign("client-a", "run-a"))
        self.assertEqual("moved", world.box.move.stamp("client-a", "run-a")["state"])

        edited = dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2, goal="Changed on the box")
        self.assertRefused(BOX_MOVED_TO_APP, lambda: world.box.move.save_campaign(edited))
        self.assertRefused(BOX_MOVED_TO_APP, lambda: world.box.move.add_job(fx.job(job_id="job-2", request_key="k-2")))
        self.assertRefused(BOX_MOVED_TO_APP, lambda: world.box.move.stop_jobs("client-a", "run-a"))
        self.assertRefused(BOX_MOVED_TO_APP, lambda: world.box.move.begin_command(fx.command()))
        self.assertRefused(BOX_MOVED_TO_APP, lambda: world.box.move.emit(fx.step_event()))

        self.assertEqual(fx.two_campaigns(), world.box.move.campaigns("client-a"))
        self.assertEqual([], world.box.store.jobs("client-a", "run-a"))
        self.assertEqual([], world.box.store.events("client-a", "run-a"))
        self.assertEqual([], world.box.store.open_commands("client-a", "run-a"))
        self.assertEqual(fx.FIXTURE_CAMPAIGN, world.box.move.get_campaign("client-a", "run-a"))

        # The side that holds the campaign writes it normally.
        kept = world.app.move.save_campaign(dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2, goal="Changed in app"))
        self.assertEqual((2, "Changed in app"), (kept["revision"], kept["goal"]))
        world.app.move.add_job(fx.job())
        self.assertEqual(["job-1"], world.app.move.stop_jobs("client-a", "run-a"))

    def test_a_campaign_moving_out_refuses_writes_until_the_move_finishes(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        move_file = world.box.move.export_move("client-a", to="app")
        edited = dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2)
        self.assertRefused(BOX_MOVING_TO_APP, lambda: world.box.move.save_campaign(edited))
        self.assertRefused(BOX_MOVING_TO_APP, lambda: world.box.move.add_job(fx.job()))
        self.assertEqual(fx.FIXTURE_CAMPAIGN, world.box.move.get_campaign("client-a", "run-a"))
        world.app.move.import_move(move_file)
        self.assertOnlyWritable(world, "app")
        world.box.move.finish_move(move_file)
        self.assertRefused(BOX_MOVED_TO_APP, lambda: world.box.move.save_campaign(edited))
        self.assertEqual(fx.FIXTURE_CAMPAIGN, world.box.move.get_campaign("client-a", "run-a"))

    def test_the_reverse_move_leaves_the_app_read_only_with_the_plain_reason(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.move_to_app()
        world.move_to_box()
        self.assertOnlyWritable(world, "box")
        self.assertEqual(fx.FIXTURE_CAMPAIGN, world.app.move.get_campaign("client-a", "run-a"))
        edited = dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2, goal="Back on the box")
        self.assertRefused(APP_MOVED_TO_BOX, lambda: world.app.move.save_campaign(edited))
        self.assertRefused(APP_MOVED_TO_BOX, lambda: world.app.move.add_job(fx.job()))
        self.assertEqual(fx.FIXTURE_CAMPAIGN, world.app.move.get_campaign("client-a", "run-a"))
        self.assertEqual("box", world.app.move.stamp("client-a", "run-a")["to"])
        self.assertEqual(2, world.box.move.save_campaign(edited)["revision"])


class TestF116A3CutOffMove(MoveCase):
    """F116-A3: a cut in the middle leaves one side the authority, never both; running again finishes it."""

    def test_a_cut_inside_the_lock_leaves_the_source_the_only_authority(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        cut = world.box.cut_move(lambda n, kind, record: n == 2)
        with self.assertRaises(fx.CutOff):
            cut.export_move("client-a", to="app")
        self.assertIsNone(world.box.move.stamp("client-a", "run-a"))
        self.assertIsNone(world.box.move.stamp("client-a", "run-b"))
        self.assertEqual([], world.app.move.campaigns("client-a"))
        self.assertOnlyWritable(world, "box")
        move_file = world.box.move.export_move("client-a", to="app")
        world.app.move.import_move(move_file)
        world.box.move.finish_move(move_file)
        self.assertOnlyWritable(world, "app")
        self.assertEqual(fx.two_campaigns(), world.app.move.campaigns("client-a"))

    def test_a_cut_after_export_leaves_the_source_locked_and_running_again_finishes_it(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        move_file = world.box.move.export_move("client-a", to="app")
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertEqual("box", world.box.move.stamp("client-a", "run-a")["from"])
        self.assertEqual(fx.two_campaigns(), world.box.move.campaigns("client-a"))
        self.assertEqual([], world.app.move.campaigns("client-a"))
        self.assertIsNone(world.app.move.stamp("client-a", "run-a"))
        self.assertNeverBoth(world)
        self.assertRefused(BOX_MOVING_TO_APP, lambda: world.box.move.save_campaign(dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2)))

        again = world.box.move.export_move("client-a", to="app")
        self.assertEqual(move_file, again)
        world.app.move.import_move(again)
        world.box.move.finish_move(again)
        self.assertOnlyWritable(world, "app")
        self.assertEqual("moved", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertEqual("moved", world.app.move.stamp("client-a", "run-a")["state"])

    def test_a_cut_after_import_leaves_the_app_the_only_authority_and_running_again_finishes_it(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        move_file = world.box.move.export_move("client-a", to="app")
        world.app.move.import_move(move_file)
        self.assertOnlyWritable(world, "app")
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertEqual("moved", world.app.move.stamp("client-a", "run-a")["state"])
        self.assertRefused(BOX_MOVING_TO_APP, lambda: world.box.move.add_job(fx.job()))

        again = world.box.move.export_move("client-a", to="app")
        self.assertEqual(move_file, again)
        second = world.app.move.import_move(again)
        self.assertEqual((0, 2), (second["imported"], second["already"]))
        finished = world.box.move.finish_move(again)
        self.assertEqual((2, 0), (finished["finished"], finished["already"]))
        self.assertOnlyWritable(world, "app")
        self.assertEqual("moved", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertEqual(fx.two_campaigns(), world.app.move.campaigns("client-a"))

    def test_a_cut_inside_import_leaves_nothing_half_imported_and_running_again_finishes_it(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        move_file = world.box.move.export_move("client-a", to="app")
        cut = world.app.cut_move(lambda n, kind, record: n == 2)
        with self.assertRaises(fx.CutOff):
            cut.import_move(move_file)
        self.assertEqual([], world.app.move.campaigns("client-a"))
        self.assertIsNone(world.app.move.stamp("client-a", "run-a"))
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertNeverBoth(world)
        self.assertFalse(world.box.move.is_writable("client-a", "run-a"))
        self.assertFalse(world.app.move.is_writable("client-a", "run-a"))

        result = world.app.move.import_move(move_file)
        self.assertEqual((2, 0), (result["imported"], result["already"]))
        world.box.move.finish_move(move_file)
        self.assertOnlyWritable(world, "app")
        self.assertEqual(fx.two_campaigns(), world.app.move.campaigns("client-a"))

    def test_a_cut_inside_finish_keeps_the_app_authority_and_running_again_finishes_it(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        move_file = world.box.move.export_move("client-a", to="app")
        world.app.move.import_move(move_file)
        self.assertOnlyWritable(world, "app")
        cut = world.box.cut_move(lambda n, kind, record: n == 2)
        with self.assertRaises(fx.CutOff):
            cut.finish_move(move_file)
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-b")["state"])
        self.assertEqual(1, world.box.store.get("client-a", "campaign_move", "run-b")["revision"])
        self.assertEqual("moved", world.app.move.stamp("client-a", "run-a")["state"])
        self.assertOnlyWritable(world, "app")

        result = world.box.move.finish_move(move_file)
        self.assertEqual((2, 0), (result["finished"], result["already"]))
        self.assertEqual("moved", world.box.move.stamp("client-a", "run-b")["state"])
        self.assertOnlyWritable(world, "app")
        self.assertEqual(fx.two_campaigns(), world.box.move.campaigns("client-a"))

    def test_a_finished_move_can_be_reversed_and_repeated_safely(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        forward = world.move_to_app()
        self.assertOnlyWritable(world, "app")
        world.clock.forward(60)
        back = world.move_to_box()
        self.assertEqual(forward["campaigns"], back["campaigns"])
        self.assertEqual(("app", "box", "2026-12-22T14:31:00Z"), (back["from"], back["to"], back["exported_at"]))
        self.assertOnlyWritable(world, "box")
        self.assertEqual("moved", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertEqual("box", world.box.move.stamp("client-a", "run-a")["to"])
        self.assertEqual("moved", world.app.move.stamp("client-a", "run-a")["state"])
        self.assertEqual("box", world.app.move.stamp("client-a", "run-a")["to"])
        self.assertEqual(fx.two_campaigns(), world.box.move.campaigns("client-a"))
        self.assertEqual(fx.two_campaigns(), world.app.move.campaigns("client-a"))

        repeat = world.app.move.export_move("client-a", to="box")
        self.assertEqual(back, repeat)
        repeated_import = world.box.move.import_move(repeat)
        self.assertEqual((0, 2), (repeated_import["imported"], repeated_import["already"]))
        repeated_finish = world.app.move.finish_move(repeat)
        self.assertEqual((0, 2), (repeated_finish["finished"], repeated_finish["already"]))
        self.assertEqual(3, world.app.store.get("client-a", "campaign_move", "run-a")["revision"])
        self.assertEqual(3, world.box.store.get("client-a", "campaign_move", "run-a")["revision"])
        self.assertOnlyWritable(world, "box")


class TestF116A4JobHold(MoveCase):
    """F116-A4: a campaign with a job running is not moved until the job ends or is stopped."""

    def test_a_queued_job_holds_the_move_until_it_is_stopped(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        world.box.move.add_job(fx.job())
        self.assertRefused("Campaign run-a has a job running (job-1, queued). "
                           "Wait for the job to end or stop it before moving.",
                           lambda: world.box.move.export_move("client-a", to="app"))
        self.assertIsNone(world.box.move.stamp("client-a", "run-a"))
        self.assertIsNone(world.box.move.stamp("client-a", "run-b"))
        self.assertEqual([], world.app.move.campaigns("client-a"))
        self.assertOnlyWritable(world, "box")
        self.assertEqual(["job-1"], world.box.move.stop_jobs("client-a", "run-a"))
        move_file = world.box.move.export_move("client-a", to="app")
        world.app.move.import_move(move_file)
        world.box.move.finish_move(move_file)
        self.assertOnlyWritable(world, "app")

    def test_a_running_job_holds_the_move_until_it_ends(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.box.move.add_job(fx.job())
        claimed = world.box.store.claim_job("client-a", "runner-1", 60, run_id="run-a")
        self.assertEqual(("running", "runner-1"), (claimed["state"], claimed["runner"]))
        self.assertRefused("Campaign run-a has a job running (job-1, running). "
                           "Wait for the job to end or stop it before moving.",
                           lambda: world.box.move.export_move("client-a", to="app"))
        self.assertEqual([], world.box.move.stop_jobs("client-a", "run-a"))
        self.assertIsNone(world.box.move.stamp("client-a", "run-a"))
        world.box.store.finish_job("client-a", "job-1", "runner-1", "done")
        world.move_to_app()
        self.assertOnlyWritable(world, "app")

    def test_a_waiting_job_holds_the_move_until_it_is_stopped(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.box.move.add_job(fx.job())
        world.box.store.claim_job("client-a", "runner-1", 60, run_id="run-a")
        world.box.store.finish_job("client-a", "job-1", "runner-1", "waiting")
        self.assertRefused("Campaign run-a has a job running (job-1, waiting). "
                           "Wait for the job to end or stop it before moving.",
                           lambda: world.box.move.export_move("client-a", to="app"))
        self.assertEqual(["job-1"], world.box.move.stop_jobs("client-a", "run-a"))
        world.move_to_app()
        self.assertOnlyWritable(world, "app")

    def test_a_failed_job_counts_as_ended(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.box.move.add_job(fx.job())
        world.box.store.claim_job("client-a", "runner-1", 60, run_id="run-a")
        world.box.store.finish_job("client-a", "job-1", "runner-1", "failed")
        move_file = world.box.move.export_move("client-a", to="app")
        self.assertEqual(["run-a"], [c["run_id"] for c in move_file["campaigns"]])

    def test_one_busy_campaign_holds_the_whole_company_in_both_directions(self):
        world = fx.World(self).seed(*fx.two_campaigns())
        world.box.move.add_job(fx.job("run-b", "job-2"))
        self.assertRefused("Campaign run-b has a job running (job-2, queued). "
                           "Wait for the job to end or stop it before moving.",
                           lambda: world.box.move.export_move("client-a", to="app"))
        self.assertIsNone(world.box.move.stamp("client-a", "run-a"))
        self.assertIsNone(world.box.move.stamp("client-a", "run-b"))
        world.box.move.stop_jobs("client-a", "run-b")
        move_file = world.box.move.export_move("client-a", to="app")
        world.app.move.import_move(move_file)
        world.box.move.finish_move(move_file)
        self.assertOnlyWritable(world, "app")

        world.app.move.add_job(fx.job("run-a", "job-3"))
        self.assertRefused("Campaign run-a has a job running (job-3, queued). "
                           "Wait for the job to end or stop it before moving.",
                           lambda: world.app.move.export_move("client-a", to="box"))
        world.app.move.stop_jobs("client-a", "run-a")
        back = world.app.move.export_move("client-a", to="box")
        world.box.move.import_move(back)
        world.app.move.finish_move(back)
        self.assertOnlyWritable(world, "box")


class PendingAccess:
    """Just enough of the access module for the pending-commands script to list queued commands."""

    def __init__(self, pending):
        self.pending = pending

    def run_view(self, client_id, run_id):
        return {"pending_actions": list(self.pending)}


@unittest.skipUnless(_takes_move(Dispatcher), "needs F66F dispatcher move guard")
class TestF116A2EngineGuard(MoveCase):
    """F116-A2: the dispatcher and the scheduler honour the move guard, not only Move's own five writes."""

    def ordered(self, side):
        return Dispatcher(side.store, side.clock, move=side.move)

    def test_a_moved_campaign_refuses_commands_at_the_door_and_the_new_owner_runs_them(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.move_to_app()
        cmd = fx.command()
        refused = self.ordered(world.box).submit(cmd)
        self.assertEqual(("refused", "conflict"), (refused["state"], refused["failure_code"]))
        self.assertEqual(BOX_MOVED_TO_APP, refused["message"])
        self.assertEqual("Open this campaign on the side it moved to.", refused["recovery_action"])
        self.assertEqual(1, world.box.store.get("client-a", "campaign", "run-a")["revision"])
        self.assertIsNone(world.box.store.result_of("client-a", cmd["request_key"]), "no command was begun")
        self.assertEqual([], world.box.store.open_commands("client-a", "run-a"))
        self.assertEqual([], world.box.store.events("client-a", "run-a"), "no event was written on the side it left")
        self.assertEqual([], world.box.store.jobs("client-a", "run-a"))

        done = self.ordered(world.app).submit(cmd)
        self.assertEqual("done", done["state"], done["message"])
        kept = world.app.store.get("client-a", "campaign", "run-a")
        self.assertEqual(("drive_it_myself", 2), (kept["working_mode"], kept["revision"]))
        self.assertEqual(1, world.box.store.get("client-a", "campaign", "run-a")["revision"], "the box copy never moved")

    def test_a_campaign_moving_out_refuses_commands_at_the_door(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.box.move.export_move("client-a", to="app")
        cmd = fx.command()
        refused = self.ordered(world.box).submit(cmd)
        self.assertEqual(("refused", "conflict"), (refused["state"], refused["failure_code"]))
        self.assertEqual(BOX_MOVING_TO_APP, refused["message"])
        self.assertEqual(1, world.box.store.get("client-a", "campaign", "run-a")["revision"])
        self.assertIsNone(world.box.store.result_of("client-a", cmd["request_key"]))
        self.assertEqual([], world.box.store.events("client-a", "run-a"))

    def test_the_pending_commands_script_also_refuses_a_moved_campaign_and_writes_nothing(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.move_to_app()
        cmd = dict(fx.command(), source_channel="command_center")
        dispatcher = Dispatcher(world.box.store, world.clock, move=world.box.move, access=PendingAccess([cmd]))
        results = run_pending(dispatcher, "client-a")
        self.assertEqual([("refused", "conflict")], [(r["state"], r["failure_code"]) for r in results])
        self.assertEqual(BOX_MOVED_TO_APP, results[0]["message"])
        self.assertIsNone(world.box.store.result_of("client-a", cmd["request_key"]))
        self.assertEqual([], world.box.store.events("client-a", "run-a"))
        self.assertEqual(1, world.box.store.get("client-a", "campaign", "run-a")["revision"])

    def test_a_dispatcher_built_with_no_move_behaves_as_before(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        plain = Dispatcher(world.box.store, world.clock)
        self.assertIsNone(plain.move)
        result = plain.submit(fx.command())
        self.assertEqual("done", result["state"], result["message"])
        kept = world.box.store.get("client-a", "campaign", "run-a")
        self.assertEqual(("drive_it_myself", 2), (kept["working_mode"], kept["revision"]))
        self.assertEqual(["step", "mode", "step"], [e["event_type"] for e in world.box.store.events("client-a", "run-a")])


def _app_imported(world):
    def answer(client_id, run_ids, digest):
        for run_id in run_ids:
            stamp = world.app.move.stamp(client_id, run_id)
            if not (stamp and stamp["state"] == "moved" and stamp["to"] == "app" and stamp["digest"] == digest):
                return False
        return True
    return answer


class RacingStore:
    """Delegates to the real store; when export checks jobs, a second connection tries to write."""

    def __init__(self, store, attempt):
        self.store, self.attempt = store, attempt

    def __getattr__(self, name):
        return getattr(self.store, name)

    def jobs(self, client_id, run_id):
        self.attempt()
        return self.store.jobs(client_id, run_id)


class TestF116ExportTransactionAndCancel(MoveCase):
    """F116 defect 2: export reads and locks in one transaction; a stuck moving lock can be cancelled."""

    def test_a_write_racing_export_between_the_read_and_the_lock_is_refused(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        outcomes = []

        def attempt():
            conn = sqlite3.connect(world.box.path, isolation_level=None, timeout=0)
            try:
                conn.execute("PRAGMA busy_timeout = 0")
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO store_meta(meta_key, meta_value) VALUES ('race', '1')")
                conn.execute("COMMIT")
                outcomes.append("accepted")
            except sqlite3.OperationalError as exc:
                outcomes.append(str(exc))
            finally:
                conn.close()

        racer = Move(RacingStore(world.box.store, attempt), side="box", now=world.clock)
        move_file = racer.export_move("client-a", to="app")
        self.assertEqual([fx.FIXTURE_CAMPAIGN], move_file["campaigns"])
        self.assertEqual(1, len(outcomes))
        self.assertIn("locked", outcomes[0], "a write between the read and the lock must be refused")
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])
        conn = sqlite3.connect(world.box.path, timeout=0)
        try:
            self.assertEqual(0, conn.execute("SELECT COUNT(*) FROM store_meta WHERE meta_key = 'race'").fetchone()[0])
        finally:
            conn.close()

    def test_a_campaign_changed_after_export_is_cancelled_and_the_next_export_succeeds(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        first = world.box.move.export_move("client-a", to="app")
        changed = dict(copy.deepcopy(fx.FIXTURE_CAMPAIGN), revision=2, goal="Changed after export")
        world.box.store.put("campaign", changed)  # what slipped in between the read and the lock before the fix
        self.assertRefused("The campaigns changed while the move was in progress. Nothing was changed; run the move again.",
                           lambda: world.box.move.export_move("client-a", to="app"))
        self.assertRefused(BOX_MOVING_TO_APP, lambda: world.box.move.save_campaign(dict(changed, revision=3)))

        cancelled = world.box.move.cancel_move("client-a", "app", _app_imported(world))
        self.assertEqual(("cancelled", "box", "app", 1), (cancelled["state"], cancelled["from"], cancelled["to"], cancelled["cancelled"]))
        self.assertEqual({"state": "moved", "from": "box", "to": "box", "digest": first["digest"],
                          "exported_at": first["exported_at"], "at": "2026-12-22T14:30:00Z"},
                         world.box.move.stamp("client-a", "run-a"))
        self.assertEqual(changed, world.box.move.get_campaign("client-a", "run-a"))
        self.assertTrue(world.box.move.is_writable("client-a", "run-a"))
        self.assertFalse(world.app.move.is_writable("client-a", "run-a"))

        written = dict(changed, revision=3, goal="Written again on the box")
        world.box.move.save_campaign(written)
        world.clock.forward(60)
        second = world.box.move.export_move("client-a", to="app")
        self.assertEqual([written], second["campaigns"])
        self.assertEqual("2026-12-22T14:31:00Z", second["exported_at"])
        self.assertNotEqual(first["digest"], second["digest"])
        self.assertEqual(("moving", "box", 3), (world.box.move.stamp("client-a", "run-a")["state"],
                                                 world.box.move.stamp("client-a", "run-a")["from"],
                                                 world.box.store.get("client-a", "campaign_move", "run-a")["revision"]))
        world.app.move.import_move(second)
        world.box.move.finish_move(second)
        self.assertOnlyWritable(world, "app")
        self.assertEqual([written], world.app.move.campaigns("client-a"))

    def test_cancel_move_after_the_app_imported_is_refused(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        move_file = world.box.move.export_move("client-a", to="app")
        world.app.move.import_move(move_file)
        self.assertRefused("The app already imported this move. Finish it there; the box cannot cancel it.",
                           lambda: world.box.move.cancel_move("client-a", "app", _app_imported(world)))
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertFalse(world.box.move.is_writable("client-a", "run-a"))
        self.assertOnlyWritable(world, "app")
        world.box.move.finish_move(move_file)
        self.assertEqual("moved", world.box.move.stamp("client-a", "run-a")["state"])

    def test_cancel_move_needs_the_other_sides_answer_and_a_moving_source_stamp(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        move_file = world.box.move.export_move("client-a", to="app")
        self.assertRefused("Cancelling a move needs the other side's answer first.",
                           lambda: world.box.move.cancel_move("client-a", "app"))
        self.assertRefused("There is no campaign to cancel a move for.",
                           lambda: world.app.move.cancel_move("client-a", "box", _app_imported(world)))
        self.assertEqual("moving", world.box.move.stamp("client-a", "run-a")["state"])
        self.assertEqual(move_file, world.box.move.export_move("client-a", to="app"))


@unittest.skipUnless(_takes_move(Scheduler), "needs F66F scheduler move guard")
class TestF116SchedulerGuard(MoveCase):
    """F116-A2: timed work skips a campaign that has left and still runs one that stayed."""

    def test_the_scheduler_tick_skips_a_moved_run_and_runs_one_that_stayed(self):
        world = fx.World(self).seed(copy.deepcopy(fx.FIXTURE_CAMPAIGN))
        world.move_to_app()
        world.box.move.save_campaign(fx.campaign("run-b"))
        world.box.store.put("binding", copy.deepcopy(tables.examples()["contracts"]["binding"]))
        calls = {"recovery": [], "reconcile": []}

        class Recovery:
            def run_checks(self, client_id, run_id):
                calls["recovery"].append((client_id, run_id))
                return []

        class Reconciler(stand_ins.ReconciliationStandIn):
            def reconcile(self, client_id, run_id, period):
                calls["reconcile"].append((client_id, run_id, period))
                return super().reconcile(client_id, run_id, period)

        scheduler = Scheduler(host=world.box.host, store=world.box.store, recovery=Recovery(),
                              reconciliation=Reconciler(), reports=None, approvals=None, report_delivery=None,
                              now=world.clock, move=world.box.move)
        self.assertIs(scheduler.move, world.box.move)
        scheduler.configure("client-a", opt_outs=["weekly_report"])
        world.clock.time = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        summary = scheduler.tick("client-a")

        self.assertEqual([("client-a", "run-b")], calls["recovery"])
        self.assertEqual([("client-a", "run-b", {"start": "2026-12-22T05:00:00Z", "end": "2026-12-23T05:00:00Z"})],
                         calls["reconcile"])
        self.assertEqual(["health_check run-b: 0 alerts changed.",
                          "daily_import run-b 2026-12-22: not trusted yet, 0 gaps, 0 unmatched."],
                         summary["ran"][:2])
        self.assertFalse(any("run-a" in line for line in summary["ran"]))
        self.assertEqual(["2026-12-22:run-b"],
                         [record["record_id"] for record in world.box.store.find("client-a", "daily_reconciliation")])
        self.assertEqual([], world.box.store.events("client-a", "run-a"), "timed work wrote nothing for the moved run")
        self.assertEqual(1, len([e for e in world.box.store.events("client-a", "run-b") if e["event_type"] == "check_in"]))


if __name__ == "__main__":
    unittest.main()
