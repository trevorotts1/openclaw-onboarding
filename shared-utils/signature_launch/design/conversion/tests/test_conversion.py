"""Conversion structure of a design system 2 page (spec rows D08-A1 to D08-A6).

Every company, word and address here is fictional and TEST-ONLY. No test opens a browser: the phone
screen comes from a stand-in, and the script that measures it runs in Node on a small stand-in page."""
import contextlib
import copy
import importlib.util
import io
import itertools
import json
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conversion_check as cc  # noqa: E402
import conversion_plan as cp  # noqa: E402

PAY = "https://pay.example.test/steady-week"
FORM = "frm-test-only-1"
OFFER = "Steady Week Lab"
PROMISE = "Plan a steady week in one hour"
STRIP = "Steady Week Lab gives you one hour, one plan and one page to keep."
LINE = "No card needed today."
PROOF = {"testimonials": [
    {"quote": "I kept my Fridays.", "attribution": "Test Person", "source_ref": "proof/test-1.txt"},
    {"quote": "Nobody can back this one up.", "attribution": "Nobody"}]}
FORMS = {"sales": ("standard", "long-form"), "opt_in": ("long-form",)}
EVERY_PLAN = [(kind, form, temperature) for kind, forms in FORMS.items() for form in forms
              for temperature in (None, "cold", "warm", "hot")]


def spec_of(form):
    return cp.read_json(cp.page_kinds.SPEC_DIR / f"{form}-v6.json")


