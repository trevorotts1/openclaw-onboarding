"""F50FU1: the daily import re-reconciles the six stored days before the day it imports."""
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f50_fixtures as fx  # noqa: E402
from f50_fixtures import CLIENT, RUN  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.measurement.reconcile import Reconciler  # noqa: E402

HEALTH, IMPORT, REPORT = ("health_check", "daily_import", "weekly_report")
NEW_YORK = "America/New_York"


def ny_day(day):
    """The New York local day period for a December date (EST, UTC minus five hours)."""
    return {"start": f"{day.isoformat()}T05:00:00Z", "end": f"{(day + timedelta(days=1)).isoformat()}T05:00:00Z"}


class RestartCase(unittest.TestCase):
    def world(self, at=fx.utc(2026, 12, 22, 14, 30)):
        return fx.World(self, opt_outs=[HEALTH, REPORT], at=at, zone=NEW_YORK)

    @staticmethod
    def restart(world, totals):
        """A new process's reconciler, built with the engine's store (as reports/F37FU1.md says)."""
        reconciler, world.calls = Reconciler(now=world.clock, store=world.store), []

        def read(client_id, run_id, period):
            world.calls.append((client_id, run_id, dict(period)))
            return {"read_at": records.time_text(world.clock()), "total": totals[period["start"]],
                    "spend": None, "ids": [], "given_by_owner": False}
        reconciler.register_source("meta", read)
        world.reconciliation = reconciler
        world.scheduler = world.worker()
        return reconciler

    def seed_day(self, world, day, total):
        campaign = world.store.get(CLIENT, "campaign", RUN)
        body = records.check_shape("reconciliation", {
            "period": ny_day(day),
            "sources": [{"name": "meta", "state": "fresh", "read_at": "2026-12-22T14:30:00Z",
                         "total": total, "spend": None, "given_by_owner": False}],
            "gaps": [], "unmatched": [], "corrections": [], "trusted": True})
        return world.store.put("daily_reconciliation", records.new(
            "stored_record", **{key: campaign[key] for key in records.SCOPE}, kind="daily_reconciliation",
            record_id=f"{day.isoformat()}:{RUN}", revision=1, body=body))


