"""F34-A2 (sends without authorization) and F34-A3 (workflow delivery is distinct from attribution).

    cd 86-ultimate-funnel-ai && python3 -m unittest discover -s tests/F34 -p 'test_*.py' -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.core.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, Refusal  # noqa: E402
from ufa.core.contracts.stand_ins import Clock  # noqa: E402
from ufa.measurement.meta import META_EVENT, MetaCapi, MetaRefusal  # noqa: E402
from ufa.measurement.records import OutcomeLedger  # noqa: E402
from ufa.measurement.reconcile import Reconciler  # noqa: E402

PERIOD = {"start": "2026-12-22T00:00:00Z", "end": "2026-12-23T00:00:00Z"}
OTHER_PERIOD = {"start": "2026-12-23T00:00:00Z", "end": "2026-12-24T00:00:00Z"}


def binding(**changes):
    base = {"channel": "meta", "dataset_id": "dataset-1", "ad_account_id": "ad-account-1", "page_id": "page-1",
            "permitted_operations": ["page.publish"]}
    base.update(changes)
    return contract_tests.example("binding", **base)


def approval(approval_id="approval-1", *, kind="publish", action="meta.send", obj=None, status="approved",
             expires_at="2027-01-01T00:00:00Z", client_id="client-a", location_id="location-a", run_id="run-a",
             decided_by=None):
    approved = status == "approved"
    request = {"kind": kind, "action": action, "object": obj or {"kind": "binding", "id": "binding-a", "revision": 1},
               "plan": "Send confirmed outcomes to this client's Meta dataset through the Conversions API workflow.",
               "audience": "Solo owners who registered", "amount": None, "expires_at": expires_at,
               "undo": "Turn the Conversions API workflow off."}
    return records.check_shape("approval", {
        "approval_id": approval_id, "client_id": client_id, "location_id": location_id, "run_id": run_id,
        "request": request, "status": status,
        "decided_by": decided_by if decided_by is not None else ({"kind": "owner", "id": "owner-1"} if approved else None),
        "decided_at": "2026-12-22T14:30:00Z" if approved else None, "decided_in": "chat" if approved else None})


def command(**changes):
    base = contract_tests.example("command", action="meta.send", target={"kind": "binding", "id": "binding-a"},
                                  inputs={}, approval_refs=["approval-1"], binding_id="binding-a")
    base.update(changes)
    return records.check("command", base)


def declaration(action="registration", **changes):
    base = {"sender": "capi", "action": action, "dataset_id": "dataset-1", "event_name": META_EVENT[action],
            "event_id_source": "outcome_key", "site": "website", "page_key": "solo", "workflow_id": "capi-workflow-1"}
    base.update(changes)
    return base


def server_workflow(action="registration", **changes):
    return declaration(action, **changes)


def outcome(**changes):
    return contract_tests.example("assignment_outcome", **changes)


def sale(**changes):
    base = {"record_type": "outcome", "outcome_kind": "sale", "outcome_key": "order-1", "record_id": "line-sale",
            "provider_key": "delivery-order-1", "value": {"amount_minor": 4900, "currency": "USD"}}
    base.update(changes)
    return outcome(**base)


def ledger_reading(ledger, clock, location_id="location-a"):
    """An authoritative source reading backed by the real outcome ledger (F36)."""
    def read(client_id, run_id, period):
        lines = ledger.lines(client_id, location_id, run_id)
        if lines is None:
            return None
        mine = [line for line in lines if line["environment"] == "live" and line["record_type"] == "outcome"
                and line["status"] in ("confirmed", "attended")
                and period["start"] <= line["event_at"] < period["end"]]
        return {"read_at": records.time_text(clock()), "total": len(mine), "spend": None,
                "ids": [line["provider_key"] for line in mine if line["provider_key"]], "given_by_owner": False}
    return read


def numbers_in(value, found=None):
    found = [] if found is None else found
    if isinstance(value, dict):
        for item in value.values():
            numbers_in(item, found)
    elif isinstance(value, list):
        for item in value:
            numbers_in(item, found)
    elif isinstance(value, int) and not isinstance(value, bool):
        found.append(value)
    return found


class Harness:
    """F04's store, F36's real ledger, F53's approvals stand-in, F03's real Authority and F34's MetaCapi."""

    def __init__(self):
        self.clock = Clock()
        self.store = stand_ins.StoreStandIn(now=self.clock)
        self.outcomes = OutcomeLedger(self.store)
        self.approvals = stand_ins.ApprovalsStandIn(now=self.clock)
        self.authority = Authority(self.approvals, self.store, self.clock)
        self.capi = MetaCapi(store=self.store, outcomes=self.outcomes, authority=self.authority, now=self.clock)

    def plant(self, rec=None):
        rec = rec or approval()
        self.approvals.plant(rec)
        return rec

    def ledger(self, line):
        self.assert_recorded = self.outcomes.record(line)
        return line

    def send(self, line, declarations=None, **more):
        return self.capi.send(command(), outcome=line, binding=binding(),
                              declarations=[declaration()] if declarations is None else declarations, **more)


