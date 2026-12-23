"""F116-A1 to F116-A4: moving a company's campaigns between the box and the app."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import move_fixtures as fx  # noqa: E402
from ufa.campaign.move import check_move_file, move_digest  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402

BOX_MOVED_TO_APP = "This campaign moved to the app. The box no longer writes it."
BOX_MOVING_TO_APP = "This campaign is moving to the app. The box no longer writes it."
APP_MOVED_TO_BOX = "This campaign moved to the box. The app no longer writes it."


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


if __name__ == "__main__":
    unittest.main()
