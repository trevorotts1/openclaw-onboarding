"""Section library, close group (spec rows D06-A1 to D06-A7).

Every name, word and address here is fictional and TEST-ONLY. No test opens a browser."""

import copy
import importlib.util
import json
import os
import re
import unittest
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
CLOSE = os.path.dirname(HERE)
DESIGN = os.path.dirname(os.path.dirname(CLOSE))


def _load(name, *relpath):
    spec = importlib.util.spec_from_file_location(name, os.path.join(DESIGN, *relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read(*relpath):
    with open(os.path.join(DESIGN, *relpath), encoding="utf-8") as handle:
        return handle.read()


close = _load("sl_close", "blocks", "close", "close.py")
tokens = _load("sl_tokens_close", "tokens", "tokens.py")
BRANDS = [json.loads(_read("tests", "fixtures", "brand_test_%s.json" % name)) for name in ("alpha", "beta")]
CSS = re.sub(r"/\*.*?\*/", "", _read("blocks", "close", "close.css"), flags=re.S)
LETTERS = ["letter-bright-photo", "letter-dark-photo", "letter-portrait-break"]
CLOSINGS = ["closing-checkout-panel", "closing-registration-strip", "closing-levels-panel"]
PAY = "https://pay.example.test/steady-week"

SLOTS = close.image_slots.build_slots([
    {"id": "IMG-009", "ghl_media_url": "https://media.example.test/founder.png", "alt_text": "Test founder at a desk"},
    {"id": "IMG-010", "alt_text": "A picture that is not uploaded yet"}])
LETTER = {
    "message": ["Before you join me, here is why this is personal.", "I once came home without arriving."],
    "struggle": ["I nodded & smiled <at the wrong moments>.", "Later I could not recall a word."],
    "decision": ["I began to hand over decisions."],
    "reason": ["Steady Week Lab exists for people like us."],
    "invite": ["Join me in the live lab."],
    "close": ["You built this.", "Now be there for it."],
    "signature": ["With respect,", "Test Founder"]}
PROOF = {
    "testimonials": [{"quote": "I kept my Fridays.", "attribution": "Test Person", "source_ref": "proof/1.txt"}],
    "counts": [{"value": "250", "label": "test graduates", "source_ref": "proof/2.txt"}],
    "credentials": [{"label": "Test Credential", "detail": "Issued 2024", "source_ref": "proof/3.txt"}]}
UNSOURCED = {"testimonials": [{"quote": "Best ever.", "attribution": "Nobody"}]}
COPY = {
    "closing-checkout-panel": {
        "headline": "Give your week a plan.",
        "cta": {"label": "Start my steady week", "microcopy": "Cancel any time.", "href": PAY}},
    "closing-registration-strip": {
        "headline": "Give your week a plan.",
        "cta": {"label": "Save my seat", "microcopy": "It takes one minute.", "popup": "sl-interest"}},
    "closing-levels-panel": {
        "headline": "Pick your level.",
        "levels": [{"name": "Level %s" % n, "promise": "Promise number %s." % n, "href": PAY + "?level=" + n}
                   for n in ("one", "two", "three")],
        "cta": {"label": "Start here", "microcopy": "Cancel any time."}},
    "proof-strip": {"proof": PROOF},
    "footer": {
        "name": "Example Company",
        "links": [{"label": "Privacy policy", "href": "/privacy"}, {"label": "Terms", "href": "https://example.test/terms"}],
        "small_print": ["Results differ from person to person."]}}
COPY.update({block: LETTER for block in LETTERS})


def _render(block, words=None, **options):
    if block in LETTERS:
        options.setdefault("pictures", {"portrait": ["IMG-009"]})
    return close.render_section(block, "12", COPY[block] if words is None else words, slots=SLOTS, **options)


class _Page(HTMLParser):
    """Every tag with its attributes, and the words a visitor sees, in order."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.tags, self.words = [], []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.words += data.split()


def _copy_words(value):
    """The words of a fixture value, in page order; addresses, popup ids and sources are not words."""
    if isinstance(value, dict):
        return [w for key, one in value.items() if key not in ("href", "popup", "source_ref") for w in _copy_words(one)]
    if isinstance(value, list):
        return [w for one in value for w in _copy_words(one)]
    return value.split()


def _expected_words(block):
    words = COPY[block]
    if block == "closing-levels-panel":  # the one button and its line are on every card
        return _copy_words(words["headline"]) + [
            w for level in words["levels"] for w in _copy_words(level) + _copy_words(words["cta"])]
    return _copy_words(words)


# ---- the stylesheet, read as rules -----------------------------------------------------------------
RULES = [([s.strip() for s in selectors.split(",")], [tuple(p.strip() for p in line.split(":", 1))
                                                      for line in body.split(";") if line.strip()])
         for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS)]
# What a declaration may say besides a token. A color or a font name is in neither list, so it is caught.
KEYWORDS = set("""auto grid flex block inline-block wrap none solid start end center stretch left right bottom top to column
    cover pointer sticky relative border-box inherit transparent srgb in calc minmax color-mix linear-gradient""".split())
TOKENS_ONLY = ("color", "font-family", "font-size", "line-height", "padding", "margin", "gap", "column-gap", "border",
               "box-shadow", "max-width", "top", "bottom", "background")
PROPORTIONS = {"width": "100%", "height": "100%", "font-weight": "700", "box-sizing": "border-box"}


def _raw_values(name, value):
    """What a declaration holds that is not a token, a layout keyword or a plain proportion."""
    left = re.sub(r"var\(--sl-[a-z0-9-]+\)", " ", value)
    found = [w for w in re.findall(r"[a-z][a-z-]*", re.sub(r"[\d.]+(?:fr|%)", " ", left), re.I) if w not in KEYWORDS]
    found += re.findall(r"#[0-9a-f]+|[\"']|[\d.]+(?!fr\b)[a-z]+", left, re.I)
    if name.startswith(TOKENS_ONLY):
        left = re.sub(r"calc\(\s+\* -1\)", " ", left)  # a token, turned around
        left = re.sub(r"(srgb,\s+)\d+%", r"\1", left)  # the strength of a tint, over the brand's color
        found += [n for n in re.findall(r"[\d.]+%?", left) if n != "0"]
    elif name in ("width", "height"):
        found += [value] if value != PROPORTIONS[name] else []
    return found


class EverySection(unittest.TestCase):
    def test_the_group_holds_the_ids_of_the_fixed_list_and_no_other(self):
        wanted = [b["id"] for b in json.loads(_read("blocks", "BLOCK-IDS.json"))["blocks"] if b["group"] == "close"]
        self.assertEqual(list(close.BLOCKS), wanted)
        self.assertEqual(sorted(COPY), sorted(wanted))
        self.assertEqual(sorted(os.listdir(os.path.join(CLOSE, "templates"))), sorted(b + ".html" for b in wanted))
        for block in close.BLOCKS.values():
            self.assertNotIn("\n", block["drawing"])
            self.assertGreater(len(block["drawing"]), 40)
        with self.assertRaisesRegex(close.SectionError, "hero-circle"):
            close.render_section("hero-circle", "1", {})

    def test_a1_each_section_renders_with_both_brands_and_carries_its_marks(self):
        for brand in BRANDS:
            for style in "ABC":
                page_css = tokens.page_css(tokens.resolve_tokens(brand, foundation=True, design_style=style))
                known = set(re.findall(r"^\s*(--sl-[a-z0-9-]+):", page_css + CSS, re.M))
                self.assertEqual(set(re.findall(r"var\((--sl-[a-z0-9-]+)\)", CSS)) - known, set())
        for block, spec in close.BLOCKS.items():
            for ground in spec["grounds"]:
                page = _Page(_render(block, ground=ground))
                root = page.tags[0]
                self.assertEqual(root[0], "footer" if block == "footer" else "section")
                self.assertEqual([root[1][k] for k in ("data-block", "data-section", "data-ground")], [block, "12", ground])
                pictures = [attrs for tag, attrs in page.tags if tag == "img"]
                self.assertEqual([(p["data-image-slot"], p["data-treatment"], p["src"], p["alt"]) for p in pictures],
                                 [("IMG-009", rule["treatment"], SLOTS["IMG-009"]["url"], "Test founder at a desk")
                                  for rule in spec["pictures"].values()])
            self.assertEqual(_render(block), _render(block, ground=spec["grounds"][0]))

    def test_a1_each_ground_is_read_with_a_text_color_that_is_safe_on_it_for_both_brands(self):
        for brand in BRANDS:
            readable = tokens.resolve_tokens(brand, foundation=True)["foundation"]["readable_text"]
            self.assertTrue(readable["ground_light"] and readable["ground_dark"] and readable["accent"])
        for selectors, lines in RULES:
            said = dict(lines)
            ground = re.fullmatch(r"var\(--sl-color-ground-(\w+)\)", said.get("background", ""))
            if ground:
                self.assertEqual(said["color"], "var(--sl-color-on-ground-%s)" % ground.group(1), selectors)

    def test_a1_the_treatments_are_the_ones_skill_71_knows_for_a_founder_letter(self):
        path = os.path.join(DESIGN, *[".."] * 3, "71-blackceo-signature-page", "references", "composition-treatments.json")
        if not os.path.isfile(path):
            self.skipTest("Skill 71 is not beside this folder")
        with open(path, encoding="utf-8") as handle:
            role = next(r for r in json.load(handle)["roles"] if r["role"] == "founder-letter")
        self.assertEqual({close.BLOCKS[b]["pictures"]["portrait"]["treatment"] for b in LETTERS},
                         {role["default"], *role["alternates"]})

    def test_a3_the_page_shows_the_copy_word_for_word_in_order_and_nothing_else(self):
        for block in close.BLOCKS:
            self.assertEqual(_Page(_render(block)).words, _expected_words(block), block)

    def test_a3_an_optional_block_that_is_not_given_leaves_no_empty_element(self):
        for block, spec in close.BLOCKS.items():
            words = {n: v for n, v in COPY[block].items() if spec["copy"][n]["required"]}
            if block != "proof-strip":
                self.assertNotRegex(_render(block, words), r"<(\w+)[^>]*>\s*</\1>", block)
        one = _render("letter-bright-photo", dict(LETTER, message=["One line."]))
        self.assertNotIn("sl-letter-lead", one)

    def test_a4_a_missing_block_or_picture_is_refused_by_name(self):
        for block, spec in close.BLOCKS.items():
            for name, rule in spec["copy"].items():
                for gone in ("absent", None, "", []):
                    words = dict(COPY[block], **{name: gone})
                    if gone == "absent":
                        del words[name]
                    if rule["required"]:
                        with self.assertRaisesRegex(close.SectionError, "%s needs the copy block '%s'" % (block, name)):
                            _render(block, words)
            for name in spec["pictures"]:
                with self.assertRaisesRegex(close.SectionError, "%s needs the picture slot '%s'" % (block, name)):
                    _render(block, pictures={})
        for name in ("label", "microcopy", "href"):
            words = copy.deepcopy(COPY["closing-checkout-panel"])
            del words["cta"][name]
            with self.assertRaisesRegex(close.SectionError, "needs the cta field '%s'" % name):
                _render("closing-checkout-panel", words)

    def test_a4_a_block_or_picture_that_is_not_declared_is_refused_by_name(self):
        for block, spec in close.BLOCKS.items():
            with self.assertRaisesRegex(close.SectionError, "%s does not declare the copy block 'testimonial'" % block):
                _render(block, dict(COPY[block], testimonial="Loved by all."))
            with self.assertRaisesRegex(close.SectionError, "%s does not declare the picture slot 'badge'" % block):
                _render(block, pictures=dict({n: ["IMG-009"] for n in spec["pictures"]}, badge=["IMG-009"]))
        for wrong, name in (({"levels": [dict(level, bonus="x") for level in COPY["closing-levels-panel"]["levels"]]}, "bonus"),
                            ({"levels": COPY["closing-levels-panel"]["levels"][:1]}, "levels")):
            with self.assertRaisesRegex(close.SectionError, name):
                _render("closing-levels-panel", dict(COPY["closing-levels-panel"], **wrong))

    def test_a4_a_value_of_the_wrong_shape_a_ground_or_a_picture_the_map_does_not_hold_is_refused(self):
        for words, name in ((dict(LETTER, reason="One string."), "reason"), (dict(LETTER, invite=["Come.", 7]), "invite"),
                            ("Dear reader", "copy block")):
            with self.assertRaisesRegex(close.SectionError, name):
                _render("letter-dark-photo", words)
        with self.assertRaisesRegex(close.SectionError, "ground_light"):
            _render("closing-checkout-panel", ground="ground_light")
        with self.assertRaisesRegex(close.SectionError, "section id"):
            close.render_section("footer", "", COPY["footer"])
        for ids in (["IMG-009", "IMG-009"], "IMG-009"):
            with self.assertRaisesRegex(close.SectionError, "one picture in the picture slot 'portrait'"):
                _render("letter-dark-photo", pictures={"portrait": ids})
        for ident in ("IMG-404", "IMG-010"):  # not in the map; not uploaded yet
            with self.assertRaisesRegex(close.image_slots.ImageSlotError, ident):
                _render("letter-dark-photo", pictures={"portrait": [ident]})

    def test_a_button_or_link_never_holds_a_script(self):
        for block, path in (("closing-checkout-panel", ("cta", "href")), ("closing-registration-strip", ("cta", "popup")),
                            ("footer", ("links", 0, "href")), ("closing-levels-panel", ("levels", 1, "href"))):
            for bad in ("javascript:alert(1)", "//evil.example.test", "https://x.example.test/a b", '"><script>'):
                words = at = copy.deepcopy(COPY[block])
                for step in path[:-1]:
                    at = at[step]
                at[path[-1]] = bad
                with self.assertRaisesRegex(close.SectionError, "refuses"):
                    _render(block, words)


class Stylesheet(unittest.TestCase):
    def test_a2_every_color_size_and_gap_is_a_token(self):
        self.assertGreater(len(RULES), 40)
        self.assertEqual({(s, name, bad) for selectors, lines in RULES for s in selectors
                          for name, value in lines for bad in _raw_values(name, value)}, set())

    def test_a2_the_check_catches_every_kind_of_raw_value(self):
        for name, value in (("color", "#fff"), ("color", "navy"), ("background", "rgb(0 0 0 / 50%)"), ("font-size", "18px"),
                            ("font-size", "1.2rem"), ("font-size", "120%"), ("font-size", "large"), ("font-family", "Georgia"),
                            ("font-family", '"Test Sans"'), ("line-height", "1.4"), ("gap", "2vw"), ("margin", "0 5%"),
                            ("padding", "var(--sl-space-3) 12px"), ("max-width", "60ch"), ("border-radius", "50%"),
                            ("border-top", "1px solid var(--sl-color-accent)"), ("width", "30%"), ("grid-template-columns", "20rem 1fr"),
                            ("box-shadow", "0 4px 12px var(--sl-color-ground-dark)"), ("padding", "calc(var(--sl-space-3) + 3px)")):
            self.assertTrue(_raw_values(name, value), (name, value))

    def test_a5_no_global_selector_no_font_face_and_no_important(self):
        for selectors, _ in RULES:
            for selector in selectors:
                self.assertRegex(selector, r"^\.sl-(?:close|letter|closing|level|proof|footer)")
                self.assertNotIn("*", selector)
        self.assertEqual(set(re.findall(r"@[^{;]+", CSS)), {"@media (min-width: 48em) ", "@media (min-width: 64em) "})
        self.assertNotIn("!", CSS)

    def test_every_class_of_the_markup_is_styled_and_every_styled_class_is_in_the_markup(self):
        used = {name for block in close.BLOCKS for _, attrs in _Page(_render(block)).tags
                for name in (attrs.get("class") or "").split()}
        styled = {name for selectors, _ in RULES for s in selectors for name in re.findall(r"\.(sl-[a-z-]+)", s)}
        self.assertEqual(styled - used, set())
        # .sl-cta is styled by page_css(), the credential's detail by design.css; a count's label is plain body text.
        self.assertEqual(used - styled, {"sl-cta", "sl-trust-credential-detail", "sl-trust-count-label"})

    def test_the_portrait_beside_the_letter_keeps_its_own_shape(self):
        """An owner's wide photo of an open notebook stood in a tall frame, and its left side was gone."""
        said = [name for selectors, lines in RULES for name, _value in lines if ".sl-letter-frame .sl-letter-image" in selectors]
        self.assertTrue(said)
        self.assertNotIn("aspect-ratio", said)
        self.assertNotIn(("position", "sticky"), [line for selectors, lines in RULES for line in lines if ".sl-letter-frame" in selectors])

    def test_words_on_a_photo_stand_on_a_tint_of_55_percent_or_more(self):
        tints = re.findall(r"var\(--sl-close-tint\) (\d+)%", CSS)
        self.assertEqual(len(tints), 2)  # from the foot of the photo on a phone, from its side on a wider screen
        self.assertTrue(all(int(strength) >= 55 for strength in tints))


class ProofStrip(unittest.TestCase):
    def test_a6_with_no_supplied_proof_record_it_renders_nothing_and_says_why(self):
        for words in ({}, {"proof": None}, {"proof": {}}, {"proof": {"testimonials": []}}, {"proof": UNSOURCED}):
            with self.assertLogs("signature_launch.close", "WARNING") as said:
                self.assertEqual(_render("proof-strip", words), "")
            self.assertIn("no supplied proof record", said.output[0])
        self.assertIn("1 item(s) name no source_ref", said.output[0])

    def test_a6_proof_with_no_source_never_shows_beside_real_proof(self):
        with self.assertLogs("signature_launch.close", "WARNING") as said:
            text = _render("proof-strip", {"proof": dict(
                PROOF, testimonials=PROOF["testimonials"] + UNSOURCED["testimonials"])})
        self.assertIn("1 item(s) left out", said.output[0])
        self.assertEqual(_Page(text).words, _copy_words(PROOF))

    def test_proof_that_is_not_a_record_is_refused(self):
        with self.assertRaisesRegex(close.SectionError, "proof record"):
            _render("proof-strip", {"proof": "Loved by all."})


class ClosingBand(unittest.TestCase):
    TAGS = {"section", "div", "h2", "h3", "ul", "li", "p", "a", "button"}  # no form, no input, no frame

    def test_a7_no_closing_band_holds_a_field_or_a_price(self):
        for block in CLOSINGS:
            page = _Page(_render(block))
            self.assertLessEqual({tag for tag, _ in page.tags}, self.TAGS)
            self.assertEqual([w for w in page.words if re.search(r"\d", w)], [])
            for name in ("price", "card_number", "fields", "form"):
                with self.assertRaisesRegex(close.SectionError, "does not declare the copy block '%s'" % name):
                    _render(block, dict(COPY[block], **{name: "x"}))

    def test_a7_a_price_inside_the_copy_is_refused_by_name(self):
        for block in CLOSINGS:
            for price in ("Only $497 today", "Now € 20", "497 USD", "Pay 20 dollars", "AUD 30 a month"):
                for name, words in (("headline", {"headline": price}),
                                    ("cta.label", {"cta": dict(COPY[block]["cta"], label=price)}),
                                    ("cta.microcopy", {"cta": dict(COPY[block]["cta"], microcopy=price)})):
                    with self.assertRaisesRegex(close.SectionError, "shows no price, and '%s'" % re.escape(name)):
                        _render(block, dict(COPY[block], **words))
        levels = copy.deepcopy(COPY["closing-levels-panel"])
        levels["levels"][0]["promise"] = "All of it for $99."
        with self.assertRaisesRegex(close.SectionError, "levels.promise"):
            _render("closing-levels-panel", levels)
        self.assertTrue(_render("closing-checkout-panel", dict(
            COPY["closing-checkout-panel"], headline="Get 5 hours back by 2027, 100% yours.")))

    def test_a7_the_sales_bands_lead_to_the_checkout_and_the_strip_opens_the_form(self):
        def buttons(block):
            return [(tag, attrs.get("href") or attrs.get("data-sl-popup-open")) for tag, attrs in _Page(_render(block)).tags
                    if "sl-cta" in (attrs.get("class") or "").split()]
        self.assertEqual(buttons("closing-checkout-panel"), [("a", PAY)])
        self.assertEqual(buttons("closing-registration-strip"), [("button", "sl-interest")])
        self.assertEqual(buttons("closing-levels-panel"), [("a", level["href"]) for level in COPY["closing-levels-panel"]["levels"]])


if __name__ == "__main__":
    unittest.main()
