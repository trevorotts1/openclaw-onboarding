"""F36-A1, F36-A2, F36-A3: outcome ledger and identity.

F36-A1  cross-client id reuse, retries and late status corrections
F36-A2  a duplicated callback cannot increment twice
F36-A3  never silently move a past assignment
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.append(str(Path(__file__).resolve().parents[1] / "F04"))
import store_fixture  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, NoClient  # noqa: E402
from ufa.core.store import Store  # noqa: E402
from ufa.measurement.records import OutcomeLedger  # noqa: E402

example = contract_tests.example


def open_store(path=None):
    """F04's real store in a scratch folder: a new one, or the one already kept at `path`."""
    return Store(host=store_fixture.host(path=path or store_fixture.new_path()), now=stand_ins.Clock())


def new_ledger():
    return OutcomeLedger(open_store())


def line(number=1, **changes):
    return example("assignment_outcome", **{"record_id": f"line-{number}", "provider_key": f"delivery-{number}", **changes})


def assignment(number=1, **changes):
    return line(number, record_type="assignment", outcome_key=None, outcome_kind=None, status="received", **changes)


def exposure(number=1, **changes):
    return line(number, record_type="exposure", outcome_key=None, outcome_kind=None, status="received", **changes)


class TestF36A1CrossClientRetriesAndCorrections(unittest.TestCase):
    """F36-A1: cross-client id reuse, retries and late status corrections."""

    def setUp(self):
        self.ledger = OutcomeLedger(open_store())

    def counts(self, client="client-a", location="location-a", **more):
        return self.ledger.counts(client, location, "run-a", **more)

    def test_ids_are_scoped_to_client_and_location(self):
        self.assertTrue(self.ledger.record(line(1)))
        self.assertTrue(self.ledger.record(line(1, client_id="client-b")), "another client may use the same ids")
        # The store keys a line by client, kind and record id: the same id at a second location of one client is a Conflict.
        with self.assertRaises(Conflict):
            self.ledger.record(line(1, location_id='location-b'))
        self.assertTrue(self.ledger.record(line(1, location_id='location-b', record_id='line-1b')), 'another location of the same client keeps its own lines')
        for client, location in (("client-a", "location-a"), ("client-b", "location-a"), ("client-a", "location-b")):
            found = self.ledger.lines(client, location, "run-a")
            self.assertEqual(1, len(found), (client, location))
            self.assertEqual((client, location), (found[0]["client_id"], found[0]["location_id"]))
        self.assertEqual({"registration": 1}, self.counts("client-b", "location-a")["by_kind"])
        self.assertEqual({"registration": 1}, self.counts("client-a", "location-b")["by_kind"])
        self.assertFalse(self.ledger.record(line(2, provider_key="delivery-1", outcome_key="submission-other")),
                         "the same provider delivery is still one delivery for its own client and location")

    def test_a_retry_is_not_recorded_twice_and_changes_nothing(self):
        first = line(1, first_source="meta:ad-1", latest_source="meta:ad-1")
        self.assertTrue(self.ledger.record(first))
        retries = [
            line(1),                                                    # the same line arrived again
            line(1, latest_source="google:kw-9"),                       # same record id, altered content
            line(2, provider_key="delivery-1", outcome_key="submission-9"),  # same provider delivery, new record id
            line(3),                                                    # same business outcome, new delivery
            line(4, event_source="another_source", outcome_key="submission-1"),  # same business outcome, another reporter
        ]
        for again in retries:
            self.assertFalse(self.ledger.record(again), again["record_id"])
        self.assertEqual([first], self.ledger.lines("client-a", "location-a", "run-a"))
        self.assertEqual({"registration": 1}, self.counts()["by_kind"])

    def test_a_late_status_correction_is_the_last_word_by_event_time(self):
        self.assertTrue(self.ledger.record(line(1, event_at="2026-12-22T14:30:00Z")))
        self.assertEqual({"registration": 1}, self.counts()["by_kind"])
        cancel = line(2, record_type="status_change", status="cancelled",
                      event_at="2026-12-23T00:00:00Z", arrived_at="2026-12-23T00:00:05Z")
        self.assertTrue(self.ledger.record(cancel))
        self.assertEqual({}, self.counts()["by_kind"])
        self.assertFalse(self.ledger.record(dict(cancel, record_id="line-9")), "a retried correction is not recorded twice")
        self.assertTrue(self.ledger.record(line(3, record_type="status_change", status="confirmed",
                                                 event_at="2026-12-23T06:00:00Z", arrived_at="2026-12-23T06:00:01Z")))
        self.assertEqual({"registration": 1}, self.counts()["by_kind"])
        late_but_older = line(4, record_type="status_change", status="refunded",
                              event_at="2026-12-22T20:00:00Z", arrived_at="2026-12-23T07:00:00Z")
        self.assertTrue(self.ledger.record(late_but_older))
        self.assertEqual({"registration": 1}, self.counts()["by_kind"],
                         "an older event that arrives late does not overrule the latest status")
        self.assertEqual(4, len(self.ledger.lines("client-a", "location-a", "run-a")),
                         "every correction is kept; the count still uses the latest event time")


