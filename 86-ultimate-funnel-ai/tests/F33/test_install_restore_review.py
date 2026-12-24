"""F33 install, page overrides, prior version restore and independent review of a clone."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.measurement import gtm  # noqa: E402


def head(cid):
    return ("<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'gtm.start':new Date().getTime(),"
            "event:'gtm.js'});})(window,document,'script','dataLayer','" + cid + "');</script>")


def body(cid):
    return '<noscript><iframe src="https://www.googletagmanager.com/ns.html?id=' + cid + '"></iframe></noscript>'


def funnel(cid="GTM-TEST01", **changes):
    item = {"funnel_id": "funnel-1", "head": head(cid), "body": body(cid)}
    item.update(changes)
    return item


def empty_page(page_key):
    return {"page_key": page_key, "versions": [
        {"version": "A", "head": "", "body": ""}, {"version": "B", "head": "", "body": ""}]}


PAGES = [
    empty_page("main"),
    {"page_key": "solo", "versions": [
        {"version": "A", "head": "", "body": ""},
        {"version": "B", "head": "<script>window.dataLayer=window.dataLayer||[];dataLayer.push({event:'ufa_form_open',environment:'preview'});</script>", "body": ""},
    ]},
]


class TestInstallInventory(unittest.TestCase):
    def test_one_container_is_planned_funnel_wide_and_every_page_override_is_listed(self):
        inventory = gtm.inventory_page_overrides(funnel(), PAGES)
        self.assertTrue(inventory["ok"])
        self.assertEqual(["GTM-TEST01"], inventory["funnel_container_ids"])
        self.assertEqual("GTM-TEST01", inventory["single_container"])
        self.assertEqual({"head": True, "body": True}, inventory["funnel_slots"])
        self.assertEqual([], inventory["duplicate_containers"])
        self.assertEqual(1, len(inventory["page_overrides"]))
        override = inventory["page_overrides"][0]
        self.assertEqual(("solo", "B", "head", "script", True),
                         (override["page_key"], override["version"], override["slot"], override["kind"], override["review_required"]))
        plan = gtm.plan_install(funnel(), PAGES)
        self.assertEqual("single_funnel_install", plan["mode"])
        self.assertEqual("GTM-TEST01", plan["container_id"])
        self.assertEqual("funnel_wide", plan["placement"])
        self.assertTrue(plan["single_install"])
        self.assertFalse(plan["publish"])
        self.assertEqual([], plan["duplicate_containers"])
        self.assertEqual(plan["page_overrides"], inventory["page_overrides"])
        self.assertEqual([{"page_key": "main", "versions": ["A", "B"]}, {"page_key": "solo", "versions": ["A", "B"]}],
                         plan["pages_checked"])
        self.assertEqual("single_funnel_install", gtm.plan_install(funnel(), PAGES, container_id="GTM-TEST01")["mode"])

    def test_every_non_empty_page_slot_is_inventoried_as_an_override(self):
        pages = [{"page_key": "main", "versions": [
            {"version": "A", "head": "<script>dataLayer.push({event:'ufa_page_view'});</script>",
             "body": "<script>dataLayer.push({event:'ufa_cta_click'});</script>"},
            {"version": "B", "head": "", "body": ""},
        ]}]
        inventory = gtm.inventory_page_overrides(funnel(), pages)
        self.assertEqual([("main", "A", "head"), ("main", "A", "body")],
                         [(o["page_key"], o["version"], o["slot"]) for o in inventory["page_overrides"]])
        self.assertTrue(all(o["kind"] == "script" and o["review_required"] for o in inventory["page_overrides"]))

    def test_a_duplicate_container_is_refused_everywhere(self):
        same_on_page = [{"page_key": "main", "versions": [
            {"version": "A", "head": head("GTM-TEST01"), "body": ""}, {"version": "B", "head": "", "body": ""}]}]
        inventory = gtm.inventory_page_overrides(funnel(), same_on_page)
        self.assertFalse(inventory["ok"])
        self.assertTrue(inventory["duplicate_containers"])
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install(funnel(), same_on_page)
        self.assertEqual("duplicate_container", caught.exception.code)

        different_on_page = [{"page_key": "main", "versions": [
            {"version": "A", "head": head("GTM-OTHER99"), "body": ""}, {"version": "B", "head": "", "body": ""}]}]
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install(funnel(), different_on_page)
        self.assertEqual("duplicate_container", caught.exception.code)

        two_containers = funnel(head=head("GTM-TEST01") + head("GTM-OTHER99"))
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install(two_containers, [])
        self.assertEqual("duplicate_container", caught.exception.code)

        two_at_funnel = funnel(head=head("GTM-TEST01"), body=body("GTM-OTHER99"))
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install(two_at_funnel, [])
        self.assertEqual("duplicate_container", caught.exception.code)

        same_slot_twice = funnel(head=head("GTM-TEST01") + head("GTM-TEST01"))
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install(same_slot_twice, [])
        self.assertEqual("duplicate_container", caught.exception.code)

    def test_a_missing_slot_or_wrong_authorized_container_is_refused(self):
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install(funnel(body=""), [])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install({"funnel_id": "funnel-1", "head": "<script>plain()</script>", "body": "<noscript></noscript>"}, [])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_install(funnel(), PAGES, container_id="GTM-OTHER99")
        self.assertEqual("conflict", caught.exception.code)


class TestPriorVersionRestore(unittest.TestCase):
    CURRENT = {"version_id": "4", "fingerprint": "1" * 64}
    PRIOR = {"version_id": "3", "fingerprint": "0" * 64}

    def test_prior_restore_backs_up_current_and_never_publishes(self):
        plan = gtm.plan_restore(self.PRIOR, self.CURRENT)
        self.assertEqual("restore_prior_version", plan["mode"])
        self.assertEqual("3", plan["restore_to"])
        self.assertEqual({"version_id": "4", "sha256": gtm.digest(self.CURRENT)}, plan["backup_current"])
        self.assertFalse(plan["overwrite_default"])
        self.assertFalse(plan["publish"])
        self.assertIn("backup", plan["steps"][0].lower())
        self.assertIn("owner publishes", plan["steps"][-1].lower())
        numeric = gtm.plan_restore({"version_id": 3}, {"version_id": 4})
        self.assertEqual(3, numeric["restore_to"])

    def test_restore_refuses_missing_prior_current_same_and_the_default_version(self):
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_restore({}, self.CURRENT)
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_restore(self.PRIOR, {})
        self.assertEqual("missing_prerequisite", caught.exception.code)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.plan_restore(self.CURRENT, self.CURRENT)
        self.assertEqual("invalid_input", caught.exception.code)
        for default in ("0", 0, "default", "Default Version"):
            with self.assertRaises(gtm.GtmRefusal) as caught:
                gtm.plan_restore({"version_id": default}, self.CURRENT)
            self.assertEqual("overwrite_default", caught.exception.code)


class TestIndependentCloneReview(unittest.TestCase):
    CLONE = {"clone_id": "clone-1", "author": "builder-1", "scripts": [
        {"script_id": "s1", "html": "<script>dataLayer.push({event:'ufa_page_view'});</script>"},
        {"script_id": "s2", "html": "<script>dataLayer.push({event:'ufa_cta_click'});</script>"},
    ]}
    REVIEW = {"reviewer": "reviewer-7", "decision": "approved", "reviewed_script_ids": ["s2", "s1"], "findings": []}

    def test_an_independent_clean_review_makes_a_clone_ready(self):
        receipt = gtm.require_independent_script_review(self.CLONE, self.REVIEW)
        self.assertEqual(("clone-1", "builder-1", "reviewer-7", "approved"), (receipt["clone_id"], receipt["author"], receipt["reviewer"], receipt["decision"]))
        self.assertTrue(receipt["independent"])
        self.assertTrue(receipt["ready"])
        self.assertEqual(["s1", "s2"], receipt["scripts_reviewed"])
        self.assertEqual([], receipt["findings"])

    def test_the_author_an_open_finding_or_an_uncovered_script_is_refused(self):
        for review, expected in (
            ({**self.REVIEW, "reviewer": "builder-1"}, "independent_review"),
            ({**self.REVIEW, "reviewer": "  "}, "independent_review"),
            ({"decision": "approved", "reviewed_script_ids": ["s1", "s2"], "findings": []}, "independent_review"),
            ({**self.REVIEW, "reviewed_script_ids": ["s1"]}, "independent_review"),
            ({**self.REVIEW, "reviewed_script_ids": ["s1", "s2", "s3"]}, "independent_review"),
            ({**self.REVIEW, "reviewed_script_ids": ["s1", "s1"]}, "independent_review"),
            ({**self.REVIEW, "findings": ["line 3 adds an unapproved tag"]}, "independent_review"),
        ):
            with self.assertRaises(gtm.GtmRefusal, msg=review) as caught:
                gtm.require_independent_script_review(self.CLONE, review)
            self.assertEqual(expected, caught.exception.code, review)
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.require_independent_script_review(self.CLONE, {})
        self.assertEqual("independent_review", caught.exception.code)

    def test_a_rejected_review_is_recorded_but_not_ready(self):
        receipt = gtm.require_independent_script_review(self.CLONE, {**self.REVIEW, "decision": "rejected", "findings": ["remove s2"]})
        self.assertFalse(receipt["ready"])
        self.assertEqual("rejected", receipt["decision"])
        self.assertEqual(["remove s2"], receipt["findings"])

    def test_a_clone_needs_its_author_and_unique_script_ids(self):
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.require_independent_script_review({**self.CLONE, "author": ""}, self.REVIEW)
        self.assertEqual("missing_prerequisite", caught.exception.code)
        duplicate = {**self.CLONE, "scripts": [self.CLONE["scripts"][0], self.CLONE["scripts"][0]]}
        with self.assertRaises(gtm.GtmRefusal) as caught:
            gtm.require_independent_script_review(duplicate, {**self.REVIEW, "reviewed_script_ids": ["s1"]})
        self.assertEqual("duplicate", caught.exception.code)


if __name__ == "__main__":
    unittest.main()
