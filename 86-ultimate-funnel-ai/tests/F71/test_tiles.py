"""F71-A1 to F71-A5 and the F64 app contract: dashboard numbers and tile requests.

F71-A1  Every measure names the phase one record it reads; a saved ledger gives the same numbers as F38.
F71-A2  Tile data makes no model call, returns comparison, source and last reconciliation, and "no data"
        with the reason when the ledger is empty or stale.
F71-A3  A tile request outside the catalogue is refused with what is available and stores nothing.
F71-A4  No number comes without its source, and a period the ledger does not cover is partial.
F71-A5  Visitors, sign-ups and sign-up rate group by audience and page version; a visit count phase one
        marks "not counted" comes back as "not counted", never zero.
"""
import copy
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, validate  # noqa: E402
from ufa.core.contracts.interfaces import Conflict  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, StoreStandIn  # noqa: E402
from ufa.measurement.meta.capi import MetaCapi  # noqa: E402
from ufa.measurement.metrics import BusinessMetrics  # noqa: E402
from ufa.measurement.records import OutcomeLedger  # noqa: E402
from ufa.measurement.reconcile import Reconciler  # noqa: E402
from ufa.studio.tiles import CATALOGUE, FILTERS, GROUPINGS, MEASURES, DashboardTiles  # noqa: E402

example = contract_tests.example
shape = contract_tests.shape

NOW = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
P_RANGE = {"kind": "range", "start": "2026-12-15", "end": "2026-12-21"}
P_UTC = {"start": "2026-12-15T00:00:00Z", "end": "2026-12-22T00:00:00Z"}
COMP_UTC = {"start": "2026-12-08T00:00:00Z", "end": "2026-12-15T00:00:00Z"}
NO_FILTERS = {"campaign_id": None, "source": None, "ad_network": None}

ID = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
TIME = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$"
LINE = r"^[^\r\n]{1,300}$"
DATE = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"

# The F64 shapes, field for field from apps/web/src/lib/contract/tiles.ts.
_PERIOD = {"anyOf": [
    {"type": "object", "additionalProperties": False, "required": ["kind", "days"],
     "properties": {"kind": {"enum": ["days"]}, "days": {"enum": [1, 7, 30]}}},
    {"type": "object", "additionalProperties": False, "required": ["kind", "start", "end"],
     "properties": {"kind": {"enum": ["range"]}, "start": {"type": "string", "pattern": DATE},
                    "end": {"type": "string", "pattern": DATE}}}]}
_FILTERS = {"type": "object", "additionalProperties": False, "required": ["campaign_id", "source", "ad_network"],
            "properties": {"campaign_id": {"anyOf": [{"type": "string", "pattern": ID}, {"type": "null"}]},
                           "source": {"anyOf": [{"type": "string", "pattern": LINE}, {"type": "null"}]},
                           "ad_network": {"anyOf": [{"type": "string", "pattern": LINE}, {"type": "null"}]}}}
_QUERY = {"type": "object", "additionalProperties": False, "required": ["measure", "grouping", "period", "filters"],
          "properties": {"measure": {"enum": list(MEASURES)}, "grouping": {"enum": list(GROUPINGS)},
                         "period": _PERIOD, "filters": _FILTERS}}
_REQUEST = {"type": "object", "additionalProperties": False,
            "required": ["title", "measure", "grouping", "period", "filters"],
            "properties": {"title": {"type": "string", "pattern": LINE}, "measure": {"enum": list(MEASURES)},
                           "grouping": {"enum": list(GROUPINGS)}, "period": _PERIOD, "filters": _FILTERS}}
_VALUE = {"anyOf": [{"type": "number"}, {"enum": ["not counted"]}]}
_ROW = {"type": "object", "additionalProperties": False, "required": ["row_key", "row_label", "value", "comparison"],
        "properties": {"row_key": {"type": "string", "pattern": ID}, "row_label": {"type": "string", "pattern": LINE},
                       "value": _VALUE, "comparison": {"anyOf": [_VALUE, {"type": "null"}]}}}
_DATA = {"type": "object", "additionalProperties": False,
         "required": ["request", "comparison_period", "rows", "source", "last_reconciled_at", "partial", "no_data_reason"],
         "properties": {"request": _QUERY, "comparison_period": {"anyOf": [_PERIOD, {"type": "null"}]},
                        "rows": {"type": "array", "items": _ROW}, "source": {"type": "string", "pattern": LINE},
                        "last_reconciled_at": {"anyOf": [{"type": "string", "pattern": TIME}, {"type": "null"}]},
                        "partial": {"type": "boolean"},
                        "no_data_reason": {"anyOf": [{"type": "string", "pattern": LINE}, {"type": "null"}]}}}
APP_CARD_KINDS = ("tile_data", "tile_request")


def check_tile_data(payload):
    found = validate.problems(payload, _DATA, "F64")
    keys = [row.get("row_key") for row in (payload.get("rows") or []) if isinstance(row, dict)]
    if len(set(keys)) != len(keys):
        found.append(validate.Problem("rows", "repeated", "row keys are unique"))
    if not payload.get("rows") and not payload.get("no_data_reason"):
        found.append(validate.Problem("no_data_reason", "missing", "an empty tile says why"))
    if found:
        raise records.ContractError("tile-data", found)
    return payload


def check_tile_request(payload):
    found = validate.problems(payload, _REQUEST, "F64")
    if found:
        raise records.ContractError("tile-request", found)
    return payload


class StudioStore(StoreStandIn):
    """StoreStandIn that checks and keeps F64's two tile card kinds beside the phase one events."""

    def __init__(self, **more):
        super().__init__(**more)
        self.app_cards = []

    def emit(self, event):
        if event.get("event_type") == "card" and event.get("card_kind") in APP_CARD_KINDS:
            for field in ("schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                          "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures",
                          "content", "next_actions"):
                if field not in event:
                    raise records.ContractError("card_event", [validate.Problem(field, "missing", "is required")])
            if event["state"] != "done" or event["record"] != {"kind": "campaign", "id": event["run_id"]}:
                raise records.ContractError("card_event", [validate.Problem("state", "not_allowed", "not a tile card")])
            (check_tile_data if event["card_kind"] == "tile_data" else check_tile_request)(event["content"])
            for known in self.app_cards:
                if (known["client_id"], known["event_id"]) == (event["client_id"], event["event_id"]):
                    if known == event:
                        return copy.deepcopy(known)
                    raise Conflict("this event id is already used for another event")
            self.app_cards.append(copy.deepcopy(event))
            return copy.deepcopy(event)
        return super().emit(event)

    def events(self, client_id, run_id, *, after=None):
        base = super().events(client_id, run_id, after=after)
        mine = [copy.deepcopy(event) for event in self.app_cards
                if (event["client_id"], event["run_id"]) == (client_id, run_id)]
        return base + mine


def money(minor, currency="USD"):
    return {"amount_minor": minor, "currency": currency}


def line(number=1, **changes):
    base = {"record_id": f"line-{number}", "provider_key": f"delivery-{number}", "outcome_key": f"result-{number}",
            "unit_id": f"visit-{number}", "assigned_at": "2026-12-15T10:00:00Z", "arm": "A",
            "experiment_id": "experiment-1", "page_key": "solo", "audience_tag": "solo",
            "first_source": "meta:ad-1", "latest_source": "meta:ad-1",
            "event_at": "2026-12-16T12:00:00Z", "arrived_at": "2026-12-16T12:00:00Z",
            "outcome_kind": "registration", "status": "confirmed", "record_type": "outcome",
            "environment": "live", "value": None}
    base.update(changes)
    return example("assignment_outcome", **base)