class TestF36A2DuplicateCallback(unittest.TestCase):
    """F36-A2: a duplicated callback cannot increment twice."""

    def test_a_callback_delivered_many_times_counts_once(self):
        ledger = new_ledger()
        callback = line(1)
        self.assertTrue(ledger.record(callback))
        before = ledger.counts("client-a", "location-a", "run-a")
        for _ in range(3):
            self.assertFalse(ledger.record(copy.deepcopy(callback)), "the same callback retried")
        self.assertFalse(ledger.record(dict(callback, record_id="line-2")),
                         "a retry with a new envelope id is still the same provider delivery")
        after = ledger.counts("client-a", "location-a", "run-a")
        self.assertEqual(before, after)
        self.assertEqual({"registration": 1}, after["by_kind"])
        self.assertEqual(1, len(ledger.lines("client-a", "location-a", "run-a")))

    def test_two_reporters_of_one_business_result_count_once(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(line(1, event_source="convert_and_flow", outcome_key="submission-1")))
        self.assertFalse(ledger.record(line(2, event_source="meta_capi", outcome_key="submission-1")),
                         "the same business result from another reporter")
        self.assertFalse(ledger.record(line(3, event_source="tiktok_events", outcome_key="submission-1",
                                            outcome_kind="registration")))
        self.assertEqual({"registration": 1}, ledger.counts("client-a", "location-a", "run-a")["by_kind"])

    def test_a_duplicated_assignment_or_exposure_callback_changes_no_count(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(assignment(1, arm="A")))
        self.assertFalse(ledger.record(assignment(2, arm="A", provider_key="delivery-2",
                                                   event_at="2026-12-22T14:31:00Z")))
        self.assertEqual(1, ledger.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm="A")["assigned"])
        shown = exposure(3, arm="A")
        self.assertTrue(ledger.record(shown))
        self.assertFalse(ledger.record(dict(shown, record_id="line-4")))
        found = ledger.counts("client-a", "location-a", "run-a")
        self.assertEqual(1, found["assigned"], "exposure is not an assignment")
        self.assertEqual({}, found["by_kind"], "exposure is not an outcome")

    def test_a_test_environment_callback_is_never_counted(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(line(1, environment="test")))
        self.assertIsNone(ledger.counts("client-a", "location-a", "run-a"), "test data is stored but never counted")
        self.assertEqual(1, len(ledger.lines("client-a", "location-a", "run-a")))
        self.assertTrue(ledger.record(line(2, outcome_key="submission-2", environment="live")))
        self.assertEqual({"registration": 1}, ledger.counts("client-a", "location-a", "run-a")["by_kind"])


