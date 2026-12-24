"""F48-A1: local calendar windows, UTC boundaries, daylight saving and the first-Monday overlap."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ufa.core.contracts.interfaces import Refusal
from ufa.reports.compose import periods

from support import NY, utc

UTC = "UTC"


class TestWeekAndMonthWindows(unittest.TestCase):
    def test_a_week_is_monday_to_sunday_local_with_start_in_and_end_out(self):
        week = periods.week_period(date(2026, 12, 14), periods.local_zone(NY))
        self.assertEqual({"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}, week)
        start, end = periods.checked_period(week)
        self.assertEqual(7 * 24 * 3600, (end - start).total_seconds())
        first, last = periods.local_range(week, NY)
        self.assertEqual((date(2026, 12, 14), date(2026, 12, 20)), (first, last))

    def test_a_week_across_spring_forward_is_one_hour_short_in_utc(self):
        week = periods.week_period(date(2026, 3, 2), periods.local_zone(NY))
        self.assertEqual({"start": "2026-03-02T05:00:00Z", "end": "2026-03-09T04:00:00Z"}, week)
        start, end = periods.checked_period(week)
        self.assertEqual(167 * 3600, (end - start).total_seconds())
        after = periods.week_period(date(2026, 3, 9), periods.local_zone(NY))
        self.assertEqual({"start": "2026-03-09T04:00:00Z", "end": "2026-03-16T04:00:00Z"}, after)

    def test_a_week_across_fall_back_is_one_hour_long_in_utc(self):
        week = periods.week_period(date(2026, 10, 26), periods.local_zone(NY))
        self.assertEqual({"start": "2026-10-26T04:00:00Z", "end": "2026-11-02T05:00:00Z"}, week)
        start, end = periods.checked_period(week)
        self.assertEqual(169 * 3600, (end - start).total_seconds())

    def test_a_month_is_a_local_calendar_month(self):
        zone = periods.local_zone(NY)
        self.assertEqual({"start": "2026-12-01T05:00:00Z", "end": "2027-01-01T05:00:00Z"},
                         periods.month_period(date(2026, 12, 15), zone))
        self.assertEqual({"start": "2026-02-01T05:00:00Z", "end": "2026-03-01T05:00:00Z"},
                         periods.month_period(date(2026, 2, 1), zone))
        self.assertEqual({"start": "2026-03-01T05:00:00Z", "end": "2026-04-01T04:00:00Z"},
                         periods.month_period(date(2026, 3, 1), zone))
        self.assertEqual((date(2026, 12, 1), date(2026, 12, 31)),
                         periods.local_range(periods.month_period(date(2026, 12, 1), zone), NY))

    def test_a_period_must_be_ordered_and_well_formed(self):
        for bad in ({"start": "2026-12-21T05:00:00Z", "end": "2026-12-14T05:00:00Z"},
                    {"start": "2026-12-14T05:00:00Z", "end": "2026-12-14T05:00:00Z"},
                    {"start": "2026-12-14", "end": "2026-12-21T05:00:00Z"},
                    {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z", "extra": 1},
                    {"start": "2026-12-14T05:00:00Z"}):
            with self.assertRaises(Refusal, msg=bad):
                periods.checked_period(bad)
        with self.assertRaises(Refusal):
            periods.local_zone("Mars/Olympus")
        with self.assertRaises(Refusal):
            periods.local_zone("not a zone")

    def test_comparison_windows_are_the_week_and_month_before(self):
        self.assertEqual({"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"},
                         periods.previous_comparison({"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}, NY))
        self.assertEqual({"start": "2026-11-01T04:00:00Z", "end": "2026-12-01T05:00:00Z"},
                         periods.previous_comparison({"start": "2026-12-01T05:00:00Z", "end": "2027-01-01T05:00:00Z"}, NY))
        self.assertEqual({"start": "2026-12-10T05:00:00Z", "end": "2026-12-14T05:00:00Z"},
                         periods.previous_comparison({"start": "2026-12-14T05:00:00Z", "end": "2026-12-18T05:00:00Z"}, NY))
        self.assertEqual({"start": "2026-11-30T05:00:00Z", "end": "2026-12-07T05:00:00Z"},
                         periods.previous_week(utc("2026-12-08T15:00:00Z"), NY))
        self.assertEqual(("2026-12-01T05:00:00Z", "2026-11-01T04:00:00Z"),
                         tuple(pair["start"] for pair in periods.month_pair(utc("2027-01-04T14:00:00Z"), NY)))


class TestScheduledWindows(unittest.TestCase):
    def test_a_weekly_monday_run_covers_the_last_full_week(self):
        windows = periods.scheduled_windows(utc("2026-12-21T14:00:00Z"), NY)
        self.assertEqual(("weekly", True, False), (windows["kind"], windows["due"], windows["first_monday"]))
        self.assertEqual({"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}, windows["weekly"])
        self.assertEqual({"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"}, windows["weekly_comparison"])
        self.assertIsNone(windows["monthly"])
        self.assertIsNone(windows["overlap"])
        self.assertEqual("2026-12-21T14:00:00Z", windows["scheduled_for"])
        self.assertEqual("2026-12-28T14:00:00Z", windows["next_scheduled_for"])
        self.assertEqual("2026-12-21", windows["local_date"])

    def test_not_due_before_nine_local_and_due_at_nine(self):
        before = periods.scheduled_windows(utc("2026-12-21T13:59:59Z"), NY)
        self.assertFalse(before["due"])
        self.assertEqual(("2026-12-21T14:00:00Z", "2026-12-21T14:00:00Z"),
                         (before["scheduled_for"], before["next_scheduled_for"]))
        at = periods.scheduled_windows(utc("2026-12-21T14:00:00Z"), NY)
        self.assertTrue(at["due"])

    def test_a_run_later_than_monday_keeps_its_mondays_period(self):
        tuesday = periods.scheduled_windows(utc("2026-12-22T14:00:00Z"), NY)
        self.assertTrue(tuesday["due"])
        self.assertEqual("2026-12-21T14:00:00Z", tuesday["scheduled_for"])
        self.assertEqual({"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}, tuesday["weekly"])
        self.assertEqual("2026-12-28T14:00:00Z", tuesday["next_scheduled_for"])

    def test_first_monday_adds_the_previous_calendar_month_and_marks_the_overlap(self):
        windows = periods.scheduled_windows(utc("2027-01-04T14:00:00Z"), NY)
        self.assertEqual(("monthly", True, True), (windows["kind"], windows["due"], windows["first_monday"]))
        self.assertEqual({"start": "2026-12-28T05:00:00Z", "end": "2027-01-04T05:00:00Z"}, windows["weekly"])
        self.assertEqual({"start": "2026-12-01T05:00:00Z", "end": "2027-01-01T05:00:00Z"}, windows["monthly"])
        self.assertEqual({"start": "2026-11-01T04:00:00Z", "end": "2026-12-01T05:00:00Z"}, windows["monthly_comparison"])
        self.assertEqual({"start": "2026-12-28T05:00:00Z", "end": "2027-01-01T05:00:00Z"}, windows["overlap"])
        self.assertEqual((date(2026, 12, 28), date(2026, 12, 31)), periods.local_range(windows["overlap"], NY))
        self.assertEqual("2027-01-11T14:00:00Z", windows["next_scheduled_for"])

    def test_first_monday_overlap_also_covers_a_week_that_lies_inside_the_month(self):
        windows = periods.scheduled_windows(utc("2026-06-01T13:00:00Z"), NY)
        self.assertTrue(windows["first_monday"])
        self.assertEqual({"start": "2026-05-25T04:00:00Z", "end": "2026-06-01T04:00:00Z"}, windows["weekly"])
        self.assertEqual({"start": "2026-05-01T04:00:00Z", "end": "2026-06-01T04:00:00Z"}, windows["monthly"])
        self.assertEqual(windows["weekly"], windows["overlap"])

    def test_first_monday_on_the_seventh_overlaps_one_day(self):
        windows = periods.scheduled_windows(utc("2026-12-07T14:00:00Z"), NY)
        self.assertTrue(windows["first_monday"])
        self.assertEqual({"start": "2026-11-30T05:00:00Z", "end": "2026-12-07T05:00:00Z"}, windows["weekly"])
        self.assertEqual({"start": "2026-11-01T04:00:00Z", "end": "2026-12-01T05:00:00Z"}, windows["monthly"])
        self.assertEqual({"start": "2026-11-30T05:00:00Z", "end": "2026-12-01T05:00:00Z"}, windows["overlap"])

    def test_schedule_uses_the_clients_zone_and_daylight_saving(self):
        london = periods.scheduled_windows(utc("2026-03-30T08:00:00Z"), "Europe/London")
        self.assertTrue(london["due"])
        self.assertEqual("2026-03-30T08:00:00Z", london["scheduled_for"])
        self.assertFalse(periods.scheduled_windows(utc("2026-03-30T07:59:59Z"), "Europe/London")["due"])
        self.assertEqual({"start": "2026-03-23T00:00:00Z", "end": "2026-03-29T23:00:00Z"}, london["weekly"])
        utc_zone = periods.scheduled_windows(utc("2026-12-21T09:00:00Z"), UTC)
        self.assertTrue(utc_zone["due"])
        self.assertEqual("2026-12-21T09:00:00Z", utc_zone["scheduled_for"])

    def test_next_monday_run_crosses_daylight_saving(self):
        self.assertEqual("2026-12-21T14:00:00Z", periods.next_monday_run(utc("2026-12-21T13:59:00Z"), NY))
        self.assertEqual("2026-12-28T14:00:00Z", periods.next_monday_run(utc("2026-12-21T14:00:00Z"), NY))
        self.assertEqual("2026-03-09T13:00:00Z", periods.next_monday_run(utc("2026-03-08T12:00:00Z"), NY))

    def test_a_moment_must_name_its_zone_and_a_period_must_be_present(self):
        with self.assertRaises(Refusal):
            periods.next_monday_run(periods.parse_time("2026-12-21T14:00:00Z").replace(tzinfo=None), NY)
        with self.assertRaises(Refusal):
            periods.scheduled_windows("2026-12-21 14:00", NY)
        with self.assertRaises(Refusal):
            periods.previous_comparison(None, NY)


if __name__ == "__main__":
    unittest.main()
