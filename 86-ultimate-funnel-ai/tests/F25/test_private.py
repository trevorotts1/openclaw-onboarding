"""Convert & Flow serves a page to everyone as soon as its funnel has a domain, with no press of Publish (seen live December 24, 2026).
So nothing goes into such a funnel before the owner's yes to exactly that, and the domain is chosen in the publish step."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
for entry in (str(HERE.parents[1]), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ufa.core.contracts import contract_tests  # noqa: E402
from _world import World  # noqa: E402
from test_change import two_blocks  # noqa: E402

DOMAIN = {"domain": True, "pages": ["page-1", "page-2"]}
WRITES = ("run_recipe", "upload_media", "record_ids")


def wrote(w):
    return [r["op"] for r in w.fake.requests if r["op"] in WRITES]


class TestNothingIsPublicBeforeTheYes(unittest.TestCase):
    def test_a_funnel_with_a_domain_is_refused_before_any_write_and_only_the_exact_yes_opens_it(self):
        with World() as w:
            w.seed_page_revision(two_blocks())
            w.fake.funnel = DOMAIN
            ask = w.install_ask(funnel_id="funnel-1")
            res = w.module.handle(ask)
            self.assertEqual(("refused", "not_authorized", "after_owner"), (res["state"], res["failure_code"], res["retry"]), res["message"])
            self.assertEqual([], wrote(w))
            says = res["details"]["plan"]
            self.assertIn("to everyone at once, before anybody presses Publish: at that domain, under /solo", says)
            self.assertIn("new funnel", res["recovery_action"])
            self.assertTrue(res["recovery_action"].endswith("details.plan as the plan."), "the whole way out is told, not cut off")
            # A yes to something else, to another revision, or without the sentence, does not open it.
            wrong = (({"action": "page.publish", "kind": "publish"}, says), ({"action": "page.install", "revision": 2}, says),
                     ({"action": "page.install"}, "Put the page into the funnel."), ({"action": "page.install", "status": "pending"}, says))
            for number, (changes, plan) in enumerate(wrong):
                w.approve_publish(f"no-{number}", plan=plan, **{"kind": "automation_write", **changes})
                res = w.module.handle({**ask, "approval_refs": [f"no-{number}"]})
                self.assertEqual(("refused", []), (res["state"], wrote(w)), changes)
            w.approve_publish("yes-1", kind="automation_write", action="page.install", plan="Put the page into the funnel Evening class. " + says)
            res = w.module.handle({**ask, "approval_refs": ["yes-1"]})
            self.assertEqual("done", res["state"], res["message"])
            self.assertIn("anyone may be able to open the page now", res["message"])

    def test_a_new_funnel_has_no_domain_and_the_owner_reads_what_is_true(self):
        with World() as w:
            w.seed_page_revision(two_blocks())
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            self.assertIn("no public address; whoever has the preview link can open it", res["message"])
            self.assertNotIn("draft", res["message"])
            self.assertEqual({"funnel_id": None, "funnel_name": "Evening class", "location_id": "location-a"},
                             next(r["args"] for r in w.fake.requests if r["op"] == "funnel"))

    def test_a_domain_nobody_can_read_stops_every_write(self):
        with World() as w:
            w.seed_page_revision(two_blocks())
            w.fake.funnel = None
            res = w.module.handle(w.install_ask())
            self.assertEqual(("failed", "unavailable", "same_request"), (res["state"], res["failure_code"], res["retry"]), res["message"])
            self.assertEqual([], wrote(w))

    def test_version_b_goes_in_on_the_yes_to_its_own_test_and_on_no_other(self):
        code = two_blocks()
        for page_key, state in (("solo", "done"), ("teams", "refused")):
            with World() as w, self.subTest(page_key):
                w.seed_page_revision(code)
                w.seed_page_revision(code, version="B")
                w.seed_installed(code)
                w.fake.funnel = DOMAIN
                test = contract_tests.example("experiment")
                test = {**test, "route": {**test["route"], "page_key": page_key}}
                w.store.put("experiment", test)
                w.approve_publish("test-yes", kind="traffic_routing", action="split.start")
                yes = w.approvals.read("client-a", "test-yes")
                yes["request"]["object"] = {"kind": "experiment", "id": test["experiment_id"], "revision": test["revision"]}
                w.approvals.plant(yes)
                res = w.module.handle({**w.install_ask(version="B", page_id="page-2", funnel_id="funnel-1"), "approval_refs": ["test-yes"]})
                self.assertEqual(state, res["state"], res["message"])
                self.assertEqual(state == "done", bool(wrote(w)))

    def test_putting_back_needs_the_yes_to_the_restore_when_the_funnel_has_a_domain(self):
        with World() as w:
            w.seed_page_revision(two_blocks())
            w.seed_installed(two_blocks())
            w.fake.funnel = DOMAIN
            self.assertEqual("refused", w.module.handle(w.put_back_ask())["state"])
            self.assertEqual([], wrote(w))
            w.approve_publish("restore-yes", action="page.restore")
            res = w.module.handle(w.put_back_ask(approval_refs=["restore-yes"]))
            self.assertEqual("done", res["state"], res["message"])

    def test_the_domain_is_part_of_the_publish_step_and_waits_for_a_yes_to_every_page_it_opens(self):
        code = two_blocks()
        with World() as w:
            for page_key, page_id in (("solo", "page-1"), ("teams", "page-2"), ("gone", "page-9")):  # page-9 is no longer in the funnel
                w.seed_page_revision(code, page_key=page_key)
                w.seed_installed(code, page_key=page_key, page_id=page_id)
            w.fake.publish_proof_run_required = True
            w.approve_publish("solo-yes")
            w.approve_publish("teams-yes", page_key="teams")
            solo = w.publish_ask(approval_refs=["solo-yes"])
            res = w.module.handle(solo)
            self.assertEqual(("refused", "missing_prerequisite", {}), (res["state"], res["failure_code"], res["details"]), res["message"])
            self.assertTrue(res["message"].endswith("These have no publish yes yet: teams version A."), res["message"])
            res = w.module.handle(w.publish_ask(page_key="teams", page_id="page-2", approval_refs=["teams-yes"]))
            self.assertIn("choose your domain under Domain", res["details"]["by_hand"][1], res["message"])
            self.assertIn("choose your domain under Domain", w.module.handle(solo)["details"]["by_hand"][1])
            w.fake.funnel = DOMAIN
            self.assertFalse([line for line in w.module.handle(solo)["details"]["by_hand"] if "choose your domain" in line])

    def test_a_page_whose_install_broke_off_holds_the_domain_back_until_it_is_gone(self):
        code = two_blocks()
        with World() as w:
            w.seed_page_revision(code)
            w.seed_page_revision(code, page_key="teams")
            w.seed_installed(code)
            w.fake.page_ids = ["page-2"]
            w.fake.fail_operations["pages.install_code"] = ("failed", "code saved, then the recipe stopped")
            broke = w.module.handle(w.install_ask(page_key="teams", funnel_id="funnel-1", page_name="Teams", path="/teams"))
            left = broke["details"]["page_id"]
            self.assertEqual(("failed", []), (broke["state"], broke["details"]["installed"]), broke["message"])
            w.fake.fail_operations.clear()
            w.fake.publish_proof_run_required = True
            w.approve_publish("solo-yes")
            w.fake.funnel = {"domain": False, "pages": ["page-1", left]}
            solo = w.publish_ask(approval_refs=["solo-yes"])
            res = w.module.handle(solo)
            self.assertEqual(("refused", {}), (res["state"], res["details"]), res["message"])
            self.assertIn(f"teams version A (a page whose install broke off: delete it there, {left})", res["message"])
            w.fake.funnel = {"domain": False, "pages": ["page-1"]}
            self.assertIn("choose your domain under Domain", w.module.handle(solo)["details"]["by_hand"][1])

    def test_a_publish_yes_already_given_closes_its_funnel_to_every_page_and_change_without_the_exact_yes(self):
        code = two_blocks()
        with World() as w:
            for page_key, revision in (("solo", 1), ("solo", 2), ("teams", 1)):
                w.seed_page_revision(code, page_key=page_key, revision=revision)
            w.seed_installed(code)
            w.fake.funnel = {"domain": False, "pages": ["page-1"]}
            w.fake.publish_proof_run_required = True
            w.approve_publish("solo-yes")
            res = w.module.handle(w.publish_ask(approval_refs=["solo-yes"]))
            self.assertIn("choose your domain under Domain", res["details"]["by_hand"][1], res["message"])
            second = w.install_ask(page_key="teams", funnel_id="funnel-1", funnel_name=None, page_name="Teams", path="/teams")
            for ask in (second, w.install_ask(page_key="teams", page_name="Teams"), w.install_ask(revision=2, page_id="page-1"), w.put_back_ask()):
                res = w.module.handle(ask)
                self.assertEqual(("refused", "not_authorized", []), (res["state"], res["failure_code"], wrote(w)), res["message"])
                self.assertIn("You already gave a publish yes in this funnel, and its clicks choose the funnel's domain.", res["details"]["plan"])
                self.assertTrue(res["message"].endswith("search engines may list it."), "the whole sentence is told, not cut off")
            plan = w.module.handle(second)["details"]["plan"]
            w.approve_publish("teams-yes", kind="automation_write", action="page.install", page_key="teams", plan=plan)
            res = w.module.handle({**second, "approval_refs": ["teams-yes"]})
            self.assertEqual("done", res["state"], res["message"])
            self.assertIn("no domain yet; by your yes anyone may be able to open the page as soon as you choose it", res["message"])

    def test_the_domain_is_asked_of_the_funnel_the_page_is_in(self):
        code = two_blocks()
        with World() as w:
            for version, revision in (("A", 1), ("A", 2), ("B", 1)):
                w.seed_page_revision(code, version=version, revision=revision)
            w.seed_installed(code)
            res = w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_id="funnel-other"))
            self.assertEqual(("refused", "invalid_input", []), (res["state"], res["failure_code"], w.fake.requests), res["message"])
            w.fake.funnel = {"domain": False, "pages": ["page-1"]}  # page-7 is somewhere else
            for ask in (w.install_ask(version="B", page_id="page-7"), w.put_back_ask(page_id="page-7")):
                res = w.module.handle(ask)
                self.assertEqual(("refused", "missing_prerequisite", []), (res["state"], res["failure_code"], wrote(w)), res["message"])
            for named in ({}, {"funnel_id": "funnel-1"}):
                res = w.module.handle(w.install_ask(revision=2, page_id="page-1", command_id=f"command-{len(named)}",
                                                    request_key=f"request-{len(named)}", **named))
                self.assertEqual("done", res["state"], res["message"])

    def test_a_new_page_goes_in_by_the_name_the_domain_was_asked_under(self):
        with World() as w:
            w.seed_page_revision(two_blocks(), page_key="teams")
            w.seed_installed(two_blocks())
            res = w.module.handle(w.install_ask(page_key="teams", funnel_id="funnel-1", funnel_name=None))
            self.assertEqual("done", res["state"], res["message"])
            asked = next(r["args"] for r in w.fake.requests if r["op"] == "funnel")
            self.assertEqual(("funnel-1", "Evening class"), (asked["funnel_id"], asked["funnel_name"]))
            self.assertEqual("Evening class", w.recipe_calls("funnels.add_page")[0]["inputs"]["container_name"])


if __name__ == "__main__":
    unittest.main()