class TestRereconcileTheLastSevenDays(RestartCase):
    def test_a_late_correction_for_an_earlier_day_is_named_on_the_next_days_tick(self):
        world = self.world()
        day_one, day_two = ny_day(date(2026, 12, 22)), ny_day(date(2026, 12, 23))
        totals = {day_one["start"]: 42, day_two["start"]: 10}
        self.restart(world, totals)
        world.tick(2026, 12, 23, 12)
        stored = world.store.get(CLIENT, "daily_reconciliation", "2026-12-22:run-a")
        self.assertEqual((1, 42, []), (stored["revision"], stored["body"]["sources"][0]["total"],
                                      stored["body"]["corrections"]))
        totals[day_one["start"]] = 44  # the source restates the earlier day's count
        self.restart(world, totals)
        summary = world.tick(2026, 12, 24, 12)
        self.assertIn("daily_import run-a 2026-12-22: correction: meta: total corrected from 42 to 44", summary["ran"])
        updated = world.store.get(CLIENT, "daily_reconciliation", "2026-12-22:run-a")
        self.assertEqual((2, 44, ["meta: total corrected from 42 to 44"]),
                         (updated["revision"], updated["body"]["sources"][0]["total"], updated["body"]["corrections"]))
        today = world.store.get(CLIENT, "daily_reconciliation", "2026-12-23:run-a")
        self.assertIn("daily_import run-a 2026-12-23: trusted, 0 gaps, 0 unmatched.", summary["ran"])
        self.assertEqual((1, 10, []), (today["revision"], today["body"]["sources"][0]["total"], today["body"]["corrections"]))

    def test_an_unchanged_earlier_day_gets_no_new_write_and_no_correction(self):
        world = self.world()
        totals = {ny_day(date(2026, 12, 22))["start"]: 42, ny_day(date(2026, 12, 23))["start"]: 10}
        self.restart(world, totals)
        world.tick(2026, 12, 23, 12)
        before = world.store.get(CLIENT, "daily_reconciliation", "2026-12-22:run-a")
        self.restart(world, totals)
        summary = world.tick(2026, 12, 24, 12)
        after = world.store.get(CLIENT, "daily_reconciliation", "2026-12-22:run-a")
        self.assertEqual(before, after)
        self.assertEqual(1, len(world.store._state["records"][(CLIENT, "daily_reconciliation", "2026-12-22:run-a")]))
        self.assertEqual([], after["body"]["corrections"])
        self.assertNotIn("corrected", " ".join(summary["ran"]))
        self.assertFalse(any("2026-12-22" in line for line in summary["ran"]))

    def test_six_days_before_are_reread_and_days_older_than_seven_are_not(self):
        world = self.world(at=fx.utc(2026, 12, 23, 14, 30))
        seeded = [date(2026, 12, 15) + timedelta(days=n) for n in range(8)]  # Dec 15 to Dec 22
        totals = {ny_day(day)["start"]: 42 for day in seeded}
        for day in seeded:
            self.seed_day(world, day, 42)
        for day in seeded:
            totals[ny_day(day)["start"]] = 44
        day_new = date(2026, 12, 23)
        totals[ny_day(day_new)["start"]] = 10
        self.restart(world, totals)
        summary = world.tick(2026, 12, 24, 12)  # imports Dec 23; six before are Dec 17 to Dec 22
        called = sorted(call[2]["start"] for call in world.calls)
        wanted = [ny_day(date(2026, 12, 17) + timedelta(days=n))["start"] for n in range(7)]
        self.assertEqual(wanted, called)
        for day in seeded[2:]:  # Dec 17 to Dec 22
            kept = world.store.get(CLIENT, "daily_reconciliation", f"{day.isoformat()}:run-a")
            self.assertEqual((2, 44, ["meta: total corrected from 42 to 44"]),
                             (kept["revision"], kept["body"]["sources"][0]["total"], kept["body"]["corrections"]), day)
        for day in seeded[:2]:  # Dec 15 and Dec 16 are older than seven days and never re-read
            kept = world.store.get(CLIENT, "daily_reconciliation", f"{day.isoformat()}:run-a")
            self.assertEqual((1, 42, []),
                             (kept["revision"], kept["body"]["sources"][0]["total"], kept["body"]["corrections"]), day)
            self.assertFalse(any(day.isoformat() in line for line in summary["ran"]), day)
        self.assertEqual(1, world.store.get(CLIENT, "daily_reconciliation", "2026-12-23:run-a")["revision"])

    def test_missing_or_unreadable_stored_days_are_skipped_in_plain_words_and_never_fail_the_import(self):
        world = self.world(at=fx.utc(2026, 12, 23, 14, 30))
        campaign = world.store.get(CLIENT, "campaign", RUN)
        world.store.put("daily_reconciliation", records.new(
            "stored_record", **{key: campaign[key] for key in records.SCOPE}, kind="daily_reconciliation",
            record_id="2026-12-22:run-a", revision=1, body={"not": "a reconciliation"}))
        totals = {ny_day(date(2026, 12, 23))["start"]: 10}
        self.restart(world, totals)
        summary = world.tick(2026, 12, 24, 12)
        lines = summary["ran"]
        self.assertTrue(any("2026-12-22" in line and "skipped" in line and "could not be read" in line for line in lines), lines)
        self.assertTrue(any("2026-12-21" in line and "skipped" in line and "no stored day" in line for line in lines), lines)
        self.assertEqual("ok", world.body["jobs"][IMPORT]["last_result"])
        self.assertFalse(any("failed" in line for line in lines))
        today = world.store.get(CLIENT, "daily_reconciliation", "2026-12-23:run-a")
        self.assertEqual((1, 10), (today["revision"], today["body"]["sources"][0]["total"]))
        self.assertEqual({"not": "a reconciliation"},
                         world.store.get(CLIENT, "daily_reconciliation", "2026-12-22:run-a")["body"])


if __name__ == "__main__":
    unittest.main()