def harness(test):
    h = Harness()
    h.plant()
    return h


class TestSendNeedsAuthorization(unittest.TestCase):
    """F34-A2: a send without a current owner's yes, consent or a valid scope is blocked."""

    def test_an_authorized_send_prepares_a_checked_event_and_records_it(self):
        h = harness(self)
        line = h.ledger(outcome())
        prepared = h.capi.plan_send(command(), outcome=line, binding=binding(), declarations=[declaration()])
        self.assertEqual([], h.capi.sends("client-a", "run-a"), "planning writes nothing")
        self.assertEqual(("CompleteRegistration", "submission-1", "dataset-1", "capi-workflow-1"),
                         (prepared["event"]["meta_event"], prepared["event"]["event_id"],
                          prepared["event"]["dataset_id"], prepared["event"]["workflow_id"]))

        result = h.capi.send(command(), outcome=line, binding=binding(), declarations=[declaration()])
        records.check("result", result)
        self.assertEqual("done", result["state"])
        self.assertEqual(("registration", "CompleteRegistration", "submission-1", "dataset-1", "capi-workflow-1", "live"),
                         (result["details"]["action"], result["details"]["event_name"], result["details"]["event_id"],
                          result["details"]["dataset_id"], result["details"]["workflow_id"], result["details"]["environment"]))
        sends = h.capi.sends("client-a", "run-a")
        self.assertEqual(1, len(sends))
        body = sends[0]["body"]
        self.assertEqual(("registration", "CompleteRegistration", "dataset-1", "submission-1", "outcome_key"),
                         (body["action"], body["meta_event"], body["dataset_id"], body["event_id"], body["event_id_source"]))
        self.assertEqual(("2026-12-22T14:30:00Z", "website", "capi-workflow-1", "live", None),
                         (body["event_time"], body["action_source"], body["workflow_id"], body["environment"],
                          body["test_event_code"]))
        self.assertEqual({"unit_ref": "visit-1"}, body["user_data"], "an opaque reference, no personal detail")
        self.assertEqual({}, body["custom_data"])
        self.assertEqual({"record_id": "line-1", "outcome_key": "submission-1", "outcome_kind": "registration",
                          "provider_key": "delivery-1"}, body["outcome"])
        self.assertEqual("approval-1", body["approved_by"])
        self.assertIsNone(body["dedupe"])
        self.assertEqual([line], h.outcomes.lines("client-a", "location-a", "run-a"), "sending writes no outcome line")
        self.assertEqual({"registration": 1}, h.outcomes.counts("client-a", "location-a", "run-a")["by_kind"])

    def test_a_send_without_any_approval_ref_is_refused_and_nothing_is_written(self):
        h = harness(self)
        line = h.ledger(outcome())
        with self.assertRaises(MetaRefusal) as caught:
            h.capi.send(command(approval_refs=[]), outcome=line, binding=binding(), declarations=[declaration()])
        self.assertEqual("not_authorized", caught.exception.code)
        self.assertEqual("not_authorized", caught.exception.problems[0].code)
        self.assertEqual([], h.capi.sends("client-a", "run-a"))
        self.assertEqual([], h.store.find("client-a", "meta_capi_send"))
        self.assertEqual([], h.store.find("client-a", "meta_delivery"))

    def test_no_authority_wired_means_nothing_is_sent(self):
        h = harness(self)
        capi = MetaCapi(store=h.store, outcomes=h.outcomes, authority=None, now=h.clock)
        line = h.ledger(outcome())
        with self.assertRaises(MetaRefusal) as caught:
            capi.send(command(), outcome=line, binding=binding(), declarations=[declaration()])
        self.assertEqual("not_authorized", caught.exception.code)
        self.assertEqual([], capi.sends("client-a", "run-a"))

    def test_a_pending_revoked_expired_or_agent_decided_yes_stops_the_send(self):
        agent_decided = approval()
        agent_decided["decided_by"] = {"kind": "agent", "id": "worker-1"}
        ownerless = approval()
        ownerless["decided_by"] = None
        for rec in (approval(status="pending"), approval(status="changes_requested"), approval(status="revoked"),
                    approval(status="superseded"), approval(status="expired"),
                    approval(expires_at="2026-12-01T00:00:00Z"), agent_decided, ownerless):
            h = Harness()
            h.plant(rec)
            line = h.ledger(outcome())
            with self.assertRaises(MetaRefusal, msg=rec["status"]) as caught:
                h.send(line)
            self.assertEqual("not_authorized", caught.exception.code, rec["status"])
            self.assertEqual([], h.capi.sends("client-a", "run-a"), rec["status"])

    def test_a_yes_for_another_client_binding_revision_action_or_kind_is_refused(self):
        cases = [
            approval(client_id="client-b"),
            approval(obj={"kind": "binding", "id": "binding-b", "revision": 1}),
            approval(obj={"kind": "binding", "id": "binding-a", "revision": 2}),
            approval(action="page.publish"),
            approval(kind="automation_write"),
        ]
        for rec in cases:
            h = Harness()
            h.plant(rec)
            line = h.ledger(outcome())
            with self.assertRaises(MetaRefusal) as caught:
                h.send(line)
            self.assertEqual("not_authorized", caught.exception.code, rec["request"])
            self.assertEqual([], h.capi.sends("client-a", "run-a"))

        h = harness(self)
        line = h.ledger(outcome())
        for changes in ({"binding_id": "binding-b"}, {"client_id": "client-b"}, {"location_id": "location-b"},
                        {"run_id": "run-b"}):
            with self.assertRaises(MetaRefusal, msg=changes) as caught:
                h.capi.send(command(**changes), outcome=line, binding=binding(), declarations=[declaration()])
            self.assertEqual("not_authorized", caught.exception.code, changes)
        self.assertEqual([], h.capi.sends("client-a", "run-a"))

    def test_the_owner_yes_is_asked_again_at_the_moment_of_action(self):
        h = harness(self)
        line = h.ledger(outcome())
        self.assertEqual("done", h.send(line)["state"])
        h.clock.forward(10 * 24 * 3600)  # past the approval's expiry
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line)
        self.assertEqual("not_authorized", caught.exception.code)
        h.plant(approval(status="revoked"))
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line)
        self.assertEqual("not_authorized", caught.exception.code)
        self.assertEqual(1, len(h.capi.sends("client-a", "run-a")))

    def test_consent_denied_or_unknown_blocks_the_send(self):
        for consent, code in (("denied", "consent_denied"), ("unknown", "consent_unknown")):
            h = harness(self)
            line = h.ledger(outcome(consent=consent))
            with self.assertRaises(MetaRefusal) as caught:
                h.send(line)
            self.assertEqual("not_authorized", caught.exception.code)
            self.assertEqual(code, caught.exception.problems[0].code)
            self.assertEqual([], h.capi.sends("client-a", "run-a"))

        h = harness(self)
        line = h.ledger(outcome())
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, consent={"ad_user_data": "denied", "ad_personalization": "granted"})
        self.assertEqual(("not_authorized", "consent_denied"), (caught.exception.code, caught.exception.problems[0].code))
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, consent={"ad_user_data": "granted"})
        self.assertEqual(("not_authorized", "consent_unknown"), (caught.exception.code, caught.exception.problems[0].code))
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, consent="granted")
        self.assertEqual("invalid_input", caught.exception.code)
        self.assertEqual([], h.capi.sends("client-a", "run-a"))
        # ad_storage is browser storage only: the server send needs ad_user_data and ad_personalization granted
        self.assertEqual("done", h.send(line, consent={"ad_user_data": "granted", "ad_personalization": "granted",
                                                        "ad_storage": "denied"})["state"])
        self.assertEqual(1, len(h.capi.sends("client-a", "run-a")))

    def test_an_outcome_not_verified_by_the_ledger_is_not_sent(self):
        h = harness(self)
        with self.assertRaises(MetaRefusal) as caught:
            h.send(outcome())
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertEqual("outcome.record_id", caught.exception.problems[0].where)

        h.ledger(outcome())
        with self.assertRaises(MetaRefusal) as caught:
            h.send(outcome(provider_key="delivery-9"))
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertEqual("mismatched_outcome", caught.exception.problems[0].code)

        for status in ("received", "cancelled", "missed", "unknown"):
            h2 = harness(self)
            line = h2.ledger(outcome(status=status))
            with self.assertRaises(MetaRefusal, msg=status) as caught:
                h2.send(line)
            self.assertEqual("invalid_input", caught.exception.code, status)

        h3 = harness(self)
        line = h3.ledger(outcome())
        h3.ledger(outcome(record_id="line-2", record_type="status_change", status="cancelled", provider_key="delivery-2",
                          event_at="2026-12-23T00:00:00Z", arrived_at="2026-12-23T00:00:05Z"))
        with self.assertRaises(MetaRefusal) as caught:
            h3.send(line)
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertIn("cancelled", str(caught.exception))
        self.assertEqual([], h3.capi.sends("client-a", "run-a"))

    def test_a_refund_or_attendance_is_not_a_meta_conversion_and_a_refunded_sale_is_not_sent(self):
        for kind, status in (("refund", "refunded"), ("attendance", "attended")):
            h = harness(self)
            line = h.ledger(outcome(record_type="outcome", outcome_kind=kind, outcome_key=f"k-{kind}",
                                    record_id=f"line-{kind}", provider_key=f"delivery-{kind}", status=status))
            with self.assertRaises(MetaRefusal) as caught:
                h.send(line, [server_workflow("paid_outcomes")])
            self.assertEqual("unsupported", caught.exception.code, kind)
            self.assertEqual([], h.capi.sends("client-a", "run-a"), kind)

        h = harness(self)
        line = h.ledger(sale())
        h.ledger(outcome(record_id="line-refund", record_type="status_change", outcome_kind="sale",
                         outcome_key="order-1", status="refunded", provider_key="delivery-refund",
                         event_at="2026-12-23T00:00:00Z", arrived_at="2026-12-23T00:00:05Z"))
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, [server_workflow("paid_outcomes")])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertIn("refunded", str(caught.exception))
        self.assertEqual([], h.capi.sends("client-a", "run-a"))

    def test_paid_outcomes_need_their_exact_value_and_currency(self):
        h = harness(self)
        line = h.ledger(sale())
        result = h.send(line, [server_workflow("paid_outcomes")])
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("Purchase", result["details"]["event_name"])
        body = h.capi.sends("client-a", "run-a")[0]["body"]
        self.assertEqual({"value_minor": 4900, "currency": "USD", "transaction_id": "order-1"}, body["custom_data"])
        self.assertEqual(("paid_outcomes", "Purchase"), (body["action"], body["meta_event"]))

        h2 = harness(self)
        no_value = h2.ledger(sale(record_id="line-sale-2", value=None, outcome_key="order-2"))
        with self.assertRaises(MetaRefusal) as caught:
            h2.send(no_value, [server_workflow("paid_outcomes")])
        self.assertEqual("invalid_input", caught.exception.code)
        self.assertIn("null is never nought", str(caught.exception))
        self.assertEqual([], h2.capi.sends("client-a", "run-a"))

    def test_a_test_event_needs_meta_test_code_and_is_never_a_production_conversion(self):
        h = harness(self)
        line = h.ledger(outcome(record_id="line-test", outcome_key="submission-t", provider_key="delivery-t",
                                environment="test"))
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line)
        self.assertEqual("invalid_input", caught.exception.code)
        self.assertEqual("test_as_production", caught.exception.problems[0].code)
        self.assertIn("production conversion", str(caught.exception))
        with self.assertRaises(MetaRefusal):
            h.send(line, test_event_code="has space")
        self.assertEqual([], h.capi.sends("client-a", "run-a"))

        result = h.send(line, test_event_code="TEST12345")
        self.assertEqual("done", result["state"], result["message"])
        body = h.capi.sends("client-a", "run-a")[0]["body"]
        self.assertEqual(("test", "TEST12345"), (body["environment"], body["test_event_code"]))
        delivery = h.capi.record_delivery("client-a", "run-a", event_id="submission-t", state="delivered",
                                          read_at="2026-12-22T14:35:00Z")
        self.assertEqual("test", delivery["body"]["environment"])

        h2 = harness(self)
        live = h2.ledger(outcome())
        with self.assertRaises(MetaRefusal) as caught:
            h2.send(live, test_event_code="TEST12345")
        self.assertEqual("invalid_input", caught.exception.code)
        self.assertEqual("not_allowed", caught.exception.problems[0].code)
        self.assertEqual([], h2.capi.sends("client-a", "run-a"))

    def test_a_sender_plan_without_a_capi_owner_for_the_outcome_is_refused(self):
        h = harness(self)
        line = h.ledger(outcome())
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, [server_workflow("bookings")])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertIn("no Conversions API workflow owns registration", str(caught.exception))

        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, [declaration(), {"sender": "native_events", "action": "registration", "dataset_id": "dataset-1",
                                          "event_name": "CompleteRegistration", "event_id_source": "outcome_key",
                                          "site": "website", "page_key": "solo"}])
        self.assertEqual("conflict", caught.exception.code)
        self.assertIn("overlapping_owners", [problem.code for problem in caught.exception.problems])

        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, [declaration(dataset_id="dataset-9")])
        self.assertEqual("conflict", caught.exception.code)
        with self.assertRaises(MetaRefusal) as caught:
            h.send(line, [declaration(workflow_id=None)])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertEqual([], h.capi.sends("client-a", "run-a"))

    def test_a_dual_send_carries_the_shared_identifiers_and_an_opaque_event_id(self):
        h = harness(self)
        line = h.ledger(outcome())
        shared = [{"sender": "gtm", "action": "registration", "dataset_id": "dataset-1",
                   "event_name": "CompleteRegistration", "event_id_source": "outcome_key", "site": "website",
                   "page_key": "solo"}, declaration()]
        result = h.send(line, shared)
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual({"browser": "gtm", "server": "capi", "dataset_id": "dataset-1",
                          "event_name": "CompleteRegistration", "event_id_source": "outcome_key"},
                         result["details"]["dual"])
        body = h.capi.sends("client-a", "run-a")[0]["body"]
        self.assertEqual(result["details"]["dual"], body["dedupe"])
        self.assertEqual("submission-1", body["event_id"])

        h2 = harness(self)
        line2 = h2.ledger(outcome())
        h2.send(line2, [declaration(event_id_source="unit_id")])
        body2 = h2.capi.sends("client-a", "run-a")[0]["body"]
        self.assertEqual(("visit-1", "unit_id"), (body2["event_id"], body2["event_id_source"]))

    def test_a_command_for_another_action_or_malformed_input_is_refused(self):
        h = harness(self)
        line = h.ledger(outcome())
        other = command(action="campaign.set_mode", inputs={"working_mode": "drive_it_myself"})
        with self.assertRaises(MetaRefusal) as caught:
            h.capi.send(other, outcome=line, binding=binding(), declarations=[declaration()])
        self.assertEqual("unsupported", caught.exception.code)
        with self.assertRaises(records.ContractError):
            h.capi.send("not a command", outcome=line, binding=binding(), declarations=[declaration()])
        with self.assertRaises(records.ContractError):
            h.capi.send(command(), outcome="not an outcome", binding=binding(), declarations=[declaration()])
        with self.assertRaises(MetaRefusal) as caught:
            h.capi.send(command(), outcome=line, binding=binding(channel="google_search"), declarations=[declaration()])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(MetaRefusal) as caught:
            h.capi.send(command(), outcome=line, binding="not a binding", declarations=[declaration()])
        self.assertEqual("invalid_input", caught.exception.code)
        self.assertEqual([], h.capi.sends("client-a", "run-a"))

    def test_the_ledger_can_be_read_from_the_store_when_no_outcomes_interface_is_wired(self):
        h = harness(self)
        capi = MetaCapi(store=h.store, outcomes=None, authority=h.authority, now=h.clock)
        line = outcome()
        h.store.put("assignment_outcome", line)
        result = capi.send(command(), outcome=line, binding=binding(), declarations=[declaration()])
        self.assertEqual("done", result["state"], result["message"])
        other = outcome(record_id="line-2", outcome_key="submission-2", provider_key="delivery-2")
        with self.assertRaises(MetaRefusal) as caught:
            capi.send(command(command_id="command-2", request_key="request-2"), outcome=other, binding=binding(),
                      declarations=[declaration()])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertEqual(1, len(capi.sends("client-a", "run-a")))

    def test_the_same_outcome_sent_again_is_the_same_record_and_changed_content_conflicts(self):
        h = harness(self)
        line = h.ledger(outcome())
        first = h.send(line)
        again = h.send(line)
        self.assertEqual(("done", "done"), (first["state"], again["state"]))
        self.assertEqual(first["details"], again["details"])
        self.assertEqual(1, len(h.capi.sends("client-a", "run-a")), "a repeat is one send record")
        with self.assertRaises(Conflict):
            h.send(line, [declaration(workflow_id="capi-workflow-2")])
        self.assertEqual(1, len(h.capi.sends("client-a", "run-a")))
        self.assertEqual("capi-workflow-1", h.capi.sends("client-a", "run-a")[0]["body"]["workflow_id"])


