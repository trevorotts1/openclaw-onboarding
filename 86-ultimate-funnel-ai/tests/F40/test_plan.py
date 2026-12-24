"""F40 acceptance rows: experiment registration.

A1 plan immutability after enrollment, sample forecast, predeclared exclusions, one active splitter,
   independent quality evidence.
A2 no lowering the threshold to force a result.
A3 one page's visitors split between its two stored versions; other pages never enrolled.
A4 registered from the Version B record; missing record or more than one named idea refused.
"""
import copy
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE))

import support  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.contract_tests import command, example, shape  # noqa: E402
from ufa.core.contracts.interfaces import NoClient  # noqa: E402
from ufa.experiments.plan import EXCLUSIONS, Experiments, predeclared_exclusions, sample_forecast  # noqa: E402


class PlanCase(unittest.TestCase):
    def refused(self, result, code, *words):
        checked = records.check("result", result)
        self.assertEqual("refused", checked["state"], checked["message"])
        self.assertEqual(code, checked["failure_code"], checked["message"])
        self.assertTrue(checked["recovery_action"], checked)
        for word in words:
            self.assertIn(word, checked["message"] + " " + checked["recovery_action"])
        return checked

    def assert_nothing_written(self, world, experiment_id="experiment-1"):
        self.assertIsNone(world.experiment(experiment_id))
        self.assertEqual([], world.store.find("client-a", "experiment"))
        self.assertEqual([], world.store.find("client-a", "experiment_plan"))

    def enrolled(self, world, experiment_id="experiment-1"):
        """Move a registered test into enrollment (F42 starts the split) as the store's next revision."""
        current = world.experiment(experiment_id)
        nxt = copy.deepcopy(current)
        nxt.update(revision=current["revision"] + 1, state="collecting")
        world.store.put("experiment", nxt)
        return nxt


class TestSampleForecast(PlanCase):
    """F40-A1 sample forecast."""

    def test_the_rea_example_needs_686_per_version(self):
        forecast = sample_forecast(0.10, 5, 1400)
        self.assertEqual((686, 1372, True), (forecast["per_arm"], forecast["total"], forecast["feasible"]))
        self.assertEqual((0.10, 0.15), (forecast["baseline_rate"], forecast["target_rate"]))
        self.assertEqual(forecast, sample_forecast(0.10, 5, 1400), "arithmetic gives the same answer twice")
        self.assertFalse(sample_forecast(0.10, 5, 1000)["feasible"])

    def test_a_null_baseline_is_unknown_never_nought(self):
        forecast = sample_forecast(None, 5, 1400)
        self.assertIsNone(forecast["per_arm"])
        self.assertIsNone(forecast["total"])
        self.assertIsNone(forecast["feasible"])

    def test_impossible_rates_are_refused(self):
        for baseline, gain in ((1.0, 5), (0.1, 0), (0.98, 5), (-0.1, 5), (0.5, 100)):
            with self.assertRaises(ValueError, msg=(baseline, gain)):
                sample_forecast(baseline, gain, 1400)

    def test_a_target_below_the_needed_sample_is_refused_with_the_figures(self):
        world = support.World()
        result = self.refused(world.register(inputs={"target_total": 1000}), "invalid_input",
                              "about 1372 visitors (686 per version) are needed", "sample target is 1000")
        self.assertIn("10% baseline", result["message"])
        self.assert_nothing_written(world)

    def test_a_gain_past_100_percent_is_refused(self):
        world = support.World()
        self.refused(world.register(inputs={"baseline_rate": 0.98}), "invalid_input", "goes past 100%")
        self.assert_nothing_written(world)

    def test_a_null_baseline_registers_and_the_plan_says_unknown(self):
        world = support.World()
        result = world.register(inputs={"baseline_rate": None, "target_total": 2, "min_days": 1,
                                        "max_enrollment_days": 1, "outcome_window_days": 0})
        self.assertEqual("done", result["state"], result["message"])
        experiment = world.experiment()
        self.assertIsNone(experiment["baseline_rate"])
        forecast = world.plan()["body"]["sample_forecast"]
        self.assertEqual((None, None, None), (forecast["per_arm"], forecast["total"], forecast["feasible"]))


