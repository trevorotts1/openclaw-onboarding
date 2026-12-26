"""F22FU3, F22FU4 and F22FU5: page.check compares a page with the landing page's plan, with the stored offer and with
the ad's brief only when that page is a landing page.

Real here: D08's conversion_plan.py and conversion_check.py, started as child processes, and F63's Quiz, which draws
the quiz page and asks for its check itself. The stand-ins are the browser (a package named playwright that reads the
headline and the buttons off the page's own code) and, as in the other F22 tests, the two measured checks and the look.
"""
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.journeys.quiz.module import Quiz  # noqa: E402

REPOSITORY = rig.SKILL_ROOT.parent
SKILL71 = REPOSITORY / "71-blackceo-signature-page"
PLANNER = REPOSITORY / "shared-utils/signature_launch/design/conversion/conversion_plan.py"
FORM, LINE = "frm-test-only-1", "No card needed today."
TERMS, PROOF, PROMISE = "Free to join; cancel any time.", "Over 2,000 students", "Words of section 1."
NOT_COMPARED = "It was not compared with the landing page's plan"

BROWSER = '''"""TEST-ONLY browser: none is started. The headline stands on the first screen, each button one screen further."""
import contextlib
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit


class Page:
    def goto(self, address, **_):
        self.html = Path(unquote(urlsplit(address).path)).read_text(encoding="utf-8")

    def evaluate(self, script):
        if "querySelectorAll" not in script:
            return True
        items, buttons = [], 0
        for tag, words in re.findall(r"(?s)<(h1|a|button)\\b[^>]*>(.*?)</\\1>", self.html):
            top = 90 if tag == "h1" else 300 + 900 * buttons
            buttons += tag != "h1"
            items.append({"tag": tag, "action": tag != "h1", "block": None, "text": re.sub("<[^>]*>", "", words),
                          "top": top, "bottom": top + 60, "left": 20, "right": 370, "stays": False, "look": "gold"})
        return items


class Browser:
    def __init__(self):
        self.chromium, self.pages = self, [Page()]

    def launch_persistent_context(self, *_, **__):
        return self

    def close(self):
        pass


@contextlib.contextmanager
def sync_playwright():
    yield Browser()
'''


class RealPlanHost(rig.ScriptedSkill71Host):
    """The rig's host, with the real comparison with the plan."""

    def __init__(self, folder, **more):
        super().__init__(folder, skills={71: str(SKILL71)}, **more)
        self.stand_ins = Path(folder) / "stand-ins"
        (self.stand_ins / "playwright").mkdir(parents=True)
        (self.stand_ins / "tmp").mkdir()
        (self.stand_ins / "playwright" / "__init__.py").write_text("", encoding="utf-8")
        (self.stand_ins / "playwright" / "sync_api.py").write_text(BROWSER, encoding="utf-8")

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        if Path(argv[1]).name != "conversion_check.py":
            return super()._child(argv, environment, folder, input_text, timeout_seconds)
        return stand_ins._real_child(argv, {**environment, "PYTHONPATH": str(self.stand_ins), "PYTHONDONTWRITEBYTECODE": "1",
                                            "TMPDIR": str(self.stand_ins / "tmp")}, folder, input_text, timeout_seconds)


