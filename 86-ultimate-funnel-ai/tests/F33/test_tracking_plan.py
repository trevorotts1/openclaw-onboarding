"""F33 TrackingPlan interface: the contract test, page tags and the stored tracking_plan record."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402
from ufa.measurement import gtm  # noqa: E402

SCOPE = {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a"}


def ready_module():
    store = stand_ins.StoreStandIn()
    tags = gtm.page_tracking_tags(gtm.default_dictionary(), "solo")
    store.put("tracking_plan", gtm.plan_record(SCOPE, "solo", tags))
    return gtm.TrackingPlan(store)


class TestTrackingPlan(contract_tests.CONTRACT_TESTS["tracking_plan"], unittest.TestCase):
    def make_ready(self):
        return ready_module()


class TestTrackingTags(unittest.TestCase):
    def test_page_tags_carry_both_versions_and_only_on_page_gtm_tags(self):
        dictionary = gtm.default_dictionary()
        tags = gtm.page_tracking_tags(dictionary, "solo")
        records.check_shape("tracking_tags", tags)
        ids = [tag["tag_id"] for tag in tags["tags"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("ufa-solo-a", ids)
        self.assertIn("ufa-solo-b", ids)
        self.assertEqual(2, sum(1 for tag in tags["tags"] if tag["sender"] == "convert_and_flow"))
        self.assertTrue(all(tag["event"] == "ufa_registration_confirmed" for tag in tags["tags"] if tag["sender"] == "convert_and_flow"))
        on_page = {row["event"] for row in dictionary["events"] if row.get("on_page")}
        sent = {tag["event"] for tag in tags["tags"] if tag["sender"] == "gtm"}
        self.assertEqual(on_page, sent)
        self.assertNotIn("ufa_native_lead", sent)
        self.assertNotIn("ufa_chat_reply", sent)
        gtm_tag_names = {name for row in dictionary["events"] for name in row.get("gtm_tags", [])}
        self.assertEqual(len(gtm_tag_names), sum(1 for tag in tags["tags"] if tag["sender"] == "gtm"))

    def test_a_page_plan_is_stored_checked_and_scoped_to_client_and_page(self):
        store = stand_ins.StoreStandIn()
        tags = gtm.page_tracking_tags(gtm.default_dictionary(), "solo")
        record = gtm.plan_record(SCOPE, "solo", tags)
        self.assertEqual("tracking_plan", record["kind"])
        self.assertEqual("run-a:solo", record["record_id"])
        self.assertEqual(tags, record["body"])
        store.put("tracking_plan", record)
        other_scope = {**SCOPE, "client_id": "client-b"}
        other_tags = gtm.page_tracking_tags(gtm.default_dictionary(), "solo", versions=("A",))
        store.put("tracking_plan", gtm.plan_record(other_scope, "solo", other_tags))
        plan = gtm.TrackingPlan(store)
        self.assertEqual(tags, plan.tags("client-a", "run-a", "solo"))
        self.assertEqual(other_tags, plan.tags("client-b", "run-a", "solo"))
        self.assertIsNone(plan.tags("client-a", "run-a", "creators"))
        self.assertIsNone(plan.tags("client-a", "run-b", "solo"))
        self.assertIsNone(plan.tags("client-c", "run-a", "solo"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                plan.tags(blank, "run-a", "solo")
        for run_id, page_key in (("", "solo"), ("run-a", "")):
            with self.assertRaises(Refusal):
                plan.tags("client-a", run_id, page_key)

    def test_bad_page_or_version_is_refused(self):
        with self.assertRaises(gtm.GtmRefusal):
            gtm.page_tracking_tags(gtm.default_dictionary(), "bad page key")
        with self.assertRaises(gtm.GtmRefusal):
            gtm.page_tracking_tags(gtm.default_dictionary(), "solo", versions=("A", "C"))
        with self.assertRaises(gtm.GtmRefusal):
            gtm.plan_record({"client_id": "client-a"}, "solo", {"tags": []})


if __name__ == "__main__":
    unittest.main()
