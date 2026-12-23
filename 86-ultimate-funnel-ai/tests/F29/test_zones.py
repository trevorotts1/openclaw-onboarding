"""F29-A1: event and recipient zones, daylight changes, quiet hours."""
import unittest

from ufa.journeys.events import zones


class TestZones(unittest.TestCase):
    def test_a_zone_must_be_an_iana_name(self):
        self.assertEqual("America/New_York", zones.zone("America/New_York").key)
        self.assertEqual("UTC", zones.zone("UTC").key)
        for bad in ("Mars/Olympus", "", " America/New_York", "America/New_York ", "a b", 7, None):
            with self.assertRaises(zones.ZoneError, msg=repr(bad)):
                zones.zone(bad)

    def test_local_start_uses_the_offset_in_force_on_that_day(self):
        # Spring forward in New York is 2027-03-14 at 02:00: 09:00 is EST the day before, EDT that day.
        self.assertEqual("2027-03-13T14:00:00Z", zones.local_to_utc("2027-03-13", "09:00", "America/New_York"))
        self.assertEqual("2027-03-14T13:00:00Z", zones.local_to_utc("2027-03-14", "09:00", "America/New_York"))
        # Fall back is 2026-11-01: 09:00 is EDT the day before, EST that day.
        self.assertEqual("2026-10-31T13:00:00Z", zones.local_to_utc("2026-10-31", "09:00", "America/New_York"))
        self.assertEqual("2026-11-01T14:00:00Z", zones.local_to_utc("2026-11-01", "09:00", "America/New_York"))
        # A wall time skipped by the spring-forward gap resolves to the real moment it names.
        self.assertEqual("2027-03-14T07:30:00Z", zones.local_to_utc("2027-03-14", "02:30", "America/New_York"))

    def test_the_same_utc_moment_has_the_right_local_offset_either_side_of_the_change(self):
        self.assertEqual("2027-03-13T08:00:00-05:00", zones.local_text("2027-03-13T13:00:00Z", "America/New_York"))
        self.assertEqual("2027-03-14T09:00:00-04:00", zones.local_text("2027-03-14T13:00:00Z", "America/New_York"))
        self.assertEqual("2026-10-31T09:00:00-04:00", zones.local_text("2026-10-31T13:00:00Z", "America/New_York"))
        self.assertEqual("2026-11-01T08:00:00-05:00", zones.local_text("2026-11-01T13:00:00Z", "America/New_York"))

    def test_quiet_hours_start_inclusive_end_exclusive_in_the_zone_given(self):
        window = {"start": "21:00", "end": "08:00"}
        # 2026-12-23 21:00 EST is 2026-12-24T02:00Z; 20:59 is one minute earlier.
        self.assertTrue(zones.is_quiet("2026-12-24T02:00:00Z", "America/New_York", window))
        self.assertFalse(zones.is_quiet("2026-12-24T01:59:00Z", "America/New_York", window))
        self.assertTrue(zones.is_quiet("2026-12-24T04:59:00Z", "America/New_York", window))   # 23:59 EST
        self.assertFalse(zones.is_quiet("2026-12-24T13:00:00Z", "America/New_York", window))  # 08:00 EST
        self.assertFalse(zones.is_quiet("2026-12-24T13:00:00Z", "America/New_York", None))
        day = {"start": "12:00", "end": "14:00"}
        self.assertTrue(zones.is_quiet("2026-12-23T17:00:00Z", "America/New_York", day))   # 12:00 EST
        self.assertFalse(zones.is_quiet("2026-12-23T16:59:00Z", "America/New_York", day))  # 11:59 EST
        self.assertTrue(zones.is_quiet("2026-12-23T18:59:00Z", "America/New_York", day))   # 13:59 EST
        self.assertFalse(zones.is_quiet("2026-12-23T19:00:00Z", "America/New_York", day))  # 14:00 EST

    def test_quiet_hours_are_judged_in_the_recipients_zone_not_the_events(self):
        window = {"start": "21:00", "end": "08:00"}
        moment = "2027-03-15T03:00:00Z"  # 23:00 EDT in New York, 20:00 PDT in Los Angeles
        self.assertTrue(zones.is_quiet(moment, "America/New_York", window))
        self.assertFalse(zones.is_quiet(moment, "America/Los_Angeles", window))

    def test_end_of_quiet_follows_the_daylight_change(self):
        window = {"start": "21:00", "end": "08:00"}
        # 00:00 EST on 2027-03-14 is 05:00Z; quiet ends at 08:00 EDT = 12:00Z, not 13:00Z.
        self.assertEqual("2027-03-14T12:00:00Z", zones.end_of_quiet("2027-03-14T05:00:00Z", "America/New_York", window))
        # 23:00 EDT on 2026-10-31 is 03:00Z; quiet ends at 08:00 EST next morning = 13:00Z.
        self.assertEqual("2026-11-01T13:00:00Z", zones.end_of_quiet("2026-11-01T03:00:00Z", "America/New_York", window))
        # 21:00 EST on 2026-12-23 is 02:00Z on the 24th; quiet ends 08:00 EST = 13:00Z that day.
        self.assertEqual("2026-12-24T13:00:00Z", zones.end_of_quiet("2026-12-24T02:00:00Z", "America/New_York", window))

    def test_end_of_quiet_takes_the_later_occurrence_of_a_repeated_fall_back_hour(self):
        window = {"start": "21:00", "end": "01:30"}
        # 2026-11-01 01:15 EST (the second pass) is 06:15Z and still quiet; quiet ends at 01:30 EST = 06:30Z.
        self.assertEqual("2026-11-01T06:30:00Z",
                         zones.end_of_quiet("2026-11-01T06:15:00Z", "America/New_York", window))
        # 01:00 EDT (the first pass) is 05:00Z; the first 01:30, 05:30Z, is still ahead of it.
        self.assertEqual("2026-11-01T05:30:00Z",
                         zones.end_of_quiet("2026-11-01T05:00:00Z", "America/New_York", window))

    def test_end_of_quiet_skips_a_spring_forward_gap(self):
        gap = {"start": "01:00", "end": "02:30"}
        # 01:00 EST on 2027-03-14 is 06:00Z; 02:30 never happens, so quiet ends at 03:30 EDT = 07:30Z.
        self.assertEqual("2027-03-14T07:30:00Z", zones.end_of_quiet("2027-03-14T06:00:00Z", "America/New_York", gap))

    def test_bad_clocks_and_windows_are_refused(self):
        for bad in ("25:00", "8:00", "08:60", "", None):
            with self.assertRaises(zones.ZoneError, msg=repr(bad)):
                zones.clock_minutes(bad)
        for bad in ({}, {"start": "21:00"}, {"start": "08:00", "end": "08:00"},
                    {"start": "21:00", "end": "08:00", "zone": "UTC"}):
            with self.assertRaises(zones.ZoneError, msg=repr(bad)):
                zones.check_quiet(bad)
        for bad in ("2026-12-22T14:30:00+00:00", "2026-02-30T10:00:00Z", "2026-12-22 14:30:00", None):
            with self.assertRaises(zones.ZoneError, msg=repr(bad)):
                zones.parse_time(bad)
        with self.assertRaises(zones.ZoneError):
            zones.local_to_utc("2027-02-30", "09:00", "America/New_York")


if __name__ == "__main__":
    unittest.main()