class TestRegistrationRecord(PlanCase):
    """F40-A1: the frozen plan holds every recorded term; the result names experiment and page."""

    def test_the_experiment_record_holds_every_recorded_term(self):
        world = support.World()
        result = world.register()
        checked = records.check("result", result)
        self.assertEqual("done", checked["state"], checked["message"])
        self.assertEqual({"experiment_id": "experiment-1", "page_key": "solo"}, checked["details"])
        self.assertEqual([{"kind": "experiment", "id": "experiment-1", "revision": 1}], checked["object_refs"])
        self.assertEqual((0, 1, None), (checked["prior_version"], checked["observed_version"], checked["failure_code"]))
        experiment = world.experiment()
        records.check("experiment", experiment)
        version_b = support.version_b_record()
        expected = {
            "client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a",
            "experiment_id": "experiment-1", "revision": 1, "state": "planned",
            "route": {"destination_id": "destination-1", "page_key": "solo"},
            "page_kind": "opt_in", "visitor_temperature": "cold", "owner": "owner-1",
            "hypothesis": "B0 should move registration: The second angle speaks to time, not money.",
            "unit": "visitor", "baseline_rate": 0.1, "spend_limit": None,
            "baseline": {"version": "A", "revision": 1}, "challenger": {"version": "B", "revision": 1},
            "version_b": version_b,
            "stopping_rule": {"min_days": 14, "max_enrollment_days": 42, "target_total": 1400},
            "outcome": {"metric": "registration", "window_days": 7, "min_gain_points": 5},
            "quality": support.QUALITY, "decision": None, "frozen_evidence": None, "authority": "ask_owner",
            "old_route": "page-1", "new_route": None, "recovery_status": "ready",
        }
        for key, value in expected.items():
            self.assertEqual(value, experiment[key], key)
        self.assertIn("Visitors of page solo only", experiment["eligible"])
        self.assertIn("unknown sources", experiment["eligible"])
        self.assertIn("Version A revision 1 stays stored", experiment["undo"])
        self.assertEqual(experiment, world.store.get("client-a", "experiment", "experiment-1"))

    def test_the_plan_record_carries_the_forecast_and_predeclared_exclusions(self):
        world = support.World()
        world.register()
        plan = world.plan()
        records.check("stored_record", plan)
        self.assertEqual(("experiment_plan", "run-a:experiment-1:plan", 1),
                         (plan["kind"], plan["record_id"], plan["revision"]))
        body = plan["body"]
        self.assertEqual(list(EXCLUSIONS), body["exclusions"])
        self.assertEqual(sample_forecast(0.1, 5, 1400), body["sample_forecast"])
        self.assertEqual([50, 50], body["split"])
        self.assertEqual({"experiment_id": "experiment-1", "page_key": "solo",
                          "baseline": {"version": "A", "revision": 1},
                          "challenger": {"version": "B", "revision": 1}},
                         {k: body[k] for k in ("experiment_id", "page_key", "baseline", "challenger")})
        traffic = body["traffic_forecast"]
        self.assertEqual((7, None, None, None), (traffic["window_days"], traffic["assigned"],
                                                 traffic["daily_visitors"], traffic["feasible"]))
        self.assertEqual({"start": "2026-12-15T14:30:00Z", "end": "2026-12-22T14:30:00Z"}, traffic["period"])
        self.assertEqual(support.NOW, body["frozen_at"])

    def test_spend_bounds_are_recorded_and_frozen(self):
        world = support.World()
        limit = {"amount_minor": 5000, "currency": "USD"}
        self.assertEqual("done", world.register(inputs={"spend_limit": limit})["state"])
        self.assertEqual(limit, world.experiment()["spend_limit"])
        self.assertEqual(limit, world.plan()["body"]["spend_limit"])
        before = world.experiment()
        changed = {"amount_minor": 9000, "currency": "USD"}
        self.refused(world.register(expected_revision=1, inputs={"spend_limit": changed}),
                     "conflict", "frozen after enrollment")
        self.assertEqual(limit, world.experiment()["spend_limit"])
        self.assertEqual(before, world.experiment())

    def test_the_predeclared_exclusions_are_fixed_and_kept_apart(self):
        first = predeclared_exclusions()
        first.append("something later")
        self.assertEqual(list(EXCLUSIONS), predeclared_exclusions())
        self.assertEqual(4, len(EXCLUSIONS))
        text = " ".join(EXCLUSIONS).lower()
        for phrase in ("other page", "unknown sources", "test traffic", "enrollment closes"):
            self.assertIn(phrase, text)


