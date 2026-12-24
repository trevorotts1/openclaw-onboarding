"""F37 daily reconciliation: sources plug in, unresolved data is traced downstream, and ad platform
claims are never added to CRM conversions or mixed across periods.

    cd 86-ultimate-funnel-ai && python3 -m unittest discover -s tests/F37 -p 'test_*.py' -v
"""
import copy
import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import PERIOD, Conflict, NoClient, Refusal  # noqa: E402
from ufa.core.contracts.stand_ins import Clock  # noqa: E402
from ufa.measurement.reconcile import Reconciler  # noqa: E402
from ufa.operations.scheduler import Scheduler  # noqa: E402

def usd(minor):
    return {"amount_minor": minor, "currency": "USD"}


def eur(minor):
    return {"amount_minor": minor, "currency": "EUR"}


def reading(total=42, spend=None, ids=(), read_at="2026-12-22T14:30:00Z", given_by_owner=False):
    """One valid `source_reading` shape, made fresh."""
    return {"read_at": read_at, "total": total, "spend": copy.deepcopy(spend), "ids": list(ids),
            "given_by_owner": given_by_owner}


class Scripted:
    """A source's read function: records each call and answers with what the test set."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, client_id, run_id, period):
        self.calls.append((client_id, run_id, copy.deepcopy(period)))
        answer = self.answer(client_id, run_id, period) if callable(self.answer) else self.answer
        return copy.deepcopy(answer)


def downstream_decision(reconciliation, verdict="recommend_b"):
    """The decision calculation (F44 stand-in) on the measurements just reconciled."""
    counts = contract_tests.shape("outcome_counts", assigned=700, by_kind={"registration": 70})
    found = stand_ins.DecisionsStandIn(verdict=verdict).decide(
        contract_tests.example("experiment"), counts, counts, reconciliation)
    return records.check("decision", found)


class TestReconcilerContract(contract_tests.CONTRACT_TESTS["reconciliation"], unittest.TestCase):
    """F37: the real module passes the same contract tests as F01's stand-in."""

    def make(self):
        return Reconciler()