def assignment(number=1, **changes):
    at = changes.pop("assigned_at", "2026-12-15T10:00:00Z")
    defaults = {"record_type": "assignment", "outcome_key": None, "outcome_kind": None, "status": "received",
                "assigned_at": at, "event_at": at, "arrived_at": changes.pop("arrived_at", at)}
    defaults.update(changes)
    return line(number, **defaults)


def outcome(number=1, **changes):
    defaults = {"unit_id": "visit-1", "event_at": "2026-12-18T12:00:00Z", "arrived_at": "2026-12-18T12:00:00Z"}
    defaults.update(changes)
    return line(number, **defaults)


def reading(minor=30000, currency="USD", *, read_at="2026-12-22T00:00:00Z", total=42, owner=False, ids=()):
    return {"read_at": read_at, "total": total, "spend": None if minor is None else money(minor, currency),
            "ids": list(ids), "given_by_owner": owner}


class FixedReconciliation:
    def __init__(self, value):
        self.value = value

    def reconcile(self, client_id, run_id, period):
        return copy.deepcopy(self.value)


def make_command(action, inputs, *, client_id="client-a", run_id="run-a", command_id="command-1",
                 request_key="request-1", origin=None):
    fields = dict(client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                  command_id=command_id, request_key=request_key, source_channel="chat",
                  principal={"kind": "owner", "id": "owner-1"}, binding_id="binding-a", action=action,
                  target={"kind": "funnel", "id": run_id}, expected_revision=0,
                  inputs=copy.deepcopy(inputs), approval_refs=[])
    if origin is not None:
        fields["origin"] = copy.deepcopy(origin)
    return records.new("command", **fields)


def tile_inputs(measure="sign_ups", grouping="funnel", period=None, filters=None):
    return {"measure": measure, "grouping": grouping, "period": copy.deepcopy(period or P_RANGE),
            "filters": copy.deepcopy(filters or NO_FILTERS)}


def request_inputs(*, title="Sign-ups by audience, last 7 days", measure="sign_ups", grouping="audience",
                   period=None, filters=None):
    return {"title": title, "measure": measure, "grouping": grouping,
            "period": copy.deepcopy(period or {"kind": "days", "days": 7}),
            "filters": copy.deepcopy(filters or NO_FILTERS)}


class World:
    def __init__(self, *, now=NOW, recon=None, store=None, source_period=None):
        self.clock = Clock(now)
        self.store = store if store is not None else StudioStore(now=self.clock)
        self.ledger = OutcomeLedger(self.store)
        self.recon = recon if recon is not None else Reconciler(now=self.clock)
        if recon is None:
            period = copy.deepcopy(source_period or P_UTC)
            self.recon.register_source("meta", lambda client_id, run_id, asked: reading(
                30000, read_at=records.time_text(self.clock())) if asked == period else None)
        self.tiles = DashboardTiles(self.ledger, self.recon, store=self.store, location_id="location-a",
                                    now=self.clock)

    def record(self, *lines):
        for item in lines:
            self.ledger.record(item)

    def data(self, measure="sign_ups", grouping="funnel", *, period=None, filters=None, action="tile.data",
             origin=None, command_id="command-1", request_key="request-1"):
        inputs = tile_inputs(measure, grouping, period, filters)
        command = make_command(action, inputs, origin=origin, command_id=command_id, request_key=request_key)
        return self.tiles.handle(command)

    def request(self, inputs, *, origin=None, command_id="req-1", request_key="req-key-1"):
        return self.tiles.handle(make_command("tile.request", inputs, origin=origin,
                                              command_id=command_id, request_key=request_key))


def rows_by_key(payload):
    return {row["row_key"]: row for row in payload["rows"]}