class TestPlanImmutabilityAndThresholds(PlanCase):
    """F40-A1 plan immutability after enrollment and F40-A2 no lowering the threshold."""

    def test_a_threshold_cannot_be_lowered_after_registration(self):
        cases = [
            ({"min_gain_points": 2}, "min_gain_points"),
            ({"target_total": 1000}, "target_total"),
            ({"min_days": 7}, "min_days"),
            ({"outcome_window_days": 3}, "outcome_window_days"),
            ({"quality": {**support.QUALITY, "max_loss_points": 10}}, "max_loss_points"),
            ({"quality": {**support.QUALITY, "min_mature_per_arm": 10}}, "min_mature_per_arm"),
            ({"quality": {**support.QUALITY, "window_days": 3}}, "quality window_days"),
        ]
        for changes, needle in cases:
            world = support.World()
            first = world.register()
            self.assertEqual("done", first["state"])
            before = world.experiment()
            result = self.refused(world.register(expected_revision=1, inputs=changes), "conflict",
                                  "No threshold can be lowered after the plan is registered", needle)
            self.assertEqual("never", result["retry"])
            self.assertEqual(before, world.experiment(), changes)
            self.assertEqual(1, world.experiment()["revision"])
            self.assertIsNone(world.plan(revision=2), changes)

    def test_after_enrollment_no_part_of_the_plan_changes(self):
        world = support.World()
        world.register()
        before = self.enrolled(world)
        self.assertEqual(("collecting", 2), (before["state"], before["revision"]))
        for changes, needle in (({"min_gain_points": 2}, "No threshold can be lowered"),
                                ({"quality": {**support.QUALITY, "max_loss_points": 10}}, "No threshold can be lowered"),
                                ({"min_gain_points": 8}, "frozen after enrollment"),
                                ({"quality": {**support.QUALITY, "window_days": 14}}, "frozen after enrollment"),
                                ({"min_days": 21}, "frozen after enrollment")):
            result = self.refused(world.register(expected_revision=2, inputs=changes), "conflict", needle)
            self.assertEqual("never", result["retry"])
        self.assertEqual(before, world.experiment())
        self.assertIsNone(world.plan(revision=2))
        self.assertEqual(before, world.module().active_test("client-a", "run-a", "solo"))

    def test_a_repeat_of_the_same_plan_writes_nothing_and_a_stale_sight_is_refused(self):
        world = support.World()
        first = world.register()
        again = world.register(expected_revision=1)
        self.assertEqual(("done", first["details"]), (again["state"], again["details"]))
        self.assertIn("already registered", again["message"])
        self.assertEqual(1, len(world.store.find("client-a", "experiment")))
        self.assertEqual(1, world.experiment()["revision"])
        stale = self.refused(world.register(expected_revision=5, inputs={"min_gain_points": 8}),
                             "stale_revision", "changed since you last saw it")
        self.assertEqual((5, 1, "after_fresh_diff"), (stale["prior_version"], stale["observed_version"], stale["retry"]))

    def test_weak_or_nonsense_thresholds_are_refused_before_anything_is_written(self):
        cases = [
            ({"min_gain_points": 0}, "above zero"),
            ({"min_gain_points": -5}, "above zero"),
            ({"min_gain_points": 101}, "more than 100"),
            ({"min_gain_points": 1e-12}, "rounds away"),
            ({"target_total": 1}, "at least two"),
            ({"min_days": 50}, "minimum days cannot be longer"),
            ({"baseline_rate": 1.0}, "not including, 1"),
            ({"baseline_rate": -0.1}, "not including, 1"),
            ({"quality": {**support.QUALITY, "max_loss_points": -1}}, "quality loss"),
            ({"quality": {**support.QUALITY, "max_loss_points": 100}}, "quality loss"),
            ({"quality": {**support.QUALITY, "min_mature_per_arm": 0}}, "At least one mature result"),
            ({"quality": {**support.QUALITY, "metric": "registration"}}, "independent event"),
        ]
        for changes, needle in cases:
            world = support.World()
            self.refused(world.register(inputs=changes), "invalid_input", needle)
            self.assert_nothing_written(world)
            self.assertIsNone(world.module().active_test("client-a", "run-a", "solo"))