class TestUnresolvedDataChain(unittest.TestCase):
    """F37-A1: unresolved data is traced through every downstream result and freezes the decision."""

    def setUp(self):
        self.reconciler = Reconciler(now=Clock())

    def test_a_missing_source_is_kept_unknown_and_freezes_the_decision(self):
        self.reconciler.register_source("forms", Scripted(reading(spend=usd(30000))))
        self.reconciler.register_source("meta", Scripted(None))
        found = records.check_shape("reconciliation", self.reconciler.reconcile("client-a", "run-a", PERIOD))
        rows = {row["name"]: row for row in found["sources"]}
        self.assertEqual(("missing", None, None, None, False),
                         (rows["meta"]["state"], rows["meta"]["read_at"], rows["meta"]["total"],
                          rows["meta"]["spend"], rows["meta"]["given_by_owner"]))
        self.assertEqual((42, usd(30000)), (rows["forms"]["total"], rows["forms"]["spend"]))
        self.assertFalse(found["trusted"])
        self.assertTrue(any(line.startswith("meta:") and "not reported" in line for line in found["gaps"]))
        decision = downstream_decision(found)
        self.assertEqual("repair", decision["verdict"])
        self.assertIsNone(decision["number_verdict"])

    def test_a_trusted_reconciliation_reaches_the_downstream_decision(self):
        self.reconciler.register_source("forms", Scripted(reading()))
        found = records.check_shape("reconciliation", self.reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertTrue(found["trusted"])
        self.assertEqual([], found["gaps"] + found["unmatched"] + found["corrections"])
        decision = downstream_decision(found)
        self.assertEqual("recommend_b", decision["verdict"])
        self.assertEqual("B", decision["number_verdict"]["winner"])

    def test_an_uncounted_total_stays_null_and_is_never_nought(self):
        self.reconciler.register_source("meta", Scripted(reading(total=None, spend=None, ids=[])))
        found = records.check_shape("reconciliation", self.reconciler.reconcile("client-a", "run-a", PERIOD))
        row = found["sources"][0]
        self.assertIsNone(row["total"])
        self.assertIsNone(row["spend"])
        self.assertNotEqual(0, row["total"])
        self.assertFalse(found["trusted"])
        self.assertIn("meta: not counted", found["gaps"])
        decision = downstream_decision(found, verdict="keep_a")
        self.assertEqual(("repair", None), (decision["verdict"], decision["number_verdict"]))

    def test_a_stale_import_is_shown_and_freezes_the_decision(self):
        self.reconciler.register_source("meta", Scripted(reading(read_at="2026-12-21T14:00:00Z")))
        found = records.check_shape("reconciliation", self.reconciler.reconcile("client-a", "run-a", PERIOD))
        row = found["sources"][0]
        self.assertEqual(("stale", "2026-12-21T14:00:00Z"), (row["state"], row["read_at"]))
        self.assertIn("meta: stale import, read at 2026-12-21T14:00:00Z", found["gaps"])
        self.assertFalse(found["trusted"])
        self.assertEqual("repair", downstream_decision(found)["verdict"])

        clock = Clock()
        reconciler = Reconciler(now=clock, stale_after=timedelta(hours=2))
        reconciler.register_source("meta", Scripted(reading()))
        self.assertTrue(reconciler.reconcile("client-a", "run-a", PERIOD)["trusted"])
        clock.forward(3 * 3600)
        later = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual("stale", later["sources"][0]["state"])
        self.assertFalse(later["trusted"])

    def test_a_read_that_fails_is_missing_not_zero(self):
        def down(client_id, run_id, period):
            raise RuntimeError("provider unreachable")

        self.reconciler.register_source("meta", down)
        found = records.check_shape("reconciliation", self.reconciler.reconcile("client-a", "run-a", PERIOD))
        row = found["sources"][0]
        self.assertEqual(("missing", None), (row["state"], row["total"]))
        self.assertIn("meta: could not be read (RuntimeError)", found["gaps"])
        self.assertFalse(found["trusted"])
        self.assertEqual("repair", downstream_decision(found)["verdict"])

    def test_a_claim_with_no_authoritative_source_is_unmatched_and_untrusted(self):
        self.reconciler.register_source("meta", Scripted(reading(total=3, ids=["claim-2", "claim-1"])), claims=True)
        found = records.check_shape("reconciliation", self.reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual(["claim-1", "claim-2"], found["unmatched"])
        self.assertTrue(any("meta: ids cannot be checked" in line for line in found["gaps"]))
        self.assertFalse(found["trusted"])
        self.assertEqual("repair", downstream_decision(found)["verdict"])

    def test_unmatched_ids_reach_every_result_and_freeze_the_decision(self):
        self.reconciler.register_source(
            "meta", Scripted(reading(total=3, ids=["claim-1", "claim-2", "submission-1"])), claims=True)
        self.reconciler.register_source(
            "convert_and_flow", Scripted(reading(total=2, ids=["submission-1", "submission-2"])), authoritative=True)
        found = records.check_shape("reconciliation", self.reconciler.reconcile("client-a", "run-a", PERIOD))
        rows = {row["name"]: row for row in found["sources"]}
        self.assertEqual({"meta": 3, "convert_and_flow": 2}, {name: row["total"] for name, row in rows.items()})
        self.assertEqual(["claim-1", "claim-2"], found["unmatched"])
        self.assertNotIn("submission-2", found["unmatched"])
        self.assertEqual([], found["gaps"], "unmatched ids are shown in their own field")
        self.assertFalse(found["trusted"])
        decision = downstream_decision(found)
        self.assertEqual(("repair", None), (decision["verdict"], decision["number_verdict"]))


class TestAdClaimsAndPeriods(unittest.TestCase):
    """F37-A2: ad platform claims are not added to CRM conversions or mixed across periods."""

    def test_ad_claims_are_never_added_to_crm_conversions(self):
        reconciler = Reconciler(now=Clock())
        reconciler.register_source(
            "meta", Scripted(reading(total=9, spend=usd(5000), ids=["claim-1", "claim-2", "submission-1"])), claims=True)
        reconciler.register_source(
            "convert_and_flow", Scripted(reading(total=2, ids=["submission-1", "submission-2"])), authoritative=True)
        found = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        rows = {row["name"]: row for row in found["sources"]}
        self.assertEqual({"meta": 9, "convert_and_flow": 2}, {name: row["total"] for name, row in rows.items()})
        self.assertEqual(["claim-1", "claim-2"], found["unmatched"])
        self.assertEqual(2, len(found["sources"]))
        self.assertNotIn("total", found)
        numbers = []

        def collect(value):
            if isinstance(value, dict):
                for item in value.values():
                    collect(item)
            elif isinstance(value, list):
                for item in value:
                    collect(item)
            elif isinstance(value, int) and not isinstance(value, bool):
                numbers.append(value)

        collect(found)
        self.assertNotIn(11, numbers, "claims and CRM conversions are never summed")
        self.assertFalse(found["trusted"])

    def test_a_plain_two_argument_source_is_checked_against_an_authority(self):
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", Scripted(reading(total=2, ids=["claim-1", "submission-1"])))
        reconciler.register_source("convert_and_flow", Scripted(reading(total=1, ids=["submission-1"])),
                                   authoritative=True)
        found = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual(["claim-1"], found["unmatched"])
        self.assertFalse(found["trusted"])

    def test_claim_changes_never_move_the_crm_total(self):
        claims = Scripted(reading(total=1, ids=["submission-1"]))
        crm = Scripted(reading(total=2, ids=["submission-1", "submission-2"]))
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", claims, claims=True)
        reconciler.register_source("convert_and_flow", crm, authoritative=True)
        first = reconciler.reconcile("client-a", "run-a", PERIOD)
        self.assertTrue(first["trusted"])
        self.assertEqual(2, {r["name"]: r["total"] for r in first["sources"]}["convert_and_flow"])
        claims.answer = reading(total=5, ids=["submission-1", "claim-9"])
        second = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual({"meta": 5, "convert_and_flow": 2}, {r["name"]: r["total"] for r in second["sources"]})
        self.assertEqual(["claim-9"], second["unmatched"])
        self.assertIn("meta: total corrected from 1 to 5", second["corrections"])
        self.assertFalse(second["trusted"])

    def test_authoritative_ids_come_from_the_outcome_ledger(self):
        ledger = stand_ins.OutcomesStandIn()
        line = contract_tests.example("assignment_outcome", event_at="2026-12-16T14:30:00Z",
                                      arrived_at="2026-12-16T14:30:00Z", assigned_at="2026-12-16T14:30:00Z")
        self.assertTrue(ledger.record(line))
        clock = Clock()

        def read_ledger(client_id, run_id, period):
            lines = ledger.lines(client_id, "location-a", run_id, period=period)
            if lines is None:
                return None
            return reading(total=len(lines), ids=[item["provider_key"] for item in lines if item["provider_key"]],
                           read_at=records.time_text(clock()))

        reconciler = Reconciler(now=clock)
        reconciler.register_source("convert_and_flow", read_ledger, authoritative=True)
        reconciler.register_source("meta", Scripted(reading(total=2, ids=["delivery-1", "delivery-99"])), claims=True)
        found = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual(["delivery-99"], found["unmatched"])
        self.assertEqual(1, {r["name"]: r["total"] for r in found["sources"]}["convert_and_flow"])
        self.assertFalse(found["trusted"])

    def test_readings_are_never_mixed_across_periods(self):
        first = PERIOD
        second = {"start": "2026-12-21T05:00:00Z", "end": "2026-12-28T05:00:00Z"}
        metas = {first["start"]: reading(total=10, ids=["m1"]), second["start"]: reading(total=40, ids=["m2"])}
        crms = {first["start"]: reading(total=10, ids=["m1"]), second["start"]: reading(total=40, ids=["m2"])}
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", lambda client_id, run_id, period: metas[period["start"]], claims=True)
        reconciler.register_source("convert_and_flow", lambda client_id, run_id, period: crms[period["start"]],
                                   authoritative=True)
        one = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", first))
        two = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", second))
        self.assertEqual((10, first), (one["sources"][0]["total"], one["period"]))
        self.assertEqual((40, second), (two["sources"][0]["total"], two["period"]))
        self.assertEqual([], one["corrections"] + two["corrections"])
        self.assertTrue(one["trusted"] and two["trusted"])

        metas[first["start"]] = reading(total=12, ids=["m1"])
        restated = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", first))
        self.assertEqual(12, restated["sources"][0]["total"])
        self.assertEqual(["meta: total corrected from 10 to 12"], restated["corrections"])
        again = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", second))
        self.assertEqual(40, again["sources"][0]["total"])
        self.assertEqual([], again["corrections"], "a restatement of one period never touches another")
        self.assertEqual(first, one["period"])

    def test_the_source_is_given_a_copy_of_the_period(self):
        seen = []

        def meddling(client_id, run_id, period):
            seen.append((client_id, run_id, dict(period)))
            period["start"] = "1999-01-01T00:00:00Z"
            period["extra"] = True
            return reading()

        reconciler = Reconciler(now=Clock())
        reconciler.register_source("forms", meddling)
        found = reconciler.reconcile("client-a", "run-a", PERIOD)
        self.assertEqual(PERIOD, found["period"])
        self.assertEqual([("client-a", "run-a", PERIOD)], seen)

    def test_spend_currencies_are_never_mixed(self):
        def build(meta_spend, crm_spend):
            reconciler = Reconciler(now=Clock())
            reconciler.register_source("meta", Scripted(reading(total=1, spend=meta_spend, ids=["m1"])), claims=True)
            reconciler.register_source("payments", Scripted(reading(total=1, spend=crm_spend, ids=["m1"])),
                                       authoritative=True)
            return records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))

        found = build(usd(5000), eur(4000))
        rows = {row["name"]: row for row in found["sources"]}
        self.assertEqual((usd(5000), eur(4000)), (rows["meta"]["spend"], rows["payments"]["spend"]))
        self.assertIn("currencies differ across sources: EUR, USD", found["gaps"])
        self.assertFalse(found["trusted"])
        self.assertEqual("repair", downstream_decision(found)["verdict"])

        same = build(usd(5000), usd(4000))
        self.assertEqual([], [line for line in same["gaps"] if "currencies differ" in line])
        self.assertTrue(same["trusted"])
        unknown = build(usd(5000), None)
        self.assertTrue(unknown["trusted"], "unknown spend is not a currency clash")

    def test_duplicate_ids_count_once_and_are_corrected(self):
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", Scripted(reading(total=2, ids=["claim-1", "claim-1"])), claims=True)
        reconciler.register_source("crm", Scripted(reading(total=1, ids=["claim-1"])), authoritative=True)
        found = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual([], found["unmatched"], "a repeated id is one id")
        self.assertIn("meta: listed claim-1 more than once; it counts once", found["corrections"])
        self.assertTrue(found["trusted"])

        lone = Reconciler(now=Clock())
        lone.register_source("meta", Scripted(reading(total=2, ids=["claim-1", "claim-1"])), claims=True)
        single = lone.reconcile("client-a", "run-a", PERIOD)
        self.assertEqual(["claim-1"], single["unmatched"], "listed twice but reported once")
        self.assertFalse(single["trusted"])