# ---- F71-A1 ---------------------------------------------------------------------------------------------------
class TestF71A1CatalogueAndSameNumbersAsF38(unittest.TestCase):
    def test_the_catalogue_is_the_fixed_list_and_every_measure_names_its_record(self):
        self.assertEqual(("visitors", "sign_ups", "sign_up_rate", "bookings", "attendance", "sales", "cost_per_result"),
                         MEASURES)
        self.assertEqual(("funnel", "audience", "page_version", "source", "ad_network", "ad", "day"), GROUPINGS)
        self.assertEqual(("campaign_id", "source", "ad_network"), FILTERS)
        self.assertEqual(set(MEASURES), set(CATALOGUE["measures"]))
        self.assertEqual(set(GROUPINGS), set(CATALOGUE["groupings"]))
        self.assertEqual(set(FILTERS), set(CATALOGUE["filters"]))
        for name in MEASURES:
            entry = CATALOGUE["measures"][name]
            self.assertIn("F36", entry["reads"], name)
            self.assertIn("F38", entry["reads"], name)
            self.assertTrue(entry["source"])
            self.assertNotIn("\n", entry["source"])
            self.assertLessEqual(len(entry["source"]), 300)
            validate.problems({"source": entry["source"]}, {"type": "object", "properties": {"source": {"type": "string", "pattern": LINE}}}, "F64")
        self.assertIn("F37", CATALOGUE["measures"]["cost_per_result"]["reads"])

    def saved(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1", arm="A", audience_tag="solo", assigned_at="2026-12-15T10:00:00Z"),
            assignment(2, unit_id="visit-2", arm="B", audience_tag="creators", assigned_at="2026-12-16T10:00:00Z"),
            assignment(3, unit_id="visit-old", arm="A", audience_tag="solo", assigned_at="2026-12-14T10:00:00Z"),
            outcome(4, unit_id="visit-1", audience_tag="solo", outcome_key="reg-1",
                    event_at="2026-12-16T12:00:00Z", arrived_at="2026-12-16T12:00:00Z"),
            outcome(5, unit_id="visit-2", arm="B", audience_tag="creators", outcome_key="reg-2",
                    event_at="2026-12-17T12:00:00Z", arrived_at="2026-12-17T12:00:00Z"),
            outcome(6, unit_id="visit-1", audience_tag="solo", outcome_kind="booking", outcome_key="book-1",
                    event_at="2026-12-17T13:00:00Z", arrived_at="2026-12-17T13:00:00Z"),
            outcome(7, unit_id="visit-1", audience_tag="solo", outcome_kind="attendance", outcome_key="attend-1",
                    status="attended", event_at="2026-12-18T10:00:00Z", arrived_at="2026-12-18T10:00:00Z"),
            outcome(8, unit_id="visit-1", audience_tag="solo", outcome_kind="sale", outcome_key="order-1",
                    value=money(10000), event_at="2026-12-18T12:00:00Z", arrived_at="2026-12-18T12:00:00Z"),
            outcome(9, unit_id="visit-1", audience_tag="solo", outcome_kind="refund", outcome_key="refund-1",
                    status="refunded", value=money(4000), event_at="2026-12-19T12:00:00Z",
                    arrived_at="2026-12-19T12:00:00Z"),
        )
        return world

    def test_tile_data_gives_the_same_numbers_as_f38_on_the_saved_ledger(self):
        world = self.saved()
        f38 = BusinessMetrics(world.ledger, world.recon, location_id="location-a", now=world.clock)
        figures = {item["name"]: item for item in f38.figures("client-a", "run-a", P_UTC)}
        expected = {
            "visitors": figures["registrations"]["denominator"],
            "sign_ups": figures["registrations"]["value"],
            "sign_up_rate": figures["registrations"]["value"] / figures["registrations"]["denominator"],
            "bookings": figures["qualified_bookings"]["value"],
            "attendance": figures["show_rate"]["value"],
            "sales": figures["net_sales"]["value"],
            "cost_per_result": figures["cost_per_verified_outcome"]["value"],
        }
        self.assertEqual({"visitors": 2, "sign_ups": 2, "sign_up_rate": 1.0, "bookings": 1, "attendance": 1.0,
                          "sales": 6000, "cost_per_result": 7500.0}, expected)
        for measure in MEASURES:
            answer = world.data(measure, "funnel", command_id=f"c-{measure}", request_key=f"r-{measure}")
            self.assertEqual("done", answer["state"], answer["message"])
            payload = check_tile_data(answer["details"])
            self.assertEqual(1, len(payload["rows"]), measure)
            row = payload["rows"][0]
            self.assertEqual(("funnel_run-a", "run-a"), (row["row_key"], row["row_label"]), measure)
            self.assertEqual(expected[measure], row["value"], f"{measure} disagrees with F38")
            self.assertEqual(CATALOGUE["measures"][measure]["source"], payload["source"])
            self.assertEqual("2026-12-22T00:00:00Z", payload["last_reconciled_at"])
            self.assertFalse(payload["partial"])
            self.assertIsNone(payload["no_data_reason"])
        visitors = world.data("visitors", "funnel")["details"]
        self.assertEqual(1, visitors["rows"][0]["comparison"], "the period before (visit-old) is compared")
        rate = world.data("sign_up_rate", "funnel")["details"]
        self.assertEqual(0.0, rate["rows"][0]["comparison"], "no sign-up in the period before, one visitor")

    def test_visitors_is_the_f38_denominator_when_one_visitor_is_assigned_in_two_experiments(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1", experiment_id="experiment-1", arm="A",
                       assigned_at="2026-12-15T10:00:00Z"),
            assignment(2, unit_id="visit-1", experiment_id="experiment-2", arm="A",
                       assigned_at="2026-12-16T10:00:00Z"),
            outcome(3, unit_id="visit-1", experiment_id="experiment-1", outcome_key="reg-1",
                    event_at="2026-12-17T12:00:00Z", arrived_at="2026-12-17T12:00:00Z"),
        )
        f38 = BusinessMetrics(world.ledger, world.recon, location_id="location-a", now=world.clock)
        figures = {item["name"]: item for item in f38.figures("client-a", "run-a", P_UTC)}
        self.assertEqual((1, 2), (figures["registrations"]["value"], figures["registrations"]["denominator"]))
        visitors = rows_by_key(world.data("visitors", "funnel")["details"])
        self.assertEqual(figures["registrations"]["denominator"], visitors["funnel_run-a"]["value"],
                         "tile visitors counts F38's first assignments per experiment and unit, not distinct units")
        rate = rows_by_key(world.data("sign_up_rate", "funnel")["details"])
        self.assertEqual(0.5, rate["funnel_run-a"]["value"], "sign-up rate divides by the same denominator")

    def test_grouping_by_funnel_lists_each_campaign_with_its_offer_name(self):
        world = World()
        for record in ({**example("campaign"), "offer_name": "Solo offer"},
                       {**example("campaign"), "run_id": "run-b", "offer_name": "Creators offer"}):
            world.store.put("campaign", record)
        world.record(
            assignment(1, unit_id="visit-1", run_id="run-a"),
            outcome(2, unit_id="visit-1", run_id="run-a", outcome_key="reg-a"),
            assignment(3, unit_id="visit-2", run_id="run-b", page_key="creators", audience_tag="creators"),
            outcome(4, unit_id="visit-2", run_id="run-b", page_key="creators", audience_tag="creators",
                    outcome_key="reg-b"),
        )
        answer = world.data("sign_ups", "funnel")
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual([("funnel_run-a", "Solo offer", 1), ("funnel_run-b", "Creators offer", 1)],
                         [(row["row_key"], row["row_label"], row["value"]) for row in payload["rows"]])
        one = world.data("sign_ups", "funnel", filters={"campaign_id": "run-b", "source": None, "ad_network": None})
        self.assertEqual(["funnel_run-b"], [row["row_key"] for row in one["details"]["rows"]])

    def test_with_no_campaign_filter_every_grouping_adds_up_all_campaigns_of_the_client(self):
        world = World()
        for client_id, run_id, location_id in (("client-a", "run-new", "location-a"), ("client-a", "run-a", "location-a"),
                                               ("client-a", "run-b", "location-b"), ("client-z", "run-z", "location-a")):
            world.store.put("campaign", {**example("campaign"), "client_id": client_id, "run_id": run_id,
                                         "location_id": location_id})
        # The same visitor id in two campaigns is two visitors, as each campaign counts it on its own.
        world.record(
            assignment(1, run_id="run-a", unit_id="visit-1", arm="A"),
            outcome(2, run_id="run-a", unit_id="visit-1", outcome_key="reg-a"),
            assignment(3, run_id="run-b", location_id="location-b", unit_id="visit-1", arm="A"),
            assignment(4, run_id="run-b", location_id="location-b", unit_id="visit-2", arm="B",
                       first_source="google:ad-9", latest_source="google:ad-9"),
            assignment(5, run_id="run-b", location_id="location-b", unit_id="visit-old", arm="A",
                       assigned_at="2026-12-14T10:00:00Z"),
            assignment(6, client_id="client-z", run_id="run-z", unit_id="visit-z", arm="A"),
        )
        found = {}
        for grouping in ("source", "ad_network", "ad", "audience", "page_version", "day"):
            answer = world.data("visitors", grouping, command_id=f"c-{grouping}", request_key=f"r-{grouping}")
            self.assertEqual("done", answer["state"], answer["message"])
            found[grouping] = {key: row["value"] for key, row in rows_by_key(check_tile_data(answer["details"])).items()}
        self.assertEqual({
            "source": {"source_meta:ad-1": 2, "source_google:ad-9": 1},
            "ad_network": {"ad_network_meta": 2, "ad_network_google": 1},
            "ad": {"ad_ad-1": 2, "ad_ad-9": 1}, "audience": {"audience_solo": 3},
            "page_version": {"page_version_A": 2, "page_version_B": 1},
            "day": {"day_2026-12-15": 3, "day_2026-12-18": "not counted"},
        }, found)
        rate = rows_by_key(world.data("sign_up_rate", "source", command_id="c-rate", request_key="r-rate")["details"])
        self.assertEqual((0.5, 0.0), (rate["source_meta:ad-1"]["value"], rate["source_meta:ad-1"]["comparison"]),
                         "one sign-up of two visitors over both campaigns, and the period before over both too")
        one = world.data("visitors", "source", filters={"campaign_id": "run-a", "source": None, "ad_network": None},
                         command_id="c-one", request_key="r-one")["details"]
        self.assertEqual({"source_meta:ad-1": 1}, {row["row_key"]: row["value"] for row in one["rows"]})

    def test_two_locations_may_use_the_same_provider_key(self):
        world = World()
        for number, run_id, location_id in ((1, "run-a", "location-a"), (2, "run-b", "location-b")):
            world.store.put("campaign", {**example("campaign"), "client_id": "client-a", "run_id": run_id,
                                         "location_id": location_id})
            world.record(outcome(number, run_id=run_id, location_id=location_id, provider_key="contact-7"))
        found = {}
        for grouping in ("funnel", "source", "audience"):
            answer = world.data("sign_ups", grouping, command_id=f"c-{grouping}", request_key=f"r-{grouping}")
            found[grouping] = {key: row["value"] for key, row in rows_by_key(answer["details"]).items()}
        self.assertEqual({"funnel": {"funnel_run-a": 1, "funnel_run-b": 1}, "source": {"source_meta:ad-1": 2},
                          "audience": {"audience_solo": 2}}, found)

    def by_group(self, world, measure, grouping, filters=None):
        answer = world.data(measure, grouping, filters=filters, command_id=f"c-{measure}-{grouping}-{bool(filters)}",
                            request_key=f"r-{measure}-{grouping}-{bool(filters)}")
        self.assertEqual("done", answer["state"], answer["message"])
        return {key: row["value"] for key, row in rows_by_key(check_tile_data(answer["details"])).items()}

    def test_a_visit_a_sale_and_a_refund_on_different_days_add_up_to_the_funnel_total(self):
        world = World()
        world.store.put("campaign", {**example("campaign"), "client_id": "client-a", "run_id": "run-a",
                                     "location_id": "location-a"})
        world.record(
            assignment(1, unit_id="visit-1"),
            outcome(2, unit_id="visit-1", outcome_kind="sale", outcome_key="order-1", value=money(500)),
            outcome(3, unit_id="visit-1", outcome_kind="refund", outcome_key="refund-1", status="refunded",
                    value=money(100), event_at="2026-12-19T12:00:00Z", arrived_at="2026-12-19T12:00:00Z"),
            outcome(4, unit_id="never-assigned", outcome_kind="sale", outcome_key="order-2", value=money(9000)))
        for filters in (None, {"campaign_id": "run-a", "source": None, "ad_network": None}):
            with self.subTest(filters=filters):
                days = self.by_group(world, "sales", "day", filters)
                self.assertEqual({"day_2026-12-15": 0, "day_2026-12-18": 500, "day_2026-12-19": -100}, days)
                self.assertEqual({"funnel_run-a": sum(days.values())}, self.by_group(world, "sales", "funnel", filters))
                self.assertEqual({"day_2026-12-15": 0, "day_2026-12-18": 0, "day_2026-12-19": 0},
                                 self.by_group(world, "sign_ups", "day", filters))
                self.assertEqual({"day_2026-12-15": 1, "day_2026-12-18": "not counted", "day_2026-12-19": "not counted"},
                                 self.by_group(world, "visitors", "day", filters))

    def test_a_result_taken_back_on_a_later_day_or_from_another_source_is_not_counted(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1"),
            outcome(2, unit_id="visit-1", outcome_kind="sale", outcome_key="order-1", value=money(500)),
            outcome(3, unit_id="visit-1", record_type="status_change", outcome_kind="sale", outcome_key="order-1",
                    status="refunded", first_source=None, latest_source=None,
                    event_at="2026-12-19T12:00:00Z", arrived_at="2026-12-19T12:00:00Z"))
        self.assertEqual({"funnel_run-a": 0}, self.by_group(world, "sales", "funnel"))
        self.assertEqual({"day_2026-12-15": 0, "day_2026-12-18": 0, "day_2026-12-19": 0},
                         self.by_group(world, "sales", "day"))
        self.assertEqual({"source_meta:ad-1": 0, "source_unknown": 0}, self.by_group(world, "sales", "source"))


