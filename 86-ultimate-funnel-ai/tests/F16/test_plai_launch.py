"""F16-A3: spending needs its own explicit grant and a verified public destination; the saved-draft,
launch and separate delivery-read paths."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import (WORKSPACE, FakeMcp, binding, brief_missing, brief_of, build, creative, delivery_command,  # noqa: E402
                      destination, draft_command, draft_fields_for, draft_record, launch_command, link,
                      paid_launch_approval)
from ufa.adapters.plai.draft import Plai  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable, Refusal  # noqa: E402

_DEFAULT = object()


# ---- F16-A3: spending needs its own explicit grant ------------------------------------------------------
class TestExplicitSpendGrant(unittest.TestCase):

    def test_a_launch_with_no_owner_yes_is_refused_before_anything_is_called(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(launch_command(approval_refs=[])))
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual([], mcp.calls, "nothing touches the provider without the owner's yes")
        self.assertEqual([], self.store.find("client-a", "plai_launch"))

    def test_a_yes_of_another_kind_action_object_or_moment_never_covers_spend(self):
        cases = [
            ("a publish yes", paid_launch_approval(kind="publish")),
            ("a yes for another action", paid_launch_approval(action="page.publish")),
            ("a yes for another ad set", paid_launch_approval(object_ref={"kind": "ad_set", "id": "ads-2"})),
            ("a yes the owner has not decided", paid_launch_approval(status="pending")),
            ("a yes the owner changed", paid_launch_approval(status="changes_requested")),
            ("an expired yes", paid_launch_approval(expires_at="2026-12-22T14:29:59Z")),
            ("a yes for another location", paid_launch_approval(location_id="location-b")),
            ("a yes for another campaign", paid_launch_approval(run_id="run-b")),
            ("a yes with no amount", paid_launch_approval(amount=None)),
            ("a yes for less than the budget", paid_launch_approval(amount={"amount_minor": 4000, "currency": "USD"})),
        ]
        for label, record in cases:
            mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
            plai = build(self, mcp=mcp, approvals=[record])
            result = records.check("result", plai.handle(launch_command()))
            self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), label)
            self.assertEqual("after_owner", result["retry"], label)
            self.assertNotIn("launch", mcp.calls, label)
            self.assertEqual([], self.store.find("client-a", "plai_launch"), label)

    def test_the_grant_is_checked_again_at_the_moment_of_action(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        self.approvals.plant({**self.approvals.read("client-a", "approval-1"), "status": "revoked"})
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertNotIn("launch", mcp.calls)

    def test_an_unrelated_approval_reference_does_not_cover_the_spend(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(launch_command(approval_refs=["approval-unknown"])))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertNotIn("launch", mcp.calls)

    def test_a_review_only_brief_is_never_launched(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, drafts=[])
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("review-only", result["message"])
        self.assertEqual([], mcp.calls, "never launch to unlock a draft")
        review = draft_record(mode="review_only_export")
        plai = build(self, mcp=mcp, drafts=[review])
        result2 = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "missing_prerequisite"), (result2["state"], result2["failure_code"]))
        self.assertEqual([], mcp.calls)

    def test_a_launch_names_a_saved_draft_of_this_ad_set_and_run(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, drafts=[draft_record(draft_fields_for(ad_set_id="ads-2"))])
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("another ad set", result["message"])
        self.assertEqual([], mcp.calls)
        other_run = draft_record(draft_fields_for(), record_id="draft-other", run_id="run-b")
        plai = build(self, mcp=mcp, drafts=[other_run])
        command = launch_command(inputs={"draft_ref": "draft-other", "budget": {"amount_minor": 5000, "currency": "USD"}})
        result = records.check("result", plai.handle(command))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual([], mcp.calls)

    def test_an_approved_creative_edited_after_the_draft_invalidates_the_launch(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        self.store.put("creative", creative(revision=2, headline="A headline changed after the draft"))
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "stale_revision"), (result["state"], result["failure_code"]))
        self.assertEqual("after_fresh_diff", result["retry"])
        self.assertNotIn("launch", mcp.calls)
        self.assertEqual([], self.store.find("client-a", "plai_launch"))

    def test_a_bound_workspace_that_changed_after_the_draft_blocks_the_launch(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        plai.access.answers["binding"] = binding(ad_workspace_id="plai-workspace-new")
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("changed after the draft", result["message"])
        self.assertNotIn("launch", mcp.calls)


# ---- F16-A3: a verified public destination ---------------------------------------------------------------
class TestVerifiedPublicDestination(unittest.TestCase):

    def attempt(self, *, destinations=_DEFAULT, link_record=None, mcp=None, approvals=None):
        fields = draft_fields_for(link_record=link_record)
        mcp = mcp or FakeMcp(drafts={"draft-1": fields})
        more = {} if destinations is _DEFAULT else {"destinations": destinations}
        plai = build(self, mcp=mcp, drafts=[draft_record(fields)], approvals=approvals, **more)
        return plai, mcp, records.check("result", plai.handle(launch_command()))

    def pages_with_solo(self, **solo_changes):
        base = destination()
        pages = copy.deepcopy(base["pages"])
        solo = next(p for p in pages if p["page_key"] == "solo")
        solo.update(solo_changes)
        return destination(pages=pages)

    def test_a_published_page_with_an_installed_id_and_an_f21_link_launches(self):
        plai, mcp, result = self.attempt()
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual({"platform_status": "submitted", "provider_ref": "campaign-1"}, result["details"])
        self.assertIn("launch", mcp.calls)
        payload = mcp.payloads[-1]
        self.assertEqual(("draft-1", WORKSPACE["workspace_id"], WORKSPACE["ad_account_id"], "meta"),
                         (payload["draft_ref"], payload["ad_workspace_id"], payload["ad_account_id"], payload["channel"]))
        self.assertEqual({"amount_minor": 5000, "currency": "USD"}, payload["budget"])
        self.assertEqual(1, len(self.store.find("client-a", "plai_launch")))

    def test_a_draft_page_blocks_the_launch(self):
        _, mcp, result = self.attempt(destinations=[self.pages_with_solo(state="draft")])
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("not published", result["message"])
        self.assertNotIn("launch", mcp.calls)

    def test_a_retired_page_blocks_the_launch(self):
        _, mcp, result = self.attempt(destinations=[self.pages_with_solo(state="retired")])
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertNotIn("launch", mcp.calls)

    def test_a_page_without_a_public_https_address_blocks(self):
        _, mcp, result = self.attempt(destinations=[self.pages_with_solo(address=None)])
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("public https address", result["message"])
        self.assertNotIn("launch", mcp.calls)

    def test_a_page_without_an_installed_page_id_blocks(self):
        versions = [{"version": "A", "revision": 1, "page_id": None}]
        _, mcp, result = self.attempt(destinations=[self.pages_with_solo(versions=versions)])
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("installed page id", result["message"])
        self.assertNotIn("launch", mcp.calls)

    def test_a_link_not_on_the_pages_own_address_blocks(self):
        bad = link(address="https://elsewhere.example.com/solo?aud=solo")
        _, mcp, result = self.attempt(link_record=bad)
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("own public address", result["message"])
        self.assertNotIn("launch", mcp.calls)

    def test_a_link_whose_tag_does_not_match_its_page_blocks(self):
        bad = link(audience_tag="creators", address="https://www.example.com/solo?aud=creators")
        _, mcp, result = self.attempt(link_record=bad)
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("audience tag", result["message"])
        self.assertNotIn("launch", mcp.calls)

    def test_a_link_not_in_f21s_approved_link_list_blocks(self):
        bad = link(address="https://www.example.com/solo?aud=solo&utm_source=elsewhere")
        _, mcp, result = self.attempt(link_record=bad)
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("approved link list", result["message"])
        self.assertNotIn("launch", mcp.calls)

    def test_a_published_page_without_a_destination_record_blocks(self):
        _, mcp, result = self.attempt(destinations=[])
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("Destination record", result["message"])
        self.assertNotIn("launch", mcp.calls)

    def test_an_empty_f21_link_list_blocks(self):
        class NoLinks(stand_ins.RoutesStandIn):
            def links(self, client_id, run_id):
                return None
        fields = draft_fields_for()
        mcp = FakeMcp(drafts={"draft-1": fields})
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clock = stand_ins.Clock()
        store = stand_ins.StoreStandIn(now=clock)
        store.put("creative", creative())
        store.put("destination", destination())
        store.put("plai_draft", draft_record(fields))
        planted = stand_ins.ApprovalsStandIn(now=clock)
        planted.plant(paid_launch_approval())
        plai = Plai(host=stand_ins.OpenClawHostStandIn(tmp.name),
                    authority=stand_ins.AuthorityStandIn(planted, now=clock), approvals=planted,
                    access=stand_ins.ModuleStandIn("access", answers={"binding": binding()}),
                    routes=NoLinks(destinations=[destination()]), store=store, mcp=mcp, browser=None, now=clock)
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("approved link list", result["message"])
        self.assertNotIn("launch", mcp.calls)


# ---- ads.draft: saved draft, review-only export, joins ---------------------------------------------------
class TestDraftPaths(unittest.TestCase):

    def test_a_proven_connection_saves_reopens_compares_and_stores_the_draft(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("saved_draft", result["details"]["mode"])
        self.assertEqual([], result["details"]["differences"])
        draft_ref = result["details"]["draft_ref"]
        self.assertTrue(draft_ref.startswith("draft-saved-"))
        self.assertIn("save_draft", mcp.calls)
        self.assertIn(("read_draft", draft_ref), mcp.calls)
        saved = self.store.get("client-a", "plai_draft", draft_ref)
        self.assertEqual(("saved_draft", "meta", "ads-1"),
                         (saved["body"]["mode"], saved["body"]["channel"], saved["body"]["ad_set_id"]))
        brief = brief_of(self, result)
        self.assertEqual(("saved_draft", draft_ref, "PLAI"), (brief["mode"], brief["draft_ref"], brief["ad_path"]))
        self.assertEqual([], self.store.find("client-a", "plai_launch"), "drafting never launches")
        self.assertNotIn("launch", mcp.calls)

    def test_review_only_export_says_so_in_its_result_and_stores_no_draft(self):
        plai = build(self, mcp=None, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertIn("review-only export", result["message"])
        self.assertEqual("review_only_export", result["details"]["mode"])
        self.assertIsNone(result["details"]["draft_ref"])
        self.assertEqual([], result["details"]["differences"])
        self.assertEqual([], self.store.find("client-a", "plai_draft"), "review-only export saves no saved-draft record")
        brief = brief_of(self, result)
        self.assertEqual("review_only_export", brief["mode"])
        self.assertIsNone(brief["draft_ref"])

    def test_the_brief_holds_the_real_words_of_every_creative_never_a_count(self):
        second = creative(creative_id="creative-2", approved_text="Bring your book idea to Thursday's class.",
                          headline="Plan your first three chapters", overlay="Save your seat", image=None)
        mcp = FakeMcp()
        plai = build(self, mcp=mcp, creatives=[creative(), second], drafts=None)
        command = draft_command(inputs={"channel": "meta", "ad_set_id": "ads-1",
                                        "creative_ids": ["creative-1", "creative-2"], "links": [link()]})
        result = records.check("result", plai.handle(command))
        self.assertEqual("done", result["state"], result["message"])
        brief = brief_of(self, result)
        self.assertEqual({"creative-1": "Outline your book in one evening. Free class on Thursday.",
                          "creative-2": "Bring your book idea to Thursday's class."},
                         {a["creative_id"]: a["approved_text"] for a in brief["ads"]})
        self.assertEqual({"creative-1": "Your book, outlined tonight", "creative-2": "Plan your first three chapters"},
                         {a["creative_id"]: a["headline"] for a in brief["ads"]})
        self.assertIsNone(next(a for a in brief["ads"] if a["creative_id"] == "creative-2")["image"],
                          "no placeholder image is invented")

    def test_a_draft_needs_one_target_matching_ad_set_and_at_least_one_creative_and_link(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, drafts=None)
        cases = (
            ("target", draft_command(target={"kind": "ad_set", "id": "ads-2"})),
            ("links", draft_command(inputs={"channel": "meta", "ad_set_id": "ads-1", "creative_ids": ["creative-1"], "links": []})),
            ("creatives", draft_command(inputs={"channel": "meta", "ad_set_id": "ads-1", "creative_ids": [], "links": [link()]})),
            ("duplicate", draft_command(inputs={"channel": "meta", "ad_set_id": "ads-1", "creative_ids": ["creative-1", "creative-1"], "links": [link()]})),
        )
        for label, command in cases:
            result = records.check("result", plai.handle(command))
            self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]), label)
            self.assertNotIn("save_draft", mcp.calls, label)
        self.assertEqual([], self.store.find("client-a", "plai_draft"))

    def test_an_unknown_creative_or_one_from_another_run_blocks_the_draft(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, drafts=None)
        command = draft_command(inputs={"channel": "meta", "ad_set_id": "ads-1", "creative_ids": ["creative-missing"], "links": [link()]})
        result = records.check("result", plai.handle(command))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertNotIn("save_draft", mcp.calls)
        plai = build(self, mcp=mcp, creatives=[creative(run_id="run-b")], drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertNotIn("save_draft", mcp.calls)

    def test_a_binding_for_another_channel_blocks_the_draft(self):
        plai = build(self, mcp=None, binding_record=binding(channel="google_search"), drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("channel", result["message"])
        brief_missing(self)

    def test_a_repeat_draft_with_a_proven_connection_does_not_reuse_an_old_draft_id(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, drafts=None)
        first = records.check("result", plai.handle(draft_command()))
        second = records.check("result", plai.handle(draft_command(command_id="command-2", request_key="request-2")))
        self.assertEqual("done", second["state"], second["message"])
        self.assertNotEqual(first["details"]["draft_ref"], second["details"]["draft_ref"])
        self.assertEqual(2, len(self.store.find("client-a", "plai_draft")))


# ---- launch outcomes and the separate delivery read ------------------------------------------------------
class TestLaunchOutcomes(unittest.TestCase):

    def test_a_launch_refused_by_plai_is_failed_and_not_stored(self):
        """Not stored as a launch: the one record says rejected, so the draft can be launched again."""
        cases = (
            ({"refused": True}, "provider_refused"),
            (Refusal("PLAi says no"), "provider_refused"),
            (NotAvailable("the connection is off"), "unavailable"),
            ({"platform_status": "rejected", "provider_ref": "campaign-3"}, "provider_refused"),
        )
        for answer, code in cases:
            mcp = FakeMcp(drafts={"draft-1": draft_fields_for()}, launch_answer=answer)
            plai = build(self, mcp=mcp)
            result = records.check("result", plai.handle(launch_command()))
            self.assertEqual(("failed", code), (result["state"], result["failure_code"]), answer)
            self.assertTrue(result["recovery_action"], answer)
            stored = self.store.find("client-a", "plai_launch")
            self.assertEqual(["rejected"], [r["body"]["platform_status"] for r in stored], answer)
            mcp.launch_answer = {"platform_status": "submitted", "provider_ref": "campaign-4"}
            again = records.check("result", plai.handle(launch_command(command_id="command-2", request_key="request-2")))
            self.assertEqual("done", again["state"], again["message"])
            self.assertEqual(2, mcp.calls.count("launch"), "a launch PLAi did not take can be tried again")
            stored = self.store.find("client-a", "plai_launch")
            self.assertEqual(["submitted"], [r["body"]["platform_status"] for r in stored], answer)

    def test_a_launch_is_recorded_before_it_is_sent(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()}, launch_answer=TimeoutError("no answer"))
        plai = build(self, mcp=mcp)
        put = self.store.put

        def put_without_launches(kind, record):
            if kind == "plai_launch":
                raise Refusal("the launch record cannot be stored")
            return put(kind, record)

        self.store.put = put_without_launches
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("failed", "unavailable"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])
        self.assertEqual(0, mcp.calls.count("launch"), "a launch that cannot be recorded is never sent")

    def test_two_launch_requests_that_overlap_send_one_launch(self):
        """The second request is handled whole while the first is still reopening the draft."""
        for label, sent_before in (("never launched", 0), ("rejected before", 1)):
            mcp = FakeMcp(drafts={"draft-1": draft_fields_for()}, launch_answer={"refused": True})
            plai = build(self, mcp=mcp)
            if sent_before:
                plai.handle(launch_command(command_id="command-0", request_key="request-0"))
            mcp.launch_answer = {"platform_status": "submitted", "provider_ref": "campaign-4"}
            read_draft, inner = mcp.read_draft, []

            def read_while_another_launches(draft_ref):
                mcp.read_draft = read_draft
                inner.append(plai.handle(launch_command(command_id="command-2", request_key="request-2")))
                return read_draft(draft_ref)

            mcp.read_draft = read_while_another_launches
            first = records.check("result", plai.handle(launch_command()))
            second = records.check("result", inner[0])
            self.assertEqual(sent_before + 1, mcp.calls.count("launch"), f"{label}: one draft is launched once")
            self.assertEqual("done", second["state"], label)
            self.assertEqual(("failed", "unavailable"), (first["state"], first["failure_code"]), label)
            self.assertIn("nothing was sent", first["message"], label)
            self.assertTrue(first["recovery_action"], label)
            stored = self.store.find("client-a", "plai_launch")
            self.assertEqual([("submitted", "request-2")],
                             [(r["body"]["platform_status"], r["body"]["request_key"]) for r in stored], label)

    def test_an_overlapping_request_with_the_same_key_is_not_sent_either(self):
        """The other request has the same key and second, and still waits for PLAi's answer."""
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()}, launch_answer=RuntimeError("no answer yet"))
        plai = build(self, mcp=mcp)
        read_draft = mcp.read_draft

        def read_while_another_waits(draft_ref):
            mcp.read_draft = read_draft
            with self.assertRaises(RuntimeError):
                plai.handle(launch_command(command_id="command-2"))
            mcp.launch_answer = {"platform_status": "submitted", "provider_ref": "campaign-4"}
            return read_draft(draft_ref)

        mcp.read_draft = read_while_another_waits
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(1, mcp.calls.count("launch"), "one draft is launched once")
        self.assertEqual(("failed", "unavailable"), (result["state"], result["failure_code"]))

    def test_a_launch_whose_answer_never_came_is_unknown_and_is_not_sent_again(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()}, launch_answer=TimeoutError("no answer"))
        plai = build(self, mcp=mcp)
        first = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (first["state"], first["failure_code"], first["retry"]))
        stored = self.store.find("client-a", "plai_launch")
        self.assertEqual(1, len(stored))
        self.assertEqual("unknown", stored[0]["body"]["platform_status"])
        again = records.check("result", plai.handle(launch_command(command_id="command-2", request_key="request-2")))
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (again["state"], again["failure_code"], again["retry"]))
        self.assertEqual(1, mcp.calls.count("launch"), "an unknown launch is never sent again")

    def test_a_launch_rejected_or_unreadable_or_unknown_status_blocks(self):
        cases = (
            ({"platform_status": "rejected", "provider_ref": "campaign-3"}, "failed"),
            ({"platform_status": "unknown", "provider_ref": "campaign-3"}, "unknown"),
            ({"platform_status": "running", "provider_ref": "campaign-3"}, "unknown"),
            ({"platform_status": "submitted", "provider_ref": None}, "unknown"),
            ({"platform_status": "submitted", "provider_ref": "no spaces allowed"}, "unknown"),
            ("not a dict", "unknown"),
            (None, "unknown"),
        )
        for answer, state in cases:
            mcp = FakeMcp(drafts={"draft-1": draft_fields_for()}, launch_answer=answer)
            plai = build(self, mcp=mcp)
            result = records.check("result", plai.handle(launch_command()))
            self.assertEqual(state, result["state"], answer)
            self.assertTrue(result["recovery_action"], answer)
            self.assertIsNotNone(result["failure_code"], answer)

    def test_a_finished_launch_is_done_once_for_the_same_request(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        first = records.check("result", plai.handle(launch_command()))
        self.assertEqual("done", first["state"], first["message"])
        again = records.check("result", plai.handle(launch_command(command_id="command-2", source_channel="command_line")))
        self.assertEqual("done", again["state"], again["message"])
        self.assertEqual(first["details"], again["details"])
        self.assertEqual(first["request_key"], again["request_key"])
        self.assertEqual(1, mcp.calls.count("launch"), "the same request key never launches twice")
        other = records.check("result", plai.handle(launch_command(command_id="command-3", request_key="request-2")))
        self.assertEqual(("refused", "conflict"), (other["state"], other["failure_code"]))
        self.assertEqual(1, mcp.calls.count("launch"), "one saved draft is launched once")
        stored = self.store.find("client-a", "plai_launch")
        self.assertEqual(1, len(stored))
        self.assertEqual(("submitted", "campaign-1"),
                         (stored[0]["body"]["platform_status"], stored[0]["body"]["provider_ref"]))

    def test_under_review_is_reported_as_under_review_never_as_live(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()},
                      launch_answer={"platform_status": "under_review", "provider_ref": "campaign-2"})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("under_review", result["details"]["platform_status"])
        self.assertEqual("under_review", self.store.find("client-a", "plai_launch")[0]["body"]["platform_status"])
        self.assertNotIn("read_delivery", mcp.calls, "a launch never invents or reads delivery")


