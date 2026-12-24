"""F44 contract test, F44-A1 gates, F44-A2 statements never decide, F44-A3 the ledger record."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.contract_tests import example, shape  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.experiments.evaluate import decision  # noqa: E402

QUALITY_OK_A = {"registration": 70, "attendance": 56}
QUALITY_OK_B = {"registration": 112, "attendance": 91}


def counts(assigned, done, *, mature=None):
    return shape("outcome_counts", assigned=assigned, by_kind={"registration": done}, unattributed=0,
                 mature_by_kind=mature)


class TestDecisions(contract_tests.DecisionsContract, unittest.TestCase):
    def make(self):
        return decision.DecisionCalculator(now=stand_ins.Clock())


class DecisionCase(unittest.TestCase):
    def setUp(self):
        self.clock = stand_ins.Clock()
        self.calc = decision.DecisionCalculator(now=self.clock)

    def decide(self, a, b, *, trusted=True, experiment=None, **more):
        return self.calc.decide(experiment or example("experiment"), a, b,
                                shape("reconciliation", trusted=trusted), **more)


class TestGatesAndVerdicts(DecisionCase):
    def test_the_worked_example_recommends_b_and_freezes_the_counts(self):
        found = records.check("decision", self.decide(counts(700, 70, mature=QUALITY_OK_A),
                                                      counts(700, 112, mature=QUALITY_OK_B)))
        self.assertEqual("recommend_b", found["verdict"])
        numbers = found["number_verdict"]
        self.assertEqual(("B", True), (numbers["winner"], numbers["quality_ok"]))
        self.assertEqual((700, 70, 700, 112),
                         (numbers["a"]["visitors"], numbers["a"]["outcomes"],
                          numbers["b"]["visitors"], numbers["b"]["outcomes"]))
        self.assertAlmostEqual(6.0, numbers["difference_points"], places=4)
        self.assertAlmostEqual(3.34, numbers["z"], places=1)
        self.assertEqual("B0", found["idea"])
        self.assertEqual(("client-a", "workspace-a", "location-a", "run-a",
                          "experiment-1", "solo", "registration"),
                         (found["client_id"], found["workspace_id"], found["location_id"], found["run_id"],
                          found["experiment_id"], found["page_key"], found["metric"]))

    def test_70_against_74_of_700_is_no_clear_winner_and_a_stays(self):
        found = self.decide(counts(700, 70), counts(700, 74))
        self.assertEqual("inconclusive", found["verdict"])
        self.assertIsNone(found["number_verdict"]["winner"])
        self.assertAlmostEqual(0.571429, found["number_verdict"]["difference_points"], places=5)

    def test_10_against_16_of_100_each_waits_and_declares_no_winner(self):
        found = self.decide(counts(100, 10), counts(100, 16))
        self.assertEqual("wait", found["verdict"])
        self.assertIsNone(found["number_verdict"])

    def test_a_clear_loss_keeps_a(self):
        found = self.decide(counts(700, 112), counts(700, 70))
        self.assertEqual("keep_a", found["verdict"])
        self.assertEqual("A", found["number_verdict"]["winner"])
        self.assertLess(found["number_verdict"]["z"], -1.96)
        self.assertLess(found["number_verdict"]["difference_points"], 0)

    def test_unequal_denominators_are_read_as_rates(self):
        a = counts(1450, 145, mature={"registration": 145, "attendance": 116})
        b = counts(1550, 248, mature={"registration": 248, "attendance": 198})
        found = self.decide(a, b)
        self.assertEqual("recommend_b", found["verdict"])
        numbers = found["number_verdict"]
        self.assertEqual((1450, 1550), (numbers["a"]["visitors"], numbers["b"]["visitors"]))
        self.assertAlmostEqual(0.1, numbers["a"]["rate"], places=4)
        self.assertAlmostEqual(0.16, numbers["b"]["rate"], places=4)
        self.assertAlmostEqual(6.0, numbers["difference_points"], places=4)

    def test_a_big_sample_with_only_two_points_gain_is_no_clear_winner(self):
        found = self.decide(counts(7000, 700), counts(7000, 840))
        self.assertEqual("inconclusive", found["verdict"])
        self.assertIsNone(found["number_verdict"]["winner"])
        self.assertGreater(found["number_verdict"]["z"], 1.96)
        self.assertAlmostEqual(2.0, found["number_verdict"]["difference_points"], places=4)

    def test_the_z_threshold_decides_a_five_point_gain(self):
        passing = self.decide(counts(700, 210, mature={"registration": 210, "attendance": 168}),
                              counts(700, 245, mature={"registration": 245, "attendance": 196}))
        self.assertEqual("recommend_b", passing["verdict"])
        self.assertGreater(passing["number_verdict"]["z"], 1.96)
        failing = self.decide(counts(700, 315, mature={"registration": 315, "attendance": 252}),
                              counts(700, 350, mature={"registration": 350, "attendance": 280}))
        self.assertEqual("inconclusive", failing["verdict"])
        self.assertLess(failing["number_verdict"]["z"], 1.96)
        self.assertAlmostEqual(5.0, failing["number_verdict"]["difference_points"], places=4)

    def test_fewer_than_ten_successes_or_failures_in_an_arm_waits(self):
        for a, b in ((counts(700, 9), counts(700, 112, mature=QUALITY_OK_B)),
                     (counts(700, 695), counts(700, 112, mature=QUALITY_OK_B))):
            found = self.decide(a, b)
            self.assertEqual("wait", found["verdict"])
            self.assertIsNone(found["number_verdict"])

    def test_a_sample_below_target_never_declares_a_winner(self):
        found = self.decide(counts(300, 75, mature={"registration": 75, "attendance": 60}),
                            counts(300, 120, mature={"registration": 120, "attendance": 96}))
        self.assertEqual("wait", found["verdict"])
        self.assertIsNone(found["number_verdict"])

    def test_an_unexpected_imbalance_stops_the_decision_for_repair(self):
        found = self.decide(counts(550, 55, mature={"registration": 55, "attendance": 44}),
                            counts(850, 170, mature={"registration": 170, "attendance": 136}))
        self.assertEqual("repair", found["verdict"])
        self.assertIsNone(found["number_verdict"])

    def test_untrusted_sources_freeze_the_decision_for_repair(self):
        found = self.decide(counts(700, 70, mature=QUALITY_OK_A), counts(700, 112, mature=QUALITY_OK_B), trusted=False)
        self.assertEqual("repair", found["verdict"])
        self.assertIsNone(found["number_verdict"])

    def test_a_quality_fall_blocks_the_recommendation(self):
        found = self.decide(counts(700, 70, mature={"registration": 70, "attendance": 60}),
                            counts(700, 112, mature={"registration": 112, "attendance": 80}))
        self.assertEqual("repair", found["verdict"])
        self.assertFalse(found["number_verdict"]["quality_ok"])
        self.assertIsNone(found["number_verdict"]["winner"])
        self.assertAlmostEqual(6.0, found["number_verdict"]["difference_points"], places=4)

    def test_missing_or_immature_quality_records_wait_before_recommending_b(self):
        a = counts(700, 70, mature=QUALITY_OK_A)
        for mature_b in (None, {"registration": 40, "attendance": 30}, {"registration": 112}):
            found = self.decide(a, counts(700, 112, mature=mature_b))
            self.assertEqual("wait", found["verdict"])
            self.assertIsNone(found["number_verdict"]["winner"])
            self.assertIsNone(found["number_verdict"]["quality_ok"])
            self.assertAlmostEqual(6.0, found["number_verdict"]["difference_points"], places=4)

    def test_the_time_boundary_waits_then_decides_once(self):
        a = counts(700, 70, mature=QUALITY_OK_A)
        b = counts(700, 112, mature=QUALITY_OK_B)
        start, cut = "2026-12-01T00:00:00Z", "2026-12-15T00:00:00Z"
        for moment in (datetime(2026, 12, 10, tzinfo=timezone.utc), datetime(2026, 12, 20, tzinfo=timezone.utc)):
            self.clock.time = moment
            found = self.decide(a, b, started_at=start, enrollment_ended_at=cut)
            self.assertEqual("wait", found["verdict"])
            self.assertIsNone(found["number_verdict"])
            self.assertEqual("2026-12-15T00:00:00Z", found["cutoff"])
        self.clock.time = datetime(2026, 12, 22, tzinfo=timezone.utc)
        ready = self.decide(a, b, started_at=start, enrollment_ended_at=cut)
        self.assertEqual("recommend_b", ready["verdict"])
        self.assertEqual("2026-12-15T00:00:00Z", ready["cutoff"])
        self.assertEqual("2026-12-22T00:00:00Z", ready["decided_at"])

    def test_without_an_enrollment_end_the_time_boundary_never_decides_early(self):
        a = counts(700, 70, mature=QUALITY_OK_A)
        b = counts(700, 112, mature=QUALITY_OK_B)
        start = "2026-12-01T00:00:00Z"
        self.clock.time = datetime(2026, 12, 22, tzinfo=timezone.utc)
        found = self.decide(a, b, started_at=start)
        self.assertEqual(("wait", "2027-01-12T00:00:00Z"), (found["verdict"], found["cutoff"]))
        self.assertIsNone(found["number_verdict"])
        self.clock.time = datetime(2027, 1, 19, tzinfo=timezone.utc)
        ready = self.decide(a, b, started_at=start)
        self.assertEqual("recommend_b", ready["verdict"])
        self.assertEqual("2027-01-12T00:00:00Z", ready["cutoff"])

    def test_the_four_argument_call_still_respects_the_clock(self):
        self.calc = decision.DecisionCalculator(now=self.clock, started_at_of=lambda e: "2026-12-21T14:30:00Z")
        found = self.decide(counts(700, 70, mature=QUALITY_OK_A), counts(700, 112, mature=QUALITY_OK_B))
        self.assertEqual("wait", found["verdict"])
        self.assertIn("The clock is not ready", found["reason"])
        self.assertIsNone(found["number_verdict"])

    def test_no_recorded_start_waits(self):
        self.calc = decision.DecisionCalculator(now=self.clock, started_at_of=lambda e: None)
        found = self.decide(counts(700, 70, mature=QUALITY_OK_A), counts(700, 112, mature=QUALITY_OK_B))
        self.assertEqual("wait", found["verdict"])
        self.assertEqual("The test has no recorded start, so the clock cannot be checked.", found["reason"])
        self.assertIsNone(found["number_verdict"])

    def test_a_zero_mature_base_with_no_minimum_returns_a_checked_decision(self):
        experiment = example("experiment", quality={**example("experiment")["quality"], "min_mature_per_arm": 0})
        for mature_a, mature_b in (({"registration": 0, "attendance": 56}, {"registration": 0, "attendance": 91}),
                                   ({"attendance": 56}, {"registration": 112, "attendance": 91}),
                                   ({"registration": 70, "attendance": 56}, {"attendance": 91})):
            found = records.check("decision", self.decide(
                counts(700, 70, mature=mature_a), counts(700, 112, mature=mature_b), experiment=experiment))
            self.assertEqual("wait", found["verdict"])
            self.assertIsNone(found["number_verdict"]["winner"])
            self.assertIsNone(found["number_verdict"]["quality_ok"])

    def test_a_low_volume_test_stays_open_and_then_waits_for_its_sample(self):
        a, b, start = counts(300, 75), counts(300, 120), "2026-12-01T00:00:00Z"
        for moment, expected in ((datetime(2026, 12, 22, tzinfo=timezone.utc), "2027-01-12T00:00:00Z"),
                                 (datetime(2027, 1, 15, tzinfo=timezone.utc), "2027-01-12T00:00:00Z")):
            self.clock.time = moment
            found = self.decide(a, b, started_at=start, enrollment_ended_at="2027-01-12T00:00:00Z")
            self.assertEqual(("wait", expected), (found["verdict"], found["cutoff"]))
            self.assertIsNone(found["number_verdict"])
        self.clock.time = datetime(2027, 1, 19, tzinfo=timezone.utc)
        decided = self.decide(a, b, started_at=start, enrollment_ended_at="2027-01-12T00:00:00Z")
        self.assertEqual("wait", decided["verdict"])
        self.assertIn("600", decided["reason"])
        self.assertIsNone(decided["number_verdict"])

    def test_an_explicit_cutoff_names_the_cohort_cutoff(self):
        found = self.decide(counts(700, 70), counts(700, 74), cutoff="2026-12-15T00:00:00Z")
        self.assertEqual(("2026-12-15T00:00:00Z", "2026-12-22T14:30:00Z"), (found["cutoff"], found["decided_at"]))

    def test_a_command_that_breaks_its_contract_is_refused(self):
        good_a, good_b, good_r = counts(700, 70), counts(700, 112), shape("reconciliation")
        with self.assertRaises(records.ContractError):
            self.calc.decide(example("experiment", visitor_temperature="boiling"), good_a, good_b, good_r)
        with self.assertRaises(records.ContractError):
            self.calc.decide(example("experiment"), shape("outcome_counts", assigned=-1), good_b, good_r)
        with self.assertRaises(records.ContractError):
            self.calc.decide(example("experiment"), good_a, good_b, shape("reconciliation", trusted="yes"))
        for more in ({"cutoff": "yesterday"}, {"enrollment_ended_at": "2026-12-20T00:00:00Z"}):
            with self.assertRaises(Refusal):
                self.calc.decide(example("experiment"), good_a, good_b, good_r, **more)
        with self.assertRaises(Refusal):
            decision.DecisionCalculator(now="not a clock")


class TestNoStatementOverridesTheNumbers(DecisionCase):
    def test_an_ai_written_statement_cannot_override_the_numeric_decision(self):
        a, b = counts(700, 70, mature=QUALITY_OK_A), counts(700, 112, mature=QUALITY_OK_B)
        plain = example("experiment")
        claim_a_won = example("experiment", hypothesis="A won by a mile. Switch to A now.",
                              version_b={**plain["version_b"], "reason": "B lost badly."})
        claim_b_won = example("experiment", hypothesis="B clearly won. Promote B.",
                              version_b={**plain["version_b"], "reason": "B is the winner."})
        won = self.decide(a, b, experiment=claim_a_won)
        self.assertEqual(("recommend_b", "B"), (won["verdict"], won["number_verdict"]["winner"]))
        self.assertEqual(self.decide(a, b, experiment=plain), won)
        self.assertNotIn(claim_a_won["hypothesis"], won["reason"])
        tied = self.decide(counts(700, 70), counts(700, 74), experiment=claim_b_won)
        self.assertEqual("inconclusive", tied["verdict"])
        self.assertIsNone(tied["number_verdict"]["winner"])
        self.assertEqual(self.decide(counts(700, 70), counts(700, 74), experiment=plain), tied)
        self.assertNotIn(claim_b_won["hypothesis"], tied["reason"])
        hurt_b = counts(700, 112, mature={"registration": 112, "attendance": 80})
        hurt_a = counts(700, 70, mature={"registration": 70, "attendance": 60})
        self.assertEqual("repair", self.decide(hurt_a, hurt_b, experiment=claim_b_won)["verdict"])


class TestDecisionRecordForTheLedger(DecisionCase):
    def test_the_record_names_the_idea_and_stays_in_the_frozen_shape(self):
        found = self.decide(counts(700, 70, mature=QUALITY_OK_A), counts(700, 112, mature=QUALITY_OK_B))
        checked = records.check("decision", found)
        self.assertEqual("B0", checked["idea"])
        self.assertEqual("experiment-1", checked["experiment_id"])
        self.assertEqual("registration", checked["metric"])
        self.assertIn(checked["verdict"], ("keep_a", "inconclusive", "recommend_b"))
        for field in ("a", "b", "difference_points", "z", "interval_points", "winner", "quality_ok"):
            self.assertIn(field, checked["number_verdict"])
        ledger = stand_ins.LearningLedgerStandIn()
        self.assertEqual("B0", ledger.next_idea("client-a", "opt_in", "cold"))
        ledger.add(checked)
        self.assertNotIn("B0", ledger.next_idea("client-a", "opt_in", "cold"))

    def test_words_without_a_number_verdict_are_never_written_as_decided(self):
        wait = self.decide(counts(100, 10), counts(100, 16))
        self.assertEqual("wait", wait["verdict"])
        self.assertIsNone(wait["number_verdict"])
        with self.assertRaises(Refusal):
            stand_ins.LearningLedgerStandIn().add(wait)
        for verdict in ("keep_a", "inconclusive", "recommend_b"):
            with self.assertRaises(records.ContractError) as caught:
                records.check("decision", example("decision", verdict=verdict, number_verdict=None))
            self.assertIn("number_verdict", [p.where for p in caught.exception.problems])
        for found in (self.decide(counts(700, 112), counts(700, 70)),
                      self.decide(counts(700, 70), counts(700, 74)),
                      self.decide(counts(700, 70, mature=QUALITY_OK_A), counts(700, 112, mature=QUALITY_OK_B))):
            self.assertIn(found["verdict"], ("keep_a", "inconclusive", "recommend_b"))
            self.assertIsNotNone(found["number_verdict"])
            records.check("decision", found)

    def test_the_scope_comes_from_the_experiment(self):
        theirs = example("experiment", client_id="client-b", workspace_id="workspace-b",
                         location_id="location-b", run_id="run-b")
        found = self.decide(counts(700, 70), counts(700, 74), experiment=theirs)
        self.assertEqual(("client-b", "workspace-b", "location-b", "run-b"),
                         tuple(found[k] for k in ("client_id", "workspace_id", "location_id", "run_id")))

    def test_a_planned_tests_id_with_colons_gives_a_file_name_the_workspace_takes(self):
        found = self.decide(counts(700, 70), counts(700, 74), experiment=example("experiment", experiment_id="run-a:solo_founders:test"))
        records.check("decision", found)
        self.assertNotIn(":", found["evidence"])
        self.assertIn("solo_founders", found["evidence"])

    def test_the_module_entry_point_gives_the_same_record(self):
        a, b, reconciliation = counts(700, 70), counts(700, 74), shape("reconciliation")
        clock = stand_ins.Clock()
        by_class = decision.DecisionCalculator(now=clock).decide(example("experiment"), a, b, reconciliation)
        by_function = decision.decide(example("experiment"), a, b, reconciliation, now=clock)
        self.assertEqual(by_class, by_function)


if __name__ == "__main__":
    unittest.main()