# ---- F71-A2 ---------------------------------------------------------------------------------------------------
class TestF71A2NoModelComparisonAndNoData(unittest.TestCase):
    def test_both_commands_register_with_no_model_and_answer_through_the_dispatcher(self):
        world = World()
        world.record(assignment(1), outcome(2, outcome_key="reg-1"))
        dispatcher = stand_ins.DispatcherStandIn(world.store, now=world.clock)
        world.tiles.register(dispatcher)
        for action in ("tile.data", "tile.request"):
            self.assertIn(action, dispatcher.no_model_commands())
        with self.assertRaises(Conflict):
            world.tiles.register(dispatcher)
        inputs = tile_inputs("sign_ups", "funnel")
        answer = dispatcher.submit(make_command("tile.data", inputs, command_id="d1", request_key="rd1"))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual(1, payload["rows"][0]["value"])
        self.assertEqual(payload, world.store.app_cards[0]["content"])
        requested = dispatcher.submit(make_command("tile.request", request_inputs(), command_id="d2",
                                                   request_key="rd2"))
        self.assertEqual("done", requested["state"], requested["message"])
        check_tile_request(requested["details"])

    def test_comparison_period_source_and_last_reconciliation_time_are_returned(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1", assigned_at="2026-12-15T10:00:00Z"),
            outcome(2, unit_id="visit-1", outcome_key="reg-1", event_at="2026-12-16T12:00:00Z",
                    arrived_at="2026-12-16T12:00:00Z"),
            assignment(3, unit_id="visit-2", assigned_at="2026-12-15T10:00:00Z"),
            outcome(4, unit_id="visit-2", outcome_key="reg-2", event_at="2026-12-18T12:00:00Z",
                    arrived_at="2026-12-18T12:00:00Z"),
            assignment(5, unit_id="visit-3", assigned_at="2026-12-09T10:00:00Z"),
            outcome(6, unit_id="visit-3", outcome_key="reg-3", event_at="2026-12-10T12:00:00Z",
                    arrived_at="2026-12-10T12:00:00Z"),
        )
        answer = world.data("sign_ups", "funnel", period={"kind": "days", "days": 7})
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual({"kind": "days", "days": 7}, payload["comparison_period"])
        self.assertEqual(CATALOGUE["measures"]["sign_ups"]["source"], payload["source"])
        self.assertEqual("2026-12-22T00:00:00Z", payload["last_reconciled_at"])
        self.assertFalse(payload["partial"])
        self.assertEqual([{"row_key": "funnel_run-a", "row_label": "run-a", "value": 2, "comparison": 1}],
                         payload["rows"])

    def test_empty_ledger_returns_no_data_with_the_reason(self):
        world = World()
        answer = world.data("visitors", "funnel", period={"kind": "days", "days": 7})
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual([], payload["rows"])
        self.assertTrue(payload["no_data_reason"].startswith("no data:"))
        self.assertIn("empty", payload["no_data_reason"])
        self.assertTrue(payload["partial"])
        self.assertEqual({"kind": "days", "days": 7}, payload["comparison_period"])
        self.assertEqual("2026-12-22T00:00:00Z", payload["last_reconciled_at"])
        self.assertTrue(payload["source"])

    def test_stale_ledger_returns_no_data_with_the_reason(self):
        clock = Clock(NOW)
        stale = Reconciler(now=clock)
        stale.register_source("meta", lambda client_id, run_id, period: reading(
            30000, read_at="2026-12-20T00:00:00Z"))
        world = World(recon=stale)
        world.record(assignment(1), outcome(2, outcome_key="reg-1"))
        answer = world.data("sign_ups", "funnel", period={"kind": "days", "days": 7})
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual([], payload["rows"])
        self.assertTrue(payload["no_data_reason"].startswith("no data:"))
        self.assertIn("stale", payload["no_data_reason"])
        self.assertIn("meta", payload["no_data_reason"])
        self.assertTrue(payload["partial"])
        self.assertEqual("2026-12-20T00:00:00Z", payload["last_reconciled_at"])

    def test_tile_data_refuses_a_measure_or_period_outside_the_catalogue(self):
        world = World()
        for inputs in (tile_inputs("profit"), tile_inputs("sign_ups", "country"),
                       tile_inputs(period={"kind": "days", "days": 3}),
                       tile_inputs(filters={"campaign_id": None, "source": None}),
                       {**tile_inputs(), "extra": 1}):
            with self.assertRaises(records.ContractError, msg=inputs):
                world.tiles.handle(make_command("tile.data", inputs))