class TestCorrections(unittest.TestCase):
    """Restatements and stale or changing imports are shown, never hidden."""

    def test_a_restated_reading_is_shown_as_a_correction(self):
        source = Scripted(reading(total=42, spend=usd(30000), ids=["id-1", "id-2"]))
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", source)
        self.assertEqual([], reconciler.reconcile("client-a", "run-a", PERIOD)["corrections"])
        source.answer = reading(total=44, spend=usd(32000), ids=["id-1", "id-3"], given_by_owner=True)
        second = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual(44, second["sources"][0]["total"])
        self.assertTrue(second["sources"][0]["given_by_owner"])
        for wanted in ("meta: total corrected from 42 to 44",
                       "meta: spend corrected from USD 30000 minor to USD 32000 minor",
                       "meta: spend is now given by the owner",
                       "meta: ids not listed before: id-3",
                       "meta: ids no longer listed: id-2"):
            self.assertIn(wanted, second["corrections"])
        self.assertTrue(second["trusted"])

    def test_missing_then_reported_and_back_is_a_correction(self):
        source = Scripted(None)
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", source)
        self.assertEqual([], reconciler.reconcile("client-a", "run-a", PERIOD)["corrections"])
        source.answer = reading(total=5)
        second = reconciler.reconcile("client-a", "run-a", PERIOD)
        self.assertIn("meta: was missing at the last check and is now reported", second["corrections"])
        self.assertTrue(second["trusted"])
        source.answer = None
        third = reconciler.reconcile("client-a", "run-a", PERIOD)
        self.assertIn("meta: was reported at the last check and is now missing", third["corrections"])
        self.assertFalse(third["trusted"])

    def test_a_currency_change_for_the_same_period_makes_the_result_untrusted(self):
        source = Scripted(reading(total=5, spend=usd(100)))
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", source)
        self.assertTrue(reconciler.reconcile("client-a", "run-a", PERIOD)["trusted"])
        source.answer = reading(total=5, spend=eur(100))
        found = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        self.assertIn("meta: spend corrected from USD 100 minor to EUR 100 minor", found["corrections"])
        self.assertIn("meta: spend currency changed from USD to EUR for the same period", found["gaps"])
        self.assertFalse(found["trusted"])
        self.assertEqual("repair", downstream_decision(found)["verdict"])

    def test_histories_never_cross_clients_runs_or_periods(self):
        answers = {("client-a", "run-a"): reading(total=10), ("client-b", "run-a"): reading(total=20),
                   ("client-a", "run-b"): reading(total=30)}
        reconciler = Reconciler(now=Clock())
        reconciler.register_source("meta", lambda client_id, run_id, period: answers[(client_id, run_id)])
        for key in answers:
            first = reconciler.reconcile(key[0], key[1], PERIOD)
            self.assertEqual([], first["corrections"], key)
            self.assertEqual(answers[key]["total"], first["sources"][0]["total"], key)
        other_period = {"start": "2026-12-21T05:00:00Z", "end": "2026-12-28T05:00:00Z"}
        other = reconciler.reconcile("client-a", "run-a", other_period)
        self.assertEqual(10, other["sources"][0]["total"])
        self.assertEqual([], other["corrections"])


