"""F48-A1: worked arithmetic, zero outcomes, missing baseline, stale totals, delayed records and corrections."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import CLIENT, NY, business, campaign, figure, make_composer, reconciliation, source, temp_folder, utc

from ufa.core.contracts import records, stand_ins
from ufa.core.contracts.interfaces import NoClient, Refusal

WEEK = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}
PREV = {"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"}
SETTLED = "2026-12-22T14:30:00Z"
RUN_AT = "2026-12-21T14:00:00Z"
NOW_FIGURES = dict(spend=42000, registrations=42, assigned=700, attended=28, net=20000)
BEFORE_FIGURES = dict(spend=30000, registrations=30, assigned=600, attended=18, net=15000)
ADVICE = "I recommend: Shorten the form by one field."


def two_weeks(now=NOW_FIGURES, before=BEFORE_FIGURES):
    def figures(client_id, run_id, period):
        chosen = now if period == WEEK else before if period == PREV else None
        return business(**chosen) if chosen else None
    return figures


class ComposeCase(unittest.TestCase):
    def build(self, *, at=SETTLED, **more):
        self.now = stand_ins.Clock(utc(at))
        more.setdefault("figures", two_weeks())
        self.composer, self.store, self.host = make_composer(temp_folder(self), now=self.now, **more)
        return self.composer

    def said(self, **more):
        return self.build(**more).scheduled_summary(CLIENT, as_of=RUN_AT)["message"]

    def by_name(self, report):
        return {item["name"]: item for item in report["metrics"]}


class TestWorkedReport(ComposeCase):
    def test_the_worked_report_reads_in_dollars_from_figures_kept_in_cents(self):
        message = self.said()
        for line in ("Last week (2026-12-14 to 2026-12-20, America/New_York):",
                     "$420 spend, up from $300 ($120).",
                     "42 registrations (out of 700), up from 30 (12).",
                     "66.7% show rate (28 of 42), up from 60% (6.7 points).",
                     "$200 recorded net sales, up from $150 ($50).",
                     "$0.48 back per ad dollar so far, down from $0.50 ($0.02).",
                     "$10 per registration, unchanged from $10.",
                     "$15 per person who attended, down from $16.67 ($1.67).",
                     ADVICE):
            self.assertIn(line, message)
        self.assertNotIn("42000", message)

    def test_the_stored_report_keeps_cents_counts_and_denominators(self):
        report = records.check("report", self.build().compose(CLIENT, WEEK))
        found = self.by_name(report)
        self.assertEqual((42000, "USD"), (found["spend"]["value"], found["spend"]["currency"]))
        self.assertEqual((1000, 42000, 42), tuple(found["cost_per_registration"][k] for k in ("value", "count", "denominator")))
        self.assertEqual((1500, 42000, 28), tuple(found["cost_per_attendee"][k] for k in ("value", "count", "denominator")))
        self.assertEqual((WEEK, SETTLED, NY, [], "Shorten the form by one field."),
                         tuple(report[k] for k in ("period", "cutoff", "timezone", "missing_counts", "action")))

    def test_the_detail_view_shows_periods_sources_and_unmatched_records(self):
        report = self.build(reconciliation_fn=lambda c, r, p: reconciliation(
            p, sources=[source("meta", spend={"amount_minor": 42000, "currency": "USD"})], unmatched=["line-9"])).compose(CLIENT, WEEK)
        detail = self.host.fetch_file(CLIENT, "run-a", report["text_file"]).decode("utf-8")
        for text in ("2026-12-14T05:00:00Z to 2026-12-21T05:00:00Z", "Comparison period: 2026-12-07T05:00:00Z", f"Cutoff: {SETTLED}",
                     "<td>$420</td>", "<td>up from $300 ($120)</td>", "meta fresh", "unmatched 1", "results with no known source",
                     "Next scheduled run: 2026-12-28T14:00:00Z"):
            self.assertIn(text, detail)

    def test_spend_the_owner_gave_is_said_wherever_it_is_used(self):
        message = self.said(figures=two_weeks(now={**NOW_FIGURES, "given_by_owner": True}))
        for line in ("$420 spend (spend given by the owner)", "$10 per registration (spend given by the owner)",
                     "back per ad dollar so far (spend given by the owner)"):
            self.assertIn(line, message)

    def test_no_currency_is_made_up_and_a_yen_has_no_cents(self):
        plain = self.said(access=None, timezone=NY, figures=lambda c, r, p: [figure("spend", 42000)])
        self.assertIn("420 spend", plain)
        self.assertNotIn("$", plain)
        self.assertIn("JPY 42000 spend", self.said(figures=lambda c, r, p: [figure("spend", 42000, currency="JPY")]))


class TestZeroUnknownAndMissing(ComposeCase):
    def test_zero_outcomes_are_nought_known_and_never_divided(self):
        message = self.said(figures=two_weeks(now=dict(spend=30000, registrations=0, assigned=500, net=0)))
        report = self.store.find(CLIENT, "report")[0]
        self.assertIn("0 registrations (out of 500), down from 30 (30).", message)
        self.assertIn("Per registration: no confirmed results yet.", message)
        self.assertEqual([], report["missing_counts"], "nought is a known total, not a missing one")
        self.assertIn(ADVICE, message)

    def test_unknown_attendance_is_not_nobody(self):
        message = self.said(figures=two_weeks(now={**NOW_FIGURES, "unknown_attendance": True}))
        report = self.store.find(CLIENT, "report")[0]
        self.assertNotIn("cost_per_attendee", self.by_name(report))
        self.assertIn("show rate: not counted: attendance is unknown", report["missing_counts"])
        self.assertIn("Recommendation withheld", message)
        self.assertNotIn("I recommend", message)

    def test_unknown_spend_is_never_nought_and_replaces_the_conclusion(self):
        message = self.said(figures=two_weeks(now={**NOW_FIGURES, "spend": None}))
        self.assertIn("Spend: spend unknown.", message)
        self.assertIn("Per registration: spend unknown.", message)
        self.assertIn("Recommendation withheld", message)
        self.assertNotIn("$0", message)

    def test_a_missing_baseline_is_named(self):
        self.assertIn("42 registrations (out of 700), no baseline to compare.", self.said(figures=two_weeks(before=None)))

    def test_with_no_recommendation_it_says_so(self):
        self.assertIn("There is no recommendation yet.", self.said(recommendation_fn=lambda *a, **k: None))
        self.assertIsNone(self.store.find(CLIENT, "report")[0]["action"])

    def test_stale_missing_and_untrusted_sources_replace_the_conclusion(self):
        for more, why in ((dict(sources=[source("meta", state="stale")]), "source meta is stale"),
                          (dict(sources=[source("meta", state="missing", read_at=None, total=None)], gaps=["meta: not counted"]), "source meta is missing"),
                          (dict(sources=[source("meta")], trusted=False), "is not trusted"), (dict(sources=[]), "no source reported")):
            message = self.said(reconciliation_fn=lambda c, r, p, more=more: reconciliation(p, **more))
            self.assertIn(why, message)
            self.assertNotIn("I recommend", message)


class TestSnapshots(ComposeCase):
    def test_asking_again_returns_the_snapshot_though_every_source_was_read_again(self):
        def read_again(client_id, run_id, period):
            return reconciliation(period, sources=[source("meta", read_at=records.time_text(self.now()))])
        shown = dict(NOW_FIGURES)
        composer = self.build(figures=two_weeks(now=shown), reconciliation_fn=read_again)
        first = composer.compose(CLIENT, WEEK)
        self.now.forward(3600)
        shown.update(registrations=43)
        self.assertEqual(first, composer.compose(CLIENT, WEEK))
        self.assertEqual([first], self.store.find(CLIENT, "report"))

    def test_a_delivery_status_written_later_does_not_disturb_it(self):
        first = self.build().compose(CLIENT, WEEK)
        sent = self.store.put("report", {**first, "revision": 2, "provider_status": "sent"})
        self.assertEqual(sent, self.composer.compose(CLIENT, WEEK))

    def test_a_report_taken_before_late_records_could_arrive_is_corrected_by_itself_once(self):
        shown = dict(NOW_FIGURES, registrations=40)
        composer = self.build(at="2026-12-21T06:00:00Z", figures=two_weeks(now=shown))
        early = composer.compose(CLIENT, WEEK)
        self.assertIn("records may still arrive", early["action"])
        self.assertEqual(early, composer.compose(CLIENT, WEEK))
        self.now.time = utc(RUN_AT)
        shown.update(registrations=42)
        message = composer.scheduled_summary(CLIENT)["message"]
        self.assertIn("42 registrations", message)
        self.assertIn(ADVICE, message)
        late = composer.compose(CLIENT, WEEK)
        self.assertEqual((early["report_id"], 42), (late["corrects_report_id"], self.by_name(late)["registrations"]["value"]))
        self.assertNotEqual(early["delivery_key"], late["delivery_key"])
        self.assertEqual(early, self.store.get(CLIENT, "report", early["report_id"]), "the first one is never rewritten")
        self.assertEqual(2, len(self.store.find(CLIENT, "report")))
        self.assertIn(b"Correction to report " + early["report_id"].encode(), self.host.fetch_file(CLIENT, "run-a", late["text_file"]))

    def test_a_later_change_goes_out_only_as_a_correction_that_names_it(self):
        shown = dict(NOW_FIGURES)
        first = self.build(figures=two_weeks(now=shown)).compose(CLIENT, WEEK)
        shown.update(net=30000)
        corrected = self.composer.compose(CLIENT, WEEK, corrects_report_id=first["report_id"])
        self.assertEqual((first["report_id"], 30000), (corrected["corrects_report_id"], self.by_name(corrected)["net_sales"]["value"]))
        self.assertEqual(corrected, self.composer.compose(CLIENT, WEEK), "the correction is now the one in force")
        for period, named in ((WEEK, "report-made-up"), (PREV, first["report_id"])):
            with self.assertRaises(Refusal):
                self.composer.compose(CLIENT, period, corrects_report_id=named)

    def test_the_baseline_is_the_stored_report_of_the_period_before(self):
        before = dict(BEFORE_FIGURES)
        composer = self.build(figures=two_weeks(before=before))
        composer.compose(CLIENT, PREV)
        before.update(registrations=99)
        self.assertIn("up from 30 (12)", composer.scheduled_summary(CLIENT, as_of=RUN_AT)["message"])

    def test_no_client_a_wrong_period_and_a_broken_figure_write_nothing(self):
        composer = self.build(campaigns=[campaign(), campaign(client_id="client-b", run_id="run-b")])
        for blank in ("", None):
            with self.assertRaises(NoClient):
                composer.compose(blank, WEEK)
        with self.assertRaises(Refusal):
            composer.compose(CLIENT, {"start": WEEK["end"], "end": WEEK["start"]})
        self.assertIsNone(composer.compose("client-b", WEEK))
        with self.assertRaises(records.ContractError):
            self.build(figures=lambda c, r, p: [{"name": "registrations"}]).compose(CLIENT, WEEK)
        self.assertEqual([], self.store.find(CLIENT, "report"))


if __name__ == "__main__":
    unittest.main()