class TestDeliveryRead(unittest.TestCase):

    def test_a_proven_connection_reads_status_and_numbers_from_the_bound_account(self):
        mcp = FakeMcp()
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(delivery_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("live", result["details"]["platform_status"])
        self.assertEqual({"read_at": "2026-12-22T14:30:00Z", "total": 42,
                          "spend": {"amount_minor": 30000, "currency": "USD"}, "ids": ["submission-1"],
                          "given_by_owner": False}, result["details"]["reading"])
        payload = mcp.payloads[-1]
        self.assertEqual(("meta", WORKSPACE["workspace_id"], WORKSPACE["ad_account_id"]),
                         (payload["channel"], payload["ad_workspace_id"], payload["ad_account_id"]))
        self.assertEqual(("2026-12-14T05:00:00Z", "2026-12-21T05:00:00Z"),
                         (payload["period"]["start"], payload["period"]["end"]))

    def launched_then_read(self, status, **command):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()},
                      launch_answer={"platform_status": "under_review", "provider_ref": "campaign-2"},
                      delivery_answer={"platform_status": status, "reading": {
                          "read_at": "2026-12-22T14:30:00Z", "total": None, "spend": None, "ids": [], "given_by_owner": False}})
        plai = build(self, mcp=mcp)
        self.assertEqual("done", plai.handle(launch_command())["state"])
        before = self.store.find("client-a", "plai_launch")
        self.assertEqual("done", records.check("result", plai.handle(delivery_command(**command)))["state"])
        return mcp, plai, before, self.store.find("client-a", "plai_launch")

    def test_an_ad_approved_after_its_launch_is_stored_as_live_and_never_launched_again(self):
        mcp, plai, _, stored = self.launched_then_read("live")
        self.assertEqual("ads-1", mcp.payloads[-1]["ad_set_id"], "the read names the ad set it is about")
        self.assertEqual(1, len(stored))
        body = stored[0]["body"]
        self.assertEqual(("live", "2026-12-22T14:30:00Z", "under_review"),
                         (body["delivery_status"], body["delivery_read_at"], body["platform_status"]))
        for status in ("rejected", "paused"):
            mcp, plai, _, stored = self.launched_then_read(status)
            self.assertEqual(status, stored[0]["body"]["delivery_status"])
            again = plai.handle(launch_command(command_id="command-9", request_key="request-9"))
            self.assertEqual("refused", again["state"], "a later status never opens the door to a second spend")
            self.assertEqual(1, mcp.calls.count("launch"))

    def test_a_status_that_is_unknown_or_of_another_channel_is_not_stored(self):
        for status, command in (("unknown", {}), ("live", {"inputs": {**delivery_command()["inputs"], "channel": "tiktok"}})):
            _, _, before, stored = self.launched_then_read(status, **command)
            self.assertEqual(before, stored, status)

    def test_a_reading_is_never_marked_given_by_the_owner(self):
        reading = {"read_at": "2026-12-22T14:30:00Z", "total": 5, "spend": None, "ids": [], "given_by_owner": True}
        mcp = FakeMcp(delivery_answer={"platform_status": "live", "reading": reading})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(delivery_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertFalse(result["details"]["reading"]["given_by_owner"])

    def test_an_under_review_or_unknown_status_is_carried_as_reported(self):
        for status in ("under_review", "draft", "absent", "paused", "rejected", "unknown"):
            mcp = FakeMcp(delivery_answer={"platform_status": status,
                                           "reading": {"read_at": "2026-12-22T14:30:00Z", "total": None,
                                                       "spend": None, "ids": [], "given_by_owner": False}})
            plai = build(self, mcp=mcp)
            result = records.check("result", plai.handle(delivery_command()))
            self.assertEqual("done", result["state"], status)
            self.assertEqual(status, result["details"]["platform_status"], status)
            self.assertIsNone(result["details"]["reading"]["total"], "not counted is null, never nought")

    def test_a_reading_that_is_not_a_reading_fails_and_counts_nothing(self):
        for answer in ({"platform_status": "live", "reading": {"nonsense": 1}},
                       {"platform_status": "live", "reading": None},
                       {"platform_status": "running", "reading": {"read_at": "2026-12-22T14:30:00Z", "total": 1,
                                                                   "spend": None, "ids": [], "given_by_owner": False}}):
            mcp = FakeMcp(delivery_answer=answer)
            plai = build(self, mcp=mcp)
            result = records.check("result", plai.handle(delivery_command()))
            self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]), answer)
            self.assertTrue(result["recovery_action"])

    def test_a_delivery_read_in_another_workspace_is_refused(self):
        mcp = FakeMcp(workspace={"workspace_id": "plai-workspace-other", "ad_account_id": WORKSPACE["ad_account_id"]})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(delivery_command()))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual(["workspace"], mcp.calls)

    def test_a_delivery_read_with_no_answer_is_unknown_and_with_a_refusal_is_failed(self):
        mcp = FakeMcp(world="no_answer")
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(delivery_command()))
        self.assertEqual(("unknown", "after_reconcile"), (result["state"], result["retry"]))
        mcp = FakeMcp(world="refuses")
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(delivery_command()))
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])


if __name__ == "__main__":
    unittest.main()
