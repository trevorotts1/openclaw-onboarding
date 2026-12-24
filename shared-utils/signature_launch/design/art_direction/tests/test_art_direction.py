"""Deterministic tests for the art direction profiles (D02).

Every brand and every intake here is fictional and TEST-ONLY.
"""

import copy
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DESIGN = os.path.abspath(os.path.join(HERE, "..", ".."))
SKILL71 = os.path.abspath(os.path.join(DESIGN, "..", "..", "..", "71-blackceo-signature-page"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as handle:
        return json.load(handle)


art = _load("sl_art_direction", os.path.join(DESIGN, "art_direction", "art_direction.py"))
composition = _load("s71_composition", os.path.join(SKILL71, "scripts", "composition.py"))

DIRECTIONS = art.load_directions()
BY_ID = {d["id"]: d for d in DIRECTIONS}
ALPHA = _json(DESIGN, "tests", "fixtures", "brand_test_alpha.json")
BETA = _json(DESIGN, "tests", "fixtures", "brand_test_beta.json")
INCOMPLETE = _json(DESIGN, "tests", "fixtures", "brand_incomplete.json")
BRANDS = [ALPHA, BETA, INCOMPLETE,
          _json(SKILL71, "assets", "brand", "blackceo-brand.json"),
          _json(SKILL71, "assets", "brand", "client-brand.template.json")]
STYLES = [s["id"] for s in _json(SKILL71, "references", "design-styles.json")["styles"]]

# The CSS named colors, plus the everyday color words a brand sheet uses.
COLOR_NAMES = """aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue
blueviolet brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan
darkblue darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen
darkorange darkorchid darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey
darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite
forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink
indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral
lightcyan lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen
lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime limegreen linen magenta
maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue
mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin
navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen
paleturquoise palevioletred papayawhip peachpuff peru pink plum powderblue purple rebeccapurple red
rosybrown royalblue saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue
slategray slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet wheat white
whitesmoke yellow yellowgreen amber burgundy charcoal cream emerald mustard scarlet taupe""".split()
COLOR_RE = re.compile(r"#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\s*\(|\b(?:%s)\b"
                      % "|".join(COLOR_NAMES), re.I)


def brand(**changes):
    """The alpha fixture with its page design rules emptied, so only the test's own input speaks."""
    return dict(copy.deepcopy(ALPHA), page_design_rules=[], **changes)


def client(style="C", **answers):
    """intake.json merged over the answers file, the way README.md tells a caller to do it."""
    return {"schema": "client-intake-answers/v1", "run_id": "TEST-ONLY", "to_confirm": [],
            "design_style": style, "creative_direction": None,
            "answers": {key: {"value": value, "status": "provided", "source": "client"}
                        for key, value in answers.items()}}


def chosen(brand_file, intake):
    return art.choose(brand_file, intake)[0]["id"]


def strings(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)
    elif isinstance(node, str):
        yield node


class Directions(unittest.TestCase):
    """D02-A1 and D02-A4: the data."""

    def test_the_eight_directions_load_complete(self):
        self.assertEqual([d["name"] for d in DIRECTIONS], [
            "Editorial Luxe", "Bold Stage", "Warm Community", "Modern Authority", "Quiet Wellness",
            "Faith and Purpose", "Street Energy", "Heritage Classic"])
        self.assertEqual(len(BY_ID), 8)
        for d in DIRECTIONS:
            with self.subTest(d["id"]):
                for role in art.ROLES:
                    self.assertEqual(len(set(d["fonts"][role])), 2)
                self.assertIn(d["density"], ("airy", "balanced", "dense"))
                self.assertIn(d["motion"], ("none", "soft", "lively"))
                for field in ("feeling", "shape_language", "fits", "avoid", "look_words", "audience_words"):
                    self.assertTrue(d[field], field)

    def test_every_font_is_public_and_banned_by_no_fixture_brand(self):
        public = set(_json(DESIGN, "art_direction", "public-fonts.json")["families"])
        for d in DIRECTIONS:
            for font in sum(d["fonts"].values(), []):
                with self.subTest(direction=d["id"], font=font):
                    self.assertIn(font, public)
                    for b in BRANDS:
                        self.assertFalse(art.tokens.is_banned_font(b, font), b["brand_id"])

    def test_no_direction_contains_a_color(self):
        for sample in ("#C9A227", "#fff", "rgb(1, 2, 3)", "Navy", "a cream wash"):
            self.assertRegex(sample, COLOR_RE)
        for d in DIRECTIONS:
            for text in strings(d):
                self.assertNotRegex(text, COLOR_RE, d["id"])


class Fonts(unittest.TestCase):
    """D02-A2, and the derive-and-document rule."""

    def test_supplied_fonts_are_kept_under_every_direction(self):
        for b in (ALPHA, BETA):
            for d in DIRECTIONS:
                result = art.fonts_for(b, d)
                self.assertEqual(result["fonts"], b["fonts"])
                self.assertEqual(result["fonts_source"], "brand")

    def test_only_the_missing_roles_come_from_the_direction(self):
        for d in DIRECTIONS:
            result = art.fonts_for(INCOMPLETE, d)
            self.assertEqual(result["fonts"], {"display": d["fonts"]["display"][0],
                                               "body": "Incomplete Body Face",
                                               "accent": d["fonts"]["accent"][0]})
            self.assertEqual(result["fonts_source"], "derived")
            self.assertIn(d["name"], result["font_rationale"])
            self.assertIsNone(result["font_reviewer"])

    def test_a_brand_ban_moves_to_the_second_choice_then_to_none(self):
        d = BY_ID["editorial-luxe"]
        missing = {role: "CLIENT_MUST_SUPPLY" for role in art.ROLES}
        first, second = d["fonts"]["display"]
        self.assertEqual(art.fonts_for(brand(fonts=missing, banned_fonts=[first.upper()]), d)
                         ["fonts"]["display"], second)
        self.assertIsNone(art.fonts_for(brand(fonts=missing, banned_fonts=[first, second]), d)
                          ["fonts"]["display"])

    def test_nothing_is_derived_when_the_policy_does_not_allow_it(self):
        b = brand(fonts=dict(ALPHA["fonts"], display="CLIENT_MUST_SUPPLY"),
                  font_policy=BETA["font_policy"])
        self.assertEqual(art.fonts_for(b, DIRECTIONS[0])["fonts"],
                         dict(ALPHA["fonts"], display=None))

    def test_a_supplied_font_the_brand_bans_is_never_swapped_silently(self):
        b = brand(fonts=dict(ALPHA["fonts"], body="Inter"))
        result = art.fonts_for(b, DIRECTIONS[0])
        self.assertIsNone(result["fonts"]["body"])
        self.assertEqual(result["fonts_source"], "brand")

    def test_derived_fonts_still_need_the_existing_reviewer_approval(self):
        """Skill 71's own gate refuses the derived fonts until a reviewer is named."""
        b = brand(fonts={role: "CLIENT_MUST_SUPPLY" for role in art.ROLES})
        bible = dict(art.fonts_for(b, DIRECTIONS[0]), selection_mode="SECRET_SAUCE_ONLY")
        with tempfile.TemporaryDirectory() as run:
            os.mkdir(os.path.join(run, "visual-mockup"))

            def gate(document):
                for name, content in (("brand.json", b), ("intake.json", {"brand_file": "brand.json"}),
                                      (os.path.join("visual-mockup", "page-visual-bible.json"), document)):
                    with open(os.path.join(run, name), "w", encoding="utf-8") as handle:
                        json.dump(content, handle)
                return subprocess.run(
                    [sys.executable, os.path.join(SKILL71, "scripts", "validate_visual_direction.py"), run],
                    capture_output=True, text=True)

            refused = gate(bible)
            self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
            self.assertIn("font_reviewer", refused.stdout)
            self.assertEqual(len(refused.stdout.strip().splitlines()), 1, refused.stdout)
            approved = gate(dict(bible, font_reviewer="TEST-ONLY reviewer"))
            self.assertEqual(approved.returncode, 0, approved.stdout + approved.stderr)


class Choosing(unittest.TestCase):
    """D02-A3 and D02-A5: the chooser."""

    def test_same_inputs_same_direction_same_one_sentence_reason(self):
        intake = client("B", audience="Tired nurses close to burnout who cannot sleep")
        before = copy.deepcopy((ALPHA, intake))
        first = art.choose(ALPHA, intake)
        reordered = {key: intake[key] for key in reversed(list(intake))}
        self.assertEqual(first, art.choose(copy.deepcopy(ALPHA), reordered))
        self.assertEqual((ALPHA, intake), before)
        self.assertEqual(first[1], 'Quiet Wellness, because the audience and offer answers mention '
                                   '"burnout", "sleep" and it suits the client\'s style B.')

    def test_two_audiences_two_directions(self):
        offer = "A six-week online program"
        first = client("C", offer_description=offer, audience="Pastors who want a fuller church on Sunday")
        second = client("C", offer_description=offer, audience="Consultants who sell to corporate teams")
        self.assertEqual(chosen(ALPHA, first), "faith-and-purpose")
        self.assertEqual(chosen(ALPHA, second), "modern-authority")

    def test_each_source_beats_the_ones_after_it(self):
        rules = brand()
        rules["page_design_rules"] = ["Every page feels like a vintage letterpress card."]
        audience = {"audience": "Rappers and dancers with a hip-hop following"}
        # style alone, then the brand's rules, then the audience, then the look, then the fonts
        self.assertEqual(chosen(brand(), client("C")), "modern-authority")
        self.assertEqual(chosen(rules, client("C")), "heritage-classic")
        self.assertEqual(chosen(rules, client("C", **audience)), "street-energy")
        look = dict(client("C", **audience), creative_direction="Like an outside style: warm editorial magazine")
        self.assertEqual(chosen(rules, look), "editorial-luxe")
        self.assertEqual(chosen(rules, client("C", visual_direction="A calm spa", **audience)), "quiet-wellness")
        rules["fonts"] = {"display": "Bebas Neue", "body": "Barlow", "accent": "Oswald"}
        self.assertEqual(chosen(rules, client("C", **audience)), "bold-stage")

    def test_what_a_brand_rules_out_does_not_count_for_it(self):
        b = brand()
        b["page_design_rules"] = ["Never playful, cozy or warm. Timeless and stately."]
        self.assertEqual(chosen(b, client("C")), "heritage-classic")
        b["page_design_rules"] = ["Nothing vintage", "Sleek"]
        self.assertEqual(chosen(b, client("C")), "modern-authority")

    def test_a_default_or_an_open_proposal_is_not_the_client_speaking(self):
        intake = client("A", audience="Churches")
        for status in ("default_to_confirm", "suggested", "unknown"):
            intake["answers"]["audience"]["status"] = status
            self.assertEqual(art.choose(brand(), intake), art.choose(brand(), client("A")))

    def test_every_direction_lists_real_styles_and_treatments(self):
        for d in DIRECTIONS:
            with self.subTest(d["id"]):
                self.assertTrue(d["suits_styles"])
                self.assertEqual(len(set(d["suits_styles"])), len(d["suits_styles"]))
                self.assertLessEqual(set(d["suits_styles"]), set(STYLES))
                self.assertLessEqual(set(d["photo_treatments"]), set(composition.treatment_ids()))
                for style in d["suits_styles"]:
                    usable = set(d["photo_treatments"]) - set(composition.style_forbidden(style))
                    self.assertGreaterEqual(len(usable), 2, style)

    def test_the_client_style_always_holds(self):
        """Point every source at every direction: it is chosen when it suits the style, never otherwise."""
        for wanted in DIRECTIONS:
            fonts = {role: wanted["fonts"][role][0] for role in art.ROLES}
            for style in STYLES:
                with self.subTest(direction=wanted["id"], style=style):
                    b = brand(fonts=fonts)
                    b["page_design_rules"] = list(wanted["look_words"])
                    intake = dict(client(style, audience=wanted["audience_words"]),
                                  creative_direction=" ".join([wanted["name"]] + wanted["look_words"]))
                    got, reason = art.choose(b, intake)
                    self.assertIn(style, got["suits_styles"])
                    self.assertTrue(reason.startswith(got["name"] + ", because "))
                    self.assertTrue(reason.endswith("style %s." % style))
                    if style in wanted["suits_styles"]:
                        self.assertEqual(got["id"], wanted["id"])

    def test_the_audience_alone_reaches_every_direction(self):
        for wanted in DIRECTIONS:
            intake = client(wanted["suits_styles"][0], audience=wanted["audience_words"])
            self.assertEqual(chosen(brand(), intake), wanted["id"])

    def test_the_style_is_read_from_the_answers_file_too(self):
        intake = client(None, design_style="B", audience="Executives and investors")
        got, _ = art.choose(brand(), intake)
        self.assertIn("B", got["suits_styles"])

    def test_no_style_recorded_is_said_and_an_unknown_one_is_refused(self):
        self.assertTrue(art.choose(brand(), client(None))[1].endswith("no design style is recorded yet."))
        with self.assertRaisesRegex(ValueError, "'D'"):
            art.choose(brand(), client("D"))
        with self.assertRaises(TypeError):
            art.choose(None, client("A"))


if __name__ == "__main__":
    unittest.main()
