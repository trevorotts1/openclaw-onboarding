"""The owner's usual ways of writing 'any time' read as "always"; nothing else does. Invented data."""
from crm import capture
from crm.journal import InstallationBlocked
from crm.tests import test_capture as base

ANY_TIME = ("24/7", "24 hours", "24 hours a day", "00:00 to 24:00",
            "  24/7 ", "24 Hours", "24   HOURS  a\tDay", " 00:00  TO  24:00")


class HoursWordingTests(base.Base):
    def test_any_time_wordings_turn_hours_off(self):
        for answer in ANY_TIME:
            with self.subTest(answer=answer):
                self.assertEqual(capture.working_hours(answer), capture.working_hours("always"))
                self.assertFalse(capture.working_hours(answer)["enabled"])

    def test_the_summary_to_approve_reads_any_time(self):
        self.answers["workingHours"] = "24/7"
        _, text = self.run_tool()
        self.assertIn("Working hours: any time", text)

    def test_other_wordings_are_still_refused(self):
        for answer in ("25:00", "sometimes", "  ", "Always", "24", "24 hour", "24/7 except Sunday",
                       "00:00 to 23:59", "09:00 to 17:00", ["24/7"]):
            with self.subTest(answer=answer), self.assertRaisesRegex(InstallationBlocked, "Answer 'workingHours'"):
                capture.working_hours(answer)

    def test_an_empty_answer_is_still_asked_for(self):
        self.answers["workingHours"] = ""
        result, text = self.run_tool()
        self.assertEqual(result, 1, text)
        for part in ("Answer 'workingHours'", "Working hours: not given yet"):
            self.assertIn(part, text)
        self.assertEqual(self.records(), {})
