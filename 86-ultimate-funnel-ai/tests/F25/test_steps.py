"""F25-A1 and F25-A3 for the form, split and split-read steps this adapter carries to Skill 6."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ufa.core.contracts import records  # noqa: E402
from _world import World  # noqa: E402


class TestFormAndSplitSteps(unittest.TestCase):
    def test_form_step_creates_a_form_with_plain_names_and_reports_its_object(self):
        with World() as w:
            base = w.ask("convert_flow.form_step")
            cmd = {**base, "inputs": {"operation": "forms.create", "operation_inputs": {"name": "Class sign-up"}}}
            res = w.module.handle(cmd)
            self.assertEqual("done", res["state"], res["message"])
            self.assertEqual([{"kind": "form", "id": "form123"}], res["details"]["objects"])
            self.assertEqual([], res["details"]["by_hand"])
            self.assertTrue(res["details"]["receipt"].startswith("runs/client-a/run-a/skill06/receipts/"))
            sent = w.recipe_calls("forms.create")[0]["inputs"]
            self.assertEqual(("forms.create", "location-a", "Example Company", True),
                             (w.recipe_calls("forms.create")[0]["operation"], sent["location_id"], sent["location_name"], sent["plain_names"]))
            self.assertEqual("Class sign-up", sent["name"])
            self.assertIn("start_url", sent)

    def test_split_step_starts_a_variant_and_finishes_with_outputs_from_skill6(self):
        for operation, expected in (("funnels.split_variant", {"kind": "page", "id": "page-2"}),
                                    ("funnels.split_finish", {"kind": "page", "id": "page-2"})):
            with self.subTest(operation=operation), World() as w:
                base = w.ask("convert_flow.split_step")
                cmd = {**base, "approval_refs": ["approval-1"],
                       "inputs": {"operation": operation, "operation_inputs": {"page_id": "page-1"}}}
                res = w.module.handle(cmd)
                self.assertEqual("done", res["state"], res["message"])
                self.assertIs(True, w.recipe_calls(operation)[0]["inputs"]["plain_names"])
                self.assertEqual("page-1", w.recipe_calls(operation)[0]["inputs"]["page_id"])
                self.assertTrue(res["details"]["receipt"].startswith("runs/client-a/run-a/skill06/receipts/"))
                self.assertIn(expected, res["details"]["objects"])
                records.check("result", res)

    def test_a_split_step_that_was_not_read_back_is_never_done(self):
        with World() as w:
            w.fake.split_receipts["funnels.split_variant"]["independent_readback"] = "REQUIRED"
            cmd = {**w.ask("convert_flow.split_step"), "approval_refs": ["approval-1"],
                   "inputs": {"operation": "funnels.split_variant", "operation_inputs": {"page_id": "page-1"}}}
            res = w.module.handle(cmd)
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))

    def test_split_read_returns_the_two_versions_numbers_from_skill6(self):
        with World() as w:
            base = w.ask("convert_flow.split_read")
            cmd = {**base, "inputs": {"operation": "funnels.split_stats", "operation_inputs": {"page_id": "page-1"}}}
            res = w.module.handle(cmd)
            self.assertEqual("done", res["state"], res["message"])
            self.assertEqual([{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}],
                             res["details"]["numbers"])
            self.assertEqual([], res["details"]["by_hand"])
            self.assertIs(True, w.recipe_calls("funnels.split_stats")[0]["inputs"]["plain_names"])
            self.assertEqual([], res["details"]["objects"])

    def test_a_split_read_without_numbers_is_never_done(self):
        with World() as w:
            w.fake.fail_operations["funnels.split_stats"] = ("NEEDS_VERIFICATION", "the numbers table was not read")
            base = w.ask("convert_flow.split_read")
            cmd = {**base, "inputs": {"operation": "funnels.split_stats", "operation_inputs": {"page_id": "page-1"}}}
            res = w.module.handle(cmd)
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
            self.assertTrue(res["recovery_action"])

    def test_activation_needs_its_own_grant_and_is_refused_before_any_skill6_call(self):
        with World() as w:
            w.approve_publish()
            for action, operation in (("convert_flow.form_step", "forms.create"),
                                      ("convert_flow.split_step", "funnels.split_variant")):
                base = w.ask(action)
                cmd = {**base, "approval_refs": ["approval-1"],
                       "inputs": {"operation": operation,
                                  "operation_inputs": {"name": "Form", "page_id": "page-1",
                                                       "auth_activation": {"expected_builder_title": "Dashboard"}}}}
                res = w.module.handle(cmd)
                self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]), action)
                self.assertIn("own grant", res["message"])
                self.assertEqual("after_owner", res["retry"])
                self.assertEqual([], w.fake.requests)


if __name__ == "__main__":
    unittest.main()