class TestDeliveryIsDistinctFromAttribution(unittest.TestCase):
    """F34-A3: workflow delivery is distinct from attribution and from Meta's claims."""

    def test_a_delivered_workflow_event_is_not_an_outcome_claim_or_attribution(self):
        h = harness(self)
        line = h.ledger(outcome())
        self.assertEqual("done", h.send(line)["state"])
        delivery = h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="delivered",
                                          receipt="runs/client-a/run-a/meta/receipt-1.json",
                                          read_at="2026-12-22T14:35:00Z")
        body = delivery["body"]
        self.assertEqual(("delivered", "submission-1", "CompleteRegistration", "capi-workflow-1", "dataset-1", "live"),
                         (body["state"], body["event_id"], body["event_name"], body["workflow_id"],
                          body["dataset_id"], body["environment"]))
        self.assertIsNone(body["attribution"], "delivery never sets attribution")
        self.assertIn("not a conversion", body["note"])
        self.assertIn("no proof of ad attribution", body["note"])
        self.assertEqual(delivery, h.capi.delivery("client-a", "run-a", "submission-1"))
        self.assertEqual([delivery], h.capi.deliveries("client-a", "run-a"))
        self.assertIsNone(h.capi.delivery("client-b", "run-a", "submission-1"))
        self.assertEqual([], h.capi.deliveries("client-b", "run-a"))
        self.assertEqual([], h.capi.sends("client-b", "run-a"))

        self.assertEqual([line], h.outcomes.lines("client-a", "location-a", "run-a"), "delivery adds no outcome line")
        self.assertEqual({"registration": 1}, h.outcomes.counts("client-a", "location-a", "run-a")["by_kind"])
        self.assertIsNone(h.capi.read("client-a", "run-a", PERIOD), "a delivery is not a Meta claim")
        self.assertEqual([], h.store.find("client-a", "meta_claim", run_id="run-a"))

        rec = Reconciler(now=h.clock)
        rec.register_source("convert_and_flow", ledger_reading(h.outcomes, h.clock), authoritative=True)
        h.capi.register_source(rec)
        found = records.check_shape("reconciliation", rec.reconcile("client-a", "run-a", PERIOD))
        rows = {row["name"]: row for row in found["sources"]}
        self.assertEqual(("missing", None), (rows["meta"]["state"], rows["meta"]["total"]))
        self.assertFalse(found["trusted"])
        self.assertTrue(any("meta: not reported" in gap for gap in found["gaps"]))
        self.assertEqual(1, rows["convert_and_flow"]["total"], "the CRM count is unchanged by the delivery")

    def test_a_retry_of_the_delivery_is_one_record_and_a_delivered_event_stays_delivered(self):
        h = harness(self)
        line = h.ledger(outcome())
        h.send(line)
        first = h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="sent",
                                       read_at="2026-12-22T14:31:00Z")
        repeat = h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="sent",
                                        read_at="2026-12-22T14:32:00Z")
        self.assertEqual((first, 1), (repeat, repeat["revision"]))
        failed = h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="failed",
                                        read_at="2026-12-22T14:33:00Z")
        self.assertEqual(("failed", 2), (failed["body"]["state"], failed["revision"]))
        delivered = h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="delivered",
                                           receipt="runs/client-a/run-a/meta/receipt-1.json",
                                           read_at="2026-12-22T14:34:00Z")
        self.assertEqual(("delivered", 3), (delivered["body"]["state"], delivered["revision"]))
        self.assertEqual(delivered, h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="delivered",
                                                           read_at="2026-12-22T14:40:00Z"))
        for state in ("sent", "failed", "unknown"):
            with self.assertRaises(Conflict, msg=state):
                h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state=state)
        self.assertEqual("delivered", h.capi.delivery("client-a", "run-a", "submission-1")["body"]["state"])
        self.assertEqual(1, len(h.capi.deliveries("client-a", "run-a")))

        with self.assertRaises(MetaRefusal) as caught:
            h.capi.record_delivery("client-a", "run-a", event_id="not-sent", state="delivered")
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(MetaRefusal) as caught:
            h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="opened")
        self.assertEqual("invalid_input", caught.exception.code)
        with self.assertRaises(MetaRefusal):
            h.capi.record_delivery("client-b", "run-a", event_id="submission-1", state="delivered")
        with self.assertRaises(MetaRefusal):
            h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="delivered", receipt="/etc/passwd")

    def test_meta_claims_are_a_claims_reading_and_never_added_to_crm_conversions(self):
        h = harness(self)
        line = h.ledger(outcome())
        self.assertEqual("done", h.send(line)["state"])
        h.capi.record_delivery("client-a", "run-a", event_id="submission-1", state="delivered",
                               read_at="2026-12-22T14:35:00Z")
        h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["delivery-1"],
                             spend={"amount_minor": 5000, "currency": "USD"}, read_at="2026-12-22T15:00:00Z")
        rec = Reconciler(now=h.clock)
        rec.register_source("convert_and_flow", ledger_reading(h.outcomes, h.clock), authoritative=True)
        self.assertIs(rec, h.capi.register_source(rec))
        found = records.check_shape("reconciliation", rec.reconcile("client-a", "run-a", PERIOD))
        rows = {row["name"]: row for row in found["sources"]}
        self.assertEqual({"convert_and_flow": 1, "meta": 1}, {name: row["total"] for name, row in rows.items()})
        self.assertEqual(("fresh", {"amount_minor": 5000, "currency": "USD"}, False),
                         (rows["meta"]["state"], rows["meta"]["spend"], rows["meta"]["given_by_owner"]))
        self.assertEqual(([], [], []), (found["unmatched"], found["gaps"], found["corrections"]))
        self.assertTrue(found["trusted"])
        self.assertEqual({"registration": 1}, h.outcomes.counts("client-a", "location-a", "run-a")["by_kind"])
        self.assertEqual(1, len(h.outcomes.lines("client-a", "location-a", "run-a")), "claims never add to the ledger")

        h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD,
                             claim_ids=["delivery-1", "claim-9"], spend={"amount_minor": 5000, "currency": "USD"},
                             read_at="2026-12-22T16:00:00Z")
        restated = records.check_shape("reconciliation", rec.reconcile("client-a", "run-a", PERIOD))
        rows = {row["name"]: row for row in restated["sources"]}
        self.assertEqual({"convert_and_flow": 1, "meta": 2}, {name: row["total"] for name, row in rows.items()})
        self.assertEqual(["claim-9"], restated["unmatched"])
        self.assertIn("meta: total corrected from 1 to 2", restated["corrections"])
        self.assertFalse(restated["trusted"])
        self.assertNotIn(3, numbers_in(restated), "Meta's claims and the CRM total are never summed")
        self.assertEqual(1, rows["convert_and_flow"]["total"], "a claim change never moves the CRM total")
        self.assertEqual(1, len(h.outcomes.lines("client-a", "location-a", "run-a")))

        reading = records.check_shape("source_reading", h.capi.read("client-a", "run-a", PERIOD))
        self.assertEqual((2, ["delivery-1", "claim-9"], "2026-12-22T16:00:00Z"),
                         (reading["total"], reading["ids"], reading["read_at"]))
        self.assertEqual(1, len(h.store.find("client-a", "meta_claim")), "a restatement is the next revision")

    def test_meta_claims_alone_are_unmatched_and_untrusted(self):
        h = harness(self)
        h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD,
                             claim_ids=["claim-1", "claim-2"], read_at="2026-12-22T15:00:00Z")
        rec = Reconciler(now=h.clock)
        h.capi.register_source(rec)
        found = records.check_shape("reconciliation", rec.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual(["claim-1", "claim-2"], found["unmatched"])
        self.assertTrue(any("meta: ids cannot be checked" in gap for gap in found["gaps"]))
        self.assertFalse(found["trusted"])
        self.assertIsNone(h.outcomes.lines("client-a", "location-a", "run-a"))
        self.assertEqual(2, found["sources"][0]["total"])

    def test_claims_are_scoped_to_client_run_and_period_and_a_missing_one_is_not_zero(self):
        h = harness(self)
        h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["claim-1"],
                             read_at="2026-12-22T15:00:00Z")
        h.capi.record_claims("client-b", "workspace-b", "location-b", "run-a", PERIOD, claim_ids=["claim-7"],
                             read_at="2026-12-22T15:00:00Z")
        self.assertEqual(["claim-1"], h.capi.read("client-a", "run-a", PERIOD)["ids"])
        self.assertEqual(["claim-7"], h.capi.read("client-b", "run-a", PERIOD)["ids"])
        self.assertIsNone(h.capi.read("client-a", "run-a", OTHER_PERIOD), "not reported is None, never zero")
        self.assertIsNone(h.capi.read("client-a", "run-b", PERIOD))
        self.assertIsNone(h.capi.read("client-c", "run-a", PERIOD))

        h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", OTHER_PERIOD, claim_ids=[],
                             read_at="2026-12-23T15:00:00Z")
        none_claimed = records.check_shape("source_reading", h.capi.read("client-a", "run-a", OTHER_PERIOD))
        self.assertEqual((0, []), (none_claimed["total"], none_claimed["ids"]), "an empty claim is nought")

        claims = [record for record in h.store.find("client-a", "meta_claim", run_id="run-a")
                  if record["body"]["period"] == PERIOD]
        self.assertEqual(1, len(claims), "one claim report per client, run and period")
        before = claims[0]
        same = h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["claim-1"],
                                    read_at="2026-12-22T15:00:00Z")
        self.assertEqual(before["revision"], same["revision"], "the same report again is one record")
        changed = h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["claim-2"],
                                       read_at="2026-12-22T15:00:00Z")
        self.assertEqual(2, changed["revision"])
        self.assertEqual(["claim-2"], h.capi.read("client-a", "run-a", PERIOD)["ids"])

        bad_calls = [
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", {"start": PERIOD["start"]}, claim_ids=[]),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", {"start": PERIOD["end"], "end": PERIOD["start"]}, claim_ids=[]),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", None, claim_ids=[]),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["has space"]),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids="claim-1"),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["claim-1"], spend={"amount_minor": -1, "currency": "USD"}),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["claim-1"], spend={"amount_minor": 5, "currency": "usd"}),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["claim-1"], given_by_owner="yes"),
            lambda: h.capi.record_claims("client-a", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=["claim-1"], read_at="yesterday"),
            lambda: h.capi.record_claims("client-a", "bad workspace", "location-a", "run-a", PERIOD, claim_ids=["claim-1"]),
            lambda: h.capi.record_claims("client-a", "workspace-a", "bad location", "run-a", PERIOD, claim_ids=["claim-1"]),
        ]
        for call in bad_calls:
            with self.assertRaises(MetaRefusal):
                call()
        with self.assertRaises(Refusal):
            h.capi.record_claims("", "workspace-a", "location-a", "run-a", PERIOD, claim_ids=[])
        with self.assertRaises(Refusal):
            h.capi.read("", "run-a", PERIOD)


if __name__ == "__main__":
    unittest.main()