class TestF36A3PastAssignment(unittest.TestCase):
    """F36-A3: never silently move a past assignment."""

    def counts(self, ledger, **more):
        return ledger.counts("client-a", "location-a", "run-a", **more)

    def test_a_retry_with_another_arm_is_refused_and_the_first_arm_stands(self):
        ledger, first = new_ledger(), assignment(1, arm="A")
        self.assertTrue(ledger.record(first))
        moved = assignment(2, arm="B", provider_key="delivery-2",
                           event_at="2026-12-22T14:31:00Z", arrived_at="2026-12-22T14:31:01Z")
        self.assertFalse(ledger.record(moved), "a new delivery cannot move a visitor already assigned")
        self.assertEqual([first], ledger.lines("client-a", "location-a", "run-a"))
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-1", arm="A")["assigned"])
        self.assertIsNone(self.counts(ledger, experiment_id="experiment-1", arm="B"))

    def test_an_identical_assignment_retry_counts_once(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(assignment(1, arm="A")))
        self.assertFalse(ledger.record(assignment(1, arm="A")))
        self.assertFalse(ledger.record(assignment(2, arm="A")))
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-1", arm="A")["assigned"])

    def test_another_experiment_or_visitor_is_its_own_assignment(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(assignment(1, experiment_id="experiment-1", unit_id="visit-1", arm="A")))
        self.assertTrue(ledger.record(assignment(2, experiment_id="experiment-1", unit_id="visit-2", arm="B")))
        self.assertTrue(ledger.record(assignment(3, experiment_id="experiment-2", unit_id="visit-1", arm="B")))
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-1", arm="A")["assigned"])
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-1", arm="B")["assigned"])
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-2", arm="B")["assigned"])
        self.assertEqual(2, self.counts(ledger, experiment_id="experiment-1")["assigned"])

    def test_an_outcome_or_exposure_never_moves_the_assignment(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(assignment(1, arm="A")))
        self.assertTrue(ledger.record(exposure(2, arm="B")))
        self.assertTrue(ledger.record(line(3, arm="B", outcome_key="submission-1", status="confirmed")))
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-1", arm="A")["assigned"])
        self.assertIsNone(self.counts(ledger, experiment_id="experiment-1", arm="B")["assigned"],
                          "the visitor was never assigned to arm B")
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-1")["assigned"])


class TestTheLedgerOutlivesTheProcess(unittest.TestCase):
    """Every scheduled check is a new process: what one ledger recorded, the next one finds in the store."""

    def setUp(self):
        self.path = store_fixture.new_path()
        self.store = open_store(self.path)

    def after_a_restart(self):
        """A second ledger on the same store, and one on the same store opened again as a new process does."""
        return OutcomeLedger(self.store), OutcomeLedger(open_store(self.path))

    def test_a_repeated_callback_is_caught_after_a_restart(self):
        first = OutcomeLedger(self.store)
        self.assertTrue(first.record(line(1)))
        before = first.counts("client-a", "location-a", "run-a")
        self.assertEqual({"registration": 1}, before["by_kind"])
        for ledger in self.after_a_restart():
            self.assertFalse(ledger.record(line(1)), "the same callback after a restart")
            self.assertFalse(ledger.record(line(2, provider_key="delivery-1")), "the same delivery in a new envelope")
            self.assertEqual(before, ledger.counts("client-a", "location-a", "run-a"))
            self.assertEqual([line(1)], ledger.lines("client-a", "location-a", "run-a"))

    def test_a_past_assignment_is_not_moved_after_a_restart(self):
        first = assignment(1, arm="A")
        self.assertTrue(OutcomeLedger(self.store).record(first))
        for ledger in self.after_a_restart():
            self.assertFalse(ledger.record(assignment(2, arm="B")), "the same visitor sent to the other arm")
            self.assertEqual([first], ledger.lines("client-a", "location-a", "run-a"))
            self.assertEqual(1, ledger.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm="A")["assigned"])
            self.assertIsNone(ledger.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm="B"))

    def test_two_clients_may_reuse_an_id_in_the_store(self):
        ours, theirs = line(1), line(1, client_id="client-b")
        ledger = OutcomeLedger(self.store)
        self.assertTrue(ledger.record(ours))
        self.assertTrue(ledger.record(theirs), "another client may use the same ids")
        for again in self.after_a_restart():
            self.assertEqual([ours], again.lines("client-a", "location-a", "run-a"))
            self.assertEqual([theirs], again.lines("client-b", "location-a", "run-a"))
            self.assertFalse(again.record(theirs))


