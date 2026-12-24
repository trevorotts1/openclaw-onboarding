"""F16-A1 and F16-A2: no direct Meta buyer; wrong workspace, budget mismatch, changed screen, unknown
save and a reopened draft that differs from the approved fields all block."""
import ast
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import (BRIEF_PATH, WORKSPACE, FakeBrowser, FakeMcp, binding, brief_missing, brief_of, build,  # noqa: E402
                      creative, delivery_command, destination, draft_command, draft_fields_for, draft_record,
                      launch_command, link, paid_launch_approval)
from ufa.adapters.plai.draft import differences  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402

ENGINE = Path(__file__).resolve().parents[2]
DRAFT_DIR = ENGINE / "ufa" / "adapters" / "plai" / "draft"
CREATIVE_FIELDS = ("creative_id", "revision", "promise_id", "approved_text", "headline", "overlay",
                   "image", "goal", "audience", "destination_ids")


# ---- the frozen contract test for the plai module ------------------------------------------------------
class TestPlaiContract(contract_tests.CONTRACT_TESTS["plai"], unittest.TestCase):
    """ModuleContract for `plai`. ads.draft sends nothing out in review-only export mode."""
    offline = ("ads.draft",)

    def make(self, world):
        return build(self, world=world)


# ---- F16-A1: no direct Meta buyer -----------------------------------------------------------------------
class TestNoDirectMetaBuyer(unittest.TestCase):

    def test_the_review_only_brief_names_plai_as_the_only_ad_path(self):
        plai = build(self, mcp=None, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("review_only_export", result["details"]["mode"])
        self.assertIsNone(result["details"]["draft_ref"])
        brief = brief_of(self, result)
        self.assertEqual("PLAI", brief["ad_path"])
        self.assertIn("no direct meta api", brief["ad_path_note"].lower())
        self.assertEqual("meta", brief["channel"])
        self.assertEqual(brief["creative_ids"], ["creative-1"])
        self.assertEqual("Your book, outlined tonight", brief["ads"][0]["headline"])
        self.assertEqual("Outline your book in one evening. Free class on Thursday.", brief["ads"][0]["approved_text"])
        self.assertEqual("Outline it tonight", brief["ads"][0]["overlay"])
        text = json.dumps(brief).lower()
        for token in ("graph.facebook", "facebook.com", "meta.com", "api.facebook"):
            self.assertNotIn(token, text, "a brief never points at a direct Meta endpoint")
        self.assertEqual(1, len(brief["links"]))
        self.assertEqual("https://www.example.com/solo?aud=solo", brief["links"][0]["address"])

    def test_a_connection_claiming_to_be_meta_is_refused_before_anything_is_called(self):
        for provider in ("meta", "meta_direct", "facebook", None):
            meta = FakeMcp(actions=("ads.draft", "ads.launch", "ads.read_delivery"))
            meta.provider = provider
            plai = build(self, mcp=meta, drafts=[])
            result = records.check("result", plai.handle(draft_command()))
            self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]), provider)
            self.assertIn("direct Meta", result["recovery_action"])
            self.assertEqual([], meta.calls, "a direct Meta connection is never called")
            self.assertEqual([], self.store.find("client-a", "plai_draft"))
            launch = records.check("result", plai.handle(launch_command()))
            self.assertEqual(("refused", "unsupported"), (launch["state"], launch["failure_code"]))
            self.assertEqual([], meta.calls)
            brief_missing(self)

    def test_a_connection_pointing_at_a_meta_address_is_refused(self):
        for attribute in ("address", "url", "endpoint", "base_url", "server_url"):
            meta = FakeMcp()
            setattr(meta, attribute, "https://graph.facebook.com/v21.0/act_123/ads")
            plai = build(self, mcp=meta)
            result = records.check("result", plai.handle(draft_command()))
            self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]), attribute)
            self.assertEqual([], meta.calls)
            brief_missing(self)

    def test_a_launch_without_a_proven_connection_stays_off(self):
        plai = build(self, mcp=None, drafts=[draft_record()])
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("failed", "unavailable"), (result["state"], result["failure_code"]))
        self.assertIn("switched off", result["message"])
        self.assertTrue(result["recovery_action"])
        self.assertEqual([], self.store.find("client-a", "plai_launch"), "nothing is launched without a proven connection")

    def test_a_connection_proven_for_another_action_does_not_unlock_launch(self):
        mcp = FakeMcp(actions=("ads.draft", "ads.read_delivery"), drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("failed", "unavailable"), (result["state"], result["failure_code"]))
        self.assertNotIn("launch", mcp.calls, "proof is exact per action")

    def test_the_engine_module_imports_nothing_that_sends_or_spawns(self):
        allowed = {"__future__", "copy", "hashlib", "json", "datetime", "typing", "ufa"}
        forbidden_calls = {"open", "__import__", "eval", "exec", "compile"}
        for path in sorted(DRAFT_DIR.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertIn(alias.name.split(".")[0], allowed, f"{path.name} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0:
                        self.assertIn((node.module or "").split(".")[0], allowed, f"{path.name} imports {node.module}")
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, forbidden_calls, path.name)
            text = path.read_text(encoding="utf-8").lower()
            for endpoint in ("https://graph.facebook", "https://www.facebook", "https://api.facebook",
                             "graph.facebook.com/", "hooks.zapier.com"):
                self.assertNotIn(endpoint, text, path.name)

    def test_the_delivery_read_without_a_connection_stays_unknown_and_uncounted(self):
        plai = build(self, mcp=None)
        result = records.check("result", plai.handle(delivery_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("unknown", result["details"]["platform_status"])
        self.assertIsNone(result["details"]["reading"]["total"])
        self.assertIsNone(result["details"]["reading"]["spend"])


# ---- F16-A2: wrong workspace blocks ---------------------------------------------------------------------
class TestWrongWorkspaceBlocks(unittest.TestCase):

    def test_a_binding_for_another_location_or_without_a_workspace_blocks(self):
        cases = [
            ("another location", binding(location_id="location-b")),
            ("another client", binding(client_id="client-b")),
            ("no PLAi workspace", binding(ad_workspace_id=None)),
            ("no ad account", binding(ad_account_id=None)),
            ("no binding at all", None),
        ]
        for label, record in cases:
            plai = build(self, mcp=None, binding_record=record, drafts=None)
            for command in (draft_command(), launch_command()):
                result = records.check("result", plai.handle(command))
                self.assertIn(result["state"], ("refused", "failed"), label)
                self.assertIn(result["failure_code"], ("not_authorized", "missing_prerequisite"), label)
                self.assertTrue(result["recovery_action"], label)
            brief_missing(self)
            self.assertEqual([], self.store.find("client-a", "plai_draft"), label)

    def test_a_connection_in_another_workspace_blocks_before_a_save(self):
        for seen in ({"workspace_id": "plai-workspace-other", "ad_account_id": WORKSPACE["ad_account_id"]},
                     {"workspace_id": WORKSPACE["workspace_id"], "ad_account_id": "plai-account-other"},
                     {"workspace_id": None, "ad_account_id": WORKSPACE["ad_account_id"]}):
            mcp = FakeMcp(workspace=seen, drafts={"draft-1": draft_fields_for()})
            plai = build(self, mcp=mcp, drafts=None)
            result = records.check("result", plai.handle(draft_command()))
            self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
            self.assertIn("workspace", result["message"])
            self.assertEqual(["workspace"], mcp.calls, "nothing is saved in another workspace")
            brief_missing(self)
            self.assertEqual([], self.store.find("client-a", "plai_draft"))

    def test_a_launch_from_another_workspace_is_refused_before_reopen_or_launch(self):
        mcp = FakeMcp(workspace={"workspace_id": "plai-workspace-other", "ad_account_id": WORKSPACE["ad_account_id"]},
                      drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual(["workspace"], mcp.calls)
        self.assertEqual([], self.store.find("client-a", "plai_launch"))

    def test_a_connection_that_cannot_say_its_workspace_blocks(self):
        for answer, state in (({"workspace_id": "x"}, "refused"), (None, "failed"), ("plai-workspace-1", "failed")):
            mcp = FakeMcp(workspace=answer, drafts={"draft-1": draft_fields_for()})
            plai = build(self, mcp=mcp, drafts=None)
            result = records.check("result", plai.handle(draft_command()))
            self.assertEqual(state, result["state"], answer)
            self.assertNotIn("save_draft", mcp.calls)
            brief_missing(self)


# ---- F16-A2: budget mismatch blocks ---------------------------------------------------------------------
class TestBudgetMismatchBlocks(unittest.TestCase):

    def test_a_budget_over_the_owners_yes_is_refused(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        command = launch_command(inputs={"draft_ref": "draft-1", "budget": {"amount_minor": 6000, "currency": "USD"}})
        result = records.check("result", plai.handle(command))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual("after_owner", result["retry"])
        self.assertNotIn("launch", mcp.calls)
        self.assertEqual([], self.store.find("client-a", "plai_launch"))

    def test_a_budget_that_differs_from_the_approved_amount_is_refused(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)  # the owner said yes to 5000 USD
        command = launch_command(inputs={"draft_ref": "draft-1", "budget": {"amount_minor": 4000, "currency": "USD"}})
        result = records.check("result", plai.handle(command))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("different budget", result["message"])
        self.assertNotIn("launch", mcp.calls)
        self.assertEqual([], self.store.find("client-a", "plai_launch"))

    def test_a_budget_in_another_currency_is_refused(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        command = launch_command(inputs={"draft_ref": "draft-1", "budget": {"amount_minor": 5000, "currency": "EUR"}})
        result = records.check("result", plai.handle(command))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.store.find("client-a", "plai_launch"))
        self.assertNotIn("launch", mcp.calls)

    def test_a_budget_of_nought_is_refused_even_with_a_yes(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, approvals=[paid_launch_approval(amount={"amount_minor": 0, "currency": "USD"})])
        command = launch_command(inputs={"draft_ref": "draft-1", "budget": {"amount_minor": 0, "currency": "USD"}})
        result = records.check("result", plai.handle(command))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertNotIn("launch", mcp.calls)

    def test_a_launch_in_another_currency_than_the_bound_account_is_refused(self):
        mcp = FakeMcp(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp, approvals=[paid_launch_approval(amount={"amount_minor": 5000, "currency": "EUR"})])
        command = launch_command(inputs={"draft_ref": "draft-1", "budget": {"amount_minor": 5000, "currency": "EUR"}})
        result = records.check("result", plai.handle(command))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("currency", result["message"])
        self.assertNotIn("launch", mcp.calls)


# ---- F16-A2: changed screen blocks ----------------------------------------------------------------------
class TestChangedScreenBlocks(unittest.TestCase):

    def test_a_changed_screen_before_saving_blocks_and_nothing_is_saved(self):
        browser = FakeBrowser(changed_step="save_draft", drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=None, browser=browser, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("screen changed", result["message"])
        self.assertNotIn("save_draft", browser.calls, "nothing is typed into a screen that changed")
        brief_missing(self)
        self.assertEqual([], self.store.find("client-a", "plai_draft"))

    def test_a_changed_screen_after_saving_leaves_the_save_unknown_and_blocks(self):
        browser = FakeBrowser(after_save="unexpected_plai_screen", drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=None, browser=browser, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual(("unknown", "unknown_outcome"), (result["state"], result["failure_code"]))
        self.assertEqual("after_reconcile", result["retry"])
        self.assertIn("screen changed", result["message"])
        brief_missing(self)
        self.assertEqual([], self.store.find("client-a", "plai_draft"), "an unknown save is never stored as a draft")

    def test_a_changed_screen_before_launching_blocks_and_launches_nothing(self):
        browser = FakeBrowser(changed_step="launch", drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=None, browser=browser)
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("screen changed", result["message"])
        self.assertNotIn("launch", browser.calls)
        self.assertEqual([], self.store.find("client-a", "plai_launch"))

    def test_a_browser_that_is_not_authorized_is_never_used(self):
        browser = FakeBrowser(authorized=False)
        plai = build(self, mcp=None, browser=browser, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("review_only_export", result["details"]["mode"])
        self.assertEqual([], browser.calls, "an unauthorized browser is never driven")

    def test_the_authorized_browser_path_saves_and_reopens_with_every_screen_checked(self):
        browser = FakeBrowser(drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=None, browser=browser, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("saved_draft", result["details"]["mode"])
        self.assertEqual(["workspace", ("open", "save_draft"), "screen", "save_draft", "screen",
                          ("open", "read_draft"), "screen", ("read_draft", result["details"]["draft_ref"])],
                         browser.calls)
        saved = self.store.get("client-a", "plai_draft", result["details"]["draft_ref"])
        self.assertEqual("saved_draft", saved["body"]["mode"])


# ---- F16-A2: unknown save blocks ------------------------------------------------------------------------
class TestUnknownSaveBlocks(unittest.TestCase):

    def assertBlockedUnknown(self, result):
        self.assertEqual(("unknown", "unknown_outcome"), (result["state"], result["failure_code"]))
        self.assertEqual("after_reconcile", result["retry"])
        self.assertTrue(result["recovery_action"])

    def test_a_save_with_no_answer_is_unknown_and_stored_nowhere(self):
        for answer in (None, TimeoutError("no answer"), {"state": "timeout"}, {"state": "unknown"}):
            mcp = FakeMcp(save_answer=answer, drafts={"draft-1": draft_fields_for()})
            plai = build(self, mcp=mcp, drafts=None)
            self.assertBlockedUnknown(records.check("result", plai.handle(draft_command())))
            brief_missing(self)
            self.assertEqual([], self.store.find("client-a", "plai_draft"))

    def test_a_save_that_did_not_confirm_is_a_failed_block(self):
        for answer in ({"saved": False}, {"saved": None}, {"state": "refused"}):
            mcp = FakeMcp(save_answer=answer, drafts={"draft-1": draft_fields_for()})
            plai = build(self, mcp=mcp, drafts=None)
            result = records.check("result", plai.handle(draft_command()))
            self.assertIn(result["state"], ("failed", "refused"))
            self.assertIsNotNone(result["failure_code"])
            brief_missing(self)
            self.assertEqual([], self.store.find("client-a", "plai_draft"))

    def test_a_save_without_a_usable_draft_reference_is_unknown(self):
        for answer in ({"saved": True}, {"saved": True, "draft_ref": None}, {"saved": True, "draft_ref": "no spaces allowed"}):
            mcp = FakeMcp(save_answer=answer, drafts={"draft-1": draft_fields_for()})
            plai = build(self, mcp=mcp, drafts=None)
            self.assertBlockedUnknown(records.check("result", plai.handle(draft_command())))
            brief_missing(self)
            self.assertEqual([], self.store.find("client-a", "plai_draft"))
            self.assertFalse(any(isinstance(c, tuple) and c[0] == "read_draft" for c in mcp.calls))

    def test_a_reopen_that_answers_nothing_is_unknown_never_assumed_saved(self):
        for answer in (None, TimeoutError("read timed out"), {"state": "timeout"}):
            mcp = FakeMcp(save_answer={"saved": True, "draft_ref": "draft-9"}, read_answer=answer)
            plai = build(self, mcp=mcp, drafts=None)
            self.assertBlockedUnknown(records.check("result", plai.handle(draft_command())))
            brief_missing(self)
            self.assertEqual([], self.store.find("client-a", "plai_draft"))

    def test_a_launch_whose_reopen_times_out_is_unknown_and_not_sent(self):
        mcp = FakeMcp(read_answer=TimeoutError("read timed out"), drafts={"draft-1": draft_fields_for()})
        plai = build(self, mcp=mcp)
        self.assertBlockedUnknown(records.check("result", plai.handle(launch_command())))
        self.assertNotIn("launch", mcp.calls)
        self.assertEqual([], self.store.find("client-a", "plai_launch"))


# ---- F16-A2: reopened draft compared against approved fields --------------------------------------------
class TestReopenedDraftMismatchBlocks(unittest.TestCase):

    def test_a_reopened_draft_with_another_headline_blocks_the_draft(self):
        changed = draft_fields_for()
        changed["creatives"][0]["headline"] = "Another headline nobody approved"
        mcp = FakeMcp(save_answer={"saved": True, "draft_ref": "draft-9"}, read_answer=changed)
        plai = build(self, mcp=mcp, drafts=None)
        result = records.check("result", plai.handle(draft_command()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("creative creative-1: headline does not match", "; ".join(result["details"]["differences"]))
        brief_missing(self)
        self.assertEqual([], self.store.find("client-a", "plai_draft"))

    def test_a_reopened_draft_with_another_destination_blocks_the_launch(self):
        changed = draft_fields_for()
        changed["links"][0]["address"] = "https://www.example.com/other?aud=solo"
        mcp = FakeMcp(drafts={"draft-1": changed})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("destination links do not match", "; ".join(result["details"]["differences"]))
        self.assertNotIn("launch", mcp.calls)
        self.assertEqual([], self.store.find("client-a", "plai_launch"))

    def test_a_reopened_draft_in_another_ad_account_blocks(self):
        changed = draft_fields_for()
        changed["ad_account_id"] = "plai-account-other"
        mcp = FakeMcp(drafts={"draft-1": changed})
        plai = build(self, mcp=mcp)
        result = records.check("result", plai.handle(launch_command()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("ad_account_id does not match", "; ".join(result["details"]["differences"]))
        self.assertNotIn("launch", mcp.calls)

    def test_fields_are_paired_by_creative_id_not_by_order(self):
        second = creative(creative_id="creative-2", headline="Plan your first three chapters")
        fields = draft_fields_for()
        fields["creative_ids"] = ["creative-1", "creative-2"]
        fields["creatives"] = [copy.deepcopy(fields["creatives"][0]), {k: copy.deepcopy(second[k]) for k in CREATIVE_FIELDS}]
        reopened = copy.deepcopy(fields)
        reopened["creatives"].reverse()
        expected = copy.deepcopy(fields)
        expected["links"] = expected["links"] * 2
        reopened["links"] = list(reversed(expected["links"]))
        self.assertEqual([], differences(expected, reopened), "reordered lists with the same ids match")
        reopened["creatives"][1]["overlay"] = "Count-only stand-in"
        self.assertIn("overlay does not match", "; ".join(differences(expected, reopened)))
        reopened["creatives"] = reopened["creatives"][:1]
        self.assertIn("missing from the reopened draft", "; ".join(differences(expected, reopened)))

    def test_an_extra_creative_or_a_count_in_place_of_words_is_reported(self):
        fields = draft_fields_for()
        reopened = copy.deepcopy(fields)
        reopened["creatives"].append({"creative_id": "creative-9"})
        self.assertIn("was not approved", "; ".join(differences(fields, reopened)))
        reopened = copy.deepcopy(fields)
        reopened["creatives"][0]["approved_text"] = "1 ad"
        self.assertIn("approved_text does not match", "; ".join(differences(fields, reopened)))
        reopened = copy.deepcopy(fields)
        del reopened["creatives"][0]["headline"]
        self.assertIn("headline does not match", "; ".join(differences(fields, reopened)))


if __name__ == "__main__":
    unittest.main()
