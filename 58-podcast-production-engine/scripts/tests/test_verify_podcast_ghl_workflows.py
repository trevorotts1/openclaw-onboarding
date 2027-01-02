#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: verify-podcast-ghl-workflows.py unit tests
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network: exercises the pure spec checks on synthetic
# workflow and trigger shapes copied from the template read-backs.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_verify_podcast_ghl_workflows.py
# =============================================================================
"""Deterministic tests for the podcast workflow verifier."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "verify-podcast-ghl-workflows.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("verify_podcast_ghl_workflows", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


VER = _load_module()


def _spec(key):
    return next(s for s in VER.EXPECTED if s["key"] == key)


def _workflow(name, status, step_types):
    return {
        "name": name,
        "status": status,
        "triggersFilePath": "location/x/workflow-triggers/%s/1" % name,
        "workflowData": {"templates": [{"type": t, "id": "id-%d" % i} for i, t in enumerate(step_types)]},
    }


def _survey_trigger(survey, active=True):
    return [{"type": "survey_submission", "active": active,
             "conditions": [{"operator": "is-any-of", "field": "survey.id", "value": [survey],
                             "title": "Survey is", "type": "string"}]}]


class SpecCoverageTests(unittest.TestCase):
    def test_every_required_workflow_has_a_spec(self):
        keys = {s["key"] for s in VER.EXPECTED}
        for key in ("01", "02", "04", "06", "07", "08", "09", "10", "11"):
            self.assertIn(key, keys)

    def test_07_and_roundtable_are_draft_with_one_inbound_trigger(self):
        for key in ("07", "09", "10"):
            s = _spec(key)
            self.assertEqual(s["status"], "draft")
            self.assertEqual(s["triggers"]["type"], "inbound_webhook")
            self.assertEqual(s["triggers"]["count"], 1)
        self.assertEqual(_spec("11")["triggers"]["type"], "contact_changed")

    def test_08_is_draft_with_form_trigger_and_webhook_step(self):
        s = _spec("08")
        self.assertEqual(s["prefix"], "08-Roundtable Start")
        self.assertEqual(s["status"], "draft")
        self.assertEqual(s["triggers"]["count"], 1)
        self.assertEqual(s["triggers"]["type"], "form_submission")
        self.assertEqual(s["triggers"]["conditions"],
                         [{"operator": "is-any-of", "field_any": ("form.id",),
                           "value": VER.ROUNDTABLE_FORM}])
        self.assertEqual(s["steps"], {"webhook": 1})


class TriggerExactnessTests(unittest.TestCase):
    def test_intake_workflow_passes(self):
        wf = _workflow("01-Podcast Intake Submitted (Interview)", "published", ["webhook", "add_contact_tag"])
        diffs = VER.check_workflow(_spec("01"), wf, _survey_trigger(VER.INTERVIEW_SURVEY), "published")
        self.assertEqual(diffs, [])

    def test_wrong_survey_filter_is_reported(self):
        wf = _workflow("01-Podcast Intake Submitted (Interview)", "published", ["webhook", "add_contact_tag"])
        diffs = VER.check_workflow(_spec("01"), wf, _survey_trigger(VER.PERSONAL_SURVEY), "published")
        self.assertTrue(any("missing trigger condition" in d for d in diffs), diffs)

    def test_extra_dead_trigger_is_reported(self):
        wf = _workflow("01-Podcast Intake Submitted (Interview)", "published", ["webhook", "add_contact_tag"])
        trigs = _survey_trigger(VER.INTERVIEW_SURVEY) + _survey_trigger(VER.PERSONAL_SURVEY)
        diffs = VER.check_workflow(_spec("01"), wf, trigs, "published")
        self.assertTrue(any("trigger count 2, expected exactly 1" in d for d in diffs), diffs)

    def test_extra_trigger_condition_is_reported(self):
        wf = _workflow("01-Podcast Intake Submitted (Interview)", "published", ["webhook", "add_contact_tag"])
        trigs = _survey_trigger(VER.INTERVIEW_SURVEY)
        trigs[0]["conditions"].append({"operator": "==", "field": "survey.status", "value": "partial"})
        diffs = VER.check_workflow(_spec("01"), wf, trigs, "published")
        self.assertTrue(any("condition(s), expected exactly 1" in d for d in diffs), diffs)

    def test_wrong_trigger_type_and_inactive_published_trigger_are_reported(self):
        wf = _workflow("01-Podcast Intake Submitted (Interview)", "published", ["webhook", "add_contact_tag"])
        trigs = _survey_trigger(VER.INTERVIEW_SURVEY, active=False)
        trigs[0]["type"] = "contact_tag"
        diffs = VER.check_workflow(_spec("01"), wf, trigs, "published")
        self.assertTrue(any("trigger type" in d for d in diffs), diffs)
        self.assertTrue(any("trigger active" in d for d in diffs), diffs)

    def test_uncommitted_trigger_is_reported(self):
        wf = _workflow("01-Podcast Intake Submitted (Interview)", "published", ["webhook", "add_contact_tag"])
        wf["triggersFilePath"] = None
        diffs = VER.check_workflow(_spec("01"), wf, _survey_trigger(VER.INTERVIEW_SURVEY), "published")
        self.assertTrue(any("triggersFilePath" in d for d in diffs), diffs)


class RequiredStepsTests(unittest.TestCase):
    def test_missing_required_step_is_reported(self):
        wf = _workflow("01-Podcast Intake Submitted (Interview)", "published", ["webhook"])
        diffs = VER.check_workflow(_spec("01"), wf, _survey_trigger(VER.INTERVIEW_SURVEY), "published")
        self.assertTrue(any("add_contact_tag = 0, need at least 1" in d for d in diffs), diffs)

    def test_07_passes_with_its_step_ladder(self):
        wf = _workflow("07-Guest Interview Invite", "draft",
                       ["sms", "email", "wait", "if_else", "if_else", "if_else",
                        "sms", "email", "wait", "if_else", "if_else", "if_else", "sms", "email"])
        trigs = [{"type": "inbound_webhook", "active": False, "conditions": []}]
        self.assertEqual(VER.check_workflow(_spec("07"), wf, trigs, "draft"), [])

    def test_10_needs_both_reminder_sends_and_waits(self):
        wf = _workflow("10-Roundtable Reminder", "draft", ["wait", "if_else", "sms", "email"])
        trigs = [{"type": "inbound_webhook", "active": False, "conditions": []}]
        diffs = VER.check_workflow(_spec("10"), wf, trigs, "draft")
        self.assertTrue(any("wait = 1, need at least 2" in d for d in diffs), diffs)
        self.assertTrue(any("sms = 1, need at least 2" in d for d in diffs), diffs)

    def test_11_needs_voice_state_and_product_conditions(self):
        wf = _workflow("11-Roundtable All Done", "draft", ["sms", "email"])
        trigs = [{"type": "contact_changed", "active": False,
                  "conditions": [{"operator": "==", "field": "contact.x", "title": "Podcast guest voice state",
                                  "value": "ready"}]}]
        diffs = VER.check_workflow(_spec("11"), wf, trigs, "draft")
        self.assertTrue(any("roundtable" in d for d in diffs), diffs)

    def test_09_needs_the_reminder_webhook_step(self):
        wf = _workflow("09-Roundtable Invite", "draft", ["sms", "email"])
        trigs = [{"type": "inbound_webhook", "active": False, "conditions": []}]
        diffs = VER.check_workflow(_spec("09"), wf, trigs, "draft")
        self.assertTrue(any("webhook = 0, need at least 1" in d for d in diffs), diffs)


def _form_trigger(form_id, active=False):
    return [{"type": "form_submission", "active": active,
             "conditions": [{"operator": "is-any-of", "field": "form.id", "value": [form_id],
                             "title": "Form is", "type": "string"}]}]


def _inventory(duo_used=False, roundtable_used=False, statuses=None, fields=None):
    base = {"01": "published", "02": "published", "04": "draft", "06": "draft",
            "07": "draft", "08": "draft", "09": "draft", "10": "draft", "11": "draft"}
    base.update(statuses or {})
    workflows = [{"name": spec["prefix"], "status": base[spec["key"]]} for spec in VER.EXPECTED]
    return {
        "products": {"duo": {"used": duo_used}, "roundtable": {"used": roundtable_used}},
        "workflows": workflows,
        "contact_fields": list(VER.TEMPLATE_CONTACT_FIELDS) if fields is None else fields,
    }


class RoundtableStartTests(unittest.TestCase):
    def test_08_passes_in_draft_when_roundtable_is_off(self):
        wf = _workflow("08-Roundtable Start", "draft", ["webhook"])
        diffs = VER.check_workflow(_spec("08"), wf, _form_trigger(VER.ROUNDTABLE_FORM), "draft")
        self.assertEqual(diffs, [])

    def test_08_draft_is_reported_when_roundtable_is_on(self):
        wf = _workflow("08-Roundtable Start", "draft", ["webhook"])
        diffs = VER.check_workflow(_spec("08"), wf, _form_trigger(VER.ROUNDTABLE_FORM), "published")
        self.assertTrue(any("status 'draft', expected 'published'" in d for d in diffs), diffs)

    def test_08_wrong_form_is_reported(self):
        wf = _workflow("08-Roundtable Start", "draft", ["webhook"])
        diffs = VER.check_workflow(_spec("08"), wf, _form_trigger("someOtherForm"), "draft")
        self.assertTrue(any("missing trigger condition" in d for d in diffs), diffs)

    def test_expected_status_follows_product_switches_off_by_default(self):
        self.assertEqual(VER.expected_workflow_status(_spec("08")), "draft")
        self.assertEqual(VER.expected_workflow_status(_spec("08"), roundtable_on=True), "published")
        self.assertEqual(VER.expected_workflow_status(_spec("07")), "draft")
        self.assertEqual(VER.expected_workflow_status(_spec("07"), duo_on=True), "published")


class TemplateInventoryTests(unittest.TestCase):
    def test_account_with_duo_and_roundtable_off_passes(self):
        self.assertEqual(VER.check_template_inventory(_inventory()), [])

    def test_missing_guest_choice_field_is_named(self):
        fields = [k for k in VER.TEMPLATE_CONTACT_FIELDS if k != "podcast_guest_choice"]
        diffs = VER.check_template_inventory(_inventory(fields=fields))
        self.assertTrue(any("missing contact field: podcast_guest_choice" in d for d in diffs), diffs)

    def test_missing_share_field_is_named(self):
        fields = [k for k in VER.TEMPLATE_CONTACT_FIELDS if k != "podcast_share_story"]
        diffs = VER.check_template_inventory(_inventory(fields=fields))
        self.assertTrue(any("missing contact field: podcast_share_story" in d for d in diffs), diffs)

    def test_missing_workflow_is_named(self):
        inv = _inventory()
        inv["workflows"] = [w for w in inv["workflows"] if w["name"] != "08-Roundtable Start"]
        diffs = VER.check_template_inventory(inv)
        self.assertTrue(any("08-Roundtable Start" in d and "missing workflow" in d for d in diffs), diffs)

    def test_roundtable_on_with_08_draft_is_reported(self):
        diffs = VER.check_template_inventory(_inventory(roundtable_used=True))
        self.assertTrue(any("08-Roundtable Start" in d and "expected 'published'" in d for d in diffs), diffs)

    def test_roundtable_on_with_08_published_passes(self):
        inv = _inventory(roundtable_used=True, statuses={"08": "published"})
        self.assertEqual(VER.check_template_inventory(inv), [])


class ResolveWorkflowTests(unittest.TestCase):
    ROWS = [
        {"id": "1", "name": "01-Podcast Intake Submitted (Interview)"},
        {"id": "2", "name": "01-Podcast Intake Submitted (Interview) (copy)"},
        {"id": "3", "name": "07-Guest Interview Invite"},
        {"id": "4", "name": "07-2nd Podcast Interview/Survey Submission v 2.1"},
    ]

    def test_single_prefix_match(self):
        row, problem = VER.resolve_workflow(self.ROWS, "07-Guest Interview Invite")
        self.assertEqual(problem, "")
        self.assertEqual(row["id"], "3")

    def test_legacy_07_does_not_match_the_new_prefix(self):
        row, problem = VER.resolve_workflow(self.ROWS, "07-Guest Interview Invite")
        self.assertNotEqual(row["id"], "4")

    def test_two_matches_stop_instead_of_picking_first(self):
        row, problem = VER.resolve_workflow(self.ROWS, "01-Podcast Intake Submitted (Interview)")
        self.assertIsNone(row)
        self.assertIn("refusing to pick the first", problem)
        self.assertIn("1 (", problem)
        self.assertIn("2 (", problem)

    def test_missing_workflow_is_reported(self):
        row, problem = VER.resolve_workflow(self.ROWS, "09-Roundtable Invite")
        self.assertIsNone(row)
        self.assertIn("missing workflow", problem)


if __name__ == "__main__":
    unittest.main()
