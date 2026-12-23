"""F35 events: native form exceptions, TikTok pair event_id reuse, missing-cookie safety, data layer and readings."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.core.contracts import interfaces, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import PERIOD  # noqa: E402
from ufa.measurement import channels  # noqa: E402
from ufa.measurement.reconcile import Reconciler  # noqa: E402

GOOGLE = {"ga4_measurement_id": "G-TEST0001", "ads_customer_id": "AW-1234567",
          "registration_label": "reg-label-a", "purchase_label": "purchase-label-a",
          "primary_goal": "ufa_registration_confirmed"}
TIKTOK = {"pixel_id": "CTESTPIXEL01", "advertiser_id": "7000000001",
          "primary_goal": "ufa_registration_confirmed"}


def google(client="client-a", location="location-a", **changes):
    return channels.bind_google(client, location, **{**GOOGLE, **changes})


def tiktok(client="client-a", location="location-a", **changes):
    return channels.bind_tiktok(client, location, **{**TIKTOK, **changes})


class TestNativeFormExceptions(unittest.TestCase):
    def lead(self, form="convert_and_flow_native", **changes):
        return {"native_form": form, "event": "ufa_native_lead", "lead_id": "lead-1", **changes}

    def test_a_native_lead_uses_its_lead_record_and_never_a_page_view(self):
        for binding, form, sender, reason in (
            (google(), "convert_and_flow_native", "convert_and_flow", "native_form_exception"),
            (google(), "tiktok_in_app", None, "platform_has_no_route_for_this_native_form"),
            (tiktok(), "tiktok_in_app", "tiktok_native", "native_form_exception"),
            (tiktok(), "convert_and_flow_native", "convert_and_flow", "native_form_exception"),
        ):
            answer = channels.native_form_lead(binding, self.lead(form))
            self.assertEqual({
                "admitted": True, "native_form": form, "lead_event": "ufa_native_lead", "lead_id": "lead-1",
                "sender": sender, "web_events": [], "page_view": False, "reason": reason,
            }, answer, (binding["platform"], form))

    def test_a_native_form_lead_refuses_web_events_and_unsafe_detail(self):
        for binding in (google(), tiktok()):
            for bad in (self.lead(event="ufa_page_view"), self.lead(event="ufa_registration_confirmed"),
                        self.lead(event="ufa_chat_reply"), self.lead(form="unknown"), self.lead(lead_id=""),
                        self.lead(lead_id="bad id"), "not a lead"):
                with self.assertRaises(channels.ChannelRefusal, msg=(binding["platform"], bad)):
                    channels.native_form_lead(binding, bad)
            for unsafe, code in ((self.lead(email="owner@example.com"), "pii"),
                                 (self.lead(note="owner@example.com"), "pii"),
                                 (self.lead(api_key="x"), "secret"),
                                 (self.lead(note="Bearer abc123secret"), "secret")):
                with self.assertRaises(channels.ChannelRefusal) as caught:
                    channels.native_form_lead(binding, unsafe)
                self.assertIn(code, channels.list_ids(caught.exception.problems))
        tampered = dict(google(), native_form_exceptions={"convert_and_flow_native": "convert_and_flow"})
        tampered["allowed_events"] = ["ufa_native_lead"]
        with self.assertRaises(channels.ChannelRefusal):
            channels.native_form_lead(tampered, self.lead())

    def test_no_web_tag_route_claims_a_native_lead(self):
        for binding in (google(), tiktok()):
            self.assertNotIn("ufa_native_lead", binding["allowed_events"])
            self.assertNotIn("ufa_chat_reply", binding["allowed_events"])
            self.assertNotIn("ufa_native_lead", {row["event"] for row in channels.sender_matrix(binding)})
            with self.assertRaises(channels.ChannelRefusal):
                channels.data_layer_for_event("client-a", binding, "ufa_native_lead", event_id="ev-1")
            account = binding["pixel_id"] if binding["platform"] == "tiktok" else binding["ga4_measurement_id"]
            self.assertEqual({"allowed": False, "reason": "native_lead_uses_lead_record"},
                             channels.destination_isolation(binding, {"account_id": account, "event": "ufa_native_lead"}))
        with self.assertRaises(channels.ChannelRefusal):
            channels.tiktok_pixel_and_events_api(tiktok(), "ufa_native_lead", event_id="ev-1")


class TestTikTokPixelAndEventsApiPairing(unittest.TestCase):
    def test_the_intentional_pair_shares_the_event_name_and_event_id(self):
        binding = tiktok()
        event_id = channels.event_id_for(binding, "ufa_registration_confirmed")
        self.assertTrue(channels.plain_id(event_id))
        self.assertEqual(event_id, channels.event_id_for(binding, "ufa_registration_confirmed"))
        self.assertNotEqual(event_id, channels.event_id_for(binding, "ufa_purchase"))
        self.assertNotEqual(event_id, channels.event_id_for(tiktok(client="client-b"), "ufa_registration_confirmed"))
        self.assertNotEqual(event_id, channels.event_id_for(google(), "ufa_registration_confirmed"))
        for event in ("ufa_registration_confirmed", "ufa_purchase"):
            shared = channels.event_id_for(binding, event)
            pair = channels.tiktok_pixel_and_events_api(binding, event, event_id=shared)
            self.assertEqual({"platform": "tiktok", "event": event, "dedupe_key": "event_id", "event_id": shared,
                              "routes": ["pixel", "events_api"], "paired": True,
                              "reason": "same_event_name_and_event_id_on_both_routes"}, pair)
            self.assertEqual(2, len(pair["routes"]))
            self.assertEqual(event, pair["event"])
            self.assertEqual(shared, pair["event_id"])
        with self.assertRaises(channels.ChannelRefusal):
            channels.event_id_for(binding, "ufa_video_view")
        tampered = dict(binding, pairing={})
        with self.assertRaises(channels.ChannelRefusal):
            channels.event_id_for(tampered, "ufa_registration_confirmed")

    def test_without_a_shared_event_id_or_pixel_only_one_route_sends(self):
        binding = tiktok()
        single = channels.tiktok_pixel_and_events_api(binding, "ufa_registration_confirmed")
        self.assertEqual({"platform": "tiktok", "event": "ufa_registration_confirmed", "dedupe_key": "event_id",
                          "event_id": None, "routes": ["events_api"], "paired": False,
                          "reason": "one_sender_without_a_shared_event_id"}, single)
        server = channels.tiktok_pixel_and_events_api(binding, "ufa_purchase", event_id="ev-042",
                                                      client_has_pixel_snippet=False)
        self.assertEqual((["events_api"], False, "ev-042", "one_sender_when_the_pixel_is_not_on_the_page"),
                         (server["routes"], server["paired"], server["event_id"], server["reason"]))
        browser = channels.tiktok_pixel_and_events_api(binding, "ufa_page_view", event_id="ev-043")
        self.assertEqual((["pixel"], False, "ev-043", "browser_only_signal"),
                         (browser["routes"], browser["paired"], browser["event_id"], browser["reason"]))
        for bad in ("bad id", 7):
            with self.assertRaises(channels.ChannelRefusal):
                channels.tiktok_pixel_and_events_api(binding, "ufa_purchase", event_id=bad)
        with self.assertRaises(channels.ChannelRefusal):
            channels.tiktok_pixel_and_events_api(binding, "ufa_purchase", event_id="ev-1", client_has_pixel_snippet="yes")

    def test_pairing_refuses_other_platforms_events_and_tampered_bindings(self):
        with self.assertRaises(channels.ChannelRefusal):
            channels.tiktok_pixel_and_events_api(google(), "ufa_purchase", event_id="ev-1")
        for event in ("ufa_video_view", "ufa_refund", "click", None):
            with self.assertRaises(channels.ChannelRefusal, msg=repr(event)):
                channels.tiktok_pixel_and_events_api(tiktok(), event, event_id="ev-1")
        tampered = dict(tiktok(), pairing={})
        with self.assertRaises(channels.ChannelRefusal):
            channels.tiktok_pixel_and_events_api(tampered, "ufa_purchase", event_id="ev-1")


class TestSafeMissingCookieBehaviour(unittest.TestCase):
    GRANTED = {"consent": {"ad_storage": "granted"}}

    def test_a_missing_empty_or_denied_cookie_never_fails_an_event(self):
        for platform in ("google", "tiktok"):
            for cookies in (None, {}, {"consent": {}}, {"consent": {"ad_storage": "denied"}},
                            {"consent": {"ad_storage": "unknown"}}):
                self.assertEqual({"cookies": {}, "click_ref": None, "source_precision": "visit", "dropped": [],
                                  "ad_storage": "denied"},
                                 channels.safe_click_reference(platform, cookies), (platform, cookies))
        binding = tiktok()
        self.assertIsNone(channels.safe_click_reference("tiktok", None)["click_ref"])
        pair = channels.tiktok_pixel_and_events_api(binding, "ufa_registration_confirmed",
                                                    event_id=channels.event_id_for(binding, "ufa_registration_confirmed"))
        self.assertTrue(pair["paired"])
        google_pair = channels.safe_click_reference("google", None)
        self.assertEqual("visit", google_pair["source_precision"])
        self.assertTrue(channels.destination_isolation(google(), {"account_id": "G-TEST0001", "event": "ufa_page_view"})["allowed"])

    def test_granted_consent_preserves_the_available_click_reference(self):
        google_cookies = {**self.GRANTED, "gclid": "gclid-abc123456", "gbraid": "gbraid-abc", "wbraid": "wbraid-abc",
                          "ad_id": "ad-1", "ufa_click_id": "visit-1"}
        kept = channels.safe_click_reference("google", google_cookies)
        self.assertEqual("granted", kept["ad_storage"])
        self.assertEqual({"kind": "gclid", "value": "gclid-abc123456"}, kept["click_ref"])
        self.assertEqual("ad", kept["source_precision"])
        self.assertEqual(["ad_id", "gbraid", "gclid", "ufa_click_id", "wbraid"], sorted(kept["cookies"]))
        self.assertEqual([], kept["dropped"])
        for kind, value in (("gbraid", "gbraid-abc"), ("wbraid", "wbraid-abc")):
            answer = channels.safe_click_reference("google", {**self.GRANTED, kind: value})
            self.assertEqual({"kind": kind, "value": value}, answer["click_ref"])
            self.assertEqual("ad", answer["source_precision"])
        ad_only = channels.safe_click_reference("google", {**self.GRANTED, "ad_id": "ad-1"})
        self.assertEqual((None, "ad_set", {"ad_id": "ad-1"}),
                         (ad_only["click_ref"], ad_only["source_precision"], ad_only["cookies"]))
        visit = channels.safe_click_reference("google", {"ufa_click_id": "visit-1"})
        self.assertEqual((None, "known_contact_link", {"ufa_click_id": "visit-1"}),
                         (visit["click_ref"], visit["source_precision"], visit["cookies"]))
        tiktok_kept = channels.safe_click_reference("tiktok", {**self.GRANTED, "ttclid": "ttclid-abc123", "gclid": "gclid-abc123456"})
        self.assertEqual(("ttclid", "ttclid-abc123", {"ttclid": "ttclid-abc123"}),
                         (tiktok_kept["click_ref"]["kind"], tiktok_kept["click_ref"]["value"], tiktok_kept["cookies"]))
        self.assertEqual([], tiktok_kept["dropped"])

    def test_denied_consent_drops_ad_ids_and_cross_network_ids_are_ignored(self):
        denied = channels.safe_click_reference("google", {"consent": {"ad_storage": "denied"},
                                                          "gclid": "gclid-abc123456", "ad_id": "ad-1", "ufa_click_id": "visit-1"})
        self.assertEqual((None, "known_contact_link", {"ufa_click_id": "visit-1"}, ["ad_id", "gclid"], "denied"),
                         (denied["click_ref"], denied["source_precision"], denied["cookies"], denied["dropped"], denied["ad_storage"]))
        missing = channels.safe_click_reference("google", {"gclid": "gclid-abc123456"})
        self.assertEqual((None, "visit", {}, ["gclid"]),
                         (missing["click_ref"], missing["source_precision"], missing["cookies"], missing["dropped"]))
        tiktok_denied = channels.safe_click_reference("tiktok", {"ttclid": "ttclid-abc123"})
        self.assertEqual(([], {}, ["ttclid"]), (list(tiktok_denied["cookies"]), tiktok_denied["cookies"], tiktok_denied["dropped"]))
        google_no_tiktok = channels.safe_click_reference("google", {**self.GRANTED, "ttclid": "ttclid-abc123"})
        self.assertEqual(({}, []), (google_no_tiktok["cookies"], google_no_tiktok["dropped"]))

    def test_bad_values_unknown_cookies_and_personal_detail_are_dropped_or_ignored(self):
        granted = {**self.GRANTED, "gclid": "short", "ufa_click_id": "bad id", "session": "abc"}
        answer = channels.safe_click_reference("google", granted)
        self.assertEqual(({}, None, "visit", ["gclid", "ufa_click_id"]),
                         (answer["cookies"], answer["click_ref"], answer["source_precision"], answer["dropped"]))
        self.assertNotIn("session", answer["cookies"])
        pii = channels.safe_click_reference("tiktok", {**self.GRANTED, "ttclid": "owner@example.com", "ad_id": "ad-1"})
        self.assertEqual(({"ad_id": "ad-1"}, ["ttclid"], "ad_set"),
                         (pii["cookies"], pii["dropped"], pii["source_precision"]))
        self.assertNotIn("owner@example.com", repr(pii))
        for bad in ([], "cookie", 5):
            with self.assertRaises(channels.ChannelRefusal):
                channels.safe_click_reference("google", bad)
        with self.assertRaises(channels.ChannelRefusal):
            channels.safe_click_reference("google", {"consent": "granted"})
        with self.assertRaises(channels.ChannelRefusal):
            channels.safe_click_reference("meta", None)


class TestDataLayerEvents(unittest.TestCase):
    def test_the_data_layer_carries_the_internal_name_and_allowed_fields_only(self):
        binding = google()
        layer = channels.data_layer_for_event("client-a", binding, "ufa_form_open", event_id="ev-041",
                                              properties={"promise": "p03", "release": "r07"})
        self.assertEqual({"event": "ufa_form_open", "event_id": "ev-041", "environment": "live",
                          "promise": "p03", "release": "r07"}, layer)
        preview = channels.data_layer_for_event("client-a", binding, "ufa_registration_confirmed", event_id="ev-042",
                                                properties={"experiment": "e05", "arm": "B"}, environment="preview")
        self.assertEqual(("preview", "e05", "B"), (preview["environment"], preview["experiment"], preview["arm"]))
        purchase = channels.data_layer_for_event("client-a", binding, "ufa_purchase", event_id="ev-043",
                                                 properties={"value": 1900, "currency": "USD", "transaction_id": "txn-1",
                                                             "promise": "p03"})
        self.assertEqual({"event": "ufa_purchase", "event_id": "ev-043", "environment": "live", "value": 1900,
                          "currency": "USD", "transaction_id": "txn-1", "promise": "p03"}, purchase)
        video = channels.data_layer_for_event("client-a", binding, "ufa_video_view", event_id="ev-044",
                                              properties={"promise": "p03"})
        self.assertEqual({"event": "ufa_video_view", "event_id": "ev-044", "environment": "live", "promise": "p03"}, video)
        empty = channels.data_layer_for_event("client-a", binding, "ufa_page_view", event_id="ev-045")
        self.assertEqual({"event": "ufa_page_view", "event_id": "ev-045", "environment": "live"}, empty)

    def test_personal_detail_secrets_and_unknown_fields_are_refused(self):
        binding = google()
        cases = [
            ({"email": "owner@example.com"}, "pii"),
            ({"promise": "owner@example.com"}, "pii"),
            ({"promise": "+1 555 123 4567"}, "pii"),
            ({"promise": "Bearer abc123secret"}, "secret"),
            ({"api_key": "x"}, "secret"),
            ({"unknown": "x"}, "not_allowed"),
            ({"promise": {"nested": 1}}, "wrong_type"),
            ({"value": 1900}, "not_allowed"),
        ]
        for properties, code in cases:
            with self.assertRaises(channels.ChannelRefusal, msg=properties) as caught:
                channels.data_layer_for_event("client-a", binding, "ufa_form_open", event_id="ev-1", properties=properties)
            self.assertIn(code, channels.list_ids(caught.exception.problems))
        with self.assertRaises(channels.ChannelRefusal) as caught:
            channels.data_layer_for_event("client-a", binding, "ufa_page_view", event_id="ev-1",
                                          properties={"promise": "a" * 301})
        self.assertIn("bad_form", channels.list_ids(caught.exception.problems))

    def test_a_purchase_needs_its_exact_value_currency_and_transaction(self):
        binding = google()
        for properties, code in (
            ({"currency": "USD", "transaction_id": "txn-1"}, "missing"),
            ({"value": 1900, "transaction_id": "txn-1"}, "missing"),
            ({"value": 1900, "currency": "USD"}, "missing"),
            ({"value": 1900, "currency": "usd", "transaction_id": "txn-1"}, "bad_form"),
            ({"value": -1, "currency": "USD", "transaction_id": "txn-1"}, "bad_form"),
            ({"value": True, "currency": "USD", "transaction_id": "txn-1"}, "bad_form"),
            ({"value": float("nan"), "currency": "USD", "transaction_id": "txn-1"}, "bad_form"),
        ):
            with self.assertRaises(channels.ChannelRefusal, msg=properties) as caught:
                channels.data_layer_for_event("client-a", binding, "ufa_purchase", event_id="ev-1", properties=properties)
            self.assertIn(code, channels.list_ids(caught.exception.problems), properties)

    def test_a_data_layer_event_is_scoped_to_its_client_and_allowed_events(self):
        binding = google()
        with self.assertRaises(interfaces.NoClient):
            channels.data_layer_for_event("", binding, "ufa_page_view", event_id="ev-1")
        for client in ("client-b", "client c"):
            with self.assertRaises(channels.ChannelRefusal):
                channels.data_layer_for_event(client, binding, "ufa_page_view", event_id="ev-1")
        for event in ("ufa_refund", "click", "ufa_native_lead", None):
            with self.assertRaises(channels.ChannelRefusal, msg=repr(event)):
                channels.data_layer_for_event("client-a", binding, event, event_id="ev-1")
        with self.assertRaises(channels.ChannelRefusal):
            channels.data_layer_for_event("client-a", binding, "ufa_page_view", event_id="bad id")
        with self.assertRaises(channels.ChannelRefusal):
            channels.data_layer_for_event("client-a", binding, "ufa_page_view", event_id="ev-1", environment="staging")
        with self.assertRaises(channels.ChannelRefusal):
            channels.data_layer_for_event("client-a", binding, "ufa_page_view", event_id="ev-1", properties="not a mapping")
        tampered = dict(binding, allowed_events=["ufa_page_view"])
        with self.assertRaises(channels.ChannelRefusal):
            channels.data_layer_for_event("client-a", tampered, "ufa_page_view", event_id="ev-1")


class TestChannelReadingsAndReconciliation(unittest.TestCase):
    def reading(self, platform, recorded, **more):
        return channels.channel_reading(platform, recorded, read_at="2026-12-22T14:30:00Z", **more)

    def test_a_channel_reading_counts_each_outcome_once_and_keeps_unknown_null(self):
        self.assertIsNone(self.reading("google", None))
        empty = records.check_shape("source_reading", self.reading("google", []))
        self.assertEqual((0, [], None, False), (empty["total"], empty["ids"], empty["spend"], empty["given_by_owner"]))
        events = [
            {"event": "ufa_registration_confirmed", "event_id": "ev-1", "environment": "live", "outcome_key": "sub-1"},
            {"event": "ufa_registration_confirmed", "event_id": "ev-1", "environment": "live", "outcome_key": "sub-1"},
            {"event": "ufa_registration_confirmed", "event_id": "ev-2", "environment": "live", "outcome_key": "sub-1"},
            {"event": "ufa_purchase", "event_id": "ev-3", "environment": "live", "outcome_key": "txn-1"},
            {"event": "ufa_registration_confirmed", "event_id": "ev-4", "environment": "live"},
            {"event": "ufa_registration_confirmed", "event_id": "ev-9", "environment": "test"},
        ]
        found = self.reading("google", events, spend={"amount_minor": 5000, "currency": "USD"})
        self.assertEqual({"read_at": "2026-12-22T14:30:00Z", "total": 3, "spend": {"amount_minor": 5000, "currency": "USD"},
                          "ids": ["ev-4", "sub-1", "txn-1"], "given_by_owner": False}, found)
        self.assertIsNone(self.reading("tiktok", events)["spend"])

    def test_a_channel_reading_refuses_bad_inputs(self):
        for bad in ({"event": "ufa_purchase"}, {"event": "click", "event_id": "e", "environment": "live"},
                    {"event": "ufa_purchase", "event_id": "bad id", "environment": "live"},
                    {"event": "ufa_purchase", "event_id": "e", "environment": "staging"},
                    {"event": "ufa_purchase", "event_id": "e", "environment": "live", "outcome_key": "bad id"}):
            with self.assertRaises(channels.ChannelRefusal, msg=bad):
                self.reading("google", [bad])
        with self.assertRaises(channels.ChannelRefusal):
            self.reading("meta", [])
        with self.assertRaises(channels.ChannelRefusal):
            self.reading("google", "not a list")
        with self.assertRaises(channels.ChannelRefusal):
            channels.channel_reading("google", [], read_at="yesterday")
        for spend in ({"amount_minor": -1, "currency": "USD"}, {"amount_minor": 10.5, "currency": "USD"},
                      {"amount_minor": 10, "currency": "usd"}, {"amount_minor": 10}):
            with self.assertRaises(channels.ChannelRefusal, msg=spend):
                self.reading("google", [], spend=spend)

    def test_channels_plug_into_daily_reconciliation_as_claims_never_the_authority(self):
        clock = stand_ins.Clock()
        reconciler = Reconciler(now=clock)
        google_events = [
            {"event": "ufa_registration_confirmed", "event_id": "ev-1", "environment": "live", "outcome_key": "sub-1"},
            {"event": "ufa_registration_confirmed", "event_id": "ev-2", "environment": "live", "outcome_key": "claim-9"},
            {"event": "ufa_registration_confirmed", "event_id": "ev-3", "environment": "test", "outcome_key": "test-1"},
        ]
        tiktok_events = [
            {"event": "ufa_registration_confirmed", "event_id": "ev-5", "environment": "live", "outcome_key": "sub-1"},
            {"event": "ufa_purchase", "event_id": "ev-6", "environment": "live", "outcome_key": "txn-1"},
        ]

        def crm(client_id, run_id, period):
            return {"read_at": "2026-12-22T14:30:00Z", "total": 2, "spend": None,
                    "ids": ["sub-1", "sub-2"], "given_by_owner": False}

        self.assertEqual("google_ads", channels.register_channel(reconciler, "google", lambda *_: google_events, now=clock))
        self.assertEqual("tiktok", channels.register_channel(reconciler, "tiktok", lambda *_: tiktok_events, now=clock))
        reconciler.register_source("convert_and_flow", crm, authoritative=True)
        found = records.check_shape("reconciliation", reconciler.reconcile("client-a", "run-a", PERIOD))
        rows = {row["name"]: row for row in found["sources"]}
        self.assertEqual({"google_ads": 2, "tiktok": 2, "convert_and_flow": 2},
                         {name: row["total"] for name, row in rows.items()})
        self.assertEqual(["claim-9", "txn-1"], found["unmatched"])
        self.assertNotIn("test-1", found["unmatched"])
        self.assertFalse(found["trusted"])
        self.assertNotIn("total", found)
        self.assertEqual("2026-12-22T14:30:00Z", rows["google_ads"]["read_at"])

        clean = Reconciler(now=stand_ins.Clock())
        channels.register_channel(clean, "google", lambda *_: google_events[:1], now=stand_ins.Clock())
        channels.register_channel(clean, "tiktok", lambda *_: tiktok_events[:1], now=stand_ins.Clock())
        clean.register_source("convert_and_flow", crm, authoritative=True)
        trusted = records.check_shape("reconciliation", clean.reconcile("client-a", "run-a", PERIOD))
        self.assertTrue(trusted["trusted"])
        self.assertEqual([], trusted["unmatched"] + trusted["gaps"])
        self.assertEqual({"google_ads": 1, "tiktok": 1, "convert_and_flow": 2},
                         {row["name"]: row["total"] for row in trusted["sources"]})

        missing = Reconciler(now=stand_ins.Clock())
        channels.register_channel(missing, "google", lambda *_: None, now=stand_ins.Clock())
        absent = records.check_shape("reconciliation", missing.reconcile("client-a", "run-a", PERIOD))
        self.assertEqual(("missing", None), (absent["sources"][0]["state"], absent["sources"][0]["total"]))
        self.assertFalse(absent["trusted"])
        self.assertIn("google_ads: not reported for this period", absent["gaps"])

        fresh = Reconciler(now=stand_ins.Clock())
        channels.register_channel(fresh, "tiktok", lambda *_: tiktok_events[:1])
        rows = {row["name"]: row for row in fresh.reconcile("client-a", "run-a", PERIOD)["sources"]}
        self.assertTrue(channels.plain_time(rows["tiktok"]["read_at"]))
        for bad in ("meta", ""):
            with self.assertRaises(channels.ChannelRefusal):
                channels.register_channel(Reconciler(), bad, lambda *_: [])
        with self.assertRaises(channels.ChannelRefusal):
            channels.register_channel(Reconciler(), "google", "not callable")


if __name__ == "__main__":
    unittest.main()