class TestOneActiveSplitterAndOnePage(PlanCase):
    """F40-A1 one active splitter and F40-A3 one page, its two stored versions only."""

    def test_a_second_active_test_on_the_same_page_is_refused(self):
        world = support.World()
        self.assertEqual("done", world.register()["state"])
        active = world.module().active_test("client-a", "run-a", "solo")
        self.assertEqual("experiment-1", active["experiment_id"])
        result = self.refused(world.register(target={"kind": "experiment", "id": "experiment-2"}),
                              "conflict", "already active on page solo", "experiment-1", "one active splitter")
        self.assertIsNone(world.experiment("experiment-2"))
        self.assertEqual("experiment-1", world.module().active_test("client-a", "run-a", "solo")["experiment_id"])
        self.assertEqual(1, len(world.store.find("client-a", "experiment")))
        finished = copy.deepcopy(world.experiment())
        finished.update(revision=2, state="verified")
        world.store.put("experiment", finished)
        self.assertIsNone(world.module().active_test("client-a", "run-a", "solo"))
        done = world.register(target={"kind": "experiment", "id": "experiment-2"})
        self.assertEqual("done", done["state"], done["message"])
        self.assertEqual("experiment-2", world.module().active_test("client-a", "run-a", "solo")["experiment_id"])

    def test_the_splitter_is_held_through_every_unfinished_state_and_released_when_finished(self):
        unfinished = ("planned", "collecting", "holding", "closed_to_analysis", "awaiting_outcome_maturity",
                      "awaiting_decision", "switching", "unresolved")
        for state in unfinished:
            world = support.World()
            world.register()
            moved = copy.deepcopy(world.experiment())
            moved.update(revision=2, state=state)
            world.store.put("experiment", moved)
            self.assertEqual(moved, world.module().active_test("client-a", "run-a", "solo"), state)
            result = world.register(target={"kind": "experiment", "id": "experiment-2"})
            self.assertEqual(("refused", "conflict"), (result["state"], result["failure_code"]), state)
            self.assertIn("already active on page solo", result["message"], state)
        for state in ("verified", "restored", "none"):
            world = support.World()
            world.register()
            finished = copy.deepcopy(world.experiment())
            finished.update(revision=2, state=state)
            world.store.put("experiment", finished)
            self.assertIsNone(world.module().active_test("client-a", "run-a", "solo"), state)
            done = world.register(target={"kind": "experiment", "id": "experiment-2"})
            self.assertEqual("done", done["state"], f"{state}: {done['message']}")

    def test_a_test_on_one_page_never_enrols_or_returns_visitors_of_another(self):
        pages = copy.deepcopy(example("destination")["pages"])
        creators = next(page for page in pages if page["page_key"] == "creators")
        creators["versions"] = [{"version": "A", "revision": 1, "page_id": None},
                                {"version": "B", "revision": 1, "page_id": None}]
        revisions = support.default_pages() + [
            support.stored_page(support.page_body("A", page_key="creators")),
            support.stored_page(support.page_body("B", page_key="creators", version_b=support.version_b_record())),
        ]
        world = support.World(destination=support.destination_record(pages=pages), page_revisions=revisions)
        self.assertEqual("done", world.register()["state"])
        asked = world.module()
        self.assertEqual("experiment-1", asked.active_test("client-a", "run-a", "solo")["experiment_id"])
        self.assertIsNone(asked.active_test("client-a", "run-a", "creators"),
                          "the solo test never enrols a visitor of the creators page")
        self.assertEqual({"destination_id": "destination-1", "page_key": "solo"},
                         world.experiment()["route"])
        second = world.register(target={"kind": "experiment", "id": "experiment-2"},
                                inputs={"page_key": "creators"})
        self.assertEqual("done", second["state"], second["message"])
        self.assertEqual({"destination_id": "destination-1", "page_key": "creators"},
                         world.experiment("experiment-2")["route"])
        self.assertEqual("experiment-1", asked.active_test("client-a", "run-a", "solo")["experiment_id"])
        self.assertEqual("experiment-2", asked.active_test("client-a", "run-a", "creators")["experiment_id"])
        self.refused(world.register(target={"kind": "experiment", "id": "experiment-3"}),
                     "conflict", "already active on page solo")
        self.refused(world.register(target={"kind": "experiment", "id": "experiment-3"},
                                    inputs={"page_key": "creators"}),
                     "conflict", "already active on page creators")

    def test_a_page_with_fewer_than_two_stored_versions_is_refused(self):
        world = support.World()
        self.refused(world.register(inputs={"page_key": "main"}), "missing_prerequisite",
                     "needs two different stored versions", "A and B", "main")
        self.assert_nothing_written(world)
        only_a = support.World(page_revisions=[support.stored_page(support.page_body("A"))])
        self.refused(only_a.register(), "missing_prerequisite",
                     "Version B revision 1 is not stored", "two stored versions")
        self.assert_nothing_written(only_a)

    def test_the_same_version_on_both_sides_is_refused(self):
        pages = copy.deepcopy(example("destination")["pages"])
        solo = next(page for page in pages if page["page_key"] == "solo")
        solo["versions"] = [{"version": "A", "revision": 1, "page_id": "page-1"},
                            {"version": "A", "revision": 1, "page_id": "page-2"}]
        world = support.World(destination=support.destination_record(pages=pages))
        self.refused(world.register(), "missing_prerequisite", "needs two different stored versions", "A, A")
        self.assert_nothing_written(world)
        solo["versions"] = [{"version": "A", "revision": 1, "page_id": "page-1"},
                            {"version": "B", "revision": 1, "page_id": "page-1"}]
        same_page = support.World(destination=support.destination_record(pages=pages))
        self.refused(same_page.register(), "conflict", "same page", "same version")
        self.assert_nothing_written(same_page)

    def test_the_destination_must_name_the_stored_revisions_and_one_destination_only(self):
        pages = copy.deepcopy(example("destination")["pages"])
        solo = next(page for page in pages if page["page_key"] == "solo")
        solo["versions"] = [{"version": "A", "revision": 2, "page_id": "page-1"},
                            {"version": "B", "revision": 1, "page_id": "page-2"}]
        world = support.World(destination=support.destination_record(pages=pages))
        stale = self.refused(world.register(), "stale_revision", "version A revision 2", "version B revision 1")
        self.assertEqual("after_fresh_diff", stale["retry"])
        self.assert_nothing_written(world)

        second = support.destination_record(destination_id="destination-2")
        twice = support.World(destinations=[support.destination_record(), second])
        self.refused(twice.register(), "conflict", "more than one destination")
        self.assert_nothing_written(twice)

        without = support.destination_record(pages=[page for page in copy.deepcopy(example("destination")["pages"])
                                                    if page["page_key"] != "solo"])
        absent = support.World(destination=without)
        self.refused(absent.register(), "missing_prerequisite", "not in this campaign's destination")
        self.assert_nothing_written(absent)

    def test_the_named_second_revision_of_version_a_is_accepted(self):
        revisions = [support.stored_page(support.page_body("A"), revision=1),
                     support.stored_page(support.page_body("A"), revision=2),
                     support.stored_page(support.page_body("B", version_b=support.version_b_record()))]
        pages = copy.deepcopy(example("destination")["pages"])
        solo = next(page for page in pages if page["page_key"] == "solo")
        solo["versions"] = [{"version": "A", "revision": 2, "page_id": "page-1"},
                            {"version": "B", "revision": 1, "page_id": "page-2"}]
        world = support.World(destination=support.destination_record(pages=pages), page_revisions=revisions)
        result = world.register(inputs={"baseline_revision": 2})
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual({"version": "A", "revision": 2}, world.experiment()["baseline"])
        self.assertEqual({"version": "A", "revision": 2}, world.plan()["body"]["baseline"])


