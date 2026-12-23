"""F44-A1: signs, denominators, z threshold, sample and quality gates, low counts and time boundary."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts.contract_tests import example, shape  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.experiments.evaluate import evaluate as calc  # noqa: E402


class TestEligibilityAndDenominators(unittest.TestCase):
    def test_eligible_counts_read_the_arm_and_refuse_impossible_counts(self):
        arm = calc.eligible_counts(shape("outcome_counts", assigned=700, by_kind={"registration": 70}), "registration")
        self.assertEqual((700, 70, None), (arm.visitors, arm.outcomes, arm.problem))
        for counts in (shape("outcome_counts", assigned=None),
                       shape("outcome_counts", assigned=0, by_kind={}),
                       shape("outcome_counts", assigned=700, by_kind={"registration": None})):
            self.assertEqual("wait", calc.eligible_counts(counts, "registration").problem[0])
        corrupt = calc.eligible_counts(shape("outcome_counts", assigned=70, by_kind={"registration": 71}), "registration")
        self.assertEqual("repair", corrupt.problem[0])
        absent_kind = calc.eligible_counts(shape("outcome_counts", assigned=700, by_kind={}), "registration")
        self.assertEqual((700, 0, None), (absent_kind.visitors, absent_kind.outcomes, absent_kind.problem))

    def test_rates_use_each_arms_own_denominator(self):
        numbers = calc.difference_test(1450, 145, 1550, 248)
        self.assertEqual((1450, 145), (numbers["a"]["visitors"], numbers["a"]["outcomes"]))
        self.assertEqual((1550, 248), (numbers["b"]["visitors"], numbers["b"]["outcomes"]))
        self.assertAlmostEqual(0.1, numbers["a"]["rate"])
        self.assertAlmostEqual(0.16, numbers["b"]["rate"])
        self.assertAlmostEqual(6.0, numbers["difference_points"], places=4)

    def test_the_difference_is_signed_b_minus_a(self):
        self.assertAlmostEqual(6.0, calc.difference_points(700, 70, 700, 112), places=6)
        self.assertAlmostEqual(-6.0, calc.difference_points(700, 112, 700, 70), places=6)
        self.assertGreater(calc.pooled_z(700, 70, 700, 112), 0)
        self.assertLess(calc.pooled_z(700, 112, 700, 70), 0)

    def test_a_zero_denominator_is_refused_and_never_divided_by(self):
        for call in (lambda: calc.difference_points(0, 0, 700, 70),
                     lambda: calc.pooled_z(700, 70, 0, 0),
                     lambda: calc.interval_points(0, 0, 700, 70)):
            with self.assertRaises(Refusal):
                call()


class TestPooledTestAndInterval(unittest.TestCase):
    def test_the_worked_example_gives_about_z_3_34_and_plus_2_5_to_9_5(self):
        numbers = calc.difference_test(700, 70, 700, 112)
        self.assertAlmostEqual(6.0, numbers["difference_points"], places=4)
        self.assertAlmostEqual(3.34, numbers["z"], places=1)
        low, high = numbers["interval_points"]
        self.assertAlmostEqual(2.49, low, places=1)
        self.assertAlmostEqual(9.51, high, places=1)
        self.assertEqual((700, 70, 0.1), (numbers["a"]["visitors"], numbers["a"]["outcomes"], numbers["a"]["rate"]))
        self.assertEqual((700, 112, 0.16), (numbers["b"]["visitors"], numbers["b"]["outcomes"], numbers["b"]["rate"]))

    def test_the_z_threshold_and_minimum_gain_are_both_required_for_b(self):
        self.assertGreater(calc.pooled_z(700, 210, 700, 245), 1.96)
        self.assertLess(calc.pooled_z(700, 315, 700, 350), 1.96)
        self.assertEqual("recommend_b", calc.pick_verdict(1.96, 5.0, 5, True))
        self.assertEqual("inconclusive", calc.pick_verdict(1.97, 4.9, 5, True))
        self.assertEqual("inconclusive", calc.pick_verdict(1.95, 10.0, 5, True))
        self.assertEqual("wait", calc.pick_verdict(1.97, 5.0, 5, None))
        self.assertEqual("repair", calc.pick_verdict(1.97, 5.0, 5, False))
        self.assertEqual("keep_a", calc.pick_verdict(-1.97, -10.0, 5, True))
        self.assertTrue(calc.useful_gain(5.0, 5))
        self.assertFalse(calc.useful_gain(4.999999, 5))


class TestImbalanceAndLowCounts(unittest.TestCase):
    def test_the_daily_imbalance_diagnostic_flags_above_10_828(self):
        self.assertAlmostEqual(0.0, calc.imbalance(700, 700))
        self.assertLess(calc.imbalance(639, 761), 10.828)
        self.assertGreater(calc.imbalance(638, 762), 10.828)
        self.assertAlmostEqual(64.285714, calc.imbalance(550, 850), places=5)
        self.assertEqual(0.0, calc.imbalance(0, 0))

    def test_low_counts_need_ten_successes_and_ten_failures_in_every_arm(self):
        self.assertIsNone(calc.low_counts(700, 70))
        self.assertIsNone(calc.low_counts(20, 10))
        self.assertIsNone(calc.low_counts(100, 10))
        self.assertIsNotNone(calc.low_counts(700, 9))
        self.assertIsNotNone(calc.low_counts(700, 691))
        self.assertIsNotNone(calc.low_counts(15, 10))


class TestQualityGate(unittest.TestCase):
    def counts(self, assigned, done, mature):
        return shape("outcome_counts", assigned=assigned, by_kind={"registration": done}, mature_by_kind=mature)

    def test_quality_passes_when_attendance_per_registrant_holds(self):
        a = self.counts(700, 70, {"registration": 70, "attendance": 56})
        b = self.counts(700, 112, {"registration": 112, "attendance": 91})
        ok, why = calc.quality_gate(example("experiment"), a, b)
        self.assertTrue(ok, why)

    def test_a_fall_larger_than_five_points_fails_quality(self):
        a = self.counts(700, 70, {"registration": 70, "attendance": 60})
        b = self.counts(700, 112, {"registration": 112, "attendance": 80})
        ok, why = calc.quality_gate(example("experiment"), a, b)
        self.assertFalse(ok, why)

    def test_missing_or_immature_quality_records_are_not_judged(self):
        a = self.counts(700, 70, {"registration": 70, "attendance": 56})
        self.assertEqual((True, "at least 50 mature registration records in each arm"),
                         calc.maturity(example("experiment"), a, self.counts(700, 112, {"registration": 112, "attendance": 91})))
        for mature in (None, {"registration": 40, "attendance": 30}, {"registration": 112}):
            b = self.counts(700, 112, mature)
            self.assertFalse(calc.maturity(example("experiment"), a, b)[0])
            ok, why = calc.quality_gate(example("experiment"), a, b)
            self.assertIsNone(ok, why)

    def test_a_zero_mature_base_is_not_ready_even_with_no_minimum(self):
        experiment = example("experiment", quality={**example("experiment")["quality"], "min_mature_per_arm": 0})
        full = {"registration": 112, "attendance": 91}
        for mature in ({"attendance": 56}, {"registration": 0, "attendance": 56}):
            a = self.counts(700, 70, mature)
            b = self.counts(700, 112, full)
            self.assertFalse(calc.maturity(experiment, a, b)[0])
            ok, why = calc.quality_gate(experiment, a, b)
            self.assertIsNone(ok, why)
        a = self.counts(700, 70, {"registration": 70, "attendance": 56})
        b = self.counts(700, 112, {"attendance": 91})
        self.assertFalse(calc.maturity(experiment, a, b)[0])
        self.assertIsNone(calc.quality_gate(experiment, a, b)[0])


class TestTimeBoundary(unittest.TestCase):
    def test_enrollment_then_both_windows_then_one_decision(self):
        experiment, start, cut = example("experiment"), "2026-12-01T00:00:00Z", "2026-12-15T00:00:00Z"
        early = calc.time_boundary(experiment, started_at=start, enrollment_ended_at=cut,
                                   as_of="2026-12-10T00:00:00Z", assigned=1400)
        self.assertEqual(("enrolling", "2026-12-15T00:00:00Z", "2026-12-22T00:00:00Z"),
                         (early.state, early.enrollment_ends_at, early.decides_at))
        window = calc.time_boundary(experiment, started_at=start, enrollment_ended_at=cut,
                                    as_of="2026-12-20T00:00:00Z", assigned=1400)
        self.assertEqual("waiting", window.state)
        ready = calc.time_boundary(experiment, started_at=start, enrollment_ended_at=cut,
                                   as_of="2026-12-22T00:00:00Z", assigned=1400)
        self.assertEqual("ready", ready.state)

    def test_without_an_enrollment_end_a_reached_sample_waits_to_the_latest_legal_end(self):
        experiment, start = example("experiment"), "2026-12-01T00:00:00Z"
        boundary = calc.time_boundary(experiment, started_at=start, as_of="2026-12-20T00:00:00Z", assigned=1400)
        self.assertEqual(("enrolling", "2027-01-12T00:00:00Z", "2027-01-19T00:00:00Z"),
                         (boundary.state, boundary.enrollment_ends_at, boundary.decides_at))
        self.assertEqual("waiting", calc.time_boundary(experiment, started_at=start, as_of="2027-01-15T00:00:00Z", assigned=1400).state)
        self.assertEqual("ready", calc.time_boundary(experiment, started_at=start, as_of="2027-01-19T00:00:00Z", assigned=1400).state)

    def test_a_low_volume_plan_waits_to_the_42_day_stop_then_still_waiting_for_the_sample(self):
        experiment, start = example("experiment"), "2026-12-01T00:00:00Z"
        boundary = calc.time_boundary(experiment, started_at=start, as_of="2026-12-22T00:00:00Z", assigned=600)
        self.assertEqual(("enrolling", "2027-01-12T00:00:00Z", "2027-01-19T00:00:00Z"),
                         (boundary.state, boundary.enrollment_ends_at, boundary.decides_at))
        self.assertEqual("waiting", calc.time_boundary(experiment, started_at=start, as_of="2027-01-15T00:00:00Z", assigned=600).state)
        self.assertEqual("ready", calc.time_boundary(experiment, started_at=start, as_of="2027-01-19T00:00:00Z", assigned=600).state)

    def test_an_explicit_enrollment_end_sets_the_cutoff(self):
        boundary = calc.time_boundary(example("experiment"), started_at="2026-12-01T00:00:00Z",
                                      enrollment_ended_at="2026-12-20T00:00:00Z", as_of="2026-12-22T00:00:00Z")
        self.assertEqual(("waiting", "2026-12-20T00:00:00Z", "2026-12-27T00:00:00Z"),
                         (boundary.state, boundary.enrollment_ends_at, boundary.decides_at))

    def test_an_impossible_clock_is_refused(self):
        experiment = example("experiment")
        for args in ({"started_at": "2026-12-01T00:00:00Z", "as_of": "2026-11-30T00:00:00Z"},
                     {"started_at": "2026-12-01T00:00:00Z", "as_of": "2026-12-22T00:00:00Z", "enrollment_ended_at": "2026-11-30T00:00:00Z"},
                     {"started_at": "2026-12-01T00:00:00Z", "as_of": "2026-12-22T00:00:00Z", "enrollment_ended_at": "2027-02-01T00:00:00Z"},
                     {"started_at": "not a time", "as_of": "2026-12-22T00:00:00Z"}):
            with self.assertRaises(Refusal, msg=args):
                calc.time_boundary(experiment, **args)
        backward = example("experiment", stopping_rule={"min_days": 20, "max_enrollment_days": 10, "target_total": 1400})
        with self.assertRaises(Refusal):
            calc.time_boundary(backward, started_at="2026-12-01T00:00:00Z", as_of="2026-12-22T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