class TestTheComparisonWithTheLandingPagesPlan(unittest.TestCase):
    def setUp(self):
        # No offer is stored and no ad's brief is kept until a test calls hold_an_offer_and_an_ad_brief (F22FU4).
        self.r = rig.Rig(self, host_class=RealPlanHost, seed=False, store_seed=False)
        self.r.store.put("destination", rig.destination_record())
        self.run_dir = Path(self.r.host.run_folder(rig.CLIENT, rig.RUN))
        self.landing = self.landing_page_and_its_plan()
        rig.seed_page(self, self.r.host, self.r.store, html=self.landing)

    def landing_page_and_its_plan(self):
        """What a run holds once its landing page is built: the brief, the copy, the real plan and the page's code."""
        spec = json.loads((SKILL71 / "references/copy-specs/long-form-v6.json").read_text(encoding="utf-8"))
        private, public = [], []
        for number in spec["sequence"]:
            words = [f"Words of section {number}."]
            private += [f"## Section {number}: Label", *words]
            if number in spec["cta_map"]["required_in_sections"]:
                private += [f"**[CTA BUTTON: Get step {number}]**", f"[CTA MICROCOPY: {LINE}]"]
                words += [f"Get step {number}", LINE]
            public += words
        for name, text in {
                "intake.json": json.dumps({"design_system": 2, "page_kind": "opt_in", "copy_version": "long-form",
                                           "traffic_temperature": "cold", "brand_file": "private/brand.json",
                                           "funnel_handoff": {"form": {"name": "Test form", "form_id": FORM}}}),
                "copy/internal-manuscript.md": "\n\n".join(private), "copy/public-copy.md": "\n\n".join(public),
                "copy/copy-manifest.json": json.dumps({"offer_name": "Evening class"})}.items():
            self.r.host.keep_file(rig.CLIENT, rig.RUN, name, text.encode("utf-8"))
        self.make_the_plan()
        plan = json.loads((self.run_dir / "conversion-plan.json").read_text(encoding="utf-8"))
        buttons = {button["section"]: button for button in plan["buttons"]}
        sections = []
        for number in plan["sections"]:
            words = "<{0}>Words of section {1}.</{0}>".format("h1" if number == "1" else "h2", number)
            if number in buttons:
                words += f'<a class="sl-cta" href="#sign-up">{buttons[number]["label"]}</a><p>{LINE}</p>'
            sections.append(f'<section data-section="{number}">{words}</section>')
        fields = "".join(f'<input name="{name}">' for name in plan["form"]["fields"])
        return ("<!doctype html><html><head><title>TEST-ONLY</title></head><body>" + "\n".join(sections)
                + f'<form id="sign-up" data-form="{FORM}">{fields}<button>Save my seat</button></form></body></html>')

    def make_the_plan(self):
        done = subprocess.run([sys.executable, str(PLANNER), str(self.run_dir)], capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)

    def check(self, page_key="solo", **inputs):
        command = rig.fresh_command("page.check")
        command["inputs"].update(page_key=page_key, **inputs)
        result = self.r.adapter.handle(command)
        records.check("result", result)
        self.assertEqual("done", result["state"], result["message"])
        return result

    def not_compared(self, result, because):
        self.assertEqual([], result["details"]["failing_lines"])
        self.assertTrue(result["details"]["passed"])
        self.assertIn(f"{NOT_COMPARED}, and the promise check left out the offer and the ad, "
                      f"because it is not the landing page: it is {because}.", result["message"])
        self.assertEqual([], self.r.called("conversion_check.py"))
        self.assertEqual(len(self.r.called("validate_page.py")), len(self.r.called("validate_design.py")))
        self.assertTrue(self.r.called("validate_page.py"))

    def compared_and_refused(self, result):
        self.assertFalse(result["details"]["passed"])
        self.assertTrue(any(line.startswith("conversion_check.py: FAIL:") for line in result["details"]["failing_lines"]),
                        result["details"]["failing_lines"])
        self.assertNotIn(NOT_COMPARED, result["message"])

    def build_the_real_quiz(self):
        """F63's own build: it stores the quiz page and offers it only when page.check passes it."""
        site = "https://www.steadystudio.com/"
        self.r.store.put("page_plan", records.new(
            "stored_record", client_id=rig.CLIENT, workspace_id=rig.WORKSPACE, location_id=rig.LOCATION, run_id=rig.RUN,
            kind="page_plan", record_id=f"{rig.RUN}:page-plan", revision=1, body={
                "promise_id": "promise-1", "offer_revision": 1, "visitor_temperature": "cold",
                "default_page": {"page_key": "main", "address": site},
                "audiences": [{"tag": tag, "name": name, "page_key": tag, "page_address": site + tag}
                              for tag, name in (("solo", "Solo founders"), ("creators", "Creators"))],
                "destination": {"approved_tags": ["solo", "creators"]}}))
        quiz = Quiz(self.r.store, host=self.r.host, skill71=self.r.adapter, now=self.r.clock)
        offered = quiz.build(rig.CLIENT, rig.RUN, binding_id="binding-a", brand={
            "palette": {"gold": "#AA8800", "navy": "#101828", "cream": "#FAF6ED"},
            "fonts": {"display": "Test Serif", "body": "Test Sans", "accent": "Test Script"}},
            questions=[{"question": "Which sounds most like you?", "options": [
                {"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]}])
        self.assertTrue(offered["body"]["offered"])

    def hold_an_offer_and_an_ad_brief(self):
        """What a real run holds as well: the stored offer, and the brief of the ad that leads to the landing page."""
        self.r.store.put("offer", rig.offer_record(terms=TERMS, extra_facts=[
            {"name": "proof", "value": PROOF, "source": "https://www.example.com/class", "state": "confirmed"}]))
        brief = {**tables.examples()["shapes"]["ad_match_brief"], "promise": PROMISE}
        intake = json.loads((self.run_dir / "intake.json").read_text(encoding="utf-8"))
        self.r.host.keep_file(rig.CLIENT, rig.RUN, "intake.json", json.dumps({**intake, "ad_match": brief}).encode("utf-8"))
        self.make_the_plan()  # the plan carries the ad's promise
        return brief

    # ---- F22FU3-A1 ------------------------------------------------------------------------------------

    def test_a1_the_real_quiz_page_in_a_run_with_a_landing_page_is_offered(self):
        self.build_the_real_quiz()
        for look_only in (True, False):  # F25 and F39 check a stored quiz without look_only
            self.not_compared(self.check("quiz-page", look_only=look_only), "a quiz")

    def test_a1_a_landing_page_is_compared_in_both_versions_with_and_without_look_only(self):
        broken = self.landing.replace(LINE, "Something nobody approved.", 1)
        rig.seed_page(self, self.r.host, self.r.store, html=broken, revision=2)
        for revision, html in ((1, self.landing), (2, broken)):
            rig.seed_page(self, self.r.host, self.r.store, html=html, version="B", revision=revision)
        for version in ("A", "B"):
            for look_only in (True, False):
                with self.subTest(version=version, look_only=look_only):
                    follows = self.check(version=version, look_only=look_only)
                    self.assertEqual(("The page passed the checks.", []),
                                     (follows["message"], follows["details"]["failing_lines"]))
                    self.compared_and_refused(self.check(version=version, look_only=look_only, revision=2))
        self.assertEqual(8, len(self.r.called("conversion_check.py")))

    # ---- F22FU3-A2 ------------------------------------------------------------------------------------

    def step_page(self, page_key, page_kind, design_record=None,
                  html='<h1>Thank you.</h1><a class="sl-cta" href="#next">Go on</a>'):
        """A step page as F23 stores it (ufa/adapters/skill49/adapter.py): no design record of Skill 71's, unless one is given."""
        host = self.r.host
        html_file = host.keep_file(rig.CLIENT, rig.RUN, f"{page_key}/A/r1.html", html.encode("utf-8"))
        paste_file = host.keep_file(rig.CLIENT, rig.RUN, f"{page_key}/A/r1-paste.html", html.encode("utf-8"))
        pictures = [{"view": "phone", "file": host.keep_file(rig.CLIENT, rig.RUN, f"{page_key}/A/r1-390.png", rig.PNG_390)},
                    {"view": "desktop", "file": host.keep_file(rig.CLIENT, rig.RUN, f"{page_key}/A/r1-1440.png", rig.PNG_1440)}]
        look_raw = records.canonical(rig.look_doc("passed")).encode("utf-8")
        look = records.check_shape("look_receipt", {
            "status": "passed", "round": 1, "average": 8.8, "failing_lines": [], "automatic_fails": [],
            "file": host.keep_file(rig.CLIENT, rig.RUN, f"{page_key}/A/r1-look.json", look_raw),
            "sha256": hashlib.sha256(look_raw).hexdigest()})
        body = rig.page_body(html_file, paste_file, pictures, design_record, look,
                             page_key=page_key, page_kind=page_kind, design_system=1)
        self.r.store.put("page_revision", records.new(
            "stored_record", client_id=rig.CLIENT, workspace_id=rig.WORKSPACE, location_id=rig.LOCATION, run_id=rig.RUN,
            kind="page_revision", record_id=f"{rig.RUN}:{page_key}:A", revision=1, body=body))

    def page_set(self, revision, *page_keys):
        self.r.store.put("page_set", records.new(
            "stored_record", client_id=rig.CLIENT, workspace_id=rig.WORKSPACE, location_id=rig.LOCATION, run_id=rig.RUN,
            kind="page_set", record_id=f"{rig.RUN}:class", revision=revision,
            body={"set_key": "class", "steps": [{"page_key": key, "revision": 1} for key in page_keys]}))

    def test_a2_a_step_page_is_told_by_the_kind_and_the_set_stored_for_it(self):
        for page_kind, because in (("checkout", "a checkout page"), ("upsell", "an upsell page"),
                                   ("downsell", "a downsell page"), ("thank_you", "a thank-you page")):
            with self.subTest(page_kind):
                self.step_page(f"class-{page_kind}", page_kind)
                self.not_compared(self.check(f"class-{page_kind}", look_only=False), because)
        self.step_page("class-main", "sales")  # the first step of a set is stored as a sales page
        self.page_set(1, "class-main", "class-thanks")
        self.not_compared(self.check("class-main"), "a step page of a set")
        self.page_set(2)  # a later build of the set stopped before its first page
        self.not_compared(self.check("class-main"), "a step page of a set")

    def test_a2_when_the_records_do_not_tell_it_the_comparison_runs(self):
        self.step_page("no-set-names-it", "sales")
        self.step_page("class-main", "sales", design_record=rig.seed_page(
            self, self.r.host, self.r.store, page_key="any")["body"]["design_record"])  # Skill 71 built this one
        self.page_set(1, "class-main")
        for page_key in ("no-set-names-it", "class-main"):
            for look_only in (True, False):
                with self.subTest(page_key=page_key, look_only=look_only):
                    self.compared_and_refused(self.check(page_key, look_only=look_only))

    # ---- F22FU4 ---------------------------------------------------------------------------------------

    def test_fu4_the_real_quiz_page_in_a_run_that_holds_an_offer_is_offered(self):
        self.hold_an_offer_and_an_ad_brief()
        self.build_the_real_quiz()
        for look_only in (True, False):
            self.not_compared(self.check("quiz-page", look_only=look_only), "a quiz")

    def test_fu4_a_step_page_in_a_run_that_holds_an_offer_is_not_refused_for_the_offers_words(self):
        self.step_page("class-upsell", "upsell", html=(REPOSITORY / "80-signature-upsell/components/pages/upsell1/default.html")
                       .read_text(encoding="utf-8"))  # the upsell page Skill 80 ships
        before = self.check("class-upsell")["details"]
        self.hold_an_offer_and_an_ad_brief()
        after = self.check("class-upsell")["details"]
        self.assertEqual((before["passed"], before["failing_lines"]), (after["passed"], after["failing_lines"]))
        self.step_page("class-main", "sales")
        self.step_page("class-thanks", "thank_you")
        self.page_set(1, "class-main", "class-thanks")
        self.not_compared(self.check("class-main"), "a step page of a set")
        self.not_compared(self.check("class-thanks", look_only=False), "a thank-you page")

    def test_fu4_a_landing_page_is_still_compared_with_the_offer_and_the_brief(self):
        brief = self.hold_an_offer_and_an_ad_brief()
        picture = brief["image"]["address"]
        page = self.landing.replace('<form id="sign-up"', f'<p>{TERMS}</p>\n<p>{PROOF}</p>\n<img src="{picture}" alt="Class">\n'
                                                          '<form id="sign-up"')
        rig.seed_page(self, self.r.host, self.r.store, html=page, revision=2)
        follows = self.check(revision=2)
        self.assertEqual(("The page passed the checks.", []), (follows["message"], follows["details"]["failing_lines"]))
        for revision, (words, line) in enumerate(((TERMS, "terms: the offer's terms"), (PROOF, "proof: the confirmed proof"),
                                                  (picture, "image: the ad's picture"), (PROMISE, "promise: the ad's promise")), 3):
            with self.subTest(line):
                rig.seed_page(self, self.r.host, self.r.store, html=page.replace(words, "Something else."), revision=revision)
                details = self.check(revision=revision)["details"]
                said = [each for each in details["failing_lines"] if not each.startswith("conversion_check.py:")]
                self.assertEqual((False, 1), (details["passed"], len(said)), details["failing_lines"])
                self.assertIn(line, said[0])

    # ---- F22FU5 ---------------------------------------------------------------------------------------

    def strip_page(self, page_key, proof_text):
        """A step page whose proof strip shows proof_text."""
        self.step_page(page_key, "upsell",
                       html=f'<h1>Thank you.</h1><a class="sl-cta" href="#next">Go on</a>\n'
                            f'<section data-block="proof-strip"><p>{proof_text}</p></section>')

    def test_fu5_a_step_page_whose_strip_shows_confirmed_proof_passes_as_it_did_before(self):
        self.hold_an_offer_and_an_ad_brief()
        self.strip_page("class-upsell", PROOF)
        for look_only in (True, False):
            with self.subTest(look_only=look_only):
                details = self.check("class-upsell", look_only=look_only)["details"]
                self.assertEqual((True, []), (details["passed"], details["failing_lines"]))

    def test_fu5_a_step_page_whose_strip_claims_unconfirmed_proof_is_refused_by_name(self):
        for name, extra_facts in (
                ("no proof fact held", []),
                ("a proof fact not confirmed", [{"name": "proof", "value": PROOF, "source": "https://www.example.com/class",
                                                  "state": "unconfirmed"}])):
            with self.subTest(name):
                self.setUp()
                self.hold_an_offer_and_an_ad_brief()
                replaced = rig.offer_record(terms=TERMS, extra_facts=extra_facts)
                replaced["revision"] = 2  # replaces the confirmed offer hold_an_offer_and_an_ad_brief stored
                self.r.store.put("offer", replaced)
                self.strip_page("class-upsell", PROOF)
                details = self.check("class-upsell")["details"]
                self.assertFalse(details["passed"])
                self.assertEqual(["proof: the page shows a proof strip with no supplied proof record"],
                                 details["failing_lines"])


if __name__ == "__main__":
    unittest.main()
