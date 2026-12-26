"""F25-A8, F25-A9 and F25-A4: changes by block name, put-back after a failed block, and the publish gate."""
from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ufa.core.contracts import contract_tests, records, stand_ins, tables, validate  # noqa: E402
from ufa.adapters.skill06 import blocks  # noqa: E402
from _world import World  # noqa: E402

STYLE = "<style>.hero{color:#112233}.close{color:#112233}</style>\n"
STYLE2 = "<style>.hero{color:#443322}.close{color:#443322}</style>\n"


def section(name, size):
    body = ("evening class solo owners outline your book " * (size // 27 + 1))[:size]
    return f'<section id="{name}"><h2>Heading {name} for the visitor</h2><p>{body}</p></section>\n'


def two_blocks(style=STYLE, extra=0):
    return style + section("one", 120000) + section("two", 120000 + extra)


def file_of(call):
    return Path(call["input_dir"]) / call["inputs"]["file"]


class TestChangeLater(unittest.TestCase):
    def test_only_the_blocks_whose_hash_changed_are_sent_each_to_its_exact_name(self):
        first, second = two_blocks(STYLE), two_blocks(STYLE2)
        expected2 = blocks.plan_blocks(second, "solo", 2)
        with World() as w:
            w.seed_page_revision(first)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            prior = w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]
            w.seed_page_revision(second, revision=2)
            w.fake.requests.clear()
            res = w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_name=None))
            self.assertEqual("done", res["state"], res["message"])
            calls = w.recipe_calls("pages.install_code")
            self.assertEqual(1, len(calls), "only the one block whose hash changed is sent")
            self.assertEqual(("solo-b01", False), (calls[0]["inputs"]["code_id"], calls[0]["inputs"]["append"]))
            self.assertEqual("https://app.gohighlevel.com/location/location-a/page-builder/page-1", calls[0]["inputs"]["start_url"],
                             "the editor does not open at an address with /v2")
            self.assertEqual(expected2["blocks"][0]["sha256"], hashlib.sha256(file_of(calls[0]).read_bytes()).hexdigest())
            self.assertEqual([b["sha256"] for b in expected2["blocks"]], [b["sha256"] for b in res["details"]["blocks"]])
            self.assertNotEqual(prior["blocks"][0]["receipt"], res["details"]["blocks"][0]["receipt"])
            self.assertEqual(prior["blocks"][1]["receipt"], res["details"]["blocks"][1]["receipt"], "unchanged block keeps its receipt")
            self.assertEqual([], w.recipe_calls("funnels.add_page"))
            stored = w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]
            self.assertEqual(2, stored["page_revision"])

    def test_a_changed_revision_reads_back_words_the_earlier_page_did_not_have(self):
        first = (STYLE + '<section id="one"><h1>Plan your book in one evening</h1>'
                 '<p>Evening class for solo owners: outline your book</p><p>Price 97</p></section>\n')
        second = first.replace("97", "47")
        with World() as w:
            w.seed_page_revision(first)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            self.assertEqual("Plan your book in one evening", w.readbacks()[-1]["markers"][0])
            w.seed_page_revision(second, revision=2)
            w.fake.requests.clear()
            res = w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_name=None))
            self.assertEqual("done", res["state"], res["message"])
            marker = w.readbacks()[-1]["markers"][0]
            self.assertEqual("Price 47", marker)
            self.assertNotIn(marker, blocks.visible_text(first))
            self.assertEqual(marker, w.recipe_calls("pages.install_code")[0]["inputs"]["marker"])

    def test_a_later_revision_is_never_planned_with_fewer_blocks_than_the_page_holds(self):
        small = STYLE + section("one", 200)
        with World() as w:
            w.seed_page_revision(two_blocks())
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            w.seed_page_revision(small, revision=2)
            w.fake.requests.clear()
            res = w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_name=None))
            self.assertEqual(("refused", "invalid_input"), (res["state"], res["failure_code"]))
            self.assertIn("already holds 2", res["message"])
            self.assertIn("1", res["message"])
            self.assertEqual([], w.fake.requests)

    def test_a_block_name_found_twice_or_not_at_all_stops_the_change(self):
        first = two_blocks()
        second = STYLE2 + section("one", 120000) + section("two", 120100) + section("three", 70000)
        for reason in ("the exact code block name was found twice on the page",
                       "the exact code block name was not found on the page"):
            with self.subTest(reason=reason), World() as w:
                w.seed_page_revision(first)
                self.assertEqual("done", w.module.handle(w.install_ask())["state"])
                w.seed_page_revision(second, revision=2)
                w.fake.requests.clear()
                w.fake.fail_blocks["solo-b02"] = ("NEEDS_BROWSER_RECOVERY", reason)
                res = w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_name=None))
                self.assertEqual(("failed", "provider_refused"), (res["state"], res["failure_code"]))
                self.assertIn("Block solo-b02 failed", res["message"])
                self.assertIn(reason, res["message"])
                self.assertEqual("solo-b02", res["details"]["failed_block"])
                self.assertEqual(["solo-b01", "solo-b02"], [c["inputs"]["code_id"] for c in w.recipe_calls("pages.install_code")])
                self.assertEqual("solo-b03", blocks.plan_blocks(second, "solo", 2)["blocks"][2]["name"])

    def test_a_copied_version_b_page_goes_in_block_by_block_by_name_on_its_own_page_id(self):
        code = two_blocks()
        with World() as w:
            w.seed_page_revision(code)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            w.seed_page_revision(code, version="B")
            w.fake.requests.clear()
            res = w.module.handle(w.install_ask(version="B", page_id="page-2", funnel_name=None))
            self.assertEqual("done", res["state"], res["message"])
            calls = w.recipe_calls("pages.install_code")
            self.assertEqual([("solo-b01", False), ("solo-b02", False)], [(c["inputs"]["code_id"], c["inputs"]["append"]) for c in calls])
            self.assertTrue(all("/page-builder/page-2" in c["inputs"]["start_url"] for c in calls))
            self.assertEqual("https://www.example.com/preview/page-2", w.readbacks()[0]["preview_url"])
            self.assertEqual("page-2", res["details"]["page_id"])
            self.assertEqual("page-2", w.store.get("client-a", "skill06_current", "run-a:solo:B")["body"]["page_id"])

    def test_a_version_b_installed_on_its_own_page_goes_whole_onto_a_second_page(self):
        code = two_blocks()
        with World() as w:
            w.seed_installed(code)
            w.seed_page_revision(code, version="B")
            self.assertEqual("done", w.module.handle(w.install_ask(version="B", page_id="page-2"))["state"])
            w.fake.requests.clear()
            res = w.module.handle(w.install_ask(version="B", page_id="page-3", command_id="command-2", request_key="request-2"))
            self.assertEqual("done", res["state"], res["message"])
            calls = w.recipe_calls("pages.install_code")
            self.assertEqual(["solo-b01", "solo-b02"], [c["inputs"]["code_id"] for c in calls])
            self.assertTrue(all("/page-builder/page-3" in c["inputs"]["start_url"] for c in calls))
            self.assertEqual("https://www.example.com/preview/page-3", w.readbacks()[0]["preview_url"])

    def test_after_a_failed_look_the_next_install_goes_on_the_same_page_and_never_makes_a_second(self):
        failed = stand_ins.ModuleStandIn("skill71", outputs={"page.check": {
            "page_key": "solo", "version": "A", "revision": 1, "passed": False, "failing_lines": ["line 4: no clear focal point"],
            "look_receipt": contract_tests.shape("look_receipt", status="failed", average=7.5,
                                                 failing_lines=["line 4: no clear focal point"], automatic_fails=[])}})
        for named in (True, False):
            with self.subTest(named=named), World(skill71=failed) as w:
                w.seed_page_revision(two_blocks())
                first = w.module.handle(w.install_ask())
                self.assertEqual("failed", first["state"])
                self.assertIsNone(w.store.get("client-a", "skill06_current", "run-a:solo:A"))
                w.module.skill71 = stand_ins.ModuleStandIn("skill71", now=w.now)
                w.seed_page_revision(two_blocks(STYLE2))
                w.fake.requests.clear()
                page = first["details"]["page_id"]
                res = w.module.handle(w.install_ask(revision=2, page_id=page if named else None, command_id="command-2", request_key="request-2"))
                self.assertEqual(("done", page), (res["state"], res["details"].get("page_id")), res["message"])
                self.assertEqual([], w.recipe_calls("funnels.create"))
                self.assertTrue(all(f"/page-builder/{page}" in c["inputs"]["start_url"] and not c["inputs"]["append"]
                                    for c in w.recipe_calls("pages.install_code")))

    def test_a_failed_block_on_a_new_page_stays_an_unpublished_draft(self):
        code = two_blocks()
        with World() as w:
            w.seed_page_revision(code)
            w.fake.fail_blocks["solo-b02"] = ("NEEDS_BROWSER_RECOVERY", "duplicate names on the page")
            res = w.module.handle(w.install_ask())
            self.assertEqual("failed", res["state"])
            self.assertIn("Block solo-b02 failed", res["message"])
            self.assertIn("duplicate names", res["message"])
            self.assertEqual("solo-b02", res["details"]["failed_block"])
            self.assertEqual([], [r for r in w.fake.requests if r["op"] == "publish_page"])
            self.assertIsNone(w.store.get("client-a", "skill06_current", "run-a:solo:A"))
            self.assertEqual(["solo-b01", "solo-b02"], [c["inputs"]["code_id"] for c in w.recipe_calls("pages.install_code")])

    def test_a_failed_block_on_a_live_page_puts_the_earlier_blocks_back_by_name(self):
        first = two_blocks()
        second = STYLE2 + section("one", 120000) + section("two", 120100) + section("three", 70000)
        prior_plan = blocks.plan_blocks(first, "solo", 2)
        with World() as w:
            w.seed_page_revision(first)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            w.seed_installed(first, page_id="page-1", published=True)
            w.approve_publish()
            w.seed_page_revision(second, revision=2)
            w.fake.requests.clear()
            w.fake.fail_blocks["solo-b02"] = ("NEEDS_BROWSER_RECOVERY", "the exact code block name was found twice")
            res = w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_name=None))
            self.assertEqual("failed", res["state"])
            self.assertIn("Block solo-b02 failed", res["message"])
            self.assertIn("put back", res["message"])
            self.assertEqual("solo-b02", res["details"]["failed_block"])
            calls = w.recipe_calls("pages.install_code")
            codes = [(c["inputs"]["code_id"], c["inputs"]["append"]) for c in calls]
            self.assertEqual([("solo-b01", False), ("solo-b02", False),
                              ("solo-b01", False), ("solo-b02", False)], codes,
                             "the changed blocks were sent, then the two earlier blocks were put back by name")
            for call, prior in zip(calls[2:], prior_plan["blocks"]):
                self.assertEqual(prior["sha256"], hashlib.sha256(file_of(call).read_bytes()).hexdigest())
            self.assertEqual([], [r for r in w.fake.requests if r["op"] == "publish_page"])
            self.assertEqual(1, w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]["page_revision"])


    def test_a_first_changed_block_failing_on_a_live_page_puts_the_earlier_blocks_back_by_name(self):
        first = two_blocks()
        second = STYLE2 + section("one", 120000) + section("two", 120100) + section("three", 70000)
        prior_plan = blocks.plan_blocks(first, "solo", 2)
        with World() as w:
            w.seed_page_revision(first)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            w.seed_installed(first, page_id="page-1", published=True)
            w.approve_publish()
            w.seed_page_revision(second, revision=2)
            w.fake.requests.clear()
            w.fake.fail_blocks["solo-b01"] = ("NEEDS_BROWSER_RECOVERY", "the page builder refused the first block")
            res = w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_name=None))
            self.assertEqual(("failed", "provider_refused"), (res["state"], res["failure_code"]))
            self.assertIn("Block solo-b01 failed", res["message"])
            self.assertIn("the page builder refused the first block", res["message"])
            self.assertIn("put back", res["message"])
            self.assertEqual("solo-b01", res["details"]["failed_block"])
            calls = w.recipe_calls("pages.install_code")
            codes = [(c["inputs"]["code_id"], c["inputs"]["append"]) for c in calls]
            self.assertEqual([("solo-b01", False), ("solo-b01", False), ("solo-b02", False)], codes,
                             "the first changed block was tried, then the two earlier blocks were put back by name")
            for call, prior in zip(calls[1:], prior_plan["blocks"]):
                self.assertEqual(prior["sha256"], hashlib.sha256(file_of(call).read_bytes()).hexdigest())
            self.assertEqual([b["marker"] for b in prior_plan["blocks"]], w.readbacks()[-1]["markers"],
                             "the put-back is read back through Skill 6")
            self.assertEqual("https://www.example.com/preview/page-1", w.readbacks()[-1]["preview_url"])
            self.assertEqual([], [r for r in w.fake.requests if r["op"] == "publish_page"])
            self.assertEqual(1, w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]["page_revision"])