class TestRecordKindsSourcesAndIdentity(unittest.TestCase):
    """The four record types stay apart; sources and visit refs are stored as given; unknown is never zero."""

    def test_assignment_exposure_outcome_and_status_change_are_separate_lines(self):
        ledger = new_ledger()
        entries = [
            assignment(1, arm="B", unit_id="visit-1"),
            exposure(2, arm="B", unit_id="visit-1"),
            line(3, unit_id="visit-1", arm="B", outcome_key="booking-1", outcome_kind="booking", status="confirmed"),
            line(4, record_type="status_change", unit_id="visit-1", arm="B", outcome_key="booking-1", outcome_kind="booking",
                 status="attended", event_at="2026-12-23T10:00:00Z", arrived_at="2026-12-23T10:00:02Z"),
        ]
        for entry in entries:
            self.assertTrue(ledger.record(entry), entry["record_type"])
        kept = ledger.lines("client-a", "location-a", "run-a")
        self.assertEqual(["assignment", "exposure", "outcome", "status_change"], [x["record_type"] for x in kept],
                         "none of the four kinds replaces or collapses into another")
        found = ledger.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm="B")
        self.assertEqual((1, {"booking": 1}), (found["assigned"], found["by_kind"]))

    def test_first_and_latest_source_are_stored_separately(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(line(1, first_source="meta:ad-1", latest_source="google:keyword-2")))
        kept = ledger.lines("client-a", "location-a", "run-a")[0]
        self.assertEqual(("meta:ad-1", "google:keyword-2"), (kept["first_source"], kept["latest_source"]))

    def test_the_opaque_visit_ref_is_carried_and_no_personal_detail_fits(self):
        ledger = new_ledger()
        self.assertTrue(ledger.record(assignment(1, unit_id="v-7f3a9c", arm="A")))
        self.assertTrue(ledger.record(line(2, unit_id="v-7f3a9c", arm="A", outcome_key="booking-1",
                                           outcome_kind="booking", status="confirmed")))
        kept = ledger.lines("client-a", "location-a", "run-a")
        self.assertEqual(["v-7f3a9c", "v-7f3a9c"], [x["unit_id"] for x in kept],
                         "the same opaque ref joins the assignment to its outcome")
        found = ledger.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm="A")
        self.assertEqual(({"booking": 1}, 1), (found["by_kind"], found["assigned"]))
        good = kept[1]
        for personal in ("visitor@example.com", "visit one"):
            with self.assertRaises(records.ContractError, msg=personal):
                ledger.record({**good, "record_id": "line-9", "provider_key": "delivery-9", "unit_id": personal})
        self.assertEqual(2, len(ledger.lines("client-a", "location-a", "run-a")), "a refused line writes nothing")

    def test_unknown_is_never_zero_and_kinds_are_counted_separately(self):
        ledger = new_ledger()
        self.assertIsNone(ledger.counts("client-a", "location-a", "run-a"))
        self.assertIsNone(ledger.lines("client-a", "location-a", "run-a"))
        ledger.record(line(1, outcome_key="sale-1", outcome_kind="sale", status="confirmed"))
        ledger.record(line(2, outcome_key="booking-1", outcome_kind="booking", status="confirmed"))
        ledger.record(line(3, record_type="status_change", outcome_key="sale-1", outcome_kind="sale", status="refunded",
                           event_at="2026-12-23T00:00:00Z", arrived_at="2026-12-23T00:00:01Z"))
        found = ledger.counts("client-a", "location-a", "run-a")
        self.assertEqual({"booking": 1}, found["by_kind"], "a refunded sale is no sale and a sale never implies a booking")
        self.assertEqual({"assigned", "by_kind", "unattributed", "mature_by_kind"}, set(found),
                         "the shape carries the four counts and no total or derived stage")
        self.assertIsNone(found["assigned"], "no assignment recorded is unknown, not zero")

    def test_reads_name_their_client_and_hand_back_copies(self):
        ledger, entry = new_ledger(), line(1)
        ledger.record(entry)
        for blank in ("", "   ", None):
            with self.assertRaises(NoClient):
                ledger.lines(blank, "location-a", "run-a")
            with self.assertRaises(NoClient):
                ledger.counts(blank, "location-a", "run-a")
        kept = ledger.lines("client-a", "location-a", "run-a")
        kept[0]["status"] = "refunded"
        self.assertEqual("confirmed", ledger.lines("client-a", "location-a", "run-a")[0]["status"],
                         "changing what a read handed back changes nothing")
        entry["status"] = "refunded"
        self.assertEqual("confirmed", ledger.lines("client-a", "location-a", "run-a")[0]["status"],
                         "changing the caller's dict after the write changes nothing")

    def test_an_invalid_line_is_refused_and_nothing_is_written(self):
        ledger = new_ledger()
        for bad in (
            line(1, record_type="click"),                                   # not one of the four kinds
            line(2, record_type="status_change", outcome_key=None),         # a status change names its outcome
            assignment(3, arm=None),                                        # an assignment names its arm
            line(4, environment="staging"),                                 # live or test only
            line(5, client_id=""),                                          # a line names its client
        ):
            with self.assertRaises(records.ContractError):
                ledger.record(bad)
        self.assertIsNone(ledger.lines("client-a", "location-a", "run-a"))
        self.assertIsNone(ledger.counts("client-a", "location-a", "run-a"))