# ---- F71-A3 ---------------------------------------------------------------------------------------------------
class TestF71A3TileRequestChecking(unittest.TestCase):
    def assert_refused(self, world, inputs, available_words):
        answer = world.request(inputs)
        self.assertEqual("refused", answer["state"], answer)
        self.assertEqual("invalid_input", answer["failure_code"])
        self.assertEqual("never", answer["retry"])
        self.assertTrue(answer["recovery_action"])
        self.assertEqual(answer, records.check("result", answer))
        self.assertIn("Available", answer["message"])
        for word in available_words:
            self.assertIn(word, answer["message"], answer["message"])
        self.assertEqual([], world.store.app_cards)
        self.assertEqual([], world.store.events("client-a", "run-a"))
        self.assertEqual([], world.store.find("client-a", "campaign"))
        return answer

    def test_measure_grouping_filter_or_period_outside_the_catalogue_is_refused_with_available(self):
        world = World()
        answer = self.assert_refused(world, request_inputs(measure="profit"), MEASURES)
        self.assertEqual(list(MEASURES), answer["details"]["available"]["measures"])
        self.assertTrue(any("profit" in text for text in answer["details"]["problems"]))
        self.assert_refused(world, request_inputs(grouping="country"), GROUPINGS)
        self.assert_refused(world, request_inputs(filters={**NO_FILTERS, "country": "US"}), FILTERS)
        self.assert_refused(world, request_inputs(filters={"campaign_id": None, "source": 7, "ad_network": None}),
                            FILTERS)
        self.assert_refused(world, request_inputs(filters={"campaign_id": None, "source": None}), FILTERS)
        self.assert_refused(world, request_inputs(period={"kind": "days", "days": 3}),
                            ["1, 7 or 30 full days before today (UTC)", "YYYY-MM-DD"])
        self.assert_refused(world, request_inputs(period={"kind": "range", "start": "2026-12-20",
                                                          "end": "2026-12-10"}), ["YYYY-MM-DD"])
        self.assert_refused(world, request_inputs(period={"kind": "weeks", "weeks": 2}), ["YYYY-MM-DD"])
        both = self.assert_refused(world, request_inputs(measure="profit", grouping="country"), ["profit", "country"])
        self.assertEqual(list(MEASURES), both["details"]["available"]["measures"])
        self.assertEqual(list(GROUPINGS), both["details"]["available"]["groupings"])
        self.assertLessEqual(len(both["message"]), 300)
        self.assertEqual([], both["object_refs"])

    def test_a_refused_request_through_the_dispatcher_stores_no_tile(self):
        world = World()
        dispatcher = stand_ins.DispatcherStandIn(world.store, now=world.clock)
        world.tiles.register(dispatcher)
        answer = dispatcher.submit(make_command("tile.request", request_inputs(measure="profit"),
                                                command_id="d1", request_key="rd1"))
        self.assertEqual("refused", answer["state"])
        self.assertEqual("invalid_input", answer["failure_code"])
        self.assertIn("visitors", answer["message"])
        self.assertEqual([], world.store.app_cards)

    def test_a_checked_request_returns_the_tile_request_payload_and_its_card(self):
        world = World()
        inputs = request_inputs()
        answer = world.request(inputs, origin={"door": "app", "ref": "studio:chat-1"})
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        payload = check_tile_request(answer["details"])
        self.assertEqual(inputs, payload)
        cards = world.store.app_cards
        self.assertEqual(1, len(cards))
        self.assertEqual(("tile_request", payload, {"kind": "campaign", "id": "run-a"}),
                         (cards[0]["card_kind"], cards[0]["content"], cards[0]["record"]))
        self.assertEqual({"door": "app", "ref": "studio:chat-1"}, cards[0]["origin"])
        self.assertEqual([], world.store.find("client-a", "campaign"), "a checked request writes no tile record")
        again = world.request(inputs, origin={"door": "app", "ref": "studio:chat-1"},
                              command_id="req-2", request_key="req-key-2")
        self.assertEqual(payload, again["details"])
        self.assertEqual(1, len(world.store.app_cards), "the same request is one card")
        plain = world.request(request_inputs(title="Visitors, last 7 days", measure="visitors", grouping="funnel"))
        self.assertEqual("done", plain["state"], plain["message"])
        self.assertEqual(2, len(world.store.app_cards))
        self.assertNotIn("origin", world.store.app_cards[-1])

    def test_broken_request_structure_raises_and_unsupported_action_is_refused(self):
        world = World()
        for inputs in ({"measure": "sign_ups", "grouping": "audience", "period": {"kind": "days", "days": 7},
                        "filters": NO_FILTERS},
                       request_inputs(title="two\nlines"),
                       request_inputs(title=""),
                       {**request_inputs(), "extra": 1},
                       request_inputs(measure=7)):
            with self.assertRaises(records.ContractError, msg=inputs):
                world.request(inputs)
        self.assertEqual([], world.store.app_cards)
        unsupported = world.tiles.handle(make_command("tile.explode", {}))
        self.assertEqual(("refused", "unsupported"), (unsupported["state"], unsupported["failure_code"]))