class TestPublishGate(unittest.TestCase):
    def test_publishing_is_refused_until_every_block_has_a_receipt_the_order_check_and_the_look(self):
        code = two_blocks()
        cases = ["missing_receipt", "order_ok", "look_passed", "wrong_revision"]
        for case in cases:
            with self.subTest(case=case), World() as w:
                w.seed_page_revision(code)
                body = w.seed_installed(code, page_id="page-1")
                w.approve_publish()
                changed = json.loads(json.dumps(body))
                if case == "missing_receipt":
                    changed["blocks"][0]["receipt"] = None
                elif case == "order_ok":
                    changed["order_ok"] = False
                elif case == "look_passed":
                    changed["look_passed"] = False
                else:
                    changed["page_revision"] = 7
                w._put_state("skill06_current", "run-a:solo:A", changed)
                w.fake.requests.clear()
                res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
                self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
                self.assertEqual([], w.fake.requests, "the publish gate is not asked when the install is not complete")

    def test_publish_succeeds_only_after_the_owner_gate_and_skill6_gate_and_a_readback(self):
        with World() as w:
            w.seed_page_revision(two_blocks())
            w.seed_installed(two_blocks(), page_id="page-1")
            w.approve_publish()
            res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
            self.assertEqual("done", res["state"], res["message"])
            details = res["details"]
            self.assertEqual({"page_key": "solo", "version": "A", "revision": 1, "page_id": "page-1",
                              "address": "https://www.example.com/solo", "read_back_at": "2026-12-22T14:30:00Z"}, details)
            seen, gate = w.fake.requests[-3:-1]
            self.assertEqual(("readback", "require_publish"), (seen["op"], gate["op"]))
            self.assertEqual("page-1", seen["args"]["page_id"])
            self.assertEqual(seen["args"]["run_dir"], gate["args"]["evidence_root"], "the gate reads the proof just made")
            self.assertEqual({"approval_ref": "approval-1", "location_id": "location-a", "page_id": "page-1",
                              "store_dir": "runs/client-a/run-a/publish-approvals"},
                             {k: gate["args"][k] for k in ("approval_ref", "location_id", "page_id", "store_dir")})
            self.assertEqual("publish_page", w.fake.requests[-1]["op"])
            stored = w.store.get("client-a", "skill06_publish", "run-a:solo:A:r1")["body"]
            self.assertEqual((True, "https://www.example.com/solo"), (stored["published"], stored["address"]))

    def test_the_publish_gate_reads_only_a_record_the_owner_decided(self):
        code = two_blocks()
        cases = [("missing_yes", None, {}), ("pending", "pending", {}),
                 ("agent_decided", "approved", {"decided_by": {"kind": "agent", "id": "worker-1"}}),
                 ("another_action", "approved", {"kind": "automation_write"}),
                 ("another_object", "approved", {"object": {"kind": "page", "id": "run-a:other:A", "revision": 1}})]
        for name, status, overrides in cases:
            with self.subTest(case=name), World() as w:
                w.seed_page_revision(code)
                w.seed_installed(code, page_id="page-1")
                if name == "missing_yes":
                    cmd = w.publish_ask(revision=1, page_id="page-1", approval_refs=[])
                else:
                    if name == "agent_decided":
                        w.approve_publish(decided_by={"kind": "agent", "id": "worker-1"})
                    elif name == "another_action":
                        w.approve_publish(kind="automation_write")
                    elif name == "another_object":
                        w.approve_publish(version="B")
                    else:
                        w.approve_publish(status=status)
                    cmd = w.publish_ask(revision=1, page_id="page-1")
                res = w.module.handle(cmd)
                self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]), res["message"])
                self.assertEqual("after_owner", res["retry"])
                self.assertEqual([], w.fake.requests)

    def test_skill6_gate_refusal_and_the_owner_gated_first_live_publish_are_told_plainly(self):
        code = two_blocks()
        with World() as w:
            w.seed_page_revision(code)
            w.seed_installed(code, page_id="page-1")
            w.approve_publish()
            w.fake.publish_gate_error = "REFUSE publish: no approval record resolves for approval_ref 'approval-1'"
            res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
            self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]))
            self.assertIn("publish gate refused", res["message"])
            self.assertEqual([r["op"] for r in w.fake.requests], ["readback", "require_publish"])
        with World() as w:
            w.seed_page_revision(code)
            w.seed_installed(code, page_id="page-1")
            w.approve_publish()
            w.fake.readback_override = {"ok": False, "render_errors": ["http 500"]}
            res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
            self.assertEqual([r["op"] for r in w.fake.requests], ["readback"], "a page that no longer reads back is not published")
        with World() as w:
            w.seed_page_revision(code)
            w.seed_installed(code, page_id="page-1")
            w.approve_publish()
            w.fake.publish_proof_run_required = True
            res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
            self.assertEqual(("refused", "unavailable"), (res["state"], res["failure_code"]))
            self.assertIn("owner-gated proof run", res["message"])
            builder = "https://app.gohighlevel.com/location/location-a/page-builder/page-1"
            self.assertIn(f"Open {builder} and click Publish", res["recovery_action"])
            clicks = res["details"]["by_hand"]
            self.assertIn("choose your domain under Domain and press Save", clicks[1])  # a new funnel has no domain
            self.assertIn("anyone can open every page of this funnel", clicks[1])
            self.assertIn(builder, clicks[2])
            self.assertIn("blue Publish button at the top right", clicks[3])
            w.module.page_read = mock.Mock(side_effect=OSError("no such address yet"))
            res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
            self.assertEqual(("refused", "unavailable", 6), (res["state"], res["failure_code"], len(res["details"].get("by_hand", ()))), res["message"])
            address, asked = w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]["seo"]["canonical"], []
            for served, state in (("<p>the old page</p>", "refused"), (code, "done")):
                w.module.page_read = lambda url: asked.append(url) or {"ok": True, "body": served}
                self.assertFalse(w.store.get("client-a", "skill06_publish", "run-a:solo:A:r1")["body"]["published"])
                res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
                self.assertEqual(state, res["state"], "only a page read back live is recorded as published")
            self.assertEqual([address] * 2, asked)
            self.assertEqual(address, w.store.get("client-a", "skill06_publish", "run-a:solo:A:r1")["body"]["address"])

    def test_a_bot_check_is_never_live_by_itself_and_only_the_owners_own_word_settles_it(self):
        code, address = two_blocks(), "https://www.example.com/solo"
        with World() as w:
            w.seed_page_revision(code)
            w.seed_installed(code, page_id="page-1")
            w.fake.publish_proof_run_required = True
            w.fake.funnel = {"domain": True, "pages": ["page-1"]}
            answer = {"ok": False, "status": 403, "body": "", "bot_check": True}
            w.module.page_read = lambda url: answer
            w.approve_publish()

            def ask(*refs):
                return w.module.handle(w.publish_ask(revision=1, page_id="page-1", approval_refs=list(refs)))
            first = ask("approval-1")
            says = first["details"].get("plan", "")
            self.assertEqual("refused", first["state"], "a bot check is not a page")
            self.assertEqual(f"I opened {address} in a private browser window and saw version A of solo there, the same as its preview.", says)
            self.assertIn("details.plan as the plan", first["recovery_action"])
            clicks = " ".join(first["details"]["by_hand"])
            self.assertIn("shows a bot check to every program", clicks)
            self.assertIn("https://www.example.com/preview/page-1", clicks)
            self.assertNotIn("reads the address itself", clicks)

            w.approve_publish("approval-2", plan="Seen it. " + says.replace("version A", "version B"))
            w.approve_publish("approval-3", plan="Seen it. " + says, status="pending")
            self.assertEqual("refused", ask("approval-1", "approval-2", "approval-3")["state"], "another sentence, and one nobody answered")
            w.approve_publish("approval-3", plan="Seen it. " + says)
            for funnel in ({"domain": False, "pages": ["page-1"]}, {"domain": True, "pages": ["page-9"]}):
                w.fake.funnel = funnel
                self.assertEqual("refused", ask("approval-1", "approval-3")["state"], "the account itself says the page cannot be there")
            w.fake.funnel = {"domain": True, "pages": ["page-1"]}
            for other in ({"ok": False, "status": 403, "body": ""}, {"ok": False, "status": 404, "body": ""}, {"ok": True, "status": 200, "body": "<p>another page</p>"}, {}):
                answer = other
                res = ask("approval-1", "approval-3")
                self.assertEqual("refused", res["state"], f"the owner's word stands in for a bot check only, not for {other}")
                self.assertNotIn("plan", res["details"])
            answer = {"ok": False, "status": 403, "body": "", "bot_check": True}
            done = ask("approval-1", "approval-3")
            self.assertEqual("done", done["state"], done)
            self.assertEqual((None, "2026-12-22T14:30:00Z"), (done["details"]["read_back_at"], done["details"]["seen_by_owner_at"]))
            self.assertIn("The owner saw it", done["message"])
            self.assertNotIn("read it back", done["message"])
            self.assertEqual([], [str(p) for p in validate.problems(done["details"], tables.actions()["page.publish"]["outputs"], "actions.json", "outputs")])
            kept = w.store.get("client-a", "skill06_publish", "run-a:solo:A:r1")["body"]
            self.assertEqual((True, None, "2026-12-22T14:30:00Z"), (kept["published"], kept["read_back_at"], kept["seen_by_owner_at"]))