class TestCorrectionsAfterARestart(unittest.TestCase):
    """Each scheduled check is a new process, so the earlier reading comes from the day the scheduler stored."""

    def setUp(self):
        self.clock = Clock()
        self.store = stand_ins.StoreStandIn(now=self.clock)
        self.store.put("campaign", contract_tests.example("campaign"))
        self.store.put("binding", contract_tests.example("binding"))

    @staticmethod
    def started(store, **answers):
        """A reconciler as a new process has it: it remembers nothing itself."""
        reconciler = Reconciler(store=store)
        for name, answer in answers.items():
            reconciler.register_source(name, Scripted(answer))
        return reconciler

    def store_a_day(self, **answers):
        """Reconcile one day and store it with the scheduler's own tick. Returns the day's period."""
        scheduler = Scheduler(host=None, store=self.store, recovery=None, reconciliation=self.started(self.store, **answers),
                              reports=None, approvals=None, report_delivery=None, now=self.clock)
        scheduler.configure("client-a", opt_outs=["health_check", "weekly_report"])
        self.clock.forward(24 * 3600)
        scheduler.tick("client-a")
        (kept,) = self.store.find("client-a", "daily_reconciliation")
        self.assertEqual([], kept["body"]["corrections"])
        return kept["body"]["period"]

    def test_a_late_correction_is_seen_after_a_restart(self):
        forms = reading(total=7, ids=["id-1"])
        period = self.store_a_day(forms=forms, meta=reading(total=42, spend=usd(30000), ids=["id-2"]))
        restarted = self.started(self.store, forms=forms, meta=reading(total=44, spend=usd(30000), ids=["id-2"]))
        self.assertEqual(["meta: total corrected from 42 to 44"],
                         restarted.reconcile("client-a", "run-a", period)["corrections"])
        self.assertEqual([], restarted.reconcile("client-a", "run-a", period)["corrections"],
                         "its own later reading comes before the stored one")

    def test_a_source_that_was_missing_in_the_stored_day_and_a_new_one(self):
        period = self.store_a_day(meta=None)
        restarted = self.started(self.store, meta=reading(total=5), forms=reading(total=7))
        self.assertEqual(["meta: was missing at the last check and is now reported"],
                         restarted.reconcile("client-a", "run-a", period)["corrections"])

    def test_only_the_same_clients_run_and_period_is_read_and_no_store_reads_nothing(self):
        period = self.store_a_day(meta=reading(total=42))
        for store, client_id, run_id, asked in ((self.store, "client-b", "run-a", period), (self.store, "client-a", "run-b", period),
                                                (self.store, "client-a", "run-a", PERIOD), (None, "client-a", "run-a", period)):
            found = self.started(store, meta=reading(total=44)).reconcile(client_id, run_id, asked)
            self.assertEqual([], found["corrections"], (client_id, run_id, asked))