# ---- F71-A4 ---------------------------------------------------------------------------------------------------
class TestF71A4SourceAndPartial(unittest.TestCase):
    def test_every_number_is_returned_with_its_source(self):
        world = World()
        world.record(assignment(1), outcome(2, outcome_key="reg-1"), outcome(3, outcome_key="book-1",
                                                                            outcome_kind="booking"))
        for measure in MEASURES:
            for grouping in ("funnel", "audience"):
                answer = world.data(measure, grouping, command_id=f"c-{measure}-{grouping}",
                                    request_key=f"r-{measure}-{grouping}")
                self.assertEqual("done", answer["state"], answer["message"])
                payload = check_tile_data(answer["details"])
                self.assertTrue(payload["source"], measure)
                self.assertIn("F36", payload["source"])
                self.assertIn("F38", payload["source"])
                if measure == "cost_per_result":
                    self.assertIn("F37", payload["source"])

    def test_a_period_the_ledger_does_not_cover_is_marked_partial(self):
        late = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)
        world = World(now=late, source_period={"start": "2026-12-15T00:00:00Z", "end": "2026-12-19T00:00:00Z"})
        world.record(
            assignment(1, unit_id="visit-1", assigned_at="2026-12-17T10:00:00Z"),
            outcome(2, unit_id="visit-1", outcome_key="reg-1", event_at="2026-12-18T12:00:00Z",
                    arrived_at="2026-12-18T12:00:00Z"),
        )
        period = {"kind": "range", "start": "2026-12-15", "end": "2026-12-18"}
        open_start = world.data("sign_ups", "funnel", period=period)
        self.assertEqual("done", open_start["state"], open_start["message"])
        self.assertTrue(open_start["details"]["partial"], "the ledger starts after the period starts")
        self.assertEqual([1], [row["value"] for row in open_start["details"]["rows"]])

        world.record(assignment(9, unit_id="visit-old", assigned_at="2026-12-14T10:00:00Z"))
        covered = world.data("sign_ups", "funnel", period=period)
        self.assertFalse(covered["details"]["partial"], "ledger covers the period from before start to read time")
        self.assertEqual([1], [row["value"] for row in covered["details"]["rows"]])

    def test_one_campaign_that_covers_the_period_does_not_hide_one_that_does_not(self):
        read_to_the_end = {"run-a": "2026-12-22T00:00:00Z", "run-b": "2026-12-22T00:00:00Z"}
        one_not_read = {**read_to_the_end, "run-b": "2026-12-21T12:00:00Z"}
        for name, b_starts, read_at, partial in (
                ("both cover it", "2026-12-14T10:00:00Z", read_to_the_end, False),
                ("run-b starts late", "2026-12-20T10:00:00Z", read_to_the_end, True),
                ("run-b ends early", "2026-12-14T10:00:00Z", one_not_read, True)):
            with self.subTest(name):
                recon = Reconciler(now=Clock(NOW))
                recon.register_source("meta", lambda client_id, run_id, asked: reading(read_at=read_at[run_id]))
                world = World(recon=recon)
                for run_id, starts in (("run-a", "2026-12-14T10:00:00Z"), ("run-b", b_starts)):
                    world.store.put("campaign", {**example("campaign"), "client_id": "client-a", "run_id": run_id,
                                                 "location_id": "location-a"})
                    world.record(assignment(f"{run_id}-1", run_id=run_id, assigned_at=starts),
                                 outcome(f"{run_id}-2", run_id=run_id, event_at="2026-12-20T12:00:00Z",
                                         arrived_at="2026-12-20T12:00:00Z"))
                payload = check_tile_data(world.data("sign_ups", "funnel")["details"])
                self.assertEqual({"funnel_run-a", "funnel_run-b"}, set(rows_by_key(payload)))
                self.assertIs(partial, payload["partial"])

    def test_reconciliation_for_another_window_marks_partial_and_withholds_cost(self):
        other = {"start": "2026-12-01T00:00:00Z", "end": "2026-12-08T00:00:00Z"}
        recon = shape("reconciliation", period=other, trusted=True, gaps=[], unmatched=[], corrections=[],
                      sources=[{"name": "meta", "state": "fresh", "read_at": "2026-12-19T12:00:00Z", "total": 42,
                                "spend": money(30000), "given_by_owner": False}])
        world = World(now=datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc), recon=FixedReconciliation(recon))
        world.record(assignment(1, assigned_at="2026-12-17T10:00:00Z"),
                     outcome(2, outcome_key="reg-1", event_at="2026-12-18T12:00:00Z",
                             arrived_at="2026-12-18T12:00:00Z"))
        period = {"kind": "range", "start": "2026-12-15", "end": "2026-12-18"}
        answer = world.data("cost_per_result", "funnel", period=period)
        payload = check_tile_data(answer["details"])
        self.assertTrue(payload["partial"])
        self.assertEqual("not counted", payload["rows"][0]["value"], "spend for another window is not used")
        self.assertIn("F37", payload["source"])
        self.assertEqual("2026-12-19T12:00:00Z", payload["last_reconciled_at"])

    def test_without_any_reconciliation_a_period_after_the_last_record_is_partial(self):
        world = World()
        world.tiles.reconciliation = None
        world.tiles.metrics.reconciliation = None
        world.record(assignment(1, assigned_at="2026-12-15T10:00:00Z"),
                     outcome(2, outcome_key="reg-1", event_at="2026-12-16T12:00:00Z",
                             arrived_at="2026-12-16T12:00:00Z"))
        answer = world.data("sign_ups", "funnel", period=P_RANGE)
        payload = check_tile_data(answer["details"])
        self.assertTrue(payload["partial"])
        self.assertIsNone(payload["last_reconciled_at"])
        self.assertEqual([1], [row["value"] for row in payload["rows"]])