class TestVersionBRecord(PlanCase):
    """F40-A4: registered from the Version B record; missing record or more than one idea refused."""

    def test_the_test_is_registered_from_the_stored_version_b_record(self):
        world = support.World()
        result = world.register()
        self.assertEqual("done", result["state"], result["message"])
        record = support.version_b_record()
        self.assertEqual(record, world.experiment()["version_b"])
        self.assertEqual(record, world.plan()["body"]["version_b"])
        for part in (record["idea"], record["reason"], record["number_to_move"]):
            self.assertIn(part, world.experiment()["hypothesis"])

    def test_a_second_version_with_no_version_b_record_is_refused(self):
        revisions = [support.stored_page(support.page_body("A")),
                     support.stored_page(support.page_body("B", version_b=None))]
        world = support.World(page_revisions=revisions)
        self.refused(world.register(), "missing_prerequisite", "no Version B record")
        self.assert_nothing_written(world)

    def test_a_record_that_is_not_the_stored_one_is_refused(self):
        stored = support.version_b_record(reason="A different angle entirely.")
        revisions = [support.stored_page(support.page_body("A")),
                     support.stored_page(support.page_body("B", version_b=stored))]
        world = support.World(page_revisions=revisions)
        self.refused(world.register(), "invalid_input", "not the one stored with version B's revision")
        self.assert_nothing_written(world)

    def test_more_than_one_named_idea_or_none_is_refused(self):
        world = support.World()
        for bad in (support.version_b_record(idea=["B0", "B1"]),
                    support.version_b_record(idea="B0, B1"),
                    support.version_b_record(idea="B9"),
                    support.version_b_record(idea=None),
                    {**support.version_b_record(), "ideas": ["B0", "B1"]}):
            with self.assertRaises(records.ContractError, msg=bad):
                world.module().handle(support.register_command(inputs={"version_b": bad}))
        self.assert_nothing_written(world)

    def test_the_one_number_to_move_is_the_test_metric(self):
        record = support.version_b_record(number_to_move="attendance")
        revisions = [support.stored_page(support.page_body("A")),
                     support.stored_page(support.page_body("B", version_b=record))]
        world = support.World(page_revisions=revisions)
        self.refused(world.register(inputs={"version_b": record}), "invalid_input",
                     "moves attendance", "not the test's metric registration")
        self.assert_nothing_written(world)

    def test_the_learning_ledger_picks_the_one_idea_under_test(self):
        wrong = support.version_b_record(idea="B1")
        wrong_pages = [support.stored_page(support.page_body("A")),
                       support.stored_page(support.page_body("B", version_b=wrong))]
        world = support.World(page_revisions=wrong_pages)
        self.refused(world.register(inputs={"version_b": wrong}), "invalid_input",
                     "picks idea B0 next", "not B1")
        self.assert_nothing_written(world)

        ledger = stand_ins.LearningLedgerStandIn()
        ledger.add(example("decision"))
        world = support.World(page_revisions=wrong_pages, ledger=ledger)
        result = world.register(inputs={"version_b": wrong})
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("B1", world.experiment()["version_b"]["idea"])

        first = support.version_b_record(idea="B0")
        first_pages = [support.stored_page(support.page_body("A")),
                       support.stored_page(support.page_body("B", version_b=first))]
        later = support.World(page_revisions=first_pages, ledger=ledger)
        self.refused(later.register(inputs={"version_b": first}), "invalid_input", "picks idea B1 next", "not B0")
        self.assert_nothing_written(later)

    def test_an_owner_without_a_paid_picture_goes_on_with_the_idea_after_it(self):
        ledger = stand_ins.LearningLedgerStandIn()
        for idea in ("B0", "B1"):
            ledger.add(example("decision", idea=idea))
        for idea, said in (("B2", "done"), ("B3", "done"), ("B4", "refused")):
            with self.subTest(idea=idea):
                record = support.version_b_record(idea=idea)
                world = support.World(ledger=ledger, page_revisions=[support.stored_page(support.page_body("A")),
                                                                     support.stored_page(support.page_body("B", version_b=record))])
                self.assertEqual(said, world.register(inputs={"version_b": record})["state"])

    def test_no_untested_idea_left_is_refused(self):
        ledger = stand_ins.LearningLedgerStandIn()
        for idea in ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8"):
            ledger.add(example("decision", idea=idea))
        world = support.World(ledger=ledger)
        self.refused(world.register(), "conflict", "no untested idea left")
        self.assert_nothing_written(world)

    def test_both_versions_must_be_the_same_page_kind_and_temperature(self):
        mismatch = support.World(page_revisions=[
            support.stored_page(support.page_body("A")),
            support.stored_page(support.page_body("B", page_kind="sales", version_b=support.version_b_record()))])
        self.refused(mismatch.register(), "invalid_input", "not the same kind of page")
        self.assert_nothing_written(mismatch)
        warm = support.World(page_revisions=[
            support.stored_page(support.page_body("A")),
            support.stored_page(support.page_body("B", temperature="warm", version_b=support.version_b_record()))])
        self.refused(warm.register(), "invalid_input", "different visitor temperatures")
        self.assert_nothing_written(warm)