class TestPutBack(unittest.TestCase):
    def test_put_back_restores_the_earlier_revisions_blocks_by_name(self):
        first, second = two_blocks(), two_blocks(STYLE2)
        plan1 = blocks.plan_blocks(first, "solo")
        with World() as w:
            w.seed_page_revision(first)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            w.seed_page_revision(second, revision=2)
            self.assertEqual("done", w.module.handle(w.install_ask(revision=2, page_id="page-1", funnel_name=None))["state"])
            w.fake.requests.clear()
            res = w.module.handle(w.put_back_ask(revision=1, page_id="page-1"))
            self.assertEqual("done", res["state"], res["message"])
            calls = w.recipe_calls("pages.install_code")
            self.assertEqual([b["name"] for b in plan1["blocks"]], [c["inputs"]["code_id"] for c in calls])
            self.assertEqual([False, False], [c["inputs"]["append"] for c in calls])
            for call, b in zip(calls, plan1["blocks"]):
                self.assertEqual(b["sha256"], hashlib.sha256(file_of(call).read_bytes()).hexdigest())
                self.assertIn("/page-builder/page-1", call["inputs"]["start_url"])
            self.assertEqual([{"name": b["name"], "place": b["place"], "bytes": b["bytes"], "sha256": b["sha256"]}
                              for b in plan1["blocks"]],
                             [{k: blk[k] for k in ("name", "place", "bytes", "sha256")} for blk in res["details"]["blocks"]])
            self.assertEqual([b["marker"] for b in plan1["blocks"]], w.readbacks()[-1]["markers"])
            current = w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]
            self.assertEqual((1, [b["sha256"] for b in plan1["blocks"]]),
                             (current["page_revision"], [b["sha256"] for b in current["blocks"]]))

    def test_put_back_refuses_a_revision_with_no_stored_block_plan_or_a_failed_look(self):
        with World() as w:
            w.seed_page_revision(two_blocks())
            res = w.module.handle(w.put_back_ask(revision=1, page_id="page-1"))
            self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
            self.assertEqual([], w.fake.requests)
        with World() as w:
            w.seed_page_revision(two_blocks(), look="failed")
            w.seed_installed(two_blocks(), page_id="page-1")
            res = w.module.handle(w.put_back_ask(revision=1, page_id="page-1"))
            self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
            self.assertIn("look", res["message"])
            self.assertEqual([], w.fake.requests)


if __name__ == "__main__":
    unittest.main()