# ---- F71-A5 ---------------------------------------------------------------------------------------------------
class TestF71A5GroupingsAndNotCounted(unittest.TestCase):
    def test_visitors_sign_ups_and_rate_group_by_audience_and_page_version(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1", arm="A", audience_tag="solo", assigned_at="2026-12-15T10:00:00Z"),
            assignment(2, unit_id="visit-2", arm="A", audience_tag="solo", assigned_at="2026-12-15T11:00:00Z"),
            assignment(3, unit_id="visit-3", arm="B", audience_tag="creators", assigned_at="2026-12-16T10:00:00Z"),
            assignment(4, unit_id="visit-4", arm="B", audience_tag="creators", assigned_at="2026-12-16T11:00:00Z"),
            assignment(5, unit_id="visit-old", arm="A", audience_tag="solo", assigned_at="2026-12-09T10:00:00Z"),
            assignment(6, unit_id="visit-older", arm="A", audience_tag="solo", assigned_at="2026-12-14T10:00:00Z"),
            outcome(7, unit_id="visit-1", arm="A", audience_tag="solo", outcome_key="reg-1",
                    event_at="2026-12-16T12:00:00Z", arrived_at="2026-12-16T12:00:00Z"),
            outcome(8, unit_id="visit-3", arm="B", audience_tag="creators", outcome_key="reg-3",
                    event_at="2026-12-17T12:00:00Z", arrived_at="2026-12-17T12:00:00Z"),
            outcome(9, unit_id="visit-4", arm=None, audience_tag="creators", outcome_key="reg-4",
                    event_at="2026-12-18T12:00:00Z", arrived_at="2026-12-18T12:00:00Z"),
            outcome(10, unit_id="visit-old", arm="A", audience_tag="solo", outcome_key="reg-old",
                    event_at="2026-12-10T12:00:00Z", arrived_at="2026-12-10T12:00:00Z"),
        )
        by_audience = {measure: {row["row_key"]: row["value"]
                                 for row in world.data(measure, "audience")["details"]["rows"]}
                       for measure in ("visitors", "sign_ups", "sign_up_rate")}
        self.assertEqual({"audience_solo": 2, "audience_creators": 2}, by_audience["visitors"])
        self.assertEqual({"audience_solo": 1, "audience_creators": 2}, by_audience["sign_ups"])
        self.assertEqual({"audience_solo": 0.5, "audience_creators": 1.0}, by_audience["sign_up_rate"])
        by_version = {measure: {row["row_key"]: row["value"]
                                for row in world.data(measure, "page_version")["details"]["rows"]}
                      for measure in ("visitors", "sign_ups", "sign_up_rate")}
        self.assertEqual({"page_version_A": 2, "page_version_B": 2}, by_version["visitors"])
        self.assertEqual({"page_version_A": 1, "page_version_B": 2}, by_version["sign_ups"],
                         "an outcome with no arm joins its visitor's assigned arm B")
        self.assertEqual({"page_version_A": 0.5, "page_version_B": 1.0}, by_version["sign_up_rate"])
        labels = {row["row_key"]: row["row_label"] for row in world.data("visitors", "audience")["details"]["rows"]}
        self.assertEqual({"audience_solo": "solo", "audience_creators": "creators"}, labels)
        versions = {row["row_key"]: row["row_label"]
                    for row in world.data("visitors", "page_version")["details"]["rows"]}
        self.assertEqual({"page_version_A": "Version A", "page_version_B": "Version B"}, versions)
        visitor_rows = rows_by_key(world.data("visitors", "audience")["details"])
        self.assertEqual(2, visitor_rows["audience_solo"]["comparison"],
                         "the comparison period is compared for the same row")
        self.assertIsNone(visitor_rows["audience_creators"]["comparison"])

    def test_a_visit_count_phase_one_marks_not_counted_comes_back_not_counted_never_zero(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1", arm="A", audience_tag="solo", assigned_at="2026-12-15T10:00:00Z"),
            outcome(2, unit_id="visit-1", arm="A", audience_tag="solo", outcome_key="reg-1",
                    event_at="2026-12-16T12:00:00Z", arrived_at="2026-12-16T12:00:00Z"),
            outcome(3, unit_id="visit-9", arm=None, assigned_at=None, audience_tag="creators",
                    outcome_key="reg-9", event_at="2026-12-17T12:00:00Z", arrived_at="2026-12-17T12:00:00Z"),
        )
        audience = rows_by_key(world.data("visitors", "audience")["details"])
        self.assertEqual(1, audience["audience_solo"]["value"])
        self.assertEqual("not counted", audience["audience_creators"]["value"])
        self.assertNotEqual(0, audience["audience_creators"]["value"])
        rates = rows_by_key(world.data("sign_up_rate", "audience")["details"])
        self.assertEqual(1.0, rates["audience_solo"]["value"])
        self.assertEqual("not counted", rates["audience_creators"]["value"])
        sign_ups = rows_by_key(world.data("sign_ups", "audience")["details"])
        self.assertEqual({"audience_solo": 1, "audience_creators": 1},
                         {key: row["value"] for key, row in sign_ups.items()})
        versions = rows_by_key(world.data("visitors", "page_version")["details"])
        self.assertEqual(1, versions["page_version_A"]["value"])
        self.assertEqual("not counted", versions["page_version_unknown"]["value"])

    def test_a_ledger_with_outcomes_but_no_assignments_marks_visitors_not_counted(self):
        world = World()
        world.record(outcome(1, unit_id="visit-9", arm=None, assigned_at=None,
                             outcome_key="reg-9", event_at="2026-12-16T12:00:00Z", arrived_at="2026-12-16T12:00:00Z"))
        payload = world.data("visitors", "funnel")["details"]
        self.assertEqual("not counted", payload["rows"][0]["value"])
        rate = world.data("sign_up_rate", "funnel")["details"]
        self.assertEqual("not counted", rate["rows"][0]["value"])
        self.assertEqual(1, world.data("sign_ups", "funnel")["details"]["rows"][0]["value"])

    def test_source_ad_network_ad_groupings_and_filters(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1", first_source="meta:ad-1", latest_source="meta:ad-1",
                       assigned_at="2026-12-15T10:00:00Z"),
            outcome(2, unit_id="visit-1", first_source="meta:ad-1", latest_source="meta:ad-1", outcome_key="reg-1",
                    event_at="2026-12-16T12:00:00Z", arrived_at="2026-12-16T12:00:00Z"),
            assignment(3, unit_id="visit-2", first_source="google:ad-2", latest_source="google:ad-2",
                       assigned_at="2026-12-15T11:00:00Z"),
            outcome(4, unit_id="visit-2", first_source="google:ad-2", latest_source="google:ad-2", outcome_key="reg-2",
                    event_at="2026-12-16T13:00:00Z", arrived_at="2026-12-16T13:00:00Z"),
        )
        sources = rows_by_key(world.data("sign_ups", "source")["details"])
        self.assertEqual({"source_meta:ad-1": 1, "source_google:ad-2": 1},
                         {key: row["value"] for key, row in sources.items()})
        networks = rows_by_key(world.data("visitors", "ad_network")["details"])
        self.assertEqual({"ad_network_meta": 1, "ad_network_google": 1},
                         {key: row["value"] for key, row in networks.items()})
        ads = rows_by_key(world.data("sign_ups", "ad")["details"])
        self.assertEqual({"ad_ad-1": 1, "ad_ad-2": 1}, {key: row["value"] for key, row in ads.items()})
        meta = world.data("visitors", "ad_network", filters={"campaign_id": None, "source": None, "ad_network": "meta"})
        self.assertEqual([("ad_network_meta", 1)], [(row["row_key"], row["value"]) for row in meta["details"]["rows"]])
        none = world.data("sign_ups", "source", filters={"campaign_id": None, "source": "tiktok:ad-9", "ad_network": None})
        self.assertEqual([], none["details"]["rows"])
        self.assertIn("filters", none["details"]["no_data_reason"])

    def test_day_grouping_compares_the_matching_day_before(self):
        world = World()
        world.record(
            assignment(1, unit_id="visit-1", assigned_at="2026-12-15T10:00:00Z"),
            outcome(2, unit_id="visit-1", outcome_key="reg-1", event_at="2026-12-15T12:00:00Z",
                    arrived_at="2026-12-15T12:00:00Z"),
            assignment(3, unit_id="visit-2", assigned_at="2026-12-16T10:00:00Z"),
            outcome(4, unit_id="visit-2", outcome_key="reg-2", event_at="2026-12-16T12:00:00Z",
                    arrived_at="2026-12-16T12:00:00Z"),
            assignment(5, unit_id="visit-3", assigned_at="2026-12-09T10:00:00Z"),
            outcome(6, unit_id="visit-3", outcome_key="reg-3", event_at="2026-12-09T12:00:00Z",
                    arrived_at="2026-12-09T12:00:00Z"),
        )
        answer = world.data("sign_ups", "day", period={"kind": "days", "days": 7})
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual([("day_2026-12-15", "2026-12-15", 1, None),
                          ("day_2026-12-16", "2026-12-16", 1, 1)],
                         [(row["row_key"], row["row_label"], row["value"], row["comparison"]) for row in payload["rows"]])

    def test_cost_per_result_is_not_counted_when_spend_cannot_be_split_by_the_grouping(self):
        world = World()
        world.record(assignment(1), outcome(2, outcome_key="reg-1"))
        audience = check_tile_data(world.data("cost_per_result", "audience")["details"])
        self.assertEqual("not counted", audience["rows"][0]["value"])
        self.assertIn("F37", audience["source"])
        filtered = check_tile_data(world.data("cost_per_result", "funnel",
                                              filters={"campaign_id": None, "source": "meta:ad-1",
                                                       "ad_network": None})["details"])
        self.assertEqual("not counted", filtered["rows"][0]["value"])
        funnel = check_tile_data(world.data("cost_per_result", "funnel")["details"])
        self.assertEqual(30000.0, funnel["rows"][0]["value"])

    def test_tile_cards_are_stored_through_the_frozen_card_event_contract(self):
        store = StoreStandIn(now=Clock(NOW))
        world = World(store=store)
        world.record(assignment(1), outcome(2, outcome_key="reg-1"))
        answer = world.data("sign_ups", "funnel")
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        events = world.store.events("client-a", "run-a")
        self.assertEqual(1, len(events))
        self.assertEqual(("card", "tile_data", "done", payload, {"kind": "campaign", "id": "run-a"}),
                         (events[0]["event_type"], events[0]["card_kind"], events[0]["state"],
                          events[0]["content"], events[0]["record"]))
        requested = world.request(request_inputs())
        self.assertEqual("done", requested["state"], requested["message"])
        requested_payload = check_tile_request(requested["details"])
        events = world.store.events("client-a", "run-a")
        self.assertEqual(2, len(events))
        self.assertEqual(("card", "tile_request", "done", requested_payload, {"kind": "campaign", "id": "run-a"}),
                         (events[1]["event_type"], events[1]["card_kind"], events[1]["state"],
                          events[1]["content"], events[1]["record"]))


