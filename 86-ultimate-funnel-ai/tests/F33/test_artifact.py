"""F33-A1 and F33-A2: every variable, trigger and destination is inspected; the template stays sanitized."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.measurement import gtm  # noqa: E402

PARAMETERS = {
    "UFA_GTM_ACCOUNT_ID": "1000001",
    "UFA_GTM_CONTAINER_ID": "GTM-TEST01",
    "UFA_GA4_MEASUREMENT_ID": "G-TEST0001",
    "UFA_GOOGLE_ADS_ID": "AW-1234567",
    "UFA_GOOGLE_ADS_REGISTRATION_LABEL": "reg-label-1",
    "UFA_GOOGLE_ADS_PURCHASE_LABEL": "purchase-label-1",
    "UFA_ENVIRONMENT": "preview",
}
CURRENT = {"version_id": "3", "fingerprint": "0" * 64}


def template():
    return gtm.default_template()


def dictionary():
    return gtm.default_dictionary()


def cv(artifact):
    return artifact["containerVersion"]


def find(items, name):
    return next(item for item in items if item.get("name") == name)


def codes(problems):
    return {problem.code for problem in problems}


class TestSanitizedTemplate(unittest.TestCase):
    def test_the_shipped_template_and_dictionary_are_clean(self):
        self.assertEqual([], gtm.validate_artifact(template(), dictionary()))
        self.assertEqual([], gtm.validate_dictionary(dictionary()))
        self.assertEqual([], gtm.validate_artifact(template()))
        self.assertEqual(template(), gtm.default_template())
        self.assertEqual(dictionary(), gtm.default_dictionary())

    def test_every_variable_trigger_and_destination_is_inspected(self):
        report = gtm.inspect_artifact(template(), dictionary())
        version = cv(template())
        self.assertEqual([v["name"] for v in version["variable"]], [r["name"] for r in report["variables"]])
        self.assertEqual([t["name"] for t in version["trigger"]], [r["name"] for r in report["triggers"]])
        self.assertEqual([t["name"] for t in version["tag"]], [r["name"] for r in report["destinations"]])
        self.assertEqual({
            "variables": len(version["variable"]),
            "triggers": len(version["trigger"]),
            "destinations": len(version["tag"]),
            "findings": 0,
        }, report["summary"])
        for row in report["destinations"]:
            self.assertIsNotNone(row["sender"], row["name"])
            self.assertIsNotNone(row["destination"], row["name"])
            self.assertEqual([], row["findings"], row["name"])
            self.assertIn(row["sender"], ("ga4", "google_ads", "consent"))
        for row in report["variables"] + report["triggers"]:
            self.assertEqual([], row["findings"], row["name"])

    def test_an_unknown_object_is_still_listed_and_flagged(self):
        mutant = template()
        cv(mutant)["variable"].append({"name": "Custom JS", "type": "j", "parameter": []})
        cv(mutant)["trigger"].append({"name": "Odd trigger", "type": "mystery"})
        cv(mutant)["tag"].append({"name": "Odd tag", "type": "mystery"})
        report = gtm.inspect_artifact(mutant, dictionary())
        names = {r["name"] for r in report["variables"]} | {r["name"] for r in report["triggers"]} | {r["name"] for r in report["destinations"]}
        self.assertTrue({"Custom JS", "Odd trigger", "Odd tag"} <= names)
        for row in report["variables"] + report["triggers"] + report["destinations"]:
            if row["name"] in ("Custom JS", "Odd trigger", "Odd tag"):
                self.assertTrue(row["findings"], row["name"])
                self.assertIn("unknown_type", {f["code"] for f in row["findings"]})
        self.assertIn("unknown_type", codes(gtm.validate_artifact(mutant, dictionary())))

    def test_a_destination_with_an_unknown_parameter_is_refused(self):
        mutant = template()
        find(cv(mutant)["tag"], "GA4 - Config")["parameter"].append({"type": "template", "key": "secret_key", "value": "x"})
        self.assertIn("unknown_parameter", codes(gtm.validate_artifact(mutant, dictionary())))

    def test_a_missing_list_is_refused(self):
        mutant = template()
        del cv(mutant)["tag"]
        with self.assertRaises(gtm.GtmRefusal):
            gtm.inspect_artifact(mutant, dictionary())
        self.assertIn("wrong_type", codes(gtm.validate_artifact(mutant, dictionary())))


class TestNoClientIdsPiiOrTokens(unittest.TestCase):
    def test_a_concrete_id_in_a_constant_or_container_is_refused(self):
        for mutate, expected in (
            (lambda v: find(v["containerVersion"]["variable"], "Const - GA4 Measurement ID")["parameter"][0].__setitem__("value", "G-ABC1234"), "client_id"),
            (lambda v: find(v["containerVersion"]["variable"], "Const - Google Ads ID")["parameter"][0].__setitem__("value", "AW-1234567"), "client_id"),
            (lambda v: v["containerVersion"].__setitem__("accountId", "123456"), "client_id"),
            (lambda v: v["containerVersion"]["container"].__setitem__("publicId", "GTM-ABC1234"), "client_id"),
            (lambda v: v["containerVersion"]["container"].__setitem__("name", "owner@example.com"), "pii"),
            (lambda v: v["containerVersion"]["container"].__setitem__("name", "+1 555 123 4567"), "pii"),
            (lambda v: v["containerVersion"]["container"].__setitem__("notes", "Bearer abc123secret"), "secret"),
        ):
            mutant = template()
            mutate(mutant)
            self.assertIn(expected, codes(gtm.validate_artifact(mutant, dictionary())))
            with self.assertRaises(gtm.GtmRefusal):
                gtm.require_valid_artifact(mutant, dictionary())

    def test_a_secret_or_pii_field_key_is_refused(self):
        for key, expected in (("access_token", "secret"), ("email", "pii"), ("client_id", "client_id")):
            mutant = template()
            cv(mutant)["container"][key] = "x"
            self.assertIn(expected, codes(gtm.validate_artifact(mutant, dictionary())), key)

    def test_a_forbidden_client_value_anywhere_is_refused(self):
        mutant = template()
        cv(mutant)["container"]["notes"] = "Prepared for client-a"
        self.assertEqual([], gtm.validate_artifact(mutant, dictionary()))
        self.assertIn("client_id", codes(gtm.validate_artifact(mutant, dictionary(), forbidden_values=("client-a",))))

    def test_a_plain_constant_is_refused_and_placeholders_are_required(self):
        mutant = template()
        find(cv(mutant)["variable"], "Const - GA4 Measurement ID")["parameter"][0]["value"] = "GA4 ID here"
        self.assertIn("client_id", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        cv(mutant)["container"]["environment"] = "preview"
        self.assertIn("environment", codes(gtm.validate_artifact(mutant, dictionary())))

    def test_a_dictionary_with_pii_or_an_unverified_confirmed_metric_is_refused(self):
        bad = dictionary()
        bad["allowed_data_layer_fields"].append("email")
        self.assertIn("pii", codes(gtm.validate_dictionary(bad)))
        bad = dictionary()
        row = next(r for r in bad["events"] if r["event"] == "ufa_page_view")
        row["confirmed_lead_metric"] = True
        self.assertIn("confirmed_metric", codes(gtm.validate_dictionary(bad)))
        bad = dictionary()
        row = next(r for r in bad["events"] if r["event"] == "ufa_attended")
        row["verified_outcome"] = False
        row["confirmed_lead_metric"] = True
        self.assertIn("confirmed_metric", codes(gtm.validate_dictionary(bad)))
        bad = dictionary()
        row = next(r for r in bad["events"] if r["event"] == "ufa_native_lead")
        row["gtm_tags"] = ["GA4 - Event page_view"]
        self.assertIn("not_allowed", codes(gtm.validate_dictionary(bad)))

    def test_the_dictionary_keeps_the_ten_events_and_approved_environments(self):
        bad = dictionary()
        bad["approved_environments"].append("staging")
        self.assertIn("environment", codes(gtm.validate_dictionary(bad)))
        bad = dictionary()
        bad["events"].pop()
        self.assertIn("missing", codes(gtm.validate_dictionary(bad)))
        bad = dictionary()
        bad["events"].append(copy.deepcopy(bad["events"][0]))
        self.assertIn("duplicate", codes(gtm.validate_dictionary(bad)))
        bad = dictionary()
        bad["events"].append({"event": "ufa_custom", "proof": "x", "policy": "x", "on_page": False,
                              "verified_outcome": False, "confirmed_lead_metric": False,
                              "senders": ["gtm"], "default_sender": "gtm", "gtm_tags": [], "fields": []})
        self.assertIn("unknown_event", codes(gtm.validate_dictionary(bad)))

    def test_no_tag_may_ship_active_or_ask_to_publish_or_overwrite(self):
        mutant = template()
        find(cv(mutant)["tag"], "GA4 - Config")["paused"] = False
        self.assertIn("publish", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        mutant["publish"] = True
        self.assertIn("publish", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        cv(mutant)["overwrite"] = True
        self.assertIn("overwrite_default", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        find(cv(mutant)["tag"], "Ads - Conversion registration_confirmed")["publish"] = True
        self.assertIn("publish", codes(gtm.validate_artifact(mutant, dictionary())))

    def test_an_interface_signal_cannot_fire_the_ads_conversion(self):
        mutant = template()
        tag = find(cv(mutant)["tag"], "Ads - Conversion registration_confirmed")
        tag["firingTriggerId"] = ["CE - ufa_page_view"]
        tag["parameter"][1]["value"] = "{{Const - Google Ads Registration Label}}"
        self.assertIn("confirmed_metric", codes(gtm.validate_artifact(mutant, dictionary())))


class TestConsentAndParameterisation(unittest.TestCase):
    def test_consent_defaults_are_denied_and_first(self):
        version = cv(template())
        consent = [t for t in version["tag"] if t["type"] == "consent_default"]
        self.assertEqual(1, len(consent))
        self.assertEqual(100, consent[0]["priority"])
        self.assertFalse(consent[0]["paused"])
        self.assertEqual(["ad_storage", "ad_user_data", "ad_personalization", "analytics_storage"],
                         [p["key"] for p in consent[0]["parameter"]])
        self.assertEqual({"denied"}, {p["value"] for p in consent[0]["parameter"]})
        for tag in version["tag"]:
            if tag is consent[0]:
                continue
            self.assertTrue(tag["paused"], tag["name"])
            self.assertEqual("needed", tag["consentStatus"], tag["name"])
            self.assertLess(tag["priority"], consent[0]["priority"], tag["name"])
            self.assertTrue(tag["consent"], tag["name"])

    def test_a_destination_before_consent_or_without_requirement_is_refused(self):
        mutant = template()
        find(cv(mutant)["tag"], "GA4 - Config")["priority"] = 100
        self.assertIn("consent_order", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        find(cv(mutant)["tag"], "Consent Default - Denied")["parameter"][0]["value"] = "granted"
        self.assertIn("consent_order", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        del find(cv(mutant)["tag"], "GA4 - Event page_view")["consent"]
        self.assertIn("consent_order", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        find(cv(mutant)["tag"], "GA4 - Event page_view")["consent"] = [{"key": "ad_storage", "value": "granted"}]
        self.assertIn("consent_order", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        find(cv(mutant)["tag"], "GA4 - Event page_view")["firingTriggerId"] = ["Consent Initialization - All Pages"]
        self.assertIn("consent_order", codes(gtm.validate_artifact(mutant, dictionary())))
        mutant = template()
        extra = copy.deepcopy(find(cv(mutant)["tag"], "Consent Default - Denied"))
        extra["name"] = "Consent Default - Denied again"
        cv(mutant)["tag"].append(extra)
        self.assertIn("consent_order", codes(gtm.validate_artifact(mutant, dictionary())))

    def test_binding_parameterizes_ids_and_approved_environments(self):
        original = template()
        bound = gtm.bind_parameters(original, PARAMETERS)
        self.assertEqual(original, template(), "the template is never changed in place")
        self.assertNotIn("{{UFA_", gtm.canonical(bound))
        self.assertEqual("1000001", cv(bound)["accountId"])
        self.assertEqual("GTM-TEST01", cv(bound)["containerId"])
        self.assertEqual("GTM-TEST01", cv(bound)["container"]["publicId"])
        self.assertEqual("preview", cv(bound)["container"]["environment"])
        self.assertEqual("G-TEST0001", find(cv(bound)["variable"], "Const - GA4 Measurement ID")["parameter"][0]["value"])
        self.assertEqual("AW-1234567", find(cv(bound)["variable"], "Const - Google Ads ID")["parameter"][0]["value"])
        live = gtm.bind_parameters(original, {**PARAMETERS, "UFA_ENVIRONMENT": "live"})
        self.assertEqual("live", cv(live)["container"]["environment"])

    def test_binding_refuses_bad_shapes_unknown_environment_and_extra_values(self):
        for changes, expected in (
            ({"UFA_ENVIRONMENT": "staging"}, "environment"),
            ({"UFA_GA4_MEASUREMENT_ID": "G-AB"}, "bad_form"),
            ({"UFA_GOOGLE_ADS_ID": "AW-12"}, "bad_form"),
            ({"UFA_GTM_CONTAINER_ID": "GTM-test"}, "bad_form"),
            ({"UFA_GTM_ACCOUNT_ID": "abc"}, "bad_form"),
            ({"UFA_GOOGLE_ADS_PURCHASE_LABEL": "x"}, "bad_form"),
        ):
            with self.assertRaises(gtm.GtmRefusal, msg=changes) as caught:
                gtm.bind_parameters(template(), {**PARAMETERS, **changes})
            self.assertIn(expected, codes(caught.exception.problems), changes)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.bind_parameters(template(), {**PARAMETERS, "UFA_EXTRA": "x"})
        self.assertIn("unknown_parameter", codes(caught.exception.problems))
        partial = dict(PARAMETERS)
        partial.pop("UFA_GA4_MEASUREMENT_ID")
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.bind_parameters(template(), partial)
        self.assertIn("missing", codes(caught.exception.problems))
        with self.assertRaises(gtm.GtmRefusal):
            gtm.bind_parameters(template(), PARAMETERS, approved_environments=["preview", "staging"])


class TestNewWorkspaceAndMergeReview(unittest.TestCase):
    def plan(self, **overrides):
        kwargs = {"parameters": PARAMETERS, "workspace_name": "UFA review", "current_version": CURRENT}
        kwargs.update(overrides)
        return gtm.plan_new_workspace(template(), **kwargs)

    def test_a_new_workspace_is_planned_backup_first_consent_before_review_and_no_publish(self):
        result = self.plan()
        self.assertEqual("new_workspace", result["mode"])
        self.assertEqual("GTM-TEST01", result["container_id"])
        self.assertEqual("1000001", result["account_id"])
        self.assertEqual("preview", result["environment"])
        self.assertTrue(result["new_workspace"])
        self.assertFalse(result["overwrite"])
        self.assertFalse(result["publish"])
        self.assertTrue(result["requires_independent_review"])
        self.assertEqual("3", result["backup"]["version_id"])
        self.assertEqual(gtm.digest(CURRENT), result["backup"]["sha256"])
        self.assertEqual(9, result["destination_count"])
        self.assertEqual(64, len(result["bound_artifact_digest"]))
        actions = [step["action"] for step in result["steps"]]
        self.assertEqual(["backup_version", "create_workspace", "import_template", "review_merge",
                          "bind_parameters", "consent_defaults", "independent_script_review"], actions)
        self.assertEqual([1, 2, 3, 4, 5, 6, 7], [step["order"] for step in result["steps"]])
        self.assertLess(actions.index("consent_defaults"), actions.index("independent_script_review"))
        self.assertNotIn("publish", actions)

    def test_a_new_workspace_refuses_overwrite_default_publish_and_an_old_name(self):
        with self.assertRaises(gtm.GtmRefusal) as caught:
            self.plan(publish=True)
        self.assertEqual("publish", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            self.plan(overwrite=True)
        self.assertEqual("overwrite_default", caught.exception.code)
        for name in ("Default Workspace", "default"):
            with self.assertRaises(gtm.GtmRefusal) as caught:
                self.plan(workspace_name=name)
            self.assertEqual("overwrite_default", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            self.plan(workspace_name="ufa REVIEW", existing_workspaces=["UFA review", "Other"])
        self.assertEqual("conflict", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            self.plan(current_version={})
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            self.plan(workspace_name="   ")
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            self.plan(parameters={**PARAMETERS, "UFA_ENVIRONMENT": "staging"})
        self.assertIn("environment", codes(caught.exception.problems))
        mutant = template()
        mutant["publish"] = True
        with self.assertRaises(gtm.GtmRefusal):
            gtm.plan_new_workspace(mutant, parameters=PARAMETERS, workspace_name="UFA review", current_version=CURRENT)

    def test_merge_review_renames_conflicts_pauses_them_and_never_overwrites(self):
        existing = template()
        find(cv(existing)["tag"], "GA4 - Config")["priority"] = 20
        incoming = template()
        before = copy.deepcopy(existing)
        result = gtm.review_merge(existing, incoming, dictionary=dictionary())
        self.assertEqual(before, existing, "existing objects are never changed")
        self.assertFalse(result["overwrite"])
        self.assertFalse(result["publish"])
        self.assertEqual(1, len(result["conflicts"]))
        conflict = result["conflicts"][0]
        self.assertEqual(("tag", "GA4 - Config"), (conflict["kind"], conflict["name"]))
        self.assertEqual("GA4 - Config (review)", conflict["incoming_name"])
        self.assertTrue(conflict["paused"])
        renamed_tag = find(result["renamed_incoming"]["tag"], "GA4 - Config (review)")
        self.assertTrue(renamed_tag["paused"])
        self.assertEqual(1, result["summary"]["conflicts"])
        version = cv(incoming)
        reviewed = {(i["kind"], i["name"]) for i in result["items"]}
        for kind, key in (("variable", "variable"), ("trigger", "trigger"), ("tag", "tag")):
            for item in version[key]:
                self.assertIn((kind, item["name"]), reviewed)
        self.assertEqual(len(version["variable"]), sum(1 for i in result["items"] if i["kind"] == "variable"))
        self.assertEqual(len(version["trigger"]), sum(1 for i in result["items"] if i["kind"] == "trigger"))
        self.assertEqual(len(version["tag"]), sum(1 for i in result["items"] if i["kind"] == "tag"))

    def test_merge_review_keeps_existing_only_objects_and_a_second_conflict_gets_a_new_name(self):
        existing = {"containerVersion": {"variable": [{"name": "Existing - keep", "type": "c", "parameter": []}],
                                         "trigger": [], "tag": []}}
        result = gtm.review_merge(existing, template(), dictionary=dictionary())
        self.assertEqual(1, len(result["kept"]))
        self.assertEqual("Existing - keep", result["kept"][0]["name"])
        self.assertEqual(0, len(result["conflicts"]))
        version = cv(template())
        self.assertEqual(len(version["variable"]) + len(version["trigger"]) + len(version["tag"]), len(result["new"]))
        existing2 = template()
        find(cv(existing2)["tag"], "GA4 - Config")["priority"] = 20
        existing2["containerVersion"]["tag"].append({"name": "GA4 - Config (review)", "type": "gaawc", "paused": True, "priority": 30})
        result = gtm.review_merge(existing2, template(), dictionary=dictionary())
        self.assertEqual("GA4 - Config (review 2)", result["conflicts"][0]["incoming_name"])

    def test_merge_review_refuses_a_duplicate_incoming_name(self):
        incoming = template()
        duplicate = copy.deepcopy(cv(incoming)["variable"][0])
        cv(incoming)["variable"].append(duplicate)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.review_merge({"containerVersion": {"variable": [], "trigger": [], "tag": []}}, incoming, dictionary=dictionary())
        self.assertEqual("duplicate", caught.exception.code)


if __name__ == "__main__":
    unittest.main()