class RunCase(unittest.TestCase):
    """One TEST-ONLY run folder, the page its plan asks for, and that page's first phone screen."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = Path(self.tmp.name)
        self.make_run()

    def write(self, name, value):
        path = self.run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")

    def make_run(self, kind="sales", form="standard", temperature=None, **intake):
        self.intake = {"design_system": 2, "page_kind": kind, "copy_version": form, **(
            {"checkout_url": PAY} if kind == "sales" else
            {"funnel_handoff": {"form": {"name": "Test form", "form_id": FORM}}})}
        if temperature:
            self.intake["traffic_temperature"] = temperature
        self.intake.update(intake)
        self.write("intake.json", self.intake)
        spec = spec_of(form)
        private, public = [], []
        for number in spec["sequence"]:
            body = [f"Words of section {number}."]
            if number == "1":
                body = [PROMISE + ".", "Bring one calendar. Leave with one plan."]
            if number == "7":
                body.append(STRIP)
            private += [f"## Section {number}: Label", *body]
            public += body
            if number in spec["cta_map"]["required_in_sections"]:
                private += [f"**[CTA BUTTON: Get step {number}]**", f"[CTA MICROCOPY: {LINE}]"]
                public += [f"Get step {number}", LINE]
        self.write("copy/internal-manuscript.md", "\n\n".join(private))
        self.write("copy/public-copy.md", "\n\n".join(public))
        self.write("copy/copy-manifest.json", {"offer_name": OFFER})

    def plan(self, **options):
        plan = cp.build_plan(self.run_dir, **options)
        self.write(cp.PLAN_FILE, plan)
        return plan

    # -- the page a plan asks for --
    def button(self, label, line=LINE):
        go = f'href="{PAY}"' if self.intake["page_kind"] == "sales" else 'href="#sign-up"'
        return f'<a class="sl-cta" {go}><span>{label}</span></a>' + (f"<p>{line}</p>" if line else "")

    def page(self, plan):
        buttons = {b["section"]: b for b in plan["buttons"]}
        out = ["<!doctype html><html><head><title>TEST-ONLY</title></head><body>"]
        if plan["sticky_button"]:
            out.append('<div data-block="sticky-phone-button">'
                       + self.button(plan["sticky_button"]["label"], None) + "</div>")
        for number in plan["sections"]:
            words = f"<h2>Words of section {number}.</h2>"
            if number == "1":
                words = f"<h1>{PROMISE}.</h1><p>Bring one calendar. Leave with one plan.</p>"
            if number in buttons:
                words += self.button(buttons[number]["label"], buttons[number]["reassurance"])
            out.append(f'<section data-block="any" data-section="{number}">{words}</section>')
            for part, block in cp.RULES["part_blocks"].items():
                if plan[part] and plan[part].get("after_section") == number:
                    out.append(f'<div data-block="{block}">{self.inside(part, plan[part])}</div>')
        out.append('<footer><a href="https://example.test/privacy">Privacy policy</a></footer>')
        if self.intake["page_kind"] == "opt_in":
            out.append(f'<form id="sign-up" data-form="{FORM}"><input name="email" type="email">'
                       '<input type="checkbox" name="consent"><button>Save my seat</button></form>')
        return "\n".join(out) + "</body></html>"

    def inside(self, part, planned):
        if part == "offer_strip":
            return "".join(f"<p>{line}</p>" for line in planned["lines"])
        if part == "proof_strip":
            return cp.trust_block.render_trust_block(planned["proof"])["html"]
        return self.button(planned["label"], planned["reassurance"])

    def phone(self, plan):
        """What a phone shows: the headline and the first button, then the rest further down."""
        def item(tag, text, top, block=None, stays=False):
            return {"tag": tag, "action": tag == "a", "block": block, "text": text, "top": top,
                    "bottom": top + 60, "left": 20, "right": 370, "stays": stays, "look": "gold"}
        items = [item("h1", PROMISE + ".", 90)]
        items += [item("a", b["label"], 300 + 900 * n) for n, b in enumerate(plan["buttons"])]
        if plan["offer_strip"]:
            items.append(item("div", STRIP, 420, block="offer-strip"))
        if plan["sticky_button"]:
            items.append(item("a", plan["sticky_button"]["label"], 780, stays=True))
        return {"width": 390, "height": 844, "items": items}

    def failures(self, html, plan, phone=None):
        return cc.check_page(self.run_dir, html, phone or self.phone(plan))[0]

    def assertFails(self, found, *wanted):
        for text in wanted:
            self.assertTrue(any(text in line for line in found), (text, found))


class Plan(RunCase):
    def test_a1_no_temperature_is_cold_and_adds_nothing_to_the_standard(self):
        for value in (None, "", "unknown", " Cold "):
            for kind, forms in FORMS.items():
                for form in forms:
                    self.make_run(kind, form, value)
                    plan, spec = self.plan(), spec_of(form)
                    self.assertEqual(plan["temperature"], "cold")
                    for part in cp.RULES["part_blocks"]:
                        self.assertIsNone(plan[part], (kind, form, part))
                    self.assertEqual([b["section"] for b in plan["buttons"]],
                                     spec["cta_map"]["required_in_sections"])
                    self.assertEqual(plan["first_phone_screen"], ["headline", "button"])
                    self.assertEqual(plan["needs"], [])

    def test_a1_a_temperature_that_is_not_in_the_table_is_refused(self):
        self.make_run(temperature="lukewarm")
        with self.assertRaisesRegex(cp.PlanError, "lukewarm"):
            self.plan()

    def test_each_temperature_adds_what_the_table_says(self):
        added = {}
        for kind, form, temperature in EVERY_PLAN:
            self.make_run(kind, form, temperature)
            plan = self.plan()
            added[kind, temperature or "cold"] = (
                [part for part in cp.RULES["part_blocks"] if plan[part]],
                (plan["sticky_button"] or {}).get("appears"), plan["first_phone_screen"][2:])
        self.assertEqual(added, {
            ("sales", "cold"): ([], None, []),
            ("sales", "warm"): (["offer_strip", "sticky_button"], "after_first_screen", []),
            ("sales", "hot"): (["offer_strip", "sticky_button"], "from_start", ["offer_strip"]),
            ("opt_in", "cold"): ([], None, []),
            ("opt_in", "warm"): (["registration_strip"], None, []),
            ("opt_in", "hot"): (["sticky_button"], "after_first_screen", [])})

    def test_a2_every_plan_keeps_every_section_in_trevors_order(self):
        for kind, form, temperature in EVERY_PLAN:
            self.make_run(kind, form, temperature)
            plan = self.plan(proof=PROOF, proof_asked=True)
            self.assertEqual(plan["sections"], spec_of(form)["sequence"], (kind, form, temperature))
            for part in cp.RULES["part_blocks"]:
                if plan[part] and part != "sticky_button":
                    self.assertIn(plan[part]["after_section"], plan["sections"])
        self.make_run("opt_in", "standard")  # a form this page kind may not use
        with self.assertRaisesRegex(cp.PlanError, "long-form"):
            self.plan()

    def test_a3_the_offer_strip_is_made_of_approved_sentences_only(self):
        self.make_run(temperature="warm")
        self.assertEqual(self.plan()["offer_strip"]["lines"], [STRIP])
        chosen = ["Leave with one plan.", "Bring one calendar. Leave with one plan."]
        self.assertEqual(self.plan(offer_lines=chosen)["offer_strip"]["lines"], chosen)
        for line in ("Leave with one great plan.", "Leave with one plan. Today only.", "Leave with one",
                     "Leave with one plan. Bring one calendar."):
            with self.assertRaisesRegex(cp.PlanError, "offer strip"):
                self.plan(offer_lines=[line])

    def test_a3_with_no_sentence_that_names_the_offer_the_strip_is_asked_for(self):
        self.make_run(temperature="hot")
        self.write("copy/copy-manifest.json", {"offer_name": "Another Offer"})
        with self.assertRaisesRegex(cp.PlanError, "--offer-line"):
            self.plan()

    def test_a4_the_proof_strip_needs_a_real_record_and_a_launch_that_asks(self):
        no_source = {"testimonials": [{"quote": "Great.", "attribution": "Nobody"}]}
        for proof, asked in ((None, True), ({}, True), (no_source, True), (PROOF, False)):
            plan = self.plan(proof=proof, proof_asked=asked)
            self.assertIsNone(plan["proof_strip"])
            self.assertTrue(plan["proof_strip_reason"])
        kept = self.plan(proof=PROOF, proof_asked=True)["proof_strip"]["proof"]["testimonials"]
        self.assertEqual([item["quote"] for item in kept], ["I kept my Fridays."])

    def test_a_reassurance_line_comes_from_approved_copy_or_is_named_as_missing(self):
        path = self.run_dir / "copy" / "internal-manuscript.md"
        path.write_text(path.read_text(encoding="utf-8").replace(f"[CTA MICROCOPY: {LINE}]", ""),
                        encoding="utf-8")
        self.assertIn("--reassurance", self.plan()["needs"][0])
        plan = self.plan(reassurance="Leave with one plan.")
        self.assertEqual({b["reassurance"] for b in plan["buttons"]}, {"Leave with one plan."})
        with self.assertRaisesRegex(cp.PlanError, "reassurance"):
            self.plan(reassurance="Cancel whenever you like.")

    def test_a_line_under_a_button_is_finished_words_for_the_visitor_or_refused(self):
        """The first seven stood on real pages, the next say the same with another verb; the last ones are good and stay."""
        for line, why in (("No form; opens the checkout page.", "how the page is built.*two scraps"), ("Opens the checkout page.", "how the page is built"),
                          ("Opens the checkout page; no form here.", "how the page is built.*two scraps"), ("Opens checkout to pay and enroll.", "how the page is built"),
                          ("Opens the checkout page to join and pay.", "how the page is built"), ("Opens the checkout page to save your place.", "how the page is built"),
                          ("Opens checkout; enter your details.", "how the page is built.*two scraps"),
                          ("Missed it; recording yours.", "two scraps"), ("Two hours; workbook kept.", "two scraps"), ("One page; Friday checklist.", "two scraps"),
                          ("Two hours \u2014 workbook kept.", "two scraps"), ("This button opens a short form.", "how the page is built"),
                          *((line, "how the page is built") for line in (
                              "Leads to the checkout page.", "Takes you to the checkout page.", "Goes to the checkout page.", "Links straight to checkout.",
                              "Sends you to our secure checkout.", "Checkout page opens next.", "A short form opens next.", "Button leads to checkout.",
                              "Leads to checkout, no sign-up.", "No opt-in, just the class."))):
            with self.subTest(line=line):
                self.make_run()
                for name in ("copy/internal-manuscript.md", "copy/public-copy.md"):
                    self.write(name, (self.run_dir / name).read_text(encoding="utf-8").replace(LINE, line))
                with self.assertRaisesRegex(cp.PlanError, why):
                    self.plan()
        cp.refuse_unfit_small_print(["You get the link by email.", "We email you the link right after you pay.", "The link arrives in your inbox.",
                                     "No sign-up fee.", "The class takes you to a finished plan.", "Your workbook goes to your inbox.",
                                     "Recording included.", "Two hours, live.", "Watch the recording if you miss it.", "Pay next, and your place is yours.",
                                     "Pay on the next page and your seat is saved.", "The checkout page shows $97.", "Next, you choose your seat.",
                                     "Live at 3:00 PM on Friday.", "Open your page every Monday.", "A short form asks for name, email, phone.",
                                     "Your payment is processed securely. You will see a confirmation right away."])

    def test_a_line_that_only_names_our_checkout_page_or_the_next_page_is_refused(self):
        """The first two stood under the first and the last button of a real page."""
        for line in ("You pay on the next page.", "Your next step is the checkout page.", "Checkout page next.", "The next step is on the next page.",
                     "Pay securely on our checkout page.", "Continue to checkout."):
            with self.subTest(line), self.assertRaisesRegex(cp.PlanError, "only names our checkout page or the next page. Say what the visitor gets"):
                cp.refuse_unfit_small_print([line])

    def test_a_headline_or_a_step_line_is_one_finished_sentence_but_never_body_text(self):
        """Rule 20: a headline and a step line refuse two scraps joined by a mark, as a line under a button does; body text and good short headlines pass."""
        self.make_run()
        words = {"offer_name": OFFER, "copy": {"1": {"headline": "One quiet oven, one steady loaf."},
                                                "11": {"steps": [{"number": "1.", "text": "Choose your flour and start."}]}},
                 "parts": {"closing": {"headline": "Bring your apron."}}}
        self.write("copy/copy-manifest.json", words)
        self.plan()

        def refused(broken):
            self.write("copy/copy-manifest.json", broken)
            with self.assertRaises(cp.PlanError) as caught:
                self.plan()
            return str(caught.exception)

        broken = copy.deepcopy(words)
        broken["copy"]["1"]["headline"] = "Two hours; workbook kept."
        self.assertRegex(refused(broken), r"the headline: 'Two hours; workbook kept\.' is two scraps joined by a mark")
        broken = copy.deepcopy(words)
        broken["copy"]["11"]["steps"][0]["text"] = "Click the button; pay next."
        self.assertRegex(refused(broken), r"the step line: 'Click the button; pay next\.' is two scraps joined by a mark")
        broken = copy.deepcopy(words)
        broken["parts"]["closing"]["headline"] = "Bring your apron: bake with us."
        self.assertRegex(refused(broken), r"the headline: 'Bring your apron: bake with us\.' is two scraps joined by a mark")
        self.write("copy/copy-manifest.json", words)
        for name in ("copy/internal-manuscript.md", "copy/public-copy.md"):
            path = self.run_dir / name
            path.write_text(path.read_text(encoding="utf-8").replace("Words of section 2.", "One loaf: one quiet hour; no fuss."),
                            encoding="utf-8")
        self.plan()  # body text keeps its colon and semicolon

    def test_the_sign_up_popup_carries_its_approved_heading_and_line(self):
        self.make_run("opt_in", "long-form")
        heading, line = "Send me the kettle plan", "Your email gets the plan, and your phone only gets a question from us."
        public = (self.run_dir / "copy/public-copy.md").read_text(encoding="utf-8")
        self.write("copy/public-copy.md", public + "\n" + heading + "\n\n" + line + "\n")
        self.write("copy/copy-manifest.json", {"offer_name": OFFER, "parts": {"popup": {"heading": heading, "line": line}}})
        plan = self.plan()
        self.assertEqual((plan["form"]["heading"], plan["form"]["intro"]), (heading, line))
        spec = importlib.util.spec_from_file_location("sl_interest_popup", cp.HERE.parent / "interest_popup" / "interest_popup.py")
        interest_popup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(interest_popup)
        html = interest_popup.render_interest_popup({"heading": plan["form"]["heading"], "intro": plan["form"]["intro"],
                                                     "fields": plan["form"]["fields"], "submit_label": "Save my seat"})
        self.assertIn(">%s</h2>" % heading, html)
        self.assertIn('<p class="sl-popup-intro">%s</p>' % line, html)
        for bad, what in (({"heading": "Get the details", "line": line}, "the popup's heading"),
                          ({"heading": heading, "line": "Your email gets the plan and a daily letter."}, "the popup's line")):
            self.write("copy/copy-manifest.json", {"offer_name": OFFER, "parts": {"popup": bad}})
            with self.assertRaisesRegex(cp.PlanError, f"{what}: .*is not a sentence of the approved copy"):
                self.plan()

    def test_buttons_that_are_not_where_the_copy_spec_puts_them_are_refused(self):
        path = self.run_dir / "copy" / "internal-manuscript.md"
        path.write_text(path.read_text(encoding="utf-8").replace("**[CTA BUTTON: Get step 3]**", ""),
                        encoding="utf-8")
        with self.assertRaisesRegex(cp.PlanError, "copy spec"):
            self.plan()

    def test_the_ads_promise_is_read_from_the_brief_and_never_invented(self):
        self.write("brief.json", {"promise": PROMISE})
        for brief in ({"promise": PROMISE}, "brief.json"):
            self.make_run(ad_match=brief)
            plan = self.plan()
            self.assertEqual((plan["ad_promise"], plan["needs"]), (PROMISE, []))
        self.make_run(ad_match={"promise": "Plan a calm week in one hour"})
        self.assertIn("ad's promise", self.plan()["needs"][0])
        self.make_run(ad_match={"offer": OFFER})
        with self.assertRaisesRegex(cp.PlanError, "names no promise"):
            self.plan()

    def test_the_one_action_the_form_and_the_brand_flag_are_in_the_plan(self):
        plan = self.plan()
        self.assertEqual((plan["action"]["target"], plan["form"], plan["look_pictures"]), (PAY, None, []))
        self.assertEqual(plan["brand_flags"], {"layout_thresholds": {"single_cta_design": True}})
        self.assertTrue(cp.validate_page.load_layout_thresholds(plan["brand_flags"])["single_cta_design"])
        self.make_run("opt_in", "long-form")
        plan = self.plan()
        self.assertEqual((plan["action"]["target"], plan["look_pictures"]), (FORM, ["open_form"]))
        self.assertEqual(plan["form"]["fields"], ["first_name", "last_name", "email", "phone"])
        self.assertEqual(self.plan(form_fields=["Email", "First name"])["form"]["fields"],
                         ["email", "first_name"])

    def test_skill_71s_own_worked_examples_can_be_planned(self):
        examples = cp.SKILL / "tests" / "fixtures" / "copy_examples"
        for kind, form, reassurance in (
                ("sales", "standard", "Bring the work you are ready to stop carrying alone."),
                ("opt_in", "long-form", None)):
            self.make_run(kind, form, "warm")
            text = (examples / f"{form}-path-b.md").read_text(encoding="utf-8")
            self.write("copy/internal-manuscript.md", text)
            public = re.sub(r"\[CTA \w+: |\]", "", re.sub(r"(?s)<!--.*?-->", "", text))
            self.write("copy/public-copy.md", public)
            self.write("copy/copy-manifest.json", {"offer_name": "Own Your Week"})
            plan = self.plan(reassurance=reassurance)
            self.assertEqual(plan["needs"], [])
            self.assertEqual(plan["buttons"][0]["label"], "Build My Freedom to Lead")
            self.assertEqual(bool(plan["offer_strip"]), kind == "sales")

    def test_the_command_writes_one_file_or_nothing(self):
        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                return cp.main([str(self.run_dir), *args]), out.getvalue()
        file = self.run_dir / "conversion-plan.json"
        self.make_run(temperature="warm")
        self.assertEqual(run("--offer-line", "Best lab on earth.")[0], 1)
        self.assertFalse(file.exists())
        self.make_run(temperature="warm", design_system=3)
        self.assertEqual(run()[0], 1)
        for value in (None, 1, "1"):
            self.make_run(temperature="warm", design_system=value)
            code, out = run()
            self.assertEqual((code, file.exists()), (0, False))
            self.assertIn("not applicable", out)
        self.make_run(temperature="warm")
        self.write("proof.json", PROOF)
        code, out = run("--proof", str(self.run_dir / "proof.json"), "--proof-strip")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(file.read_text(encoding="utf-8")),
                         cp.build_plan(self.run_dir, proof=PROOF, proof_asked=True))


class Page(RunCase):
    def test_the_page_each_plan_asks_for_passes(self):
        for kind, form, temperature in EVERY_PLAN:
            self.make_run(kind, form, temperature, ad_match={"promise": PROMISE})
            plan = self.plan(proof=PROOF, proof_asked=True)
            self.assertEqual(self.failures(self.page(plan), plan), [], (kind, form, temperature))

    def test_a2_a_page_that_moves_merges_or_drops_a_section_fails(self):
        plan = self.plan()
        html = self.page(plan)
        third, fourth = (re.search(rf'<section[^>]*data-section="{n}">.*?</section>', html).group(0)
                         for n in "34")
        merged = third.replace("</section>", "") + re.sub(r"^<section[^>]*>", "", fourth)
        for changed in (html.replace(third + "\n" + fourth, fourth + "\n" + third),
                        html.replace(third, ""), html.replace(third + "\n" + fourth, merged),
                        html.replace(third, third + '<section data-section="13">More.</section>')):
            self.assertNotEqual(changed, html)
            self.assertFails(self.failures(changed, plan), "the page's sections are")

    def test_a2_a_plan_edited_to_another_order_fails(self):
        plan = self.plan()
        edited = copy.deepcopy(plan)
        edited["sections"][2:4] = ["4", "3"]
        self.write(cp.PLAN_FILE, edited)
        self.assertFails(self.failures(self.page(edited), edited), "its sections is")

    def test_the_three_beats_of_section_five_are_one_section(self):
        plan = self.plan()
        html = self.page(plan)
        five = re.search(r'<section[^>]*data-section="5">.*?</section>', html).group(0)
        beats = '<div data-section="5A">A.</div><div data-section="5B">B.</div>'
        self.assertEqual(self.failures(html.replace(five, beats + five.replace('"5"', '"5C"')), plan), [])

    def test_a3_an_offer_strip_with_any_other_word_fails(self):
        self.make_run(temperature="warm")
        plan = self.plan()
        html = self.page(plan)
        for strip in (STRIP + " Today only.", STRIP.replace("one plan", "one great plan"), ""):
            self.assertFails(self.failures(html.replace(STRIP, strip), plan), "the offer strip reads")
        plan["offer_strip"]["lines"] = ["Best lab on earth."]  # the plan file edited by hand
        self.write(cp.PLAN_FILE, plan)
        self.assertFails(self.failures(self.page(plan), plan), "not a sentence of the approved copy")

    def test_a4_a_proof_strip_that_was_not_planned_or_not_supplied_fails(self):
        plan = self.plan()
        html = self.page(plan)
        self.assertFails(self.failures(html.replace(
            "<footer>", '<div data-block="proof-strip">Loved by all.</div><footer>'), plan),
            "proof strip the plan does not have")
        plan = self.plan(proof=PROOF, proof_asked=True)
        self.assertFails(self.failures(self.page(plan).replace("I kept my Fridays.", "Best ever."), plan),
                         "the proof strip reads")

    def test_added_parts_sit_where_the_plan_puts_them_and_hold_their_button(self):
        for kind, form, temperature, block, name in (
                ("sales", "standard", "warm", "offer-strip", "offer strip"),
                ("opt_in", "long-form", "warm", "closing-registration-strip", "registration strip"),
                ("opt_in", "long-form", "hot", "sticky-phone-button", "sticky button")):
            self.make_run(kind, form, temperature)
            plan = self.plan()
            html = self.page(plan)
            part = re.search(rf'<div data-block="{block}">.*?</div>', html).group(0)
            self.assertFails(self.failures(html.replace(part, ""), plan), f"one {name}; the page has 0")
            self.assertFails(self.failures(html.replace(part, part + part), plan), "the page has 2")
            if block != "sticky-phone-button":
                self.assertFails(self.failures(html.replace(part, "").replace("<footer>", part + "<footer>"),
                                               plan), name)
            if block != "offer-strip":
                empty = f'<div data-block="{block}"></div>'
                self.assertFails(self.failures(html.replace(part, empty), plan), "holds no main button")

    def test_a5_the_first_section_holds_the_ads_promise_word_for_word(self):
        self.make_run(ad_match={"promise": PROMISE})
        plan = self.plan()
        html = self.page(plan)
        headline = f"<h1>{PROMISE}.</h1>"
        for same in (f"<h1>{PROMISE.upper()}!</h1>", "<h1>Plan a <em>steady</em> week<br>in one&nbsp;hour</h1>"):
            shown = self.phone(plan)
            shown["items"][0]["text"] = re.sub("<br>", " ", re.sub("</?(h1|em)>", "", same))
            shown["items"][0]["text"] = shown["items"][0]["text"].replace("&nbsp;", " ")
            self.assertEqual(self.failures(html.replace(headline, same), plan, shown), [])
        lost = "does not hold the ad's promise"
        for other in ("Plan a calm week in one hour", "Plan a steady week in an hour", "One hour, one steady week",
                      "Plan a steady week in one hours", ""):
            self.assertFails(self.failures(html.replace(headline, f"<h1>{other}</h1>"), plan), lost)
        moved = html.replace(headline, "<h1>Hello.</h1>")  # the promise, but in a later or hidden place
        for at in ("<h2>Words of section 2.</h2>", "<footer>"):
            self.assertFails(self.failures(moved.replace(at, f"<p>{PROMISE}</p>{at}"), plan), lost)
        hidden = f"<h1>Hello.</h1><p hidden>{PROMISE}</p>"
        self.assertFails(self.failures(html.replace(headline, hidden), plan), lost)
        inside = moved.replace('</section>\n<section data-block="any" data-section="2">',
                               f'<section data-block="any" data-section="2"><p>{PROMISE}</p>', 1)
        self.assertFails(self.failures(inside, plan), lost)

    def test_a5_a_brief_recorded_after_the_plan_makes_it_out_of_date(self):
        plan = self.plan()
        self.intake["ad_match"] = {"promise": "Sleep better by Friday"}
        self.write("intake.json", self.intake)
        self.assertFails(self.failures(self.page(plan), plan), "its ad_promise is None")

    def test_a6_a_second_competing_action_fails(self):
        for kind, form in (("sales", "standard"), ("opt_in", "long-form")):
            self.make_run(kind, form)
            plan = self.plan()
            html = self.page(plan)
            for extra in ('<a href="https://other.example.test/">Read our blog</a>',
                          '<a href="https://other.example.test/"><img alt="Badge"></a>',
                          '<a class="btn" href="#words">See what is inside</a>',
                          '<button type="button">Watch the video</button>',
                          '<div role="button">Chat with us</div>',
                          '<a href="tel:5550100">Call</a>',
                          '<form><input name="email"><button>Join the newsletter</button></form>',
                          '<iframe src="https://forms.example.test/widget/booking/other"></iframe>',
                          '<a href="https://other.example.test/terms">Terms</a>'):
                changed = html.replace("Words of section 6.", f"Words of section 6.</h2><p id='words'>{extra}</p><h2>")
                self.assertFails(self.failures(changed, plan), "a second action competes")
            menu = "<body><nav><a href='#sign-up'>Home</a></nav>"
            self.assertFails(self.failures(html.replace("<body>", menu), plan), "carries a menu")

    def test_a6_a_link_to_the_main_action_a_place_on_the_page_and_the_law_do_not_compete(self):
        plan = self.plan()
        html = self.page(plan).replace(
            "<h2>Words of section 12.</h2>",
            f'<p id="letter">You can <a href="{PAY}">join me here</a> or read <a href="#letter">my letter</a> '
            "again.</p>")
        self.assertEqual(self.failures(html, plan), [])

    def test_a6_a_main_button_with_no_reassurance_line_fails(self):
        self.make_run(temperature="hot")
        plan = self.plan()
        html = self.page(plan)
        line = f"<p>{LINE}</p>"
        gone = "no approved reassurance line under it"
        self.assertFails(self.failures(html.replace(line, "", 1), plan), gone)
        self.assertFails(self.failures(html.replace(line, "<p>Cancel whenever you like.</p>", 1), plan), gone)
        self.assertFails(self.failures(html.replace(line, f"<p hidden>{LINE}</p>", 1), plan), gone)
        self.assertFails(self.failures(html.replace(line, line + line, 1), plan), "more than one")
        for button in plan["buttons"]:
            button["reassurance"] = "Cancel whenever you like."  # the plan file edited by hand
        self.write(cp.PLAN_FILE, plan)
        self.assertFails(self.failures(self.page(plan), plan), "not a sentence of the approved copy")

    def test_a6_each_section_holds_the_buttons_the_plan_gives_it(self):
        plan = self.plan()
        html = self.page(plan)
        second = self.button("Get step 2")
        self.assertFails(self.failures(html.replace(second, ""), plan), "section 2 has 0 main buttons")
        self.assertFails(self.failures(html.replace(second, f"<div hidden>{second}</div>"), plan),
                         "section 2 has 0 main buttons")
        self.assertFails(self.failures(html.replace(second, second * 2), plan), "section 2 has 2 main buttons")
        moved = html.replace("<h2>Words of section 7.</h2>", "<h2>Words of section 7.</h2>" + second)
        self.assertFails(self.failures(moved, plan), "section 7 has 1 main buttons")
        self.assertFails(self.failures(html.replace("<body>", "<body>" + second), plan), "before the first section")
        closing = f'<div data-block="closing-checkout-panel">{self.button("Get step 10")}</div>'
        self.assertEqual(self.failures(html.replace("<footer>", closing + "<footer>"), plan), [])

    def test_a6_the_first_phone_screen_holds_the_headline_and_a_button(self):
        self.make_run(temperature="hot")
        plan = self.plan()
        html = self.page(plan)
        for index, name in ((0, "headline"), (1, "button"), (-2, "offer strip")):
            for change in ({"top": 800, "bottom": 860}, {"left": -40}, {"right": 420}, {"text": "Hello"},
                           {"block": None}):
                shown = self.phone(plan)
                shown["items"][index].update(change)
                found = self.failures(html, plan, shown)
                if ("block" in change) == (name == "offer strip") or "top" in change:
                    self.assertFails(found, f"the first phone screen does not hold the {name}")
        only_sticky = self.phone(plan)
        only_sticky["items"][1].update(top=900, bottom=960)
        self.assertFails(self.failures(html, plan, only_sticky), "does not hold the button")
        self.assertFails(self.failures(html, plan, dict(self.phone(plan), width=1440)), "measured at 1440")

    def test_the_stay_on_screen_button_follows_the_plan(self):
        self.make_run(temperature="hot")
        plan = self.plan()
        shown = self.phone(plan)
        shown["items"][-1]["stays"] = False
        self.assertFails(self.failures(self.page(plan), plan, shown), "not there from the start")
        self.make_run()
        plan = self.plan()
        shown = self.phone(plan)
        shown["items"][2]["stays"] = True
        self.assertFails(self.failures(self.page(plan), plan, shown), "the plan has none")

    def test_two_button_treatments_fail(self):
        plan = self.plan()
        shown = self.phone(plan)
        shown["items"][2]["look"] = "navy"
        self.assertFails(self.failures(self.page(plan), plan, shown), "2 treatments")

    def test_the_form_asks_only_what_the_offer_needs_and_says_what_happens_next(self):
        self.make_run("opt_in", "long-form")
        plan = self.plan()
        html = self.page(plan)
        for field in ('<input name="company_size">', '<select name="budget"></select>', '<textarea id="why"></textarea>'):
            self.assertFails(self.failures(html.replace("<button>", field + "<button>"), plan),
                             "the offer does not need")
        for said in ("Submit", "Continue", ""):
            self.assertFails(self.failures(html.replace("Save my seat", said), plan), "not what happens next")

    def test_a_form_inside_an_embed_is_named_as_not_read(self):
        self.make_run("opt_in", "long-form")
        plan = self.plan()
        form = re.search(r"<form.*?</form>", self.page(plan)).group(0)

        def with_embed(form_id):
            embed = f'<div id="sign-up"><iframe src="https://forms.example.test/widget/form/{form_id}"></iframe></div>'
            return cc.check_page(self.run_dir, self.page(plan).replace(form, embed), self.phone(plan))
        failures, notes = with_embed(FORM)
        self.assertEqual(failures, [])
        self.assertIn("the form is an embed", notes[0])
        self.assertFails(with_embed("another-form")[0], "a form that is not the page's own")

    def test_the_page_with_the_popup_component_passes(self):
        spec = importlib.util.spec_from_file_location(
            "sl_interest_popup", cp.HERE.parent / "interest_popup" / "interest_popup.py")
        interest_popup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(interest_popup)
        self.make_run("opt_in", "long-form")
        plan = self.plan()
        html = self.page(plan)
        form = re.search(r"<form.*?</form>", html).group(0)
        popup = interest_popup.render_interest_popup({"submit_label": "Save my seat"})
        html = html.replace(form, popup).replace('href="#sign-up"', 'href="#" data-sl-popup-open="sl-interest"')
        self.assertEqual(self.failures(html, plan), [])
        self.assertFails(self.failures(html.replace("Save my seat", "Continue"), plan), "'Continue'")


class Command(RunCase):
    def browser(self, items, log):
        """A stand-in for Playwright that answers with `items`, or fails to start when it is None."""
        class Tab:
            def goto(self, url, **options):
                log["url"] = url

            def evaluate(self, script):
                return items if script == cc.PHONE_JS else True

        class Context:
            pages = [Tab()]

            def close(self):
                log["closed"] = True

        def launch(profile, **options):
            log.update(options, profile=profile)
            if items is None:
                raise RuntimeError("no browser here")
            return Context()
        chromium = types.SimpleNamespace(launch_persistent_context=launch)
        api = types.ModuleType("playwright.sync_api")
        api.sync_playwright = lambda: contextlib.nullcontext(types.SimpleNamespace(chromium=chromium))
        return mock.patch.dict(sys.modules, {"playwright": types.ModuleType("playwright"),
                                             "playwright.sync_api": api})

    def check(self, items, log=None):
        with self.browser(items, {} if log is None else log), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            return cc.main([str(self.run_dir)]), out.getvalue()

    def test_pass_fail_and_a_page_that_could_not_be_measured(self):
        plan, log = self.plan(), {}
        self.write("responsive-html/index.html", self.page(plan))
        code, out = self.check(self.phone(plan)["items"], log)
        self.assertEqual(code, 0, out)
        self.assertEqual((log["viewport"], log["headless"], log["closed"]),
                         ({"width": 390, "height": 844}, True, True))
        self.assertTrue(log["url"].endswith("/responsive-html/index.html"))
        self.assertFalse(Path(log["profile"]).exists())
        code, out = self.check([])
        self.assertEqual(code, 1)
        self.assertIn("FAIL: the first phone screen does not hold the headline", out)
        code, out = self.check(None)
        self.assertEqual(code, 2)
        self.assertIn("was not measured", out)
        self.assertNotIn("PASS", out)

    def test_a_missing_plan_or_page_never_passes_and_system_1_is_not_applicable(self):
        self.assertEqual(self.check([])[0], 2)
        self.write("responsive-html/index.html", "<p>Hello.</p>")
        self.assertEqual(self.check([])[0], 2)
        self.make_run(design_system=1)
        code, out = self.check([])
        self.assertEqual(code, 0)
        self.assertIn("not applicable", out)


NODE_PAGE = r"""
const make = (tag, text, box, style = {}, attrs = {}, parent = null) => ({
  nodeType: 1, tagName: tag.toUpperCase(), value: attrs.value, parentElement: parent, textContent: text,
  style: Object.assign({display: 'block', visibility: 'visible', opacity: '1', position: 'static',
                        backgroundColor: 'gold', color: 'navy', borderTopLeftRadius: '8px'}, style),
  getAttribute: name => (name in attrs ? attrs[name] : null),
  getBoundingClientRect: () => ({top: box[0], bottom: box[1], left: 20, right: 370}),
  matches: list => list.split(',').some(s => s === tag || (s.startsWith('[') && s.slice(1).split(/[=\]]/)[0] in attrs)),
  cloneNode() { return {textContent: text, querySelectorAll: () => []}; }});
