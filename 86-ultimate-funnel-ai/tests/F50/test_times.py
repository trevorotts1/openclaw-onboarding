"""F50-A1, time zones and clock changes: the slots themselves."""
import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f50_fixtures import utc  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.operations.scheduler import times  # noqa: E402

NEW_YORK = times.zone("America/New_York")


class TestSlots(unittest.TestCase):
    def test_a_local_hour_stays_put_when_the_offset_moves(self):
        for zone, after, wanted in (
                ("America/New_York", utc(2026, 12, 22, 14, 30), utc(2026, 12, 23, 12)), ("America/New_York", utc(2026, 7, 15, 12), utc(2026, 7, 16, 11)),
                ("America/New_York", utc(2026, 3, 7, 12), utc(2026, 3, 8, 11)), ("America/New_York", utc(2026, 10, 31, 11), utc(2026, 11, 1, 12)),
                ("Asia/Kolkata", utc(2026, 12, 22, 14, 30), utc(2026, 12, 23, 1, 30)), ("Pacific/Auckland", utc(2026, 12, 22, 14, 30), utc(2026, 12, 22, 18)),
                ("UTC", utc(2026, 12, 22, 7), utc(2026, 12, 23, 7))):
            self.assertEqual(wanted, times.next_slot(after, tz=times.zone(zone), at="07:00"), (zone, after))

    def test_an_hour_the_clocks_skip_or_repeat_gives_one_slot_that_day(self):
        for at, first in (("02:30", utc(2026, 3, 6, 12)), ("01:30", utc(2026, 10, 30, 12))):
            slots = times.due_slots(times.next_slot(first, tz=NEW_YORK, at=at), first + timedelta(days=5), tz=NEW_YORK, at=at)
            days = [slot.astimezone(NEW_YORK).date() for slot in slots]
            self.assertEqual(5, len(days))
            self.assertEqual([days[0] + timedelta(days=n) for n in range(5)], days, at)

    def test_a_weekday_and_a_quarter_of_an_hour(self):
        monday = {"tz": NEW_YORK, "at": "09:00", "weekday": "mon"}
        self.assertEqual(utc(2026, 12, 28, 14), times.next_slot(utc(2026, 12, 22, 14, 30), **monday))
        self.assertEqual(utc(2027, 1, 4, 14), times.next_slot(utc(2026, 12, 28, 14), **monday), "a slot is never its own next one")
        self.assertEqual(utc(2026, 12, 22, 14, 45), times.next_slot(utc(2026, 12, 22, 14, 30), every_minutes=15))
        self.assertEqual([utc(2026, 12, 22, 14, 45), utc(2026, 12, 22, 15)],
                         times.due_slots(utc(2026, 12, 22, 14, 45), utc(2026, 12, 22, 15, 14, 59), every_minutes=15))

    def test_a_day_is_as_long_as_it_was_there(self):
        for slot, start, end in ((utc(2026, 12, 23, 12), "2026-12-22T05:00:00Z", "2026-12-23T05:00:00Z"),
                                 (utc(2026, 3, 9, 11), "2026-03-08T05:00:00Z", "2026-03-09T04:00:00Z"),     # 23 hours
                                 (utc(2026, 11, 2, 12), "2026-11-01T04:00:00Z", "2026-11-02T05:00:00Z")):  # 25 hours
            self.assertEqual({"start": start, "end": end}, times.day_before(slot, NEW_YORK)[1])

    def test_the_week_is_monday_to_sunday_whatever_day_the_report_goes_out(self):
        week = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}
        for slot in (utc(2026, 12, 21, 14), utc(2026, 12, 23, 14), utc(2026, 12, 27, 14)):
            self.assertEqual((week, None), times.report_periods(slot, NEW_YORK))
        self.assertEqual(({"start": "2026-12-28T05:00:00Z", "end": "2027-01-04T05:00:00Z"}, {"start": "2026-12-01T05:00:00Z", "end": "2027-01-01T05:00:00Z"}),
                         times.report_periods(utc(2027, 1, 4, 14), NEW_YORK))

    def test_a_zone_nobody_knows_is_refused(self):
        for name in ("Mars/Olympus", "America/Indiana", "../UTC"):
            with self.assertRaises(Refusal, msg=name):
                times.zone(name)


if __name__ == "__main__":
    unittest.main()