class TestInputChecks(unittest.TestCase):
    """Bad names, periods, clients and readings are refused with nothing kept."""

    def test_a_source_is_registered_once_and_must_be_named(self):
        reconciler = Reconciler()
        reconciler.register_source("meta", lambda *_: None)
        with self.assertRaises(Conflict):
            reconciler.register_source("meta", lambda *_: None)
        for bad in ("", "has space", "x" * 130, None):
            with self.assertRaises(Refusal, msg=repr(bad)):
                reconciler.register_source(bad, lambda *_: None)
        with self.assertRaises(Refusal):
            reconciler.register_source("new", "not callable")
        with self.assertRaises(Refusal):
            reconciler.register_source("both", lambda *_: None, authoritative=True, claims=True)
        with self.assertRaises(Refusal):
            Reconciler(stale_after=timedelta(0))

    def test_the_period_the_run_and_the_client_are_checked(self):
        reconciler = Reconciler()
        reconciler.register_source("forms", lambda *_: reading())
        for blank in ("", None, "   "):
            with self.assertRaises(NoClient):
                reconciler.reconcile(blank, "run-a", PERIOD)
        with self.assertRaises(Refusal):
            reconciler.reconcile("client a", "run-a", PERIOD)
        with self.assertRaises(Refusal):
            reconciler.reconcile("client-a", "run a", PERIOD)
        bad_periods = [
            {"start": PERIOD["start"]},
            {**PERIOD, "extra": 1},
            {"start": PERIOD["end"], "end": PERIOD["start"]},
            {"start": PERIOD["start"], "end": PERIOD["start"]},
            {"start": "2026-12-14", "end": PERIOD["end"]},
            None,
        ]
        for period in bad_periods:
            with self.assertRaises(Refusal, msg=repr(period)):
                reconciler.reconcile("client-a", "run-a", period)

    def test_a_reading_that_breaks_its_shape_is_refused(self):
        reconciler = Reconciler()
        reconciler.register_source("meta", lambda *_: {"read_at": "2026-12-22T14:30:00Z"})
        with self.assertRaises(records.ContractError):
            reconciler.reconcile("client-a", "run-a", PERIOD)