class TestIndependentQualityAndPlaybook(PlanCase):
    """F40-A1 independent quality evidence; F10's playbook names the result and the quality event."""

    def test_quality_must_be_a_different_event_than_the_metric(self):
        world = support.World()
        self.refused(world.register(inputs={"quality": {**support.QUALITY, "metric": "registration"}}),
                     "invalid_input", "independent event")
        self.assert_nothing_written(world)

    def test_the_playbook_names_the_primary_metric_and_the_quality_event(self):
        world = support.World()
        self.refused(world.register(inputs={"quality": {**support.QUALITY, "metric": "booking"}}),
                     "invalid_input", "measures quality by attendance", "not booking")
        self.assert_nothing_written(world)
        self.refused(world.register(inputs={"metric": "booking"}), "invalid_input",
                     "counts registration as its result", "not booking")
        self.assert_nothing_written(world)

    def test_without_playbook_rules_nothing_is_registered(self):
        world = support.World(playbooks=stand_ins.ModuleStandIn("playbooks", answers={"rules": None}))
        self.refused(world.register(), "missing_prerequisite", "playbook rules are not known")
        self.assert_nothing_written(world)


class TestInfeasibleVolume(PlanCase):
    """F40-A1 sample forecast and the simple refusal of infeasible volume."""

    def test_recent_traffic_too_low_for_the_enrollment_window_is_refused(self):
        world = support.World(outcomes=support.seeded_outcomes(6))
        result = self.refused(
            world.register(inputs={"baseline_rate": None, "target_total": 42, "min_days": 14,
                                   "max_enrollment_days": 42, "outcome_window_days": 7}),
            "invalid_input", "At 6 visitors in the last 7 days", "about 49 days", "allows only 42 days")
        self.assertIn("Raise the enrollment deadline", result["recovery_action"])
        self.assert_nothing_written(world)

    def test_enough_recent_traffic_registers_and_records_the_forecast(self):
        world = support.World(outcomes=support.seeded_outcomes(7))
        result = world.register(inputs={"baseline_rate": None, "target_total": 42, "min_days": 14,
                                        "max_enrollment_days": 42, "outcome_window_days": 7})
        self.assertEqual("done", result["state"], result["message"])
        traffic = world.plan()["body"]["traffic_forecast"]
        self.assertEqual((7, 1.0, 42, True),
                         (traffic["assigned"], traffic["daily_visitors"], traffic["days_to_target"], traffic["feasible"]))

    def test_old_traffic_outside_the_forecast_window_is_unknown_not_zero(self):
        world = support.World(outcomes=support.seeded_outcomes(1, at="2026-12-01T14:30:00Z"))
        result = world.register(inputs={"baseline_rate": None, "target_total": 42, "min_days": 14,
                                        "max_enrollment_days": 42, "outcome_window_days": 7})
        self.assertEqual("done", result["state"], result["message"])
        traffic = world.plan()["body"]["traffic_forecast"]
        self.assertEqual((None, None, None), (traffic["assigned"], traffic["days_to_target"], traffic["feasible"]))


