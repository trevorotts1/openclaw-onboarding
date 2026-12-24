"""F35 bindings: destination and label isolation, one primary goal per outcome, no duplicate source."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.core.contracts import interfaces  # noqa: E402
from ufa.measurement import channels  # noqa: E402

GOOGLE_A = {"ga4_measurement_id": "G-TEST0001", "ads_customer_id": "AW-1234567",
            "registration_label": "reg-label-a", "purchase_label": "purchase-label-a",
            "primary_goal": "ufa_registration_confirmed"}
TIKTOK_A = {"pixel_id": "CTESTPIXEL01", "advertiser_id": "700001",
            "primary_goal": "ufa_registration_confirmed"}
GOOGLE_B = {"ga4_measurement_id": "G-TEST0002", "ads_customer_id": "AW-7654321",
            "registration_label": "reg-label-b", "purchase_label": "purchase-label-b",
            "primary_goal": "ufa_registration_confirmed"}
TIKTOK_B = {"pixel_id": "CTESTPIXEL02", "advertiser_id": "700002",
            "primary_goal": "ufa_registration_confirmed"}


def google(client="client-a", location="location-a", **changes):
    return channels.bind_google(client, location, **{**GOOGLE_A, **changes})


def tiktok(client="client-a", location="location-a", **changes):
    return channels.bind_tiktok(client, location, **{**TIKTOK_A, **changes})


class TestBindings(unittest.TestCase):
    def test_google_binding_binds_ga4_ads_and_one_primary_goal(self):
        binding = google()
        self.assertEqual([], channels.binding_problems(binding))
        self.assertEqual(("google", "client-a", "location-a", "binding:google:client-a:location-a"),
                         (binding["platform"], binding["client_id"], binding["location_id"], binding["binding_id"]))
        actions = {a["action"]: a for a in binding["actions"]}
        self.assertEqual({"reg", "purchase"}, set(actions))
        self.assertEqual(("ufa_registration_confirmed", "ufa_registration_confirmed", "AW-1234567", "reg-label-a", True),
                         (actions["reg"]["event"], actions["reg"]["ga4_event"], actions["reg"]["conversion_id"],
                          actions["reg"]["conversion_label"], actions["reg"]["primary"]))
        self.assertEqual(("ufa_purchase", "purchase", "AW-1234567", "purchase-label-a", False),
                         (actions["purchase"]["event"], actions["purchase"]["ga4_event"], actions["purchase"]["conversion_id"],
                          actions["purchase"]["conversion_label"], actions["purchase"]["primary"]))
        self.assertEqual("AW-1234567:reg-label-a", binding["primary_destination_id"])
        self.assertEqual("AW-1234567:reg-label-a", actions["reg"]["destination_id"])
        self.assertEqual({"separate": True, "counts_as_primary": False, "click_credit": False,
                          "event": "ufa_video_view"},
                         {k: binding["video_views"][k] for k in ("separate", "counts_as_primary", "click_credit", "event")})
        self.assertIn("ufa_video_view", binding["allowed_events"])
        self.assertNotIn("ufa_native_lead", binding["allowed_events"])
        self.assertNotIn("ufa_chat_reply", binding["allowed_events"])
        self.assertEqual("denied", binding["consent"]["default"])
        self.assertEqual(["ad_storage", "ad_user_data", "ad_personalization", "analytics_storage"],
                         binding["consent"]["required_advertising"])

        purchase_first = google(primary_goal="ufa_purchase")
        self.assertEqual([], channels.binding_problems(purchase_first))
        by_action = {a["action"]: a["primary"] for a in purchase_first["actions"]}
        self.assertEqual({"reg": False, "purchase": True}, by_action)
        self.assertEqual("AW-1234567:purchase-label-a", purchase_first["primary_destination_id"])
        self.assertEqual("binding-1", google(binding_id="binding-1")["binding_id"])

    def test_tiktok_binding_pairs_pixel_and_events_api_on_event_id(self):
        binding = tiktok()
        self.assertEqual([], channels.binding_problems(binding))
        self.assertEqual(("tiktok", "CTESTPIXEL01", "700001"),
                         (binding["platform"], binding["pixel_id"], binding["advertiser_id"]))
        self.assertEqual({"browser": "pixel", "server": "events_api", "event_id_field": "event_id",
                          "dedupe_key": "event_id", "same_event_name": True,
                          "events": ["ufa_registration_confirmed", "ufa_purchase"]},
                         binding["pairing"])
        self.assertEqual({"tiktok_in_app": "tiktok_native", "convert_and_flow_native": "convert_and_flow"},
                         binding["native_form_exceptions"])
        self.assertEqual(["ad_storage", "ad_user_data", "ad_personalization"],
                         binding["consent"]["required_advertising"])
        self.assertNotIn("ufa_video_view", binding["allowed_events"])
        self.assertNotIn("ufa_native_lead", binding["allowed_events"])
        by_event = {a["event"]: a for a in binding["actions"]}
        self.assertEqual((True, "CTESTPIXEL01:ufa_registration_confirmed"),
                         (by_event["ufa_registration_confirmed"]["primary"], by_event["ufa_registration_confirmed"]["destination_id"]))
        self.assertEqual(False, by_event["ufa_purchase"]["primary"])
        self.assertEqual("CTESTPIXEL01:ufa_registration_confirmed", binding["primary_destination_id"])
        paid = tiktok(primary_goal="ufa_purchase")
        self.assertEqual("CTESTPIXEL01:ufa_purchase", paid["primary_destination_id"])

    def test_bind_google_refuses_bad_inputs(self):
        cases = [
            ({"ga4_measurement_id": "G-AB"}, "bad_form"),
            ({"ads_customer_id": "AW-12"}, "bad_form"),
            ({"registration_label": "x"}, "bad_form"),
            ({"purchase_label": "bad label!"}, "bad_form"),
            ({"purchase_label": "reg-label-a"}, "duplicate"),
            ({"primary_goal": "ufa_page_view"}, "not_allowed"),
            ({"converted_at": "yesterday"}, "bad_form"),
            ({"binding_id": "bad binding id"}, "bad_form"),
        ]
        for changes, expected in cases:
            with self.assertRaises(channels.ChannelRefusal, msg=changes) as caught:
                google(**changes)
            self.assertIn(expected, channels.list_ids(caught.exception.problems), changes)
        for blank in ("", "   ", None):
            with self.assertRaises(interfaces.NoClient, msg=repr(blank)):
                google(client=blank)
        with self.assertRaises(channels.ChannelRefusal):
            google(location="location a")

    def test_bind_tiktok_refuses_bad_inputs(self):
        for changes, expected in (
            ({"pixel_id": "lowercase"}, "bad_form"),
            ({"pixel_id": "SHORT"}, "bad_form"),
            ({"advertiser_id": "abc"}, "bad_form"),
            ({"primary_goal": "ufa_page_view"}, "not_allowed"),
            ({"converted_at": "2026-12-22"}, "bad_form"),
            ({"binding_id": "bad binding"}, "bad_form"),
        ):
            with self.assertRaises(channels.ChannelRefusal, msg=changes) as caught:
                tiktok(**changes)
            self.assertIn(expected, channels.list_ids(caught.exception.problems), changes)
        for blank in ("", None):
            with self.assertRaises(interfaces.NoClient):
                tiktok(client=blank)

    def test_binding_problems_catches_tampering(self):
        self.assertEqual(["wrong_type"], channels.list_ids(channels.binding_problems("not a binding")))
        self.assertEqual(["not_allowed"], channels.list_ids(channels.binding_problems({"schema_version": "1.0", "platform": "x"})))
        self.assertIn("unsupported_version", channels.list_ids(channels.binding_problems({"platform": "google"})))

        def codes_for(mutate, base=None):
            binding = copy.deepcopy(base or google())
            mutate(binding)
            return channels.list_ids(channels.binding_problems(binding))

        self.assertIn("duplicate_primary", codes_for(lambda b: b["actions"][1].update(primary=True)))
        self.assertIn("duplicate_primary", codes_for(lambda b: [a.update(primary=False) for a in b["actions"]]))
        self.assertIn("not_allowed", codes_for(lambda b: [a.update(primary=a["action"] == "purchase") for a in b["actions"]]))
        self.assertIn("not_allowed", codes_for(lambda b: b["actions"][0].update(ga4_event="page_view")))
        self.assertIn("not_allowed", codes_for(lambda b: b["actions"][0].update(conversion_id="AW-9999999")))
        self.assertIn("bad_form", codes_for(lambda b: b["actions"][0].update(conversion_label="x")))
        self.assertIn("not_allowed", codes_for(lambda b: b["video_views"].update(separate=False)))
        self.assertIn("not_allowed", codes_for(lambda b: b["video_views"].update(counts_as_primary=True)))
        self.assertIn("not_allowed", codes_for(lambda b: b["allowed_events"].append("ufa_native_lead")))
        self.assertIn("not_allowed", codes_for(lambda b: b["allowed_events"].remove("ufa_video_view")))
        self.assertIn("consent_order", codes_for(lambda b: b["consent"].update(default="granted")))
        self.assertIn("not_allowed", codes_for(lambda b: b["native_form_exceptions"].update(tiktok_in_app="tiktok_native")))
        self.assertIn("pii", codes_for(lambda b: b.update(extra="owner@example.com")))
        self.assertIn("secret", codes_for(lambda b: b.update(api_key="x")))
        self.assertIn("secret", codes_for(lambda b: b.update(notes="Bearer abc123secret")))
        self.assertIn("missing", codes_for(lambda b: b["native_form_exceptions"].pop("convert_and_flow_native")))

        def tiktok_codes(mutate):
            binding = copy.deepcopy(tiktok())
            mutate(binding)
            return channels.list_ids(channels.binding_problems(binding))

        self.assertIn("bad_form", tiktok_codes(lambda b: b.update(pixel_id="pixel-1")))
        self.assertIn("bad_form", tiktok_codes(lambda b: b.update(advertiser_id="abc")))
        self.assertIn("not_allowed", tiktok_codes(lambda b: b["pairing"].update(same_event_name=False)))
        self.assertIn("not_allowed", tiktok_codes(lambda b: b["pairing"].update(events=["ufa_purchase"])))
        self.assertIn("not_allowed", tiktok_codes(lambda b: b["allowed_events"].append("ufa_video_view")))
        self.assertIn("missing", tiktok_codes(lambda b: b["native_form_exceptions"].update(tiktok_in_app="convert_and_flow")))
        self.assertIn("duplicate_primary", tiktok_codes(lambda b: b["actions"][1].update(primary=True)))


class TestDestinationAndLabelIsolation(unittest.TestCase):
    def test_a_google_binding_writes_only_its_own_property_account_and_labels(self):
        binding = google()
        other = google(client="client-b", **GOOGLE_B)
        allowed = [
            ({"account_id": "G-TEST0001", "event": "ufa_page_view"}, "allowed_event"),
            ({"account_id": "G-TEST0001", "event": "ufa_video_view"}, "allowed_event"),
            ({"account_id": "G-TEST0001", "event": "ufa_registration_confirmed"}, "allowed_event"),
            ({"account_id": "G-TEST0001", "event": "ufa_purchase"}, "allowed_event"),
            ({"account_id": "AW-1234567", "event": "ufa_registration_confirmed", "conversion_label": "reg-label-a",
              "conversion_id": "AW-1234567"}, "label_isolated"),
            ({"account_id": "AW-1234567", "event": "ufa_purchase", "conversion_label": "purchase-label-a"}, "label_isolated"),
        ]
        for destination, reason in allowed:
            answer = channels.destination_isolation(binding, destination)
            self.assertEqual(True, answer["allowed"], destination)
            self.assertEqual(reason, answer["reason"], destination)
        refused = [
            ({"account_id": "G-OTHER001", "event": "ufa_page_view"}, "another_account"),
            ({"account_id": "AW-9999999", "event": "ufa_registration_confirmed", "conversion_label": "reg-label-a"},
             "another_account"),
            ({"account_id": "G-TEST0001", "event": "ufa_registration_confirmed", "conversion_label": "reg-label-a"},
             "another_account"),
            ({"account_id": "AW-1234567", "event": "ufa_registration_confirmed", "conversion_label": "reg-label-b"},
             "another_label"),
            ({"account_id": "AW-1234567", "event": "ufa_purchase", "conversion_label": "purchase-label-b"},
             "another_label"),
            ({"account_id": "AW-1234567", "event": "ufa_purchase", "conversion_label": "reg-label-a"},
             "wrong_event_for_label"),
            ({"account_id": "AW-1234567", "event": "ufa_registration_confirmed", "conversion_label": "reg-label-a",
              "conversion_id": "AW-7654321"}, "another_label"),
            ({"account_id": "AW-1234567", "event": "ufa_registration_confirmed"}, "ads_conversion_needs_label"),
            ({"account_id": "AW-1234567", "event": "ufa_page_view"}, "ads_conversion_needs_label"),
            ({"account_id": "AW-1234567", "event": "ufa_refund"}, "event_not_allowed"),
            ({"account_id": "AW-1234567", "event": "ufa_native_lead"}, "native_lead_uses_lead_record"),
        ]
        for destination, reason in refused:
            answer = channels.destination_isolation(binding, destination)
            self.assertEqual(False, answer["allowed"], destination)
            self.assertEqual(reason, answer["reason"], destination)
        self.assertEqual(True, channels.destination_isolation(other, {"account_id": "AW-7654321", "event": "ufa_purchase",
                                                                     "conversion_label": "purchase-label-b"})["allowed"])
        self.assertEqual("another_label",
                         channels.destination_isolation(other, {"account_id": "AW-7654321", "event": "ufa_purchase",
                                                               "conversion_label": "purchase-label-a"})["reason"])
        self.assertEqual("another_account",
                         channels.destination_isolation(other, {"account_id": "G-TEST0001", "event": "ufa_page_view"})["reason"])

    def test_a_tiktok_binding_writes_only_its_own_pixel_and_advertiser(self):
        binding = tiktok()
        for account in ("CTESTPIXEL01", "700001"):
            self.assertEqual({"allowed": True, "reason": "allowed_event"},
                             channels.destination_isolation(binding, {"account_id": account, "event": "ufa_purchase"}))
        self.assertEqual("another_account",
                         channels.destination_isolation(binding, {"account_id": "COTHERPIXL01", "event": "ufa_purchase"})["reason"])
        self.assertEqual("another_account",
                         channels.destination_isolation(binding, {"account_id": "700099", "event": "ufa_purchase"})["reason"])
        self.assertEqual("event_not_allowed",
                         channels.destination_isolation(binding, {"account_id": "CTESTPIXEL01", "event": "ufa_video_view"})["reason"])
        self.assertEqual("native_lead_uses_lead_record",
                         channels.destination_isolation(binding, {"account_id": "700001", "event": "ufa_native_lead"})["reason"])

    def test_a_destination_needs_an_account_an_internal_event_and_a_valid_binding(self):
        binding = google()
        for destination in ({}, {"account_id": "AW-1234567"}, {"event": "ufa_purchase"}, {"account_id": "", "event": "ufa_purchase"},
                            {"account_id": "AW-1234567", "event": "click"}, "not a destination", None):
            with self.assertRaises(channels.ChannelRefusal, msg=repr(destination)):
                channels.destination_isolation(binding, destination)
        tampered = copy.deepcopy(binding)
        tampered["actions"][1]["primary"] = True
        with self.assertRaises(channels.ChannelRefusal):
            channels.destination_isolation(tampered, {"account_id": "G-TEST0001", "event": "ufa_page_view"})

    def test_one_account_pixel_or_label_bound_to_two_clients_is_refused(self):
        good = [google(), tiktok(), google(client="client-b", **GOOGLE_B), tiktok(client="client-b", **TIKTOK_B)]
        self.assertEqual(4, len(channels.bind_all(good)))
        pairs = [
            (google(), google(client="client-b", **{**GOOGLE_B, "ga4_measurement_id": "G-TEST0001"})),
            (google(), google(client="client-b", **{**GOOGLE_B, "ads_customer_id": "AW-1234567"})),
            (google(), google(client="client-b", **{**GOOGLE_B, "registration_label": "reg-label-a"})),
            (google(), google(client="client-b", **{**GOOGLE_B, "purchase_label": "purchase-label-a"})),
            (tiktok(), tiktok(client="client-b", **{**TIKTOK_B, "pixel_id": "CTESTPIXEL01"})),
            (tiktok(), tiktok(client="client-b", **{**TIKTOK_B, "advertiser_id": "700001"})),
        ]
        for first, second in pairs:
            with self.assertRaises(interfaces.Conflict):
                channels.bind_all([first, second])
        with self.assertRaises(channels.ChannelRefusal):
            channels.bind_all("not a list")
        tampered = copy.deepcopy(google())
        tampered["allowed_events"].append("ufa_native_lead")
        with self.assertRaises(channels.ChannelRefusal):
            channels.bind_all([tampered])
        same_client = [google(), google(location="location-b"), google()]
        self.assertEqual(3, len(channels.bind_all(same_client)))


class TestSinglePrimaryGoal(unittest.TestCase):
    def test_sender_matrix_shows_one_primary_and_video_views_apart(self):
        binding = google()
        rows = channels.sender_matrix(binding)
        self.assertEqual([], channels.binding_problems(binding))
        primaries = [row for row in rows if row["primary"]]
        self.assertEqual(1, len(primaries))
        self.assertEqual(("ufa_registration_confirmed", "AW-1234567:reg-label-a", "gtm"),
                         (primaries[0]["event"], primaries[0]["destination_id"], primaries[0]["sender"]))
        ga4_rows = [row for row in rows if row["destination_id"] == "G-TEST0001"]
        self.assertTrue(ga4_rows and all(row["primary"] is False for row in ga4_rows))
        video = next(row for row in rows if row["event"] == "ufa_video_view")
        self.assertEqual((True, False, False), (video["separate_from_clicks"], video["primary"], video["primary"]))
        self.assertNotIn("ufa_native_lead", {row["event"] for row in rows})
        self.assertNotIn("ufa_chat_reply", {row["event"] for row in rows})
        self.assertEqual({"ufa_page_view", "ufa_form_open", "ufa_cta_click", "ufa_video_view",
                          "ufa_registration_confirmed", "ufa_purchase"}, {row["event"] for row in rows})
        purchase_first = channels.sender_matrix(google(primary_goal="ufa_purchase"))
        self.assertEqual(["AW-1234567:purchase-label-a"],
                         [row["destination_id"] for row in purchase_first if row["primary"]])

    def test_tiktok_matrix_pairs_both_routes_under_one_shared_event_id(self):
        binding = tiktok()
        rows = channels.sender_matrix(binding)
        conversion = [row for row in rows if row["event"] in ("ufa_registration_confirmed", "ufa_purchase")]
        for event in ("ufa_registration_confirmed", "ufa_purchase"):
            mine = [row for row in conversion if row["event"] == event]
            self.assertEqual(["browser", "server"], [row["route"] for row in mine])
            self.assertEqual(["pixel", "events_api"], [row["sender"] for row in mine])
            self.assertEqual({"event_id"}, {row["event_id_field"] for row in mine})
            self.assertTrue(all(row["counts_once"] for row in mine))
            self.assertEqual({"CTESTPIXEL01"}, {row["destination_id"] for row in mine})
        primary_rows = [row for row in conversion if row["primary"]]
        self.assertEqual(("ufa_registration_confirmed", 2), (primary_rows[0]["event"], len(primary_rows)))
        self.assertEqual(1, len({row["event"] for row in primary_rows}))
        interface = [row for row in rows if row["event"] == "ufa_page_view"]
        self.assertEqual([("browser", "pixel", False)], [(r["route"], r["sender"], r["primary"]) for r in interface])

    def test_block_duplicate_primary_refuses_a_second_source_for_one_outcome(self):
        second = google(ads_customer_id="AW-5555555", registration_label="reg-label-c", purchase_label="purchase-label-c")
        with self.assertRaises(interfaces.Conflict):
            channels.block_duplicate_primary([google(), second])
        split = google(ads_customer_id="AW-5555555", registration_label="reg-label-c", purchase_label="purchase-label-c",
                       primary_goal="ufa_purchase")
        plan = channels.block_duplicate_primary([google(), split])
        self.assertFalse(plan["duplicate_primary"])
        self.assertEqual({("AW-1234567:reg-label-a", "reg"), ("AW-5555555:purchase-label-c", "purchase")},
                         {(p["destination_id"], p["action"]) for p in plan["primaries"]})
        both_networks = channels.block_duplicate_primary([google(), tiktok()])
        self.assertEqual(2, len(both_networks["primaries"]))
        self.assertEqual({"google:ufa_registration_confirmed", "tiktok:ufa_registration_confirmed"},
                         set(both_networks["event_ids"]))
        for key, event in (("google:ufa_registration_confirmed", "ufa_registration_confirmed"),
                           ("tiktok:ufa_registration_confirmed", "ufa_registration_confirmed")):
            self.assertEqual(channels.event_id_for(google() if key.startswith("google") else tiktok(), event),
                             both_networks["event_ids"][key])
        elsewhere = google(location="location-b")
        self.assertEqual(2, len(channels.block_duplicate_primary([google(), elsewhere])["primaries"]))
        tampered = copy.deepcopy(google())
        tampered["actions"][0]["primary"] = False
        with self.assertRaises(channels.ChannelRefusal):
            channels.block_duplicate_primary([tampered])
        with self.assertRaises(interfaces.Conflict):
            channels.block_duplicate_primary([google(), google()] + [second])


if __name__ == "__main__":
    unittest.main()