class TestF71DaysPeriodAndStoredReads(unittest.TestCase):
    def test_one_day_cost_per_result_reads_the_full_day_phase_one_stored(self):
        self.assertIn("1, 7 or 30 full days before today (UTC)", CATALOGUE["periods"])
        clock = Clock(datetime(2026, 12, 22, 14, 3, 27, tzinfo=timezone.utc))
        store = StudioStore(now=clock)
        capi = MetaCapi(store=store, now=clock)
        window = {"start": "2026-12-21T00:00:00Z", "end": "2026-12-22T00:00:00Z"}
        capi.record_claims("client-a", "workspace-a", "location-a", "run-a", window, claim_ids=[],
                           spend=money(30000), read_at="2026-12-22T06:00:00Z")
        recon = Reconciler(now=clock)
        capi.register_source(recon)
        ledger = OutcomeLedger(store)
        ledger.record(assignment(1, unit_id="visit-1", assigned_at="2026-12-21T00:00:00Z"))
        ledger.record(outcome(2, unit_id="visit-1", outcome_key="reg-1", event_at="2026-12-21T12:00:00Z",
                              arrived_at="2026-12-21T12:00:00Z"))
        tiles = DashboardTiles(ledger, recon, store=store, location_id="location-a", now=clock)
        answer = tiles.handle(make_command(
            "tile.data", tile_inputs("cost_per_result", "funnel", period={"kind": "days", "days": 1})))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual(30000.0, payload["rows"][0]["value"])
        self.assertEqual("2026-12-22T06:00:00Z", payload["last_reconciled_at"])
        self.assertFalse(payload["partial"])

    def test_one_day_tile_asks_the_reconciler_for_one_window_all_day(self):
        window = {"start": "2026-12-21T00:00:00Z", "end": "2026-12-22T00:00:00Z"}
        asked = []

        def source(client_id, run_id, period):
            asked.append((period["start"], period["end"]))
            return reading(30000, read_at="2026-12-22T06:00:00Z") if period == window else None

        recon = Reconciler()
        recon.register_source("meta", source)
        for at in (datetime(2026, 12, 22, 14, 3, 27, tzinfo=timezone.utc),
                   datetime(2026, 12, 22, 18, 40, 0, tzinfo=timezone.utc)):
            world = World(now=at, recon=recon)
            world.record(assignment(1, unit_id="visit-1", assigned_at="2026-12-21T10:00:00Z"),
                         outcome(2, unit_id="visit-1", outcome_key="reg-1", event_at="2026-12-21T12:00:00Z",
                                 arrived_at="2026-12-21T12:00:00Z"))
            answer = world.data("sign_ups", "funnel", period={"kind": "days", "days": 1})
            self.assertEqual("done", answer["state"], answer["message"])
            self.assertEqual(1, rows_by_key(answer["details"])["funnel_run-a"]["value"])
        self.assertEqual([(window["start"], window["end"])] * 2, asked)
        self.assertEqual(1, len(set(asked)))

    def test_stored_daily_reconciliation_gives_the_last_reconciled_time(self):
        at = datetime(2026, 12, 22, 14, 3, 27, tzinfo=timezone.utc)
        store = StudioStore(now=Clock(at))
        body = shape("reconciliation", period=P_UTC, trusted=True, gaps=[], unmatched=[], corrections=[],
                     sources=[{"name": "meta", "state": "fresh", "read_at": "2026-12-22T06:00:00Z", "total": 42,
                               "spend": None, "given_by_owner": False}])
        store.put("daily_reconciliation", records.new(
            "stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
            run_id="run-a", kind="daily_reconciliation", record_id="2026-12-21:run-a", revision=1, body=body))
        recon = Reconciler(now=Clock(at))
        recon.register_source("meta", lambda client_id, run_id, period: None)
        world = World(now=at, recon=recon, store=store)
        world.record(assignment(1, unit_id="visit-1", assigned_at="2026-12-21T10:00:00Z"),
                     outcome(2, unit_id="visit-1", outcome_key="reg-1", event_at="2026-12-21T12:00:00Z",
                             arrived_at="2026-12-21T12:00:00Z"))
        answer = world.data("sign_ups", "funnel", period={"kind": "days", "days": 7})
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual("2026-12-22T06:00:00Z", payload["last_reconciled_at"])
        self.assertEqual([1], [row["value"] for row in payload["rows"]])

    def test_stored_daily_reconciliation_covers_the_days_period_end_so_it_is_not_partial(self):
        at = datetime(2026, 12, 22, 14, 3, 27, tzinfo=timezone.utc)
        store = StudioStore(now=Clock(at))
        window = {"start": "2026-12-21T00:00:00Z", "end": "2026-12-22T00:00:00Z"}
        body = shape("reconciliation", period=window, trusted=True, gaps=[], unmatched=[], corrections=[],
                     sources=[{"name": "meta", "state": "fresh", "read_at": "2026-12-22T06:00:00Z", "total": 42,
                               "spend": None, "given_by_owner": False}])
        store.put("daily_reconciliation", records.new(
            "stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
            run_id="run-a", kind="daily_reconciliation", record_id="2026-12-21:run-a", revision=1, body=body))
        recon = Reconciler(now=Clock(at))
        recon.register_source("meta", lambda client_id, run_id, period: None)
        world = World(now=at, recon=recon, store=store)
        world.record(assignment(1, unit_id="visit-1", assigned_at="2026-12-21T00:00:00Z"),
                     outcome(2, unit_id="visit-1", outcome_key="reg-1", event_at="2026-12-21T12:00:00Z",
                             arrived_at="2026-12-21T12:00:00Z"))
        answer = world.data("sign_ups", "funnel", period={"kind": "days", "days": 1})
        self.assertEqual("done", answer["state"], answer["message"])
        payload = check_tile_data(answer["details"])
        self.assertEqual("2026-12-22T06:00:00Z", payload["last_reconciled_at"])
        self.assertFalse(payload["partial"], "the stored daily read covers the end of the days period")
        self.assertEqual([1], [row["value"] for row in payload["rows"]])

    def test_a_store_that_refuses_the_card_makes_tile_data_raise(self):
        class RefusingStore(StudioStore):
            def emit(self, event):
                raise records.ContractError("card_event", [validate.Problem("card_kind", "not_allowed", "refused")])

        world = World(store=RefusingStore(now=Clock(NOW)))
        world.record(assignment(1), outcome(2, outcome_key="reg-1"))
        with self.assertRaises(records.ContractError):
            world.data("sign_ups", "funnel")


if __name__ == "__main__":
    unittest.main()