class TestNotConnected(unittest.TestCase):
    """A source with no live reader yet is reported as not connected: no total, no verdict, never nought."""

    def test_a_source_that_is_not_connected_says_so_and_gives_no_total_verdict_or_match(self):
        from ufa.measurement.reconcile.reconciler import NotConnected

        def no_reader(client_id, run_id, period):
            raise NotConnected("convert_and_flow is not connected")

        reconciler = Reconciler(now=Clock())
        reconciler.register_source("convert_and_flow", no_reader, authoritative=True)
        reconciler.register_source("meta", Scripted(reading(total=2, ids=["claim-1", "claim-2"])), claims=True)
        found = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        row = {r["name"]: r for r in found["sources"]}["convert_and_flow"]
        self.assertEqual(("missing", None, None, None), (row["state"], row["read_at"], row["total"], row["spend"]))
        self.assertIn("convert_and_flow: not connected", found["gaps"])
        self.assertNotIn("could not be read", " ".join(found["gaps"]))
        self.assertEqual(["claim-1", "claim-2"], found["unmatched"])
        self.assertIn("meta: ids cannot be checked, no authoritative reading for this period", found["gaps"])
        self.assertFalse(found["trusted"])
        decision = downstream_decision(found)
        self.assertEqual(("repair", None), (decision["verdict"], decision["number_verdict"]))


if __name__ == "__main__":
    unittest.main()