class TestCommandAndClientScope(PlanCase):
    """The module's door: checked commands, its own action only, a named client, nothing written on refusal."""

    def test_the_module_names_itself_and_refuses_another_module_action(self):
        world = support.World()
        self.assertEqual("experiments", Experiments.module)
        result = world.module().handle(command("report.send", approval_refs=["approval-1"]))
        self.refused(result, "unsupported")
        self.assertEqual("unsupported", result["failure_code"])

    def test_a_command_that_breaks_its_contract_is_not_carried_out(self):
        world = support.World()
        broken = support.register_command()
        broken["inputs"]["something_else"] = 1
        with self.assertRaises(records.ContractError) as caught:
            world.module().handle(broken)
        self.assertIn("inputs.something_else", [problem.where for problem in caught.exception.problems])
        self.assert_nothing_written(world)

    def test_the_target_and_revision_must_be_a_new_experiment(self):
        world = support.World()
        self.refused(world.register(target={"kind": "page", "id": "experiment-1"}), "invalid_input",
                     "names an experiment as its target")
        self.assert_nothing_written(world)
        stale = self.refused(world.register(expected_revision=2), "stale_revision", "changed since you last saw it")
        self.assertEqual((2, 0, "after_fresh_diff"), (stale["prior_version"], stale["observed_version"], stale["retry"]))
        self.assert_nothing_written(world)

    def test_an_experiment_id_of_another_campaign_is_refused(self):
        world = support.World()
        other = example("experiment", run_id="run-b")
        world.store.put("experiment", other)
        self.refused(world.register(), "conflict", "another campaign")
        self.assertEqual([], world.store.find("client-a", "experiment", run_id="run-a"))
        self.assertEqual([], world.store.find("client-a", "experiment_plan"))
        self.assertEqual(other, world.store.get("client-a", "experiment", "experiment-1"))

    def test_every_read_names_its_client_and_clients_never_meet(self):
        world = support.World()
        world.register()
        module = world.module()
        self.assertIsNone(module.active_test("client-b", "run-a", "solo"))
        for blank in ("", "   ", None):
            with self.assertRaises(NoClient):
                module.active_test(blank, "run-a", "solo")
        other = world.module().handle(support.register_command(client_id="client-b"))
        self.refused(other, "missing_prerequisite", "not in this campaign's destination")
        self.assertIsNone(world.store.get("client-b", "experiment", "experiment-1"))
        self.assertIsNone(world.store.get("client-b", "experiment_plan", "run-a:experiment-1:plan"))


if __name__ == "__main__":
    unittest.main()
