"""Shipped template values that the product's own graph check would not miss if they changed."""
import unittest

from crm import templates
from crm.journal import InstallationBlocked
from crm.tests import test_templates as base


class ShippedValueTests(unittest.TestCase):
    def test_guard_carries_the_pilot_flag_and_reads_the_reply_fields(self):
        self.assertIs(templates.guard({**base.PLAN, "pilot": True})["pilot"], True)
        guard = templates.guard(base.PLAN)
        reply = templates.workflow(base.PLAN)["nodes"]["guard"]["attributes"]["webhookResponse"]["data"]
        self.assertEqual(
            [guard[key] for key in ("decisionField", "responseCampaignField", "responseRevisionField")],
            ["1.response." + name for name in reply])
        self.assertEqual(list(reply), ["decision", "campaignId", "revision"])

    def test_routes_name_this_installation_and_connection_and_their_own_documents(self):
        value = templates.routes(base.SCOPE, "grant", "install", "connection")
        self.assertEqual((value["installationId"], value["connectionRef"]), ("install", "connection"))
        documents = {key: record["schemaRef"] for key, record in value["operations"].items()}
        for key, document in documents.items():
            folder = "workflows" if key.startswith("workflowApi.") else "conversation-ai"
            with self.subTest(key=key):
                self.assertRegex(document, rf"^/docs/v3/ghl/{folder}/[a-z-]+\.md$")
        self.assertEqual(len(set(documents.values())), 15)

    def test_condition_ids_differ_from_each_other_and_stay_the_same_between_compiles(self):
        def ids():
            branch = templates.workflow(base.PLAN)["nodes"]["eligible"]["attributes"]["branches"][0]
            segment = branch["segments"][0]
            return [branch["id"], segment["__segmentId"], *(c["__conditionId"] for c in segment["conditions"])]

        self.assertEqual(len(set(ids())), 5)
        self.assertEqual(ids(), ids())

    def test_every_eligibility_condition_must_hold(self):
        branch = templates.workflow(base.PLAN)["nodes"]["eligible"]["attributes"]["branches"][0]
        self.assertEqual((branch["operator"], [s["operator"] for s in branch["segments"]]), ("and", ["and"]))
        self.assertEqual([c["conditionOperator"] for c in branch["segments"][0]["conditions"]], ["=="] * 3)

    def test_the_guard_reply_is_saved_and_both_ends_leave_only_this_workflow(self):
        nodes = templates.workflow(base.PLAN)["nodes"]
        self.assertIs(nodes["guard"]["attributes"]["saveResponse"], True)
        for end in ("claimedEnd", "declinedEnd"):
            with self.subTest(end=end):
                self.assertEqual(nodes[end]["attributes"]["workflow_id"], ["$ATS.THIS_WORKFLOW"])

    def test_a_capture_still_holding_the_unsettled_placeholder_is_refused(self):
        capture = templates.workflow(base.PLAN)
        capture["nodes"]["claimedEnd"]["attributes"]["workflow_id"] = ["$ATS.WORKFLOW_ID"]
        with self.assertRaisesRegex(InstallationBlocked, "not settled"):
            templates.require_settled(capture)

    def test_the_domain_recipe_checks_the_screen_before_and_after(self):
        value = templates.recipe("funnel-domain", base.RECIPE)
        empty = "Please select a domain"
        self.assertIn({"action": "expect_text", "value": empty, "target": {"by": "text", "value": empty}},
                      value["before"])
        shows_host = {"action": "expect_text", "value": base.RECIPE["host"],
                      "target": {"by": "css", "value": "#add-remove-domain"}}
        self.assertIn(shows_host, value["readback"])


if __name__ == "__main__":
    unittest.main()
