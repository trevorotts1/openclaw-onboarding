#!/usr/bin/env python3
"""Unit tests for shared-utils/fab_qc.py — the FAB-QC funnel/automation build-quality gate.

Locks down the six library-aware dimensions and the >=8.5 + hard-miss verdict the audit
asked for: a faithful build passes; a thin/placeholder build fails naming D2; a build that
force-copied a template over an EXPLICIT user spec fails naming D5; a funnel that silently
dropped its linked_automations fails naming D6; a missing-persona build trips fail-closed D4.

Run:
    python3 tests/unit/fab-qc.test.py
    or: pytest tests/unit/fab-qc.test.py
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).parent
_REPO_ROOT = _HERE.parent.parent
_SHARED_UTILS = _REPO_ROOT / "shared-utils"
assert _SHARED_UTILS.is_dir(), f"shared-utils not found at {_SHARED_UTILS}"
sys.path.insert(0, str(_SHARED_UTILS))

_spec = importlib.util.spec_from_file_location("fab_qc", _SHARED_UTILS / "fab_qc.py")
fab_qc = importlib.util.module_from_spec(_spec)
sys.modules["fab_qc"] = fab_qc          # required so @dataclass can resolve cls.__module__
_spec.loader.exec_module(fab_qc)


def _faithful_funnel() -> dict:
    return {
        "kind": "funnel",
        "match_decision": {
            "flex_decision": "USE_TEMPLATE", "intent_mode": "HANDS_OFF_DO_IT_ALL",
            "funnel_template_id": "squeeze-page", "matched_template_id": "squeeze-page",
            "linked_automations": {"automations": [{"automation_id": "soap-opera-sequence"}]},
        },
        "template": {
            "pageStructure": [{"page": "optin", "blocks": ["hero", "form"]},
                              {"page": "thankyou", "blocks": ["cta"]}],
            "copyFramework": {"primaryPersona": "Russell Brunson"},
            "books": ["DotCom Secrets"],
        },
        "artifact": {"pages": [
            {"page_id": "p1", "copy": {
                "hero": ("Get our free funnel swipe file today and finally grow the email list "
                         "you have put off building for months. Inside you get the exact opt-in "
                         "page, the seven-email follow-up sequence, and the pre-launch checklist "
                         "we use to ship a converting funnel in a single focused afternoon, with "
                         "no guesswork and nothing left to chance for a busy founder."),
                "form": "Enter your best email for instant access"}},
            {"page_id": "p2", "copy": {"cta": "Check your inbox for the link"}}]},
        "verify": {"overall_pass": True, "pages": [{"status": 200, "marker_present": True},
                                                   {"status": 200, "marker_present": True}]},
        "persona_log": "selected_persona: russell-brunson-the-funnel-hackers-cookbook\nrationale: page flow",
        "link_map": {"links": [{"funnel_template_id": "squeeze-page",
                                "primary_followup": {"automation_id": "soap-opera-sequence"}}]},
    }


class TestFabQc(unittest.TestCase):
    def test_weights_sum_to_100(self):
        self.assertEqual(sum(fab_qc.W.values()), 100)
        self.assertEqual(fab_qc.THRESHOLD, 8.5)

    def test_faithful_build_passes(self):
        r = fab_qc.grade(_faithful_funnel())
        self.assertTrue(r["passed"], r)
        self.assertGreaterEqual(r["score"], 8.5)
        self.assertEqual(r["hard_misses"], [])

    def test_thin_placeholder_copy_fails_naming_d2(self):
        inp = _faithful_funnel()
        inp["artifact"] = {"pages": [{"copy": {"hero": "[HEADLINE]", "form": "TODO"}},
                                     {"copy": {"cta": "Lorem ipsum dolor"}}]}
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D2 Copy substance", r["hard_misses"])

    def test_thin_body_slot_below_floor_is_hard_miss_d2(self):
        # FIX-XC-04a: a body slot under the 40-word floor (no placeholder) HARD-MISSES D2.
        inp = _faithful_funnel()
        inp["artifact"] = {"pages": [
            {"copy": {"hero": "Grow your list fast with our free funnel swipe file today"}},
            {"copy": {"cta": "Check your inbox"}}]}
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D2 Copy substance", r["hard_misses"])

    def test_page_lengthclass_floor_below_short_form_is_hard_miss_d2(self):
        # FIX-XC-04a: total page copy under the template lengthClass floor HARD-MISSES D2.
        inp = _faithful_funnel()
        inp["template"]["lengthClass"] = "short-form"   # >= 350 stripped words required
        r = fab_qc.grade(inp)          # faithful fixture carries only ~60 words total
        self.assertFalse(r["passed"])
        self.assertIn("D2 Copy substance", r["hard_misses"])

    def test_headline_and_cta_slots_are_exempt_at_low_floor(self):
        # FIX-XC-04a: short slots (headline/CTA/form) are legitimately short and pass.
        inp = _faithful_funnel()
        inp["template"].pop("lengthClass", None)
        inp["artifact"] = {"pages": [
            {"copy": {"headline": "Reclaim Your Focused Mornings Today", "cta": "Apply for the program",
                      "hero": ("A substantive hero paragraph that clears the forty word body "
                               "floor with real message-matched copy about the transformation "
                               "you get, the proof behind it, and exactly what to do next so a "
                               "reader never has to guess about the offer on this page today.")}},
            {"copy": {"cta": "Check your inbox for access"}}]}
        r = fab_qc.grade(inp)
        self.assertNotIn("D2 Copy substance", r["hard_misses"], r)

    def test_force_template_over_explicit_fails_naming_d5(self):
        inp = _faithful_funnel()
        inp["match_decision"]["intent_mode"] = "EXPLICIT_USER_SPEC"
        inp["match_decision"]["flex_decision"] = "USE_TEMPLATE"   # overrode the explicit spec
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D5 Flexibility honored", r["hard_misses"])

    def test_explicit_honored_passes_d5(self):
        inp = _faithful_funnel()
        inp["match_decision"]["intent_mode"] = "EXPLICIT_USER_SPEC"
        inp["match_decision"]["flex_decision"] = "HONOR_USER"
        r = fab_qc.grade(inp)
        self.assertTrue(r["passed"], r)

    def test_missing_persona_trips_failclosed_d4(self):
        inp = _faithful_funnel()
        inp["persona_log"] = ""
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D4 Persona grounding", r["hard_misses"])

    # ── B-U5 / U19 — FAB-QC D4 v2: bundle-aware voice grounding ─────────────
    # (the FAB-QC half of the U17<->U19 merge-paired unit, B.0 item 5: the
    # prior spec's P0 self-defeat is what these tests exist to close.)

    def test_bundle_active_grounds_on_blend_voice_not_template_persona(self):
        # A log naming the BLEND VOICE (not the template persona "Russell
        # Brunson" the fixture's copyFramework declares) must PASS D4 when a
        # bundle receipt is active — this is the v1 P0 self-defeat, fixed.
        inp = _faithful_funnel()
        inp["persona_log"] = "selected_persona: hormozi-100m-offers\nvoice_persona: hormozi-100m-offers\n"
        inp["persona_bundle"] = {"source": "threaded", "voice_persona_id": "hormozi-100m-offers"}
        r = fab_qc.grade(inp)
        self.assertTrue(r["passed"], r)
        self.assertNotIn("D4 Persona grounding", r["hard_misses"])

    def test_bundle_active_log_naming_only_template_persona_is_hard_miss(self):
        # Honest template-persona-only copy under an ACTIVE bundle must now
        # HARD MISS naming "blend voice not grounded" — the exact defect the
        # prior spec's P0 shipped (v2_dispatcher wired without the D4 fix).
        inp = _faithful_funnel()
        inp["persona_log"] = "selected_persona: russell-brunson-the-funnel-hackers-cookbook\n"
        inp["persona_bundle"] = {"source": "local", "voice_persona_id": "hormozi-100m-offers"}
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D4 Persona grounding", r["hard_misses"])
        d4 = next(d for d in r["dimensions"] if d["name"] == "D4 Persona grounding")
        self.assertIn("blend voice not grounded", d4["observed"])

    def test_legacy_fixture_no_receipt_is_byte_identical_scorecard(self):
        # No persona_bundle key at all (every pre-B-U5 caller) -> the FULL
        # scorecard must be byte-identical to the pre-unit golden scorecard.
        inp_legacy = _faithful_funnel()
        inp_with_empty_bundle = _faithful_funnel()
        inp_with_empty_bundle["persona_bundle"] = {}
        inp_with_absent_source = _faithful_funnel()
        inp_with_absent_source["persona_bundle"] = {"source": "absent"}
        golden = fab_qc.grade(inp_legacy)
        self.assertEqual(golden, fab_qc.grade(inp_with_empty_bundle))
        self.assertEqual(golden, fab_qc.grade(inp_with_absent_source))
        self.assertTrue(golden["passed"], golden)

    def test_bundle_active_still_failclosed_on_missing_log(self):
        # The "no log -> 0.0 HARD MISS" fail-closed floor is unchanged in
        # BOTH modes.
        inp = _faithful_funnel()
        inp["persona_log"] = ""
        inp["persona_bundle"] = {"source": "cc", "voice_persona_id": "hormozi-100m-offers"}
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D4 Persona grounding", r["hard_misses"])
        d4 = next(d for d in r["dimensions"] if d["name"] == "D4 Persona grounding")
        self.assertEqual(d4["score"], 0.0)

    # ── U117 (E6-3/G9) — voice_persona_grounded() extraction ────────────────
    # score_d4's bundle-aware token-match rule is now a standalone reusable
    # predicate (page_qc.py's comms-conformance "blend actually used" check
    # calls this SAME function rather than re-deriving the match rule). Pure
    # refactor: the two tests above (already passing unmodified) prove
    # score_d4's OWN behavior is byte-identical; these two prove the
    # extracted helper itself is correct in isolation.
    def test_voice_persona_grounded_direct_hit_and_miss(self):
        self.assertTrue(fab_qc.voice_persona_grounded(
            "selected_persona: hormozi-100m-offers\n", "hormozi-100m-offers"))
        self.assertFalse(fab_qc.voice_persona_grounded(
            "selected_persona: russell-brunson-the-funnel-hackers-cookbook\n",
            "hormozi-100m-offers"))

    def test_voice_persona_grounded_blank_inputs_never_crash(self):
        self.assertFalse(fab_qc.voice_persona_grounded("", ""))
        self.assertFalse(fab_qc.voice_persona_grounded("some log text", ""))
        self.assertFalse(fab_qc.voice_persona_grounded("", "hormozi-100m-offers"))

    def test_load_inputs_from_evidence_reads_persona_bundle_receipt(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            routing = os.path.join(td, "routing")
            os.makedirs(routing, exist_ok=True)
            with open(os.path.join(routing, "persona-bundle-receipt.json"), "w") as f:
                json.dump({"source": "local", "voice_persona_id": "wiebe-copy-hackers"}, f)
            inp = fab_qc.load_inputs_from_evidence(td, "funnel")
            self.assertEqual(inp["persona_bundle"]["voice_persona_id"], "wiebe-copy-hackers")

    def test_load_inputs_from_evidence_absent_receipt_is_empty_dict(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "routing"), exist_ok=True)
            inp = fab_qc.load_inputs_from_evidence(td, "funnel")
            self.assertEqual(inp["persona_bundle"], {})

    def test_silently_dropped_linked_automations_fails_naming_d6(self):
        inp = _faithful_funnel()
        inp["match_decision"]["linked_automations"] = {"automations": []}
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D6 Funnel<->automation link", r["hard_misses"])

    def test_user_override_of_linked_automation_is_honored_d6(self):
        inp = _faithful_funnel()
        inp["match_decision"]["linked_automations"] = {
            "automations": [{"automation_id": "soap-opera-sequence", "overridden_by_user": True}]}
        r = fab_qc.grade(inp)
        self.assertTrue(r["passed"], r)

    def test_render_5xx_is_hard_miss_d3(self):
        inp = _faithful_funnel()
        inp["verify"] = {"overall_pass": False, "pages": [{"status": 500}]}
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D3 Render/soundness", r["hard_misses"])

    def test_create_new_makes_d1_and_d4_na(self):
        inp = _faithful_funnel()
        inp["match_decision"]["flex_decision"] = "CREATE_NEW"
        inp["template"] = None
        inp["persona_log"] = "selected_persona: net-new persona chosen"
        r = fab_qc.grade(inp)
        # net-new with no template: D1 N/A=10, build still scoreable
        self.assertTrue(r["passed"], r)

    def test_automation_kind_scores_on_sequence_and_wf(self):
        inp = {
            "kind": "automation",
            "match_decision": {"flex_decision": "USE_TEMPLATE", "intent_mode": "HANDS_OFF_DO_IT_ALL"},
            "template": {"sequence": [{"channel": "email"}, {"channel": "email"}],
                         "copy_persona": {"primary": "Russell Brunson"}, "source_books": ["DotCom Secrets"]},
            "artifact": {"steps": [{"channel": "email", "copy": "Welcome aboard, here is what happens next today"},
                                   {"channel": "email", "copy": "Day two: the story behind why we built this for you"}]},
            "verify": {"items": [{"id": "WF-3", "status": "PASS"}, {"id": "WF-7", "status": "PASS"}]},
            "persona_log": "selected_persona: russell-brunson",
        }
        r = fab_qc.grade(inp)
        self.assertTrue(r["passed"], r)

    def test_automation_wf_fail_is_hard_miss_d3(self):
        inp = {
            "kind": "automation",
            "match_decision": {"flex_decision": "USE_TEMPLATE", "intent_mode": "HANDS_OFF_DO_IT_ALL"},
            "template": {"sequence": [{"channel": "email"}], "copy_persona": {"primary": "Brunson"}},
            "artifact": {"steps": [{"channel": "email", "copy": "real substantive copy goes here now"}]},
            "verify": {"items": [{"id": "WF-3", "status": "FAIL"}]},
            "persona_log": "selected_persona: brunson",
        }
        r = fab_qc.grade(inp)
        self.assertFalse(r["passed"])
        self.assertIn("D3 Render/soundness", r["hard_misses"])



_AD_TO_TEXT = _REPO_ROOT / "06-ghl-install-pages" / "funnel-templates" / "lead" / "ad-to-text.json"


def _ad_to_text_copy() -> dict:
    """One slot per visible run of the real render (CC hero.ts, design 1)."""
    return {
        "kicker": "Example Company LLC",
        "headline": "Curious about Free 15-minute brand review?",
        "body": "Reviews are held by phone or video on weekdays.",
        "cta": "Text Me Now",
        "help": ("Text Me Now opens your messaging app. You must review the message, then tap "
                 "Send yourself. No message is sent automatically. Message and data rates may apply."),
        "fallback": "Need help texting? Copy this text, then send it to +15555550100 from your messaging app.",
        "draft": "Hi! Can you tell me how the free brand review works?",
        "copy_button": "Copy text",
    }


def _ad_to_text(copy_=None, template=None) -> dict:
    return {
        "kind": "funnel",
        "match_decision": {"flex_decision": "USE_TEMPLATE", "intent_mode": "HANDS_OFF_DO_IT_ALL"},
        "template": template or json.loads(_AD_TO_TEXT.read_text(encoding="utf-8")),
        "artifact": {"pages": [{"copy": _ad_to_text_copy() if copy_ is None else copy_}]},
        "verify": {"overall_pass": True, "pages": [{"status": 200}]},
        "persona_log": "selected_persona: copy-closer",
    }


class TestOneActionShortPage(unittest.TestCase):
    def _assert_miss(self, inp, reason):
        d2 = fab_qc.score_d2(inp)
        self.assertTrue(d2.hard_miss, d2.observed)
        self.assertIn(reason, d2.observed)

    def _with(self, **changes) -> dict:
        page = {**_ad_to_text_copy(), **changes}
        return _ad_to_text({k: v for k, v in page.items() if v is not None})

    def test_real_shape_page_passes(self):
        r = fab_qc.grade(_ad_to_text())
        self.assertTrue(r["passed"], r)
        self.assertEqual(r["hard_misses"], [])

    def test_bad_pages_are_hard_misses(self):
        cases = [
            ({"headline": None}, "missing headline"),
            ({"headline": "  "}, "missing headline"),
            ({"body": None}, "missing offer/promise line"),
            ({"cta": None}, "button must be"),
            ({"cta": "Submit"}, "button must be"),
            ({"cta_2": "Buy Now"}, "button must be"),
            ({"help": None}, "missing required text"),
            ({"help": "Tap the button to text us."}, "Message and data rates may apply"),
            ({"fallback": None}, "Copy this text"),
            ({"body": "Call [CLIENT TO SUPPLY] today"}, "surviving placeholder"),
            ({"headline": "Curious about Your offer?"}, "surviving placeholder"),
            ({"body": "word " * 80}, "slot over 360 characters"),
            ({f"body{i}": "a b " * 40 for i in range(4)}, "page too long"),
        ]
        for changes, reason in cases:
            with self.subTest(reason=reason, changes=list(changes)):
                self._assert_miss(self._with(**changes), reason)

    def test_second_page_is_a_hard_miss(self):
        inp = _ad_to_text()
        inp["artifact"]["pages"].append({"copy": {"cta": "Text Me Now"}})
        self._assert_miss(inp, "exactly one page")

    def test_false_claim_of_the_template_is_refused(self):
        registered = json.loads(_AD_TO_TEXT.read_text(encoding="utf-8"))
        for template in (
            {"id": "ad-to-text", "lengthClass": "short-form"},
            {**registered, "id": "squeeze-page"},
            {**registered, "copyStandard": {"cta": "Submit"}},
        ):
            with self.subTest(template=template["id"]):
                self._assert_miss(_ad_to_text(template=template), "not the registered template")

    def test_registered_template_is_found_in_every_shipped_layout(self):
        # (shared-utils folder, Skill 6 folder) of each place this scorer runs from
        layouts = {
            "openclaw box": ("skills/shared-utils", "skills/06-ghl-install-pages"),
            "999 box": ("skills/shared-utils", "skills/ghl-install-pages"),
            "999 checkout": ("shared-utils", ".claude/skills/ghl-install-pages"),
            "999 pinned helper": ("installer-registration/helpers/shared-utils",
                                  ".claude/skills/ghl-install-pages"),
        }
        altered = {**json.loads(_AD_TO_TEXT.read_text(encoding="utf-8")), "copyStandard": {"cta": "Submit"}}
        for name, (utils, skill6) in layouts.items():
            with self.subTest(layout=name), tempfile.TemporaryDirectory() as tmp:
                scorer = Path(tmp, utils, "fab_qc.py")
                template = Path(tmp, skill6, "funnel-templates", "lead", "ad-to-text.json")
                for src, dst in ((_SHARED_UTILS / "fab_qc.py", scorer), (_AD_TO_TEXT, template)):
                    dst.parent.mkdir(parents=True)
                    shutil.copy(src, dst)
                for inp, passed in ((_ad_to_text(), True), (_ad_to_text(template=altered), False)):
                    inputs = Path(tmp, "inputs.json")
                    inputs.write_text(json.dumps(inp), encoding="utf-8")
                    run = subprocess.run([sys.executable, str(scorer), "--inputs", str(inputs), "--json"],
                                         capture_output=True, text=True, check=False)
                    self.assertEqual(json.loads(run.stdout)["passed"], passed, run.stdout + run.stderr)

    def _run_scorer(self, scorer, inp):
        inputs = Path(scorer).parent / "inputs.json"
        inputs.write_text(json.dumps(inp), encoding="utf-8")
        run = subprocess.run([sys.executable, str(scorer), "--inputs", str(inputs), "--json"],
                             capture_output=True, text=True, check=False)
        return json.loads(run.stdout)["passed"]

    def test_a_template_link_leading_out_of_its_skill_folder_is_refused(self):
        outside_copy = {**json.loads(_AD_TO_TEXT.read_text(encoding="utf-8")), "name": "outside-copy-not-registered"}
        with tempfile.TemporaryDirectory() as tmp:
            scorer = Path(tmp, "shared-utils", "fab_qc.py")
            scorer.parent.mkdir(parents=True)
            shutil.copy(_SHARED_UTILS / "fab_qc.py", scorer)
            outside = Path(tmp, "outside-copy.json")
            outside.write_text(json.dumps(outside_copy), encoding="utf-8")
            template = Path(tmp, "ghl-install-pages", "funnel-templates", "lead", "ad-to-text.json")
            template.parent.mkdir(parents=True)
            template.symlink_to(outside)
            # the page claims the outside copy's own shape, which the link made look registered
            self.assertFalse(self._run_scorer(scorer, _ad_to_text(template=outside_copy)))

    def test_onboarding_layout_refuses_a_linked_template_at_the_first_candidate(self):
        # shared-utils beside 06-ghl-install-pages: the linked file IS the first candidate
        outside_copy = {**json.loads(_AD_TO_TEXT.read_text(encoding="utf-8")), "name": "outside-copy-not-registered"}
        for linked in (True, False):
            with self.subTest(linked=linked), tempfile.TemporaryDirectory() as tmp:
                scorer = Path(tmp, "shared-utils", "fab_qc.py")
                scorer.parent.mkdir(parents=True)
                shutil.copy(_SHARED_UTILS / "fab_qc.py", scorer)
                template = Path(tmp, "06-ghl-install-pages", "funnel-templates", "lead", "ad-to-text.json")
                template.parent.mkdir(parents=True)
                if linked:
                    outside = Path(tmp, "outside-copy.json")
                    outside.write_text(json.dumps(outside_copy), encoding="utf-8")
                    template.symlink_to(outside)
                    self.assertFalse(self._run_scorer(scorer, _ad_to_text(template=outside_copy)))
                else:
                    shutil.copy(_AD_TO_TEXT, template)
                    self.assertTrue(self._run_scorer(scorer, _ad_to_text()))

    def test_a_skill_folder_that_is_a_link_still_finds_the_registered_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            scorer = Path(tmp, "skills", "shared-utils", "fab_qc.py")
            scorer.parent.mkdir(parents=True)
            shutil.copy(_SHARED_UTILS / "fab_qc.py", scorer)
            real = Path(tmp, "real-ghl-install-pages", "funnel-templates", "lead")
            real.mkdir(parents=True)
            shutil.copy(_AD_TO_TEXT, real / "ad-to-text.json")
            Path(tmp, "skills", "ghl-install-pages").symlink_to(Path(tmp, "real-ghl-install-pages"), target_is_directory=True)
            self.assertTrue(self._run_scorer(scorer, _ad_to_text()))

    def test_ordinary_page_under_the_registered_template_fails(self):
        self._assert_miss(_ad_to_text({"headline": "Get our free swipe file",
                                       "cta": "Send me the file"}), "button must be")

    def test_ordinary_short_form_page_keeps_its_floors(self):
        d2 = fab_qc.score_d2(_ad_to_text(template={"id": "squeeze-page", "lengthClass": "short-form"}))
        self.assertTrue(d2.hard_miss)
        self.assertIn("<350", d2.observed)
        self.assertIn("'cta'", d2.observed)   # the 3-word button is still under 4

    def test_create_new_gets_no_short_standard(self):
        inp = _ad_to_text()
        inp["match_decision"]["flex_decision"] = "CREATE_NEW"
        self._assert_miss(inp, "below-floor slot")

if __name__ == "__main__":
    unittest.main(verbosity=2)
