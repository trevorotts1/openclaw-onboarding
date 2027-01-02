#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: activate-podcast-fb-workflows.py unit tests
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network.  Proves the workflow matcher finds a workflow
# by stored id or stable name prefix, stops when two workflows match, and handles
# case/whitespace variants.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_activate_podcast_fb_workflows.py
# =============================================================================
"""Deterministic tests for the workflow-name matcher in activate-podcast-fb-workflows.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "activate-podcast-fb-workflows.py"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "activate_podcast_fb_workflows", str(_SCRIPT)
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ACT = _load_module()

_SAMPLE_ROWS = [
    {
        "id": "1",
        "name": "01a - Update Facebook audience when survey completed (must update to work)",
    },
    {
        "id": "2",
        "name": (
            "02-Fb Podcast Lead That DID NOT COMPLETE INTERVIEW "
            "(MUST ADD TRIGGER FOR FB LEAD FORM AD related to Podcast)"
        ),
    },
    {
        "id": "3",
        "name": (
            "02a-2nd Fb Podcast Interview (Lead That DID NOT COMPLETE INTERVIEW "
            "(MUST ADD TRIGGER FOR FB LEAD FORM AD related to Podcast)"
        ),
    },
    {
        "id": "4",
        "name": "03-Podcast LeadForm Fb Ad submitted (MUST ADD TRIGGER FOR FB LEAD FORM AD)",
    },
    {"id": "5", "name": "01a-fake-decoy-workflow-that-shares-prefix"},
]

# The script matches stable prefixes that survive a placeholder rename.
_PREFIXES = [prefix for _k, prefix, _u in ACT.FB_WORKFLOWS]
_TEMPLATE_NAMES = [row["name"] for row in _SAMPLE_ROWS[:4]]


class StablePrefixTests(unittest.TestCase):
    """FB_WORKFLOWS prefixes match the shipped template names and the renamed copies."""

    def test_prefixes_are_prefixes_of_template_names(self):
        for prefix, full in zip(_PREFIXES, _TEMPLATE_NAMES):
            self.assertTrue(full.lower().startswith(prefix.lower()), prefix)

    def test_prefix_match_finds_correct_row(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, _PREFIXES[0])
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "1")

    def test_prefix_match_does_not_hit_decoy(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, _PREFIXES[0])
        self.assertIsNotNone(m)
        self.assertNotEqual(m["id"], "5")

    def test_renamed_placeholder_copy_still_matches(self):
        rows = [{"id": "2", "name": "02-Fb Podcast Lead That DID NOT COMPLETE INTERVIEW"}]
        m = ACT._match_workflow(rows, _PREFIXES[1])
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "2")

    def test_substring_not_at_start_rejected(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, "Fb Ad")
        self.assertIsNone(m)


class DuplicateMatchTests(unittest.TestCase):
    """Two matching workflows stop with a clear message instead of picking the first."""

    def test_two_prefix_matches_raise(self):
        rows = _SAMPLE_ROWS + [{"id": "9", "name": _PREFIXES[2] + " (copy)"}]
        with self.assertRaises(ACT.MatchError) as ctx:
            ACT._match_workflow(rows, _PREFIXES[2])
        self.assertIn("refusing to pick the first", str(ctx.exception))
        self.assertIn("3", str(ctx.exception))
        self.assertIn("9", str(ctx.exception))

    def test_stored_id_selects_one_of_two_matches(self):
        rows = _SAMPLE_ROWS + [{"id": "9", "name": _PREFIXES[2] + " (copy)"}]
        m = ACT._match_workflow(rows, _PREFIXES[2], stored_id="9")
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "9")

    def test_stored_id_finds_renamed_copy_by_id(self):
        rows = [{"id": "7", "name": "renamed workflows"}]
        m = ACT._match_workflow(rows, _PREFIXES[1], stored_id="7")
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "7")

    def test_load_workflow_ids_reads_inline_json(self):
        ids = ACT.load_workflow_ids('{"02": "wf-2"}')
        self.assertEqual(ids, {"02": "wf-2"})

    def test_load_workflow_ids_empty_is_empty_map(self):
        self.assertEqual(ACT.load_workflow_ids(""), {})


class CaseAndWhitespaceTests(unittest.TestCase):
    """Case and leading/trailing whitespace must be normalized before comparison."""

    def test_lowercase_with_whitespace(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, "  %s  " % _PREFIXES[3].lower())
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "4")

    def test_uppercase_variant(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, _PREFIXES[2].upper())
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "3")

    def test_mixed_case_original(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, _PREFIXES[2])
        self.assertIsNotNone(m)
        self.assertEqual(m["id"], "3")


class MissingTests(unittest.TestCase):
    """A name not in the list must return None."""

    def test_completely_missing(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, "NON-EXISTENT WORKFLOW")
        self.assertIsNone(m)

    def test_empty_string(self):
        m = ACT._match_workflow(_SAMPLE_ROWS, "")
        self.assertIsNone(m, "empty string should not match anything")


class SelfTestCLITests(unittest.TestCase):
    """The --self-test flag must exit 0."""

    def test_self_test_exits_zero(self):
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), "--self-test"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_self_test_output_shows_all_passed(self):
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), "--self-test"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertIn("ALL ASSERTIONS PASSED", result.stdout)

class ChecklistOrderTests(unittest.TestCase):
    """The checklist adds the builder triggers before the publish step (F59)."""

    def test_trigger_step_precedes_publish_step(self):
        text = ACT.CHECKLIST
        self.assertIn("Facebook Lead Form TRIGGER", text)
        self.assertLess(text.index("BEFORE publishing"), text.index("--execute"))

class RequiredIdsTests(unittest.TestCase):
    """--execute must refuse before any write unless every required id is supplied."""

    def test_audience_needs_account_and_audience(self):
        self.assertEqual(
            ACT.missing_fb_ids({"audience"}, {"fb_account": "", "fb_audience": "", "fb_pixel": "", "fb_token": ""}),
            ["--fb-account", "--fb-audience"],
        )

    def test_capi_needs_pixel_and_token(self):
        self.assertEqual(
            ACT.missing_fb_ids({"capi"}, {"fb_account": "", "fb_audience": "", "fb_pixel": "", "fb_token": ""}),
            ["--fb-pixel", "--fb-token"],
        )

    def test_none_missing_when_all_supplied(self):
        vals = {"fb_account": "a", "fb_audience": "b", "fb_pixel": "c", "fb_token": "d"}
        self.assertEqual(ACT.missing_fb_ids({"audience", "capi"}, vals), [])

    def test_execute_without_ids_exits_one_and_names_needed_flags(self):
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), "--location", "loc_offline_test", "--execute"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("--execute needs every Facebook id", result.stderr)

    def test_execute_partially_configured_exits_one(self):
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), "--location", "loc_offline_test", "--execute",
             "--fb-account", "act_offline_test"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("--fb-audience", result.stderr)
        self.assertIn("nothing written", result.stderr)

class ReadBackTests(unittest.TestCase):
    """Success needs each written Facebook field to read back equal to the input."""

    def _templates(self, account="act_1", audience="aud_1", pixel="pix_1", token="tok_1"):
        return [
            {"type": "facebook_add_to_custom_audience",
             "attributes": {"facebook_account_id": account, "facebook_custom_audience_id": audience}},
            {"type": "facebook_conversion_api",
             "attributes": {"pixel_id": pixel, "access_token": token}},
        ]

    def test_all_fields_match(self):
        vals = {"fb_account": "act_1", "fb_audience": "aud_1", "fb_pixel": "pix_1", "fb_token": "tok_1"}
        ok, checked, problems = ACT.verify_fb_fields(self._templates(), vals)
        self.assertTrue(ok)
        self.assertEqual(checked, 4)
        self.assertEqual(problems, [])

    def test_mismatched_token_fails_and_never_prints_value(self):
        vals = {"fb_account": "act_1", "fb_audience": "aud_1", "fb_pixel": "pix_1", "fb_token": "tok_1"}
        ok, _checked, problems = ACT.verify_fb_fields(self._templates(token="tok_old"), vals)
        self.assertFalse(ok)
        self.assertEqual(len(problems), 1)
        self.assertIn("access_token", problems[0])
        self.assertNotIn("tok_old", problems[0])

    def test_missing_audience_field_fails(self):
        vals = {"fb_account": "act_1", "fb_audience": "aud_1", "fb_pixel": "pix_1", "fb_token": "tok_1"}
        ok, _checked, problems = ACT.verify_fb_fields(self._templates(audience=""), vals)
        self.assertFalse(ok)
        self.assertEqual(len(problems), 1)
