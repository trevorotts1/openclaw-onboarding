"""Version B of a design system 2 page (D15 rows A1 to A5).

Every company, word, picture and address here is fictional and TEST-ONLY. No test opens a
browser, calls a provider or reads a credential. The run folders come from the D13 fixture
(the real layout, block, conversion and assembly code)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import (APPROVED_B0, B0_CHANGES, B3_CLAIM, B4_LABEL, NUMBER, PROOF, REASON,  # noqa: E402
                     checks, idea_request, look_receipt, measured, request)

vb = support.vb
records = support.records


def body(page):
    """The page below its shared style block: markup, where a block must be drawn or not."""
    return page.split("<body>", 1)[-1] if "<body>" in page else page


def font_imports(page):
    """The @import url(...) lines at the start of the page's shared style block, in order."""
    style = page.split("<style>", 1)[1].split("</style>", 1)[0]
    return [line.strip() for line in style.splitlines() if line.strip().startswith("@import url(")]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = self.scratch_root()

    def scratch_root(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def fixture(self, name="run", **options):
        return support.Fixture(self.tmp / name, **options)


# ---- D15-A1 ---------------------------------------------------------------------------------------
class OneIdeaOnly(Base):
    def test_a1_two_ideas_are_refused_and_nothing_is_written(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        for request_doc in (
            {"ideas": ["B0", "B1"], "reason": REASON, "number_to_move": NUMBER},
            {"idea": "B0", "ideas": ["B1"], "reason": REASON, "number_to_move": NUMBER},
        ):
            with self.assertRaises(vb.VersionBError) as caught:
                vb.build_version_b(fixture.root, request_doc)
            self.assertIn("2 ideas", str(caught.exception))
        self.assertEqual(before, support.snapshot(fixture.root))

    def test_a1_no_idea_is_refused_and_nothing_is_written(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        for request_doc in ({"reason": REASON, "number_to_move": NUMBER},
                            {"ideas": [], "reason": REASON, "number_to_move": NUMBER},
                            {"idea": None, "reason": REASON, "number_to_move": NUMBER},
                            {"ideas": "B0", "reason": REASON, "number_to_move": NUMBER},
                            request("B9"), request("second angle")):
            with self.assertRaises(vb.VersionBError):
                vb.build_version_b(fixture.root, request_doc)
        self.assertEqual(before, support.snapshot(fixture.root))

    def test_a1_the_builder_has_its_alias(self):
        self.assertIs(vb.build, vb.build_version_b)


# ---- D13FU2: the Version B page loads the same fonts as Version A ---------------------------------
class FontImportsCarriedToVersionB(Base):
    def test_d13fu2_a6_the_version_b_page_carries_the_same_import_lines_as_version_a(self):
        fixture = self.fixture()
        fixture.build_and_write()
        a_page = (fixture.root / "responsive-html" / "index.html").read_text(encoding="utf-8")
        a_imports = font_imports(a_page)
        self.assertEqual(3, len(a_imports))
        vb.build_version_b(fixture.root, idea_request("B1", fixture))
        b_page = (fixture.root / "responsive-html" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(a_imports, font_imports(b_page))


# ---- D13FU3: the Version B page carries the same font variables as Version A ----------------------
def font_variables(page):
    style = page.split("<style>", 1)[1].split("</style>", 1)[0]
    return sorted(line.strip() for line in style.splitlines() if line.strip().startswith("--sl-font-"))

class FontVariablesCarriedToVersionB(Base):
    def test_d13fu3_a3_the_version_b_page_carries_the_same_font_variables_as_version_a(self):
        fixture = self.fixture()
        fixture.build_and_write()
        a_vars = font_variables((fixture.root / "responsive-html" / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(['--sl-font-accent: "Fixture Script", "DM Sans", "Trebuchet MS", sans-serif;',
                          '--sl-font-body: "Fixture Sans", "Public Sans", Verdana, sans-serif;',
                          '--sl-font-display: "Fixture Serif", Fraunces, Georgia, "Times New Roman", serif;'],
                         a_vars)
        vb.build_version_b(fixture.root, idea_request("B1", fixture))
        b_page = (fixture.root / "responsive-html" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(a_vars, font_variables(b_page))

# ---- D15-A3 ---------------------------------------------------------------------------------------
class RecordShape(Base):
    def test_a3_the_request_needs_reason_and_number_to_move(self):
        fixture = self.fixture()
        for request_doc in (
            {"idea": "B1", "number_to_move": NUMBER},
            {"idea": "B1", "reason": REASON},
            {"idea": "B1", "reason": "", "number_to_move": NUMBER},
            {"idea": "B1", "reason": "First sentence. Second sentence.", "number_to_move": NUMBER},
            {"idea": "B1", "reason": REASON, "number_to_move": "not a plain id!"},
        ):
            with self.assertRaises(vb.VersionBError):
                vb.build_version_b(fixture.root, request_doc)

    def test_a3_every_field_of_the_record_is_required(self):
        valid = {"idea": "B0", "reason": REASON, "number_to_move": NUMBER,
                 "unchanged": ["the look", "the layout"], "file": "version-b.json",
                 "sha256": "0" * 64}
        self.assertEqual(valid, vb.check_record(dict(valid)))
        for field in ("idea", "reason", "number_to_move", "unchanged", "file", "sha256"):
            broken = {key: value for key, value in valid.items() if key != field}
            with self.assertRaises(vb.VersionBError) as caught:
                vb.check_record(broken)
            self.assertIn("missing", str(caught.exception))
        for broken in (dict(valid, idea="B9"), dict(valid, unchanged=[]),
                       dict(valid, sha256="short"), dict(valid, reason="Two sentences. Not one."),
                       dict(valid, number_to_move="bad id!")):
            with self.assertRaises(vb.VersionBError):
                vb.check_record(broken)

    def test_a3_the_builder_writes_a_checked_record_naming_idea_reason_number_and_unchanged(self):
        fixture = self.fixture()
        result = vb.build_version_b(fixture.root, request("B1"))
        record = result["version_b"]
        records.check_shape("version_b_record", record)
        self.assertEqual(("B1", REASON, NUMBER), (record["idea"], record["reason"], record["number_to_move"]))
        self.assertIsInstance(record["unchanged"], list)
        self.assertTrue(record["unchanged"])
        self.assertEqual("version-b.json", record["file"])
        path = fixture.root / "version-b.json"
        raw = path.read_bytes()
        self.assertEqual(record["sha256"], vb._sha256(raw))
        body = json.loads(raw.decode("utf-8"))
        self.assertEqual({"idea", "reason", "number_to_move", "unchanged"}, set(body))
        self.assertEqual({key: record[key] for key in body}, body)
        self.assertTrue((fixture.root / "version-b-diff.json").is_file())


# ---- D15-A2 ---------------------------------------------------------------------------------------
class DiffShowsOnlyTheNamedPart(Base):
    def assert_built_only(self, idea, **fixture_options):
        fixture = self.fixture("run-" + idea, **fixture_options)
        result = vb.build_version_b(fixture.root, idea_request(idea, fixture))
        diff = result["diff"]
        self.assertEqual(idea, diff["idea"])
        self.assertTrue(diff["only_named_idea"])
        self.assertTrue(diff["changed"])
        self.assertEqual(diff, json.loads((fixture.root / "version-b-diff.json").read_text(encoding="utf-8")))
        for key in diff["changed"]:
            if idea == "B0":
                self.assertTrue(key.startswith(("copy:1:", "copy:5:")) or key == "parts:closing:headline", key)
            elif idea == "B1":
                self.assertIn(key, ("layout:1:block", "layout:1:ground", "layout:1:treatment"))
            elif idea == "B2":
                self.assertTrue(key.startswith("pictures:1:") or key.startswith("image_map:"), key)
            elif idea == "B3":
                self.assertEqual("copy:1:headline", key)
            elif idea == "B4":
                self.assertTrue(key.startswith(("cta:", "plan:button:")), key)
            elif idea == "B5":
                self.assertEqual("plan:offer_strip", key)
            elif idea == "B6":
                self.assertEqual("plan:sticky_button", key)
            elif idea == "B7":
                self.assertTrue(key.startswith(("layout:", "pictures:")), key)
            elif idea == "B8":
                self.assertIn(key, ("plan:proof_strip", "plan:proof_strip_reason"))
        return fixture, result

    def test_a2_every_idea_builds_and_differs_only_in_its_named_part(self):
        for idea in vb.IDEA_ORDER:
            with self.subTest(idea=idea):
                fixture, result = self.assert_built_only(idea)
                self.assertTrue(result["files"])
                for rel in ("responsive-html/index.html", "responsive-html/page.txt",
                            "responsive-html/paste-ready.html", "responsive-html/design-record.json",
                            "final-mockups/mockup.html", "version-b.json", "version-b-diff.json"):
                    self.assertTrue((fixture.root / rel).is_file(), rel)
                self.assertEqual((fixture.root / "responsive-html/page.txt").read_bytes(),
                                 (fixture.root / "responsive-html/paste-ready.html").read_bytes())

    def test_a2_b0_sneaking_another_section_is_refused(self):
        fixture = self.fixture()
        changes = json.loads(json.dumps(B0_CHANGES))
        changes["copy"]["2"] = {"headline": APPROVED_B0[0]}
        before = support.snapshot(fixture.root)
        with self.assertRaises(vb.VersionBError) as caught:
            vb.build_version_b(fixture.root, request(
                "B0", approved_copy=list(APPROVED_B0), changes=changes))
        self.assertIn("section 2", str(caught.exception))
        self.assertEqual(before, support.snapshot(fixture.root))

    def test_a2_b3_and_b4_do_not_accept_another_ideas_change(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        with self.assertRaises(vb.VersionBError):
            vb.build_version_b(fixture.root, request("B3", approved_copy=[B3_CLAIM], claim=B3_CLAIM,
                                                     changes={"copy": {"2": {"headline": "Other."}}}))
        with self.assertRaises(vb.VersionBError):
            vb.build_version_b(fixture.root, request("B4", approved_copy=[B4_LABEL], button_label=B4_LABEL,
                                                     changes={"layout": "cover-story"}))
        self.assertEqual(before, support.snapshot(fixture.root))

    def test_a2_b1_needs_a_different_hero_section_with_the_same_words_and_picture(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        current = fixture.rows[0]["block"]
        with self.assertRaises(vb.VersionBError):
            vb.build_version_b(fixture.root, request("B1", hero_block=current))
        with self.assertRaises(vb.VersionBError):
            vb.build_version_b(fixture.root, request("B1", hero_block="pain-split"))
        self.assertEqual(before, support.snapshot(fixture.root))
        built = vb.build_version_b(fixture.root, request("B1", hero_block="hero-type-led"))
        self.assertTrue(set(built["diff"]["changed"]) <= {"layout:1:block", "layout:1:ground", "layout:1:treatment"})
        self.assertIn("layout:1:block", built["diff"]["changed"])
        self.assertIn("layout:1:treatment", built["diff"]["changed"])
        page = body((fixture.root / "responsive-html/index.html").read_text(encoding="utf-8"))
        self.assertIn('data-block="hero-type-led"', page)
        self.assertIn(fixture.copy_map["1"]["headline"], page)
        self.assertIn(fixture.manifest["pictures"]["1"]["photo"], (fixture.root / "copy/copy-manifest.json").read_text(encoding="utf-8"))

    def test_a2_b7_chooses_or_takes_another_layout_and_refuses_the_same_one(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        with self.assertRaises(vb.VersionBError):
            vb.build_version_b(fixture.root, request("B7", layout=fixture.layout["id"]))
        with self.assertRaises(vb.VersionBError):
            vb.build_version_b(fixture.root, request("B7", layout="not-a-layout"))
        self.assertEqual(before, support.snapshot(fixture.root))
        built = vb.build_version_b(fixture.root, request("B7", layout="cover-story"))
        self.assertEqual("cover-story", built["design_record"]["layout"])
        self.assertIn("layout:id", built["diff"]["changed"])
        self.assertTrue(any(key.startswith("pictures:") for key in built["diff"]["changed"]))
        page = body((fixture.root / "responsive-html/index.html").read_text(encoding="utf-8"))
        self.assertIn('data-block="hero-bright-photo"', page)

    def test_a2_page_parts_reports_one_changed_part(self):
        fixture = self.fixture()
        manifest = json.loads(json.dumps(fixture.manifest))
        manifest["copy"]["1"]["headline"] = "A new approved claim."
        before = vb.page_parts(fixture.manifest, fixture.plan, json.loads(
            (fixture.root / "image-map-upload/image-map.json").read_text(encoding="utf-8")),
            fixture.layout, "standard")
        after = vb.page_parts(manifest, fixture.plan, json.loads(
            (fixture.root / "image-map-upload/image-map.json").read_text(encoding="utf-8")),
            fixture.layout, "standard")
        self.assertEqual(["copy:1:headline"], vb._changed_keys(before, after))


# ---- D15-A4 ---------------------------------------------------------------------------------------
class ApprovedCopyAndPaidPicture(Base):
    def test_a4_unapproved_words_are_refused_for_every_idea_that_adds_words(self):
        cases = [
            ("B0", request("B0", changes={"form_headline": "Words nobody approved."})),
            ("B0", request("B0", approved_copy=list(APPROVED_B0), changes={
                "copy": {"1": {"headline": "Words nobody approved."}}})),
            ("B3", request("B3", claim="Words nobody approved.")),
            ("B4", request("B4", button_label="Words nobody approved.")),
            ("B5", request("B5", offer_lines=["Words nobody approved."])),
        ]
        for idea, request_doc in cases:
            with self.subTest(idea=idea, request=request_doc):
                fixture = self.fixture("run-%s-%d" % (idea, id(request_doc)))
                before = support.snapshot(fixture.root)
                with self.assertRaises(vb.VersionBError) as caught:
                    vb.build_version_b(fixture.root, request_doc)
                self.assertIn("not in approved copy", str(caught.exception))
                self.assertEqual(before, support.snapshot(fixture.root))

    def test_a4_b2_makes_no_paid_picture_without_the_recorded_approval(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        for request_doc in (request("B2"),
                            request("B2", picture_approval_id=""),
                            request("B2", allow_paid=False, picture_approval_id="approval-1")):
            with self.assertRaises(vb.VersionBError):
                vb.build_version_b(fixture.root, request_doc)
        self.assertEqual(before, support.snapshot(fixture.root))

    def test_a4_b2_with_the_approval_and_a_new_picture_entry_builds_and_records_it(self):
        fixture = self.fixture()
        entry = fixture.entry("IMG-900", "1", "photo")
        result = vb.build_version_b(fixture.root, request(
            "B2", picture_approval_id="approval-1", picture_entry=entry))
        diff = result["diff"]
        self.assertEqual("approval-1", diff["paid_picture_approval"])
        self.assertEqual("IMG-900", diff["new_picture"])
        self.assertIn("pictures:1:photo", diff["changed"])
        self.assertIn("image_map:IMG-900", diff["changed"])
        page = (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")
        self.assertIn(entry["ghl_media_url"], page)
        self.assertEqual(entry, json.loads((fixture.root / "image-map-upload/image-map.json").read_text(
            encoding="utf-8"))["images"][-1])
        self.assertEqual("IMG-900", json.loads((fixture.root / "copy/copy-manifest.json").read_text(
            encoding="utf-8"))["pictures"]["1"]["photo"])

    def test_a4_a_picture_approval_record_that_is_not_an_owner_yes_is_refused(self):
        fixture = self.fixture()
        pending = support.contract_tests.shape("approval", status="pending",
                                               decided_by=None, decided_at=None)
        with self.assertRaises(vb.VersionBError):
            vb.build_version_b(fixture.root, request(
                "B2", picture_approval_id="approval-1", picture_approval=pending))

    def test_a4_b8_needs_real_proof_with_sources_and_the_launch_allowing_it(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        unsubstantiated = {"testimonials": [{"quote": "A quote with no source.", "attribution": "Nobody"}]}
        for request_doc in (request("B8", proof=PROOF),
                            request("B8", proof_allowed=True),
                            request("B8", proof_allowed=True, proof=unsubstantiated),
                            request("B8", proof_allowed=True, proof=PROOF, after_section="99")):
            with self.assertRaises(vb.VersionBError):
                vb.build_version_b(fixture.root, request_doc)
        self.assertEqual(before, support.snapshot(fixture.root))
        built = vb.build_version_b(fixture.root, request("B8", proof_allowed=True, proof=PROOF))
        self.assertIn("plan:proof_strip", built["diff"]["changed"])
        page = body((fixture.root / "responsive-html/index.html").read_text(encoding="utf-8"))
        self.assertIn('data-block="proof-strip"', page)
        self.assertIn("I kept my Fridays.", page)
        self.assertNotIn("Nobody can back this one up.", page)


# ---- idea details ---------------------------------------------------------------------------------
class IdeaDetails(Base):
    def test_b0_changes_the_hero_the_statement_band_and_the_form_headline(self):
        fixture = self.fixture()
        built = vb.build_version_b(fixture.root, idea_request("B0", fixture))
        self.assertEqual(["copy:1:headline", "copy:1:support", "copy:5:body", "copy:5:headline",
                          "parts:closing:headline"], built["diff"]["changed"])
        page = (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")
        for new in APPROVED_B0:
            self.assertIn(new, page)
        self.assertNotIn(fixture.copy_map["1"]["headline"], page)
        plan = json.loads((fixture.root / "conversion-plan.json").read_text(encoding="utf-8"))
        phone = support.d13.phone_for(plan, APPROVED_B0[0])
        failures, _notes = support.d13.conversion_check.check_page(fixture.root, page, phone)
        self.assertEqual([], failures)

    def test_b3_changes_only_the_opening_claim(self):
        fixture = self.fixture()
        built = vb.build_version_b(fixture.root, request("B3", approved_copy=[B3_CLAIM], claim=B3_CLAIM))
        self.assertEqual(["copy:1:headline"], built["diff"]["changed"])
        page = (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")
        self.assertIn(B3_CLAIM, page)
        self.assertNotIn(fixture.copy_map["1"]["headline"], page)

    def test_b4_changes_the_button_words_and_the_planned_label(self):
        fixture = self.fixture()
        built = vb.build_version_b(fixture.root, request("B4", approved_copy=[B4_LABEL], button_label=B4_LABEL))
        self.assertTrue(any(key.startswith("plan:button:") for key in built["diff"]["changed"]))
        page = (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")
        self.assertIn(B4_LABEL, page)
        self.assertNotIn("Begin step 1", page)
        plan = json.loads((fixture.root / "conversion-plan.json").read_text(encoding="utf-8"))
        self.assertEqual({B4_LABEL}, {button["label"] for button in plan["buttons"]})
        phone = support.d13.phone_for(plan, fixture.copy_map["1"]["headline"])
        failures, _notes = support.d13.conversion_check.check_page(fixture.root, page, phone)
        self.assertEqual([], failures)

    def test_b5_turns_the_offer_strip_on_and_off(self):
        fixture = self.fixture("on")
        built = vb.build_version_b(fixture.root, request("B5", offer_lines=["One last invitation to own your week."]))
        self.assertEqual(["plan:offer_strip"], built["diff"]["changed"])
        page = body((fixture.root / "responsive-html/index.html").read_text(encoding="utf-8"))
        self.assertIn('data-block="offer-strip"', page)
        full = (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")
        plan = json.loads((fixture.root / "conversion-plan.json").read_text(encoding="utf-8"))
        phone = support.d13.phone_for(plan, fixture.copy_map["1"]["headline"], offer_strip=True)
        failures, _notes = support.d13.conversion_check.check_page(fixture.root, full, phone)
        self.assertEqual([], failures)

        off = self.fixture("off", temperature="warm")
        self.assertTrue(off.plan.get("offer_strip"))
        built = vb.build_version_b(off.root, request("B5"))
        self.assertEqual(["plan:offer_strip"], built["diff"]["changed"])
        self.assertIsNone(json.loads((off.root / "conversion-plan.json").read_text(encoding="utf-8"))["offer_strip"])
        self.assertNotIn('data-block="offer-strip"',
                         body((off.root / "responsive-html/index.html").read_text(encoding="utf-8")))

    def test_b6_turns_the_stay_on_screen_button_on_and_off(self):
        fixture = self.fixture("on")
        built = vb.build_version_b(fixture.root, request("B6"))
        self.assertEqual(["plan:sticky_button"], built["diff"]["changed"])
        self.assertIn('data-block="sticky-phone-button"',
                      body((fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")))
        off = self.fixture("off", temperature="hot")
        self.assertTrue(off.plan.get("sticky_button"))
        built = vb.build_version_b(off.root, request("B6"))
        self.assertEqual(["plan:sticky_button"], built["diff"]["changed"])
        self.assertIsNone(json.loads((off.root / "conversion-plan.json").read_text(encoding="utf-8"))["sticky_button"])
        self.assertNotIn('class="sl-opening-sticky"',
                         (off.root / "responsive-html/index.html").read_text(encoding="utf-8"))

    def test_b8_adds_a_proof_strip_only_with_sourced_proof(self):
        fixture = self.fixture()
        built = vb.build_version_b(fixture.root, request("B8", proof_allowed=True, proof=PROOF))
        self.assertEqual(["plan:proof_strip", "plan:proof_strip_reason"], built["diff"]["changed"])
        plan = json.loads((fixture.root / "conversion-plan.json").read_text(encoding="utf-8"))
        self.assertEqual({"after_section": "10", "proof": {"testimonials": [PROOF["testimonials"][0]],
                                                           "credentials": [], "counts": []}},
                         plan["proof_strip"])


# ---- D14FU2: version A without a design record uses intake.json's last_layout ---------------------
class VersionALastLayout(Base):
    def second_page(self):
        first = self.fixture("first")
        last = first.layout["id"]
        following = support.d13.assemble.recipes.choose(first.brand, first.intake, first.direction,
                                                         last_layout=last)[0]
        fixture = self.fixture("second", layout_id=following["id"])
        fixture.write("intake.json", dict(fixture.intake, last_layout=last,
                                          brand_owner=fixture.brand["brand_id"]))
        return fixture, last, following["id"]

    def test_d14fu2_a2_version_a_with_no_design_record_uses_the_last_layout_the_page_build_uses(self):
        fixture, last, following = self.second_page()
        self.assertFalse((fixture.root / "responsive-html" / "design-record.json").exists())
        expected = vb.ASSEMBLE.assemble(fixture.root)["design_record"]["layout"]
        self.assertEqual(expected, following)
        self.assertNotEqual(expected, last)
        built = vb.build_version_b(fixture.root, request("B3", approved_copy=[B3_CLAIM], claim=B3_CLAIM))
        self.assertEqual(built["design_record"]["layout"], expected)


# ---- D15-A5 ---------------------------------------------------------------------------------------
class SameChecksAndSameLook(Base):
    def test_a5_both_versions_must_pass_the_same_measured_checks_and_look(self):
        passed = vb.offer_gate(checks()["a"], checks()["b"])
        self.assertTrue(passed["offered"], passed)
        failed_measured = measured(passed=False, failures=["contrast: hero: 2 to 1, needs 4.5 to 1"])
        failed_look = look_receipt(status="failed", average=7.9,
                                   failing_lines=["line 4 is 7: contrast on the hero"])
        cases = [
            (checks(b_measured=failed_measured), "version B"),
            (checks(b_measured=measured(not_measured="Playwright is not installed")), "version B"),
            (checks(a_measured=failed_measured), "version A"),
            (checks(b_look=failed_look), "version B"),
            (checks(a_look=failed_look), "version A"),
            (checks(b_look={"status": "passed", "average": 8.4, "round": 1, "failing_lines": [],
                            "automatic_fails": [], "file": "runs/run-a/look.json",
                            "sha256": "0" * 64}), "version B"),
            ({"a": checks()["a"]}, "version B"),
            ({"b": checks()["b"]}, "version A"),
        ]
        for pair, who in cases:
            with self.subTest(pair=pair):
                answer = vb.offer_gate(pair.get("a"), pair.get("b"))
                self.assertFalse(answer["offered"])
                self.assertTrue(any(who in reason for reason in answer["reasons"]), answer["reasons"])

    def test_a5_a_built_pair_is_offered_only_when_every_check_passed(self):
        fixture = self.fixture("no-checks")
        built = vb.build_version_b(fixture.root, request("B1"))
        self.assertFalse(built["offered"])
        self.assertTrue(built["offer"]["reasons"])

        good = self.fixture("good")
        built = vb.build_version_b(good.root, request("B1", checks=checks()))
        self.assertTrue(built["offered"], built["offer"])
        self.assertEqual({"offered": True, "reasons": []}, built["offer"])

        bad = self.fixture("bad")
        failed = look_receipt(status="failed", average=7.9, failing_lines=["line 2 is 7: type"])
        built = vb.build_version_b(bad.root, request("B1", checks=checks(b_look=failed)))
        self.assertFalse(built["offered"])
        self.assertTrue(any("version B" in reason for reason in built["offer"]["reasons"]))

    def test_a5_a_d11_result_file_shape_is_read_the_same_way(self):
        result = {"schema": "skill71-look-result/v1", "status": "passed",
                  "averages": {"1": 8.7, "2": 8.8}, "counted": [1, 2],
                  "failing_lines": [], "automatic_fails": []}
        self.assertTrue(vb.offer_gate(checks()["a"], {"measured": measured(), "look": result})["offered"])
        failed = dict(result, status="failed", failing_lines=["line 4 is 7: contrast"])
        self.assertFalse(vb.offer_gate(checks()["a"], {"measured": measured(), "look": failed})["offered"])
        low = dict(result, averages={"1": 8.7, "2": 8.2})
        self.assertFalse(vb.offer_gate(checks()["a"], {"measured": measured(), "look": low})["offered"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