class TestAgreesWithTheStandIn(unittest.TestCase):
    """F36: the stand-in is what other features test against, so the real ledger answers the same."""

    def test_the_same_events_give_the_same_answers(self):
        real, reference = new_ledger(), stand_ins.OutcomesStandIn()
        events = [
            assignment(1, arm="A", experiment_id="experiment-1", unit_id="visit-1"),
            assignment(2, arm="B", experiment_id="experiment-1", unit_id="visit-1"),   # moving an assignment: refused
            assignment(3, arm="B", experiment_id="experiment-1", unit_id="visit-2"),
            exposure(4, arm="A", experiment_id="experiment-1", unit_id="visit-1"),
            line(5, arm="A", experiment_id="experiment-1", unit_id="visit-1", outcome_key="submission-1",
                 outcome_kind="registration", event_at="2026-12-16T00:00:00Z", assigned_at="2026-12-01T00:00:00Z"),
            line(5, arm="A", experiment_id="experiment-1", unit_id="visit-1", outcome_key="submission-1",
                 outcome_kind="registration", event_at="2026-12-16T00:00:00Z", assigned_at="2026-12-01T00:00:00Z"),  # retry
            line(6, arm="A", experiment_id="experiment-1", unit_id="visit-1", outcome_key="submission-1",
                 outcome_kind="registration", event_at="2026-12-17T00:00:00Z", assigned_at="2026-12-01T00:00:00Z"),
            line(7, arm="A", experiment_id="experiment-1", unit_id="visit-1", record_type="status_change",
                 outcome_key="submission-1", outcome_kind="registration", status="cancelled",
                 event_at="2026-12-18T00:00:00Z", assigned_at="2026-12-01T00:00:00Z", arrived_at="2026-12-18T00:00:01Z"),
            line(8, client_id="client-b"),
            line(9, environment="test", outcome_key="submission-9"),
        ]
        for entry in events:
            self.assertEqual(reference.record(copy.deepcopy(entry)), real.record(copy.deepcopy(entry)), entry["record_id"])
        december = {"start": "2026-12-01T00:00:00Z", "end": "2026-12-15T00:00:00Z"}
        for client in ("client-a", "client-b"):
            for period in (None, december):
                # The stand-in keeps arrival order; the ledger gives the same lines by event time, then record id.
                self.assertEqual(sorted(reference.lines(client, "location-a", "run-a", period=period),
                                        key=lambda x: (x["event_at"], x["record_id"])),
                                 real.lines(client, "location-a", "run-a", period=period))
        for query in ({}, {"experiment_id": "experiment-1"}, {"experiment_id": "experiment-1", "arm": "A"},
                      {"experiment_id": "experiment-1", "arm": "B"}, {"mature_before": "2026-12-18T00:00:00Z"},
                      {"experiment_id": "experiment-1", "period": december, "mature_before": "2026-12-18T00:00:00Z"},
                      {"period": december}):
            self.assertEqual(reference.counts("client-a", "location-a", "run-a", **query),
                             real.counts("client-a", "location-a", "run-a", **query), query)


if __name__ == "__main__":
    unittest.main()