const bar = make('div', '', [780, 844], {position: 'fixed'});
const faded = make('div', '', [0, 844], {opacity: '0'});
const all = [make('h1', 'Hello', [90, 150]), make('a', 'Go', [300, 360]),
  make('input', '', [400, 460], {}, {value: 'Send it'}), make('div', 'Chat', [500, 560], {}, {role: 'button'}),
  make('section', 'Strip', [600, 660], {}, {'data-block': 'offer-strip'}), make('a', 'Go', [790, 840], {}, {}, bar),
  make('a', 'Faded', [10, 60], {}, {}, faded), make('a', 'Gone', [10, 60], {display: 'none'}),
  make('a', 'Flat', [10, 10])];
globalThis.getComputedStyle = el => el.style;
globalThis.document = {querySelectorAll: list => all.filter(el => el.matches(list))};
console.log(JSON.stringify((SCRIPT)()));
"""


class PhoneScript(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "script not run: Node is not installed here")
    def test_it_reports_what_a_visitor_can_see(self):
        done = subprocess.run(["node", "-e", NODE_PAGE.replace("SCRIPT", cc.PHONE_JS)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        seen = [(i["tag"], i["text"], i["action"], i["stays"], i["block"]) for i in json.loads(done.stdout)]
        self.assertEqual(seen, [
            ("h1", "Hello", False, False, None), ("a", "Go", True, False, None),
            ("input", "Send it", True, False, None), ("div", "Chat", True, False, None),
            ("section", "Strip", False, False, "offer-strip"), ("a", "Go", True, True, None)])


class Rules(unittest.TestCase):
    def test_the_table_covers_every_page_kind_and_temperature_and_names_only_known_parts(self):
        table = cp.RULES["additions"]
        self.assertEqual(sorted(table), sorted(cp.page_kinds.kind_ids()))
        for kind, temperature in itertools.product(table, cp.RULES["temperatures"]):
            self.assertLessEqual(set(table[kind][temperature]), set(cp.RULES["part_blocks"]))

    def test_every_block_name_is_one_of_the_design_systems_own(self):
        ids = cp.HERE.parent / "blocks" / "BLOCK-IDS.json"
        if not ids.is_file():
            self.skipTest("the list of block ids (D01) is not in this tree yet")
        known = {block["id"] for block in cp.read_json(ids)["blocks"]}
        self.assertLessEqual({*cp.RULES["part_blocks"].values(), *cp.RULES["unnumbered_blocks"]}, known)

    def test_a_test_or_empty_address_is_told_from_a_real_one(self):
        for url in ("https://www.example.com/", "https://example.org/x", "https://shop.example.test/x",
                    "https://localhost/x", "https://127.0.0.1/x", "", "#", " / "):
            with self.subTest(url=url):
                self.assertTrue(cp.is_test_address(url))
        for url in ("https://link.convertandflow.com/preview/abc", "https://www.steadystudio.com/checkout",
                    "https://example.com.evil.net/x"):
            with self.subTest(url=url):
                self.assertFalse(cp.is_test_address(url))


if __name__ == "__main__":
    unittest.main()
