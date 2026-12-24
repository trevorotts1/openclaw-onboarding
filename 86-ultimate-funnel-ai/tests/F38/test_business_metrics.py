"""F38-A1, F38-A2, F38-A3: business metrics.

F38-A1  divide-by-zero, missing join, duplicate order, partial refund, non-comparable date windows
        and shared spend across A and B are each handled and tested.
F38-A2  every figure states its count and denominator.
F38-A3  spend is read from a proven source or given by the owner and labelled so with its date and
        period; with neither, cost figures read "spend unknown" and never zero.
"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable, Refusal  # noqa: E402
from ufa.measurement.metrics import BusinessMetrics  # noqa: E402

example = contract_tests.example
shape = contract_tests.shape

# One fixed week: start included, end not included.
P = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-22T05:00:00Z"}
OTHER = {"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"}
T_ASSIGN = "2026-12-15T10:00:00Z"
T_OUT = "2026-12-18T12:00:00Z"
AFTER = "2026-12-23T01:00:00Z"
NOW_OPEN = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)       # 7-day window closes 2026-12-29T05:00:00Z
NOW_CLOSED = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)

REQUIRED_NAMES = {"registrations", "qualified_bookings", "show_rate", "cost_per_verified_outcome",
                  "net_sales", "return_on_ad_spend"}
ALL_NAMES = REQUIRED_NAMES | {"spend", "cohort_verified_outcomes", "unattributed_outcomes"}


def money(minor, currency="USD"):
    return {"amount_minor": minor, "currency": currency}


def line(number=1, **changes):
    base = {"record_id": f"line-{number}", "provider_key": f"delivery-{number}", "outcome_key": f"result-{number}",
            "unit_id": f"visit-{number}", "assigned_at": T_ASSIGN, "arm": "A", "experiment_id": "experiment-1",
            "page_key": "solo", "event_at": T_OUT, "arrived_at": T_OUT, "outcome_kind": "registration",
            "status": "confirmed", "record_type": "outcome", "environment": "live", "value": None}
    base.update(changes)
    return example("assignment_outcome", **base)


def assignment(number=1, **changes):
    at = changes.pop("assigned_at", T_ASSIGN)
    defaults = {"record_type": "assignment", "outcome_key": None, "outcome_kind": None, "status": "received",
                "assigned_at": at, "event_at": at, "arrived_at": changes.pop("arrived_at", at)}
    defaults.update(changes)
    return line(number, **defaults)


def outcome(number=1, **changes):
    """An outcome that joins the experiment assignment of its unit (visit-1 by default)."""
    defaults = {"unit_id": "visit-1"}
    defaults.update(changes)
    return line(number, **defaults)


def plain(number=1, **changes):
    """A run-level outcome with no experiment: joined by its page alone."""
    defaults = {"experiment_id": None, "arm": None, "assigned_at": None}
    defaults.update(changes)
    return line(number, **defaults)


class FixedReconciliation:
    """A reconciliation that returns one fixed answer, to test another window or an untrusted result."""

    def __init__(self, value):
        self.value = value

    def reconcile(self, client_id, run_id, period):
        return self.value


def reading(minor, currency="USD", *, read_at="2026-12-22T14:30:00Z", total=42, owner=False):
    return shape("source_reading", read_at=read_at, total=total, spend=money(minor, currency), ids=[],
                 given_by_owner=owner)


def spending(minor, currency="USD", *, read_at="2026-12-22T14:30:00Z", name="meta", owner=False, total=42):
    recon = stand_ins.ReconciliationStandIn()
    recon.register_source(name, lambda client_id, run_id, period: reading(
        minor, currency, read_at=read_at, total=total, owner=owner))
    return recon


def checked(found):
    assert found is not None, "expected figures"
    names = [item["name"] for item in found]
    assert len(names) == len(set(names)), names
    for item in found:
        records.check_shape("figure", item)
    return {item["name"]: item for item in found}


def show(ledger, recon=None, *, client="client-a", run="run-a", period=P, now=NOW_OPEN, store=None,
         location_id="location-a"):
    module = BusinessMetrics(ledger, recon if recon is not None else stand_ins.ReconciliationStandIn(),
                             store=store, location_id=location_id, now=now)
    found = module.figures(client, run, period)
    return None if found is None else checked(found), module


def with_store(ledger, *, now=NOW_OPEN):
    store = stand_ins.StoreStandIn(now=now)
    store.put("campaign", example("campaign"))
    module = BusinessMetrics(ledger, stand_ins.ReconciliationStandIn(), store=store, now=now)
    return module, store


# ---- F38-A1: inspect the six hazards -----------------------------------------------------------------
class TestF38A1DivideByZero(unittest.TestCase):
    def test_zero_assignments_and_zero_verified_outcomes_never_divide(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(assignment(2))
        found, _ = show(ledger, spending(20000))
        self.assertIsNone(found["show_rate"]["value"])
        self.assertEqual((0, 0), (found["show_rate"]["count"], found["show_rate"]["denominator"]))
        self.assertIn("divide by zero avoided", found["show_rate"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])
        self.assertEqual((20000, 0), (found["cost_per_verified_outcome"]["count"], found["cost_per_verified_outcome"]["denominator"]))
        self.assertIn("No confirmed results yet.", found["cost_per_verified_outcome"]["note"])
        self.assertIn("divide by zero avoided", found["cost_per_verified_outcome"]["note"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])
        self.assertIn("No confirmed results yet.", found["return_on_ad_spend"]["note"])

    def test_no_bookings_and_unknown_attendance_are_not_counted_as_no_show(self):
        empty = stand_ins.OutcomesStandIn()
        empty.record(assignment(1))
        no_booking, _ = show(empty)
        self.assertIsNone(no_booking["show_rate"]["value"])
        self.assertEqual(0, no_booking["show_rate"]["denominator"])
        self.assertIn("divide by zero avoided", no_booking["show_rate"]["note"])

        unknown = stand_ins.OutcomesStandIn()
        unknown.record(assignment(1))
        unknown.record(outcome(2, outcome_kind="booking", outcome_key="booking-1"))
        found, _ = show(unknown)
        self.assertIsNone(found["show_rate"]["value"], "unknown attendance is never shown as 0%")
        self.assertEqual((0, 1), (found["show_rate"]["count"], found["show_rate"]["denominator"]))
        self.assertIn("attendance is unknown for all 1 qualified bookings", found["show_rate"]["note"])
        self.assertIn("missing attendance status: 1 qualified bookings", found["show_rate"]["note"])

    def test_zero_spend_roas_is_not_counted_but_a_proven_zero_spend_is_zero(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(outcome(2, outcome_key="reg-1"))
        found, _ = show(ledger, spending(0))
        self.assertEqual(0, found["spend"]["value"])
        self.assertIsInstance(found["spend"]["value"], int)
        self.assertIn("proven read", found["spend"]["source"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])
        self.assertEqual((0, 0), (found["return_on_ad_spend"]["count"], found["return_on_ad_spend"]["denominator"]))
        self.assertIn("spend is zero", found["return_on_ad_spend"]["note"])

    def test_bad_period_is_refused(self):
        module = BusinessMetrics(stand_ins.OutcomesStandIn(), stand_ins.ReconciliationStandIn(), location_id="location-a")
        for bad in ({"start": P["end"], "end": P["start"]}, {"start": P["start"]}, {"start": "2026-12-14", "end": P["end"]},
                    {"start": P["start"], "end": P["end"], "extra": 1}, None):
            with self.assertRaises(records.ContractError, msg=bad):
                module.figures("client-a", "run-a", bad)


class TestF38A1MissingJoin(unittest.TestCase):
    def test_outcome_with_no_page_is_unattributed_and_kept_visible(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, page_key=None, outcome_key="reg-unlinked"))
        found, _ = show(ledger)
        self.assertEqual("missing join", found["unattributed_outcomes"]["note"].split(":")[0])
        self.assertEqual((1, 1), (found["unattributed_outcomes"]["count"], found["unattributed_outcomes"]["denominator"]))
        self.assertIn("kinds: registration", found["unattributed_outcomes"]["note"])
        self.assertIn("excluded from cost and return on ad spend", found["unattributed_outcomes"]["note"])
        self.assertIn("unattributed outcomes kept visible: 1", found["registrations"]["note"])
        self.assertEqual(0, found["cost_per_verified_outcome"]["denominator"])

    def test_outcome_without_matching_assignment_is_unattributed(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1, unit_id="visit-1"))
        ledger.record(outcome(2, unit_id="visit-left", outcome_key="reg-left"))
        ledger.record(outcome(3, unit_id="visit-1", outcome_key="reg-joined"))
        found, _ = show(ledger)
        self.assertEqual((1, 2), (found["unattributed_outcomes"]["count"], found["unattributed_outcomes"]["denominator"]))
        self.assertEqual(1, found["cost_per_verified_outcome"]["denominator"])

    def test_unattributed_sales_feed_neither_net_sales_nor_roas(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, page_key=None, outcome_kind="sale", outcome_key="order-unlinked", value=money(5000)))
        found, _ = show(ledger, spending(20000))
        self.assertEqual((0, 0), (found["net_sales"]["value"], found["net_sales"]["count"]))
        self.assertIn("unattributed sales kept visible: 1", found["net_sales"]["note"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])
        self.assertIn("No confirmed results yet.", found["return_on_ad_spend"]["note"])
        self.assertIn("unattributed outcomes kept separate", found["cost_per_verified_outcome"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])


class TestF38A1DuplicateOrder(unittest.TestCase):
    def test_duplicate_order_recorded_once(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="sale", outcome_key="order-1", value=money(10000)))
        again = plain(3, outcome_kind="sale", outcome_key="order-1", value=money(10000))
        self.assertFalse(ledger.record(again), "the same business result is held once")
        found, _ = show(ledger, spending(20000))
        self.assertEqual((10000, 1), (found["net_sales"]["value"], found["net_sales"]["count"]))
        self.assertEqual(20000.0, found["cost_per_verified_outcome"]["value"])
        self.assertEqual(0.5, found["return_on_ad_spend"]["value"])

    def test_metrics_dedupe_repeated_business_result_and_record_id_given_directly(self):
        module = BusinessMetrics(stand_ins.OutcomesStandIn(), spending(20000), location_id="location-a", now=NOW_OPEN)
        sale = plain(2, outcome_kind="sale", outcome_key="order-1", value=money(10000))
        same_order_other_envelope = plain(3, outcome_kind="sale", outcome_key="order-1", value=money(10000))
        same_record_again = dict(sale, event_at="2026-12-19T12:00:00Z")
        found = checked(module.compute("client-a", "run-a", P,
                                       [assignment(1), sale, same_order_other_envelope, same_record_again]))
        self.assertEqual((10000, 1), (found["net_sales"]["value"], found["net_sales"]["count"]))
        self.assertEqual(1, found["cost_per_verified_outcome"]["denominator"])

    def test_duplicate_provider_delivery_counts_once(self):
        module = BusinessMetrics(stand_ins.OutcomesStandIn(), spending(20000), location_id="location-a", now=NOW_OPEN)
        first = plain(2, outcome_kind="sale", outcome_key="order-1", value=money(10000), event_source="meta_capi", provider_key="delivery-x")
        retried = plain(3, outcome_kind="sale", outcome_key="order-2", value=money(10000), event_source="meta_capi", provider_key="delivery-x")
        found = checked(module.compute("client-a", "run-a", P, [assignment(1), first, retried]))
        self.assertEqual((10000, 1), (found["net_sales"]["value"], found["net_sales"]["count"]))


class TestF38A1PartialRefund(unittest.TestCase):
    def test_partial_refund_is_subtracted_not_ignored_or_full_reversal(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="sale", outcome_key="order-1", value=money(10000)))
        ledger.record(plain(3, outcome_kind="refund", outcome_key="refund-1", status="refunded", value=money(4000),
                            event_at="2026-12-19T12:00:00Z"))
        found, _ = show(ledger, spending(20000))
        self.assertEqual((6000, 1), (found["net_sales"]["value"], found["net_sales"]["count"]))
        self.assertEqual("USD", found["net_sales"]["currency"])
        self.assertIn("settled sales 10000 minor units less recorded refunds 4000 = 6000 minor units", found["net_sales"]["note"])
        self.assertIn("partial refunds kept as their own amount", found["net_sales"]["note"])
        self.assertEqual(0.3, found["return_on_ad_spend"]["value"])
        self.assertEqual(20000.0, found["cost_per_verified_outcome"]["value"])

    def test_a_period_with_only_a_refund_has_net_sales_below_nought(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="refund", outcome_key="refund-1", status="refunded", value=money(4000)))
        for name, recon, value in (("spend unknown", None, None), ("spend zero", spending(0), None),
                                   ("other currency", spending(20000, "EUR"), None), ("spend known", spending(20000), -0.2)):
            with self.subTest(name):
                found, _ = show(ledger, recon)
                self.assertEqual(-4000, found["net_sales"]["value"])
                self.assertEqual((value, None), (found["return_on_ad_spend"]["value"], found["return_on_ad_spend"]["count"]))

    def test_full_refund_by_status_change_removes_the_sale(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="sale", outcome_key="order-2", value=money(10000)))
        ledger.record(plain(3, record_type="status_change", outcome_kind="sale", outcome_key="order-2",
                            status="refunded", value=None, event_at="2026-12-19T13:00:00Z"))
        found, _ = show(ledger, spending(20000))
        self.assertEqual((0, 0), (found["net_sales"]["value"], found["net_sales"]["count"]))
        self.assertEqual(0, found["cost_per_verified_outcome"]["denominator"])

    def test_duplicate_refund_counts_once(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="sale", outcome_key="order-1", value=money(10000)))
        ledger.record(plain(3, outcome_kind="refund", outcome_key="refund-1", status="refunded", value=money(4000)))
        self.assertFalse(ledger.record(plain(4, outcome_kind="refund", outcome_key="refund-1", status="refunded", value=money(4000))))
        found, _ = show(ledger, spending(20000))
        self.assertEqual(6000, found["net_sales"]["value"])
        self.assertIn("refunds counted: 1", found["net_sales"]["note"])


class TestF38A1NonComparableDateWindows(unittest.TestCase):
    def setUp(self):
        self.ledger = stand_ins.OutcomesStandIn()
        self.ledger.record(assignment(1))
        self.ledger.record(outcome(2, outcome_key="reg-1"))

    def test_reconciliation_for_another_period_is_not_used(self):
        other = shape("reconciliation", period=OTHER, trusted=True,
                      sources=[{"name": "meta", "state": "fresh", "read_at": "2026-12-15T00:00:00Z", "total": 42,
                                "spend": money(30000), "given_by_owner": False}], gaps=[], unmatched=[], corrections=[])
        found, _ = show(self.ledger, FixedReconciliation(other))
        self.assertIsNone(found["spend"]["value"])
        self.assertEqual("spend not comparable", found["spend"]["source"])
        self.assertIn("not comparable date window", found["spend"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])
        self.assertIn("not comparable date window", found["cost_per_verified_outcome"]["note"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])

    def test_same_start_with_other_end_is_not_comparable(self):
        shifted = {"start": P["start"], "end": "2026-12-23T05:00:00Z"}
        other = shape("reconciliation", period=shifted, trusted=True,
                      sources=[{"name": "meta", "state": "fresh", "read_at": "2026-12-23T00:00:00Z", "total": 42,
                                "spend": money(30000), "given_by_owner": False}], gaps=[], unmatched=[], corrections=[])
        found, _ = show(self.ledger, FixedReconciliation(other))
        self.assertIsNone(found["spend"]["value"])
        self.assertIn("not comparable date window", found["spend"]["note"])

    def test_owner_spend_for_another_period_is_not_used(self):
        module, _ = with_store(self.ledger)
        module.record_owner_spend("client-a", "run-a", OTHER, money(20000))
        found = checked(module.figures("client-a", "run-a", P))
        self.assertIsNone(found["spend"]["value"])
        self.assertEqual("nobody has given the spend", found["spend"]["source"])
        self.assertIn("owner-given spend is for another period (not comparable date window)", found["spend"]["note"])

    def test_a_matching_period_is_used(self):
        found, _ = show(self.ledger, spending(30000))
        self.assertEqual(30000, found["spend"]["value"])
        self.assertIn(P["start"], found["spend"]["source"])
        self.assertIn(P["end"], found["spend"]["source"])


class TestF38A1SharedSpendAcrossAAndB(unittest.TestCase):
    def test_shared_spend_counted_once_over_both_arms(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1, unit_id="visit-1", arm="A"))
        ledger.record(assignment(2, unit_id="visit-2", arm="B"))
        ledger.record(outcome(3, unit_id="visit-1", arm="A", outcome_key="reg-a"))
        ledger.record(outcome(4, unit_id="visit-2", arm="B", outcome_key="reg-b"))
        ledger.record(outcome(5, unit_id="visit-1", arm="A", outcome_kind="sale", outcome_key="order-a", value=money(10000)))
        ledger.record(outcome(6, unit_id="visit-2", arm="B", outcome_kind="sale", outcome_key="order-b", value=money(20000)))
        found, _ = show(ledger, spending(30000))
        self.assertEqual(30000, found["spend"]["value"], "the shared budget is one spend figure, never doubled")
        self.assertEqual(1, sum(1 for item in found.values() if item["name"] == "spend"))
        self.assertEqual(7500.0, found["cost_per_verified_outcome"]["value"],
                         "the shared spend is used once over all verified outcomes, never split per arm")
        self.assertEqual((30000, 4), (found["cost_per_verified_outcome"]["count"], found["cost_per_verified_outcome"]["denominator"]))
        self.assertIn("spend shared across versions A and B; not split per arm", found["cost_per_verified_outcome"]["note"])
        self.assertIn("spend shared across versions A and B; not split per arm", found["spend"]["note"])
        self.assertEqual(1.0, found["return_on_ad_spend"]["value"])
        self.assertIn("spend shared across versions A and B; not split per arm", found["return_on_ad_spend"]["note"])

    def test_single_arm_has_no_shared_spend_label(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1, unit_id="visit-1", arm="A"))
        ledger.record(outcome(2, unit_id="visit-1", arm="A", outcome_key="reg-a"))
        found, _ = show(ledger, spending(30000))
        self.assertNotIn("shared across versions", found["cost_per_verified_outcome"]["note"])
        self.assertEqual(30000.0, found["cost_per_verified_outcome"]["value"])


# ---- F38-A2: count and denominator ---------------------------------------------------------------------
class TestF38A2CountAndDenominator(unittest.TestCase):
    def ledger(self):
        ledger = stand_ins.OutcomesStandIn()
        for number in (1, 2):
            for arm, unit in (("A", f"visit-{number}"), ("B", f"visit-{number + 2}")):
                ledger.record(assignment(number if arm == "A" else number + 2, unit_id=unit, arm=arm))
        ledger.record(outcome(5, unit_id="visit-1", arm="A", outcome_key="reg-1"))
        ledger.record(outcome(6, unit_id="visit-2", arm="A", outcome_key="reg-2"))
        ledger.record(outcome(7, unit_id="visit-3", arm="B", outcome_key="reg-3"))
        ledger.record(outcome(8, unit_id="visit-1", arm="A", outcome_kind="booking", outcome_key="book-1"))
        ledger.record(outcome(9, unit_id="visit-2", arm="A", outcome_kind="booking", outcome_key="book-2"))
        ledger.record(outcome(10, unit_id="visit-3", arm="B", outcome_kind="booking", outcome_key="book-3"))
        ledger.record(outcome(11, unit_id="visit-1", arm="A", outcome_kind="attendance", outcome_key="attend-1", status="attended"))
        ledger.record(outcome(12, unit_id="visit-2", arm="A", outcome_kind="attendance", outcome_key="attend-2", status="missed"))
        return ledger

    def test_every_figure_states_its_count_and_its_denominator(self):
        found, _ = show(self.ledger(), now=NOW_OPEN)
        self.assertEqual((3, 3, 4), (found["registrations"]["value"], found["registrations"]["count"], found["registrations"]["denominator"]))
        self.assertIn("denominator: 4 visitors assigned in period", found["registrations"]["note"])
        self.assertEqual((3, 3, 4), (found["qualified_bookings"]["value"], found["qualified_bookings"]["count"], found["qualified_bookings"]["denominator"]))
        self.assertIn("denominator: 4 visitors assigned in period", found["qualified_bookings"]["note"])
        show_rate = found["show_rate"]
        self.assertEqual((1 / 3, 1, 3), (show_rate["value"], show_rate["count"], show_rate["denominator"]))
        self.assertIn("denominator: 3 qualified bookings", show_rate["note"])
        self.assertIn("observed attendance: 1 attended, 1 missed", show_rate["note"])
        self.assertIn("missing attendance status: 1 qualified bookings, not counted as a no-show", show_rate["note"])
        cohort = found["cohort_verified_outcomes"]
        self.assertEqual((6, 6, 4), (cohort["value"], cohort["count"], cohort["denominator"]))
        self.assertIn("denominator: 4 visitors assigned in period", cohort["note"])
        self.assertIn("incomplete cohort: 7-day outcome window closes 2026-12-29T05:00:00Z", cohort["note"])
        cost = found["cost_per_verified_outcome"]
        self.assertIsNone(cost["value"])
        self.assertEqual(6, cost["denominator"])
        self.assertIn("denominator: 6 verified outcomes", cost["note"])
        self.assertEqual((0, 0, None), (found["net_sales"]["value"], found["net_sales"]["count"], found["net_sales"]["denominator"]))
        self.assertIn("denominator: not a rate", found["net_sales"]["note"])
        self.assertEqual((0, 7), (found["unattributed_outcomes"]["value"], found["unattributed_outcomes"]["denominator"]),
                         "confirmed outcomes in the base: 3 registrations, 3 bookings and 1 attended (the missed booking is not confirmed)")
        roas = found["return_on_ad_spend"]
        self.assertIsNone(roas["value"])
        self.assertIn("denominator: spend unknown", roas["note"])

    def test_figures_are_checked_shapes_with_the_required_names_and_are_deterministic(self):
        ledger = self.ledger()
        first, module = show(ledger, now=NOW_OPEN)
        self.assertTrue(REQUIRED_NAMES <= set(first))
        self.assertEqual(ALL_NAMES, set(first))
        for name, item in first.items():
            self.assertEqual({"name", "value", "count", "denominator", "currency", "source", "note"}, set(item), name)
            self.assertTrue(item["source"])
        again = checked(module.figures("client-a", "run-a", P))
        self.assertEqual(first, again, "the same stored lines give the same figures")

    def test_only_live_lines_of_this_client_and_run_are_counted(self):
        module = BusinessMetrics(stand_ins.OutcomesStandIn(), stand_ins.ReconciliationStandIn(), location_id="location-a", now=NOW_OPEN)
        mixed = [
            assignment(1),
            assignment(2, client_id="client-b"),
            assignment(3, run_id="run-b"),
            outcome(4, environment="test", outcome_key="reg-test"),
            outcome(5, outcome_key="reg-live"),
        ]
        found = checked(module.compute("client-a", "run-a", P, mixed))
        self.assertEqual((1, 1), (found["registrations"]["count"], found["registrations"]["denominator"]))
        self.assertEqual(1, found["unattributed_outcomes"]["denominator"], "only the live line of this run is in the base")
        self.assertEqual(0, found["unattributed_outcomes"]["count"])


# ---- F38-A3: spend provenance ---------------------------------------------------------------------------
class TestF38A3SpendProvenance(unittest.TestCase):
    def ledger(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(outcome(2, outcome_key="reg-1"))
        return ledger

    def test_proven_source_used_and_labelled_with_date_and_period(self):
        found, _ = show(self.ledger(), spending(30000, read_at="2026-12-22T14:30:00Z"))
        spend = found["spend"]
        self.assertEqual(30000, spend["value"])
        self.assertIsInstance(spend["value"], int, "spend stays in integer minor units")
        self.assertEqual((30000, None, "USD"), (spend["count"], spend["denominator"], spend["currency"]))
        self.assertEqual("proven read: meta at 2026-12-22T14:30:00Z for 2026-12-14T05:00:00Z to 2026-12-22T05:00:00Z", spend["source"])
        self.assertIn("integer minor units by currency", spend["note"])
        cost = found["cost_per_verified_outcome"]
        self.assertEqual(30000.0, cost["value"])
        self.assertEqual((30000, 1, "USD"), (cost["count"], cost["denominator"], cost["currency"]))
        self.assertEqual(spend["source"], cost["source"])
        self.assertIn("denominator: 1 verified outcomes", cost["note"])

    def test_stale_source_is_not_used(self):
        stale = shape("reconciliation", period=P, trusted=True, gaps=[], unmatched=[], corrections=[],
                      sources=[{"name": "meta", "state": "stale", "read_at": "2026-12-20T00:00:00Z", "total": 42,
                                "spend": money(30000), "given_by_owner": False}])
        module = BusinessMetrics(self.ledger(), FixedReconciliation(stale), location_id="location-a", now=NOW_OPEN)
        found = checked(module.figures("client-a", "run-a", P))
        self.assertIsNone(found["spend"]["value"])
        self.assertEqual("spend source is stale", found["spend"]["source"])
        self.assertIn("stale", found["spend"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])
        self.assertIn("spend unknown", found["cost_per_verified_outcome"]["note"])

    def test_owner_given_source_from_reconciliation_is_labelled_with_date_and_period(self):
        found, _ = show(self.ledger(), spending(20000, read_at="2026-12-22T16:00:00Z", name="owner_chat", owner=True))
        expected = "given by the owner at 2026-12-22T16:00:00Z for 2026-12-14T05:00:00Z to 2026-12-22T05:00:00Z"
        self.assertEqual(20000, found["spend"]["value"])
        self.assertEqual(expected, found["spend"]["source"])
        self.assertEqual(expected, found["cost_per_verified_outcome"]["source"])
        self.assertEqual(20000.0, found["cost_per_verified_outcome"]["value"])

    def test_owner_given_spend_is_stored_with_date_and_period_and_read_back_once(self):
        module, store = with_store(self.ledger())
        saved = module.record_owner_spend("client-a", "run-a", P, money(20000))
        self.assertEqual("owner_spend", saved["kind"])
        self.assertEqual(1, saved["revision"])
        self.assertTrue(saved["record_id"].startswith("owner-spend:"))
        self.assertEqual({"period": P, "spend": money(20000), "given_at": "2026-12-23T12:00:00Z", "given_by": "owner"}, saved["body"])
        again = module.record_owner_spend("client-a", "run-a", P, money(20000))
        self.assertEqual(saved, again, "the same owner figure is stored once")
        self.assertEqual(1, len(store.find("client-a", "owner_spend", run_id="run-a")))
        found = checked(module.figures("client-a", "run-a", P))
        expected = "given by the owner at 2026-12-23T12:00:00Z for 2026-12-14T05:00:00Z to 2026-12-22T05:00:00Z"
        self.assertEqual(20000, found["spend"]["value"])
        self.assertEqual(expected, found["spend"]["source"])
        self.assertEqual(20000.0, found["cost_per_verified_outcome"]["value"])
        changed = module.record_owner_spend("client-a", "run-a", P, money(25000), given_at="2026-12-22T18:00:00Z")
        self.assertEqual(saved["record_id"], changed["record_id"])
        self.assertEqual(2, changed["revision"])
        self.assertEqual(1, len(store.find("client-a", "owner_spend", run_id="run-a")))
        found = checked(module.figures("client-a", "run-a", P))
        self.assertEqual(25000, found["spend"]["value"])
        self.assertEqual("given by the owner at 2026-12-22T18:00:00Z for 2026-12-14T05:00:00Z to 2026-12-22T05:00:00Z",
                         found["spend"]["source"])
        third = module.record_owner_spend("client-a", "run-a", P, money(26000), given_at="2026-12-22T19:00:00Z")
        self.assertEqual((saved["record_id"], 3), (third["record_id"], third["revision"]))
        self.assertEqual(1, len(store.find("client-a", "owner_spend", run_id="run-a")))
        self.assertEqual(26000, checked(module.figures("client-a", "run-a", P))["spend"]["value"])

    def test_stored_owner_spend_does_not_cross_location_or_client(self):
        module, store = with_store(self.ledger())
        module.record_owner_spend("client-a", "run-a", P, money(20000))

        other_location = stand_ins.OutcomesStandIn()
        other_location.record(assignment(1, location_id="location-b"))
        other_location.record(outcome(2, location_id="location-b", outcome_key="reg-b"))
        at_b = BusinessMetrics(other_location, stand_ins.ReconciliationStandIn(), store=store,
                               location_id="location-b", now=NOW_OPEN)
        found_b = checked(at_b.figures("client-a", "run-a", P))
        self.assertIsNone(found_b["spend"]["value"], "another location's owner spend is not this location's")

        other_client = stand_ins.OutcomesStandIn()
        other_client.record(assignment(1, client_id="client-b", outcome_key=None))
        other_client.record(outcome(2, client_id="client-b", outcome_key="reg-b"))
        at_client = BusinessMetrics(other_client, stand_ins.ReconciliationStandIn(), store=store,
                                    location_id="location-a", now=NOW_OPEN)
        found_c = checked(at_client.figures("client-b", "run-a", P))
        self.assertIsNone(found_c["spend"]["value"], "another client's owner spend is not this client's")

    def test_proven_source_without_spend_is_unknown_never_zero(self):
        recon = shape("reconciliation", period=P, trusted=True, gaps=[], unmatched=[], corrections=[],
                      sources=[{"name": "meta", "state": "fresh", "read_at": "2026-12-22T00:00:00Z", "total": 42,
                                "spend": None, "given_by_owner": False}])
        module = BusinessMetrics(self.ledger(), FixedReconciliation(recon), location_id="location-a", now=NOW_OPEN)
        found = checked(module.figures("client-a", "run-a", P))
        self.assertIsNone(found["spend"]["value"])
        self.assertEqual("nobody has given the spend", found["spend"]["source"])
        self.assertIn("spend unknown", found["spend"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])
        self.assertIn("spend unknown", found["cost_per_verified_outcome"]["note"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])

    def test_neither_source_reads_spend_unknown_and_never_zero(self):
        found, _ = show(self.ledger())
        self.assertIsNone(found["spend"]["value"])
        self.assertNotEqual(0, found["spend"]["value"])
        self.assertEqual("nobody has given the spend", found["spend"]["source"])
        self.assertIn("spend unknown", found["spend"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])
        self.assertEqual("nobody has given the spend", found["cost_per_verified_outcome"]["source"])
        self.assertIn("spend unknown", found["cost_per_verified_outcome"]["note"])
        self.assertEqual(1, found["cost_per_verified_outcome"]["denominator"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])
        self.assertIn("spend unknown", found["return_on_ad_spend"]["note"])
        for name in ("spend", "cost_per_verified_outcome", "return_on_ad_spend"):
            self.assertIsNone(found[name]["value"], name)

    def test_owner_given_zero_is_a_labelled_zero_not_unknown(self):
        found, _ = show(self.ledger(), spending(0, name="owner_chat", owner=True))
        self.assertEqual(0, found["spend"]["value"])
        self.assertIn("given by the owner", found["spend"]["source"])
        self.assertEqual(0.0, found["cost_per_verified_outcome"]["value"])
        self.assertIn("given by the owner", found["cost_per_verified_outcome"]["source"])

    def test_multi_currency_spend_is_never_added(self):
        recon = shape("reconciliation", period=P, trusted=True, gaps=[], unmatched=[], corrections=[], sources=[
            {"name": "meta", "state": "fresh", "read_at": "2026-12-22T00:00:00Z", "total": 42, "spend": money(1000, "USD"), "given_by_owner": False},
            {"name": "google", "state": "fresh", "read_at": "2026-12-22T00:00:00Z", "total": 12, "spend": money(2000, "EUR"), "given_by_owner": False},
        ])
        module = BusinessMetrics(self.ledger(), FixedReconciliation(recon), location_id="location-a", now=NOW_OPEN)
        found = checked(module.figures("client-a", "run-a", P))
        self.assertIsNone(found["spend"]["value"])
        self.assertEqual("spend in more than one currency", found["spend"]["source"])
        self.assertIn("not added", found["spend"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])
        self.assertEqual("spend in more than one currency", found["cost_per_verified_outcome"]["source"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])

    def test_owner_given_spend_in_two_currencies_is_unknown(self):
        module, _ = with_store(self.ledger())
        module.record_owner_spend("client-a", "run-a", P, money(1000, "USD"))
        module.record_owner_spend("client-a", "run-a", P, money(2000, "EUR"))
        found = checked(module.figures("client-a", "run-a", P))
        self.assertIsNone(found["spend"]["value"])
        self.assertEqual("spend in more than one currency", found["spend"]["source"])
        self.assertIn("given by the owner in more than one currency (EUR, USD); not added", found["spend"]["note"])
        self.assertIsNone(found["cost_per_verified_outcome"]["value"])

    def test_untrusted_reconciliation_is_labelled(self):
        recon = shape("reconciliation", period=P, trusted=False, gaps=["forms: not counted"], unmatched=[], corrections=[],
                      sources=[{"name": "meta", "state": "fresh", "read_at": "2026-12-22T00:00:00Z", "total": 42,
                                "spend": money(1000), "given_by_owner": False}])
        module = BusinessMetrics(self.ledger(), FixedReconciliation(recon), location_id="location-a", now=NOW_OPEN)
        found = checked(module.figures("client-a", "run-a", P))
        self.assertEqual(1000, found["spend"]["value"])
        self.assertIn("reconciliation not trusted: forms: not counted", found["spend"]["note"])
        self.assertIn("reconciliation not trusted: forms: not counted", found["cost_per_verified_outcome"]["note"])

    def test_owner_spend_input_is_checked(self):
        module, store = with_store(self.ledger())
        for bad_money in ({"amount_minor": 10.5, "currency": "USD"}, {"amount_minor": -1, "currency": "USD"},
                          {"amount_minor": 100, "currency": "usd"}, {"amount_minor": 100}, "100"):
            with self.assertRaises(records.ContractError, msg=bad_money):
                module.record_owner_spend("client-a", "run-a", P, bad_money)
        for bad_period in ({"start": P["end"], "end": P["start"]}, {"start": P["start"]}):
            with self.assertRaises(records.ContractError, msg=bad_period):
                module.record_owner_spend("client-a", "run-a", bad_period, money(100))
        with self.assertRaises(records.ContractError):
            module.record_owner_spend("client-a", "run-a", P, money(100), given_at="yesterday")
        with self.assertRaises(Refusal):
            module.record_owner_spend("client-a", "run-missing", P, money(100))
        with self.assertRaises(NoClient):
            module.record_owner_spend("", "run-a", P, money(100))
        no_store = BusinessMetrics(stand_ins.OutcomesStandIn(), stand_ins.ReconciliationStandIn(), location_id="location-a",
                                   now=NOW_OPEN)
        with self.assertRaises(NotAvailable):
            no_store.record_owner_spend("client-a", "run-a", P, money(100))
        self.assertEqual([], store.find("client-a", "owner_spend", run_id="run-a"), "nothing was written")


# ---- incomplete cohorts and delayed outcomes -------------------------------------------------------------
class TestCohortAndDelayedLabels(unittest.TestCase):
    def ledger(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(outcome(2, outcome_key="reg-1", event_at=T_OUT, arrived_at=AFTER))
        ledger.record(outcome(3, outcome_key="reg-2", event_at=AFTER, arrived_at=AFTER))
        return ledger

    def test_incomplete_cohort_and_delayed_outcomes_are_labelled(self):
        found, _ = show(self.ledger(), now=NOW_OPEN)
        self.assertEqual(1, found["registrations"]["count"], "the delayed result that happened in the period is still in it")
        self.assertIn("incomplete cohort: 7-day outcome window closes 2026-12-29T05:00:00Z", found["registrations"]["note"])
        self.assertIn("delayed outcomes: 2 after period end", found["registrations"]["note"])
        cohort = found["cohort_verified_outcomes"]
        self.assertEqual((2, 2, 1), (cohort["value"], cohort["count"], cohort["denominator"]),
                         "the result arriving after the period end counts to its assigned cohort")
        self.assertIn("incomplete cohort: 7-day outcome window closes 2026-12-29T05:00:00Z", cohort["note"])
        self.assertIn("delayed outcomes: 2 after period end", cohort["note"])

    def test_complete_cohort_is_labelled_complete(self):
        found, _ = show(self.ledger(), now=NOW_CLOSED)
        self.assertIn("cohort complete: 7-day outcome window closed 2026-12-29T05:00:00Z", found["cohort_verified_outcomes"]["note"])
        self.assertNotIn("incomplete cohort", found["cohort_verified_outcomes"]["note"])

    def test_without_a_clock_completeness_is_not_checked_and_delays_are_still_labelled(self):
        module = BusinessMetrics(self.ledger(), stand_ins.ReconciliationStandIn(), location_id="location-a", now=None)
        found = checked(module.figures("client-a", "run-a", P))
        self.assertIn("cohort completeness not checked (no clock)", found["cohort_verified_outcomes"]["note"])
        self.assertIn("delayed outcomes: 2 after period end", found["cohort_verified_outcomes"]["note"])


# ---- arithmetic and currency -----------------------------------------------------------------------------
class TestWorkedReportAndCurrency(unittest.TestCase):
    def test_worked_report_net_sales_attendance_and_roas(self):
        ledger = stand_ins.OutcomesStandIn()
        for i in range(1, 701):
            ledger.record(assignment(i, unit_id=f"visitor-{i}", arm="A"))
        for i in range(1, 43):
            ledger.record(outcome(1000 + i, unit_id=f"visitor-{i}", outcome_key=f"reg-{i}"))
        for i in range(1, 29):
            ledger.record(outcome(2000 + i, unit_id=f"visitor-{i}", outcome_key=f"attend-{i}",
                                  outcome_kind="attendance", status="attended"))
        for i in range(1, 4):
            ledger.record(outcome(3000 + i, unit_id=f"visitor-{i}", outcome_key=f"order-{i}",
                                  outcome_kind="sale", value=money(10000)))
        ledger.record(outcome(4001, unit_id="visitor-1", outcome_key="refund-1",
                              outcome_kind="refund", status="refunded", value=money(10000)))
        found, _ = show(ledger, spending(42000), now=NOW_CLOSED)
        self.assertEqual((42, 42, 700), (found["registrations"]["value"], found["registrations"]["count"], found["registrations"]["denominator"]))
        show_rate = found["show_rate"]
        self.assertAlmostEqual(28 / 42, show_rate["value"])
        self.assertEqual((28, 42), (show_rate["count"], show_rate["denominator"]))
        self.assertIn("missing attendance status: 14 confirmed registrations (no booking outcomes in run), not counted as a no-show",
                      show_rate["note"])
        self.assertEqual((20000, 3, "USD"), (found["net_sales"]["value"], found["net_sales"]["count"], found["net_sales"]["currency"]))
        self.assertIn("settled sales 30000 minor units less recorded refunds 10000 = 20000 minor units", found["net_sales"]["note"])
        self.assertAlmostEqual(20000 / 42000, found["return_on_ad_spend"]["value"])
        self.assertEqual((20000, 42000), (found["return_on_ad_spend"]["count"], found["return_on_ad_spend"]["denominator"]))
        self.assertAlmostEqual(42000 / 45, found["cost_per_verified_outcome"]["value"])
        self.assertEqual((42000, 45, "USD"), (found["cost_per_verified_outcome"]["count"],
                                              found["cost_per_verified_outcome"]["denominator"],
                                              found["cost_per_verified_outcome"]["currency"]))

    def test_multi_currency_net_sales_is_unknown_and_never_added(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="sale", outcome_key="order-usd", value=money(10000, "USD")))
        ledger.record(plain(3, outcome_kind="sale", outcome_key="order-eur", value=money(9000, "EUR")))
        found, _ = show(ledger, spending(30000, "USD"))
        self.assertIsNone(found["net_sales"]["value"])
        self.assertIn("more than one currency (EUR, USD); not added", found["net_sales"]["note"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])
        self.assertIn("net sales unknown", found["return_on_ad_spend"]["note"])

    def test_roas_never_compares_two_currencies(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="sale", outcome_key="order-usd", value=money(10000, "USD")))
        found, _ = show(ledger, spending(5000, "EUR"))
        self.assertEqual(10000, found["net_sales"]["value"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])
        self.assertIn("net sales currency USD differs from spend currency EUR", found["return_on_ad_spend"]["note"])

    def test_missing_payment_value_makes_net_sales_unknown(self):
        ledger = stand_ins.OutcomesStandIn()
        ledger.record(assignment(1))
        ledger.record(plain(2, outcome_kind="sale", outcome_key="order-novalue", value=None))
        found, _ = show(ledger, spending(20000))
        self.assertIsNone(found["net_sales"]["value"])
        self.assertIn("missing payment data means net sales unknown", found["net_sales"]["note"])
        self.assertIsNone(found["return_on_ad_spend"]["value"])
        self.assertIn("net sales unknown", found["return_on_ad_spend"]["note"])


# ---- scoping -----------------------------------------------------------------------------------------------
class TestScope(unittest.TestCase):
    def setUp(self):
        self.ledger = stand_ins.OutcomesStandIn()
        self.ledger.record(assignment(1))
        self.ledger.record(outcome(2, outcome_key="reg-1"))

    def test_blank_client_is_refused(self):
        module = BusinessMetrics(self.ledger, stand_ins.ReconciliationStandIn(), location_id="location-a")
        for blank in ("", None, "   "):
            with self.assertRaises(NoClient):
                module.figures(blank, "run-a", P)

    def test_unknown_client_or_run_is_none(self):
        found, _ = show(self.ledger, client="client-b")
        self.assertIsNone(found)
        found, _ = show(self.ledger, run="run-b")
        self.assertIsNone(found)

    def test_no_known_location_is_none(self):
        module = BusinessMetrics(self.ledger, stand_ins.ReconciliationStandIn())
        self.assertIsNone(module.figures("client-a", "run-a", P))


if __name__ == "__main__":
    unittest.main()
