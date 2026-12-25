"""Section library, story group (spec piece D04, rows A1 to A6)."""

import copy
import html.parser
import importlib.util
import json
import os
import re
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
STORY = os.path.dirname(HERE)
DESIGN = os.path.abspath(os.path.join(STORY, "..", ".."))
REFERENCES = os.path.abspath(os.path.join(DESIGN, "..", "..", "..", "71-blackceo-signature-page", "references"))


def _load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(*path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json(*path):
    with open(os.path.join(*path), encoding="utf-8") as handle:
        return json.load(handle)


story = _load("sl_story", STORY, "story.py")
tokens = _load("sl_story_tokens", DESIGN, "tokens", "tokens.py")
FIXTURE = _json(HERE, "fixtures", "story_test_only.json")
RULES = _json(REFERENCES, "composition-treatments.json")
SLOTS = story.image_slots.build_slots(FIXTURE["image_map"])
CSS = re.sub(r"/\*.*?\*/", " ", story._read("story.css"), flags=re.S)


def cases():
    """(design, copy, pictures) for every design, with every fixture text it can take."""
    for block, spec in story.BLOCKS.items():
        pictures = {name: ["IMG-003" if name == "field" else "IMG-002"] for name in spec["pictures"]}
        for text in (("beats",) if "5A" in spec["copy"] else ("short", "long")):
            words = copy.deepcopy(FIXTURE[text])
            if spec["copy"]["headline"]["required"]:
                words["headline"] = FIXTURE["long"]["headline"]
            yield block, words, pictures


def in_order(words):
    """Every visible text of a copy, in reading order."""
    cta = words.get("cta") or {}
    texts = [words.get("headline")]
    for name in ("body", "5A", "5B", "5C", "closing"):
        texts += words.get(name) or []
    return [t for t in texts + [cta.get("label"), cta.get("microcopy")] if t]


class Page(html.parser.HTMLParser):
    """The tags of a section, and each visible text with the classes it stands inside."""

    def __init__(self, text):
        super().__init__()
        self.open, self.tags, self.texts = [], [], []
        self.feed(text)
        assert not self.open, self.open

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag != "img":
            self.open.append((tag, set((attrs.get("class") or "").split())))

    def handle_endtag(self, tag):
        assert self.open.pop()[0] == tag, tag

    def handle_data(self, data):
        if data.strip():
            self.texts.append((data.strip(), set().union(*[classes for _tag, classes in self.open])))

    def words(self, inside=None, outside=None):
        return " ".join(text for text, classes in self.texts
                        if (inside is None or inside in classes) and (outside is None or outside not in classes)).split()


def rules(css):
    """[(selector, [(property, value)])]; a rule inside @media counts like any other."""
    return [(" ".join(selector.split()), [tuple(part.strip() for part in line.split(":", 1))
                                          for line in body.split(";") if line.strip()])
            for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


PROPORTIONS = re.compile(r"aspect-ratio|grid-(area|column|template-columns)|columns|font-weight")
FROM_TOKENS = {"font-family": r"var\(--sl-font-[a-z]+\)", "font-size": r"var\(--sl-text-[a-z]+\)",
               "line-height": r"var\(--sl-leading-[a-z]+\)"}
COLOR_WORDS = {"solid", "none", "transparent", "inherit", "currentcolor", "linear-gradient", "auto"}


def raw_values(css):
    """Every declaration that writes a color, size, gap or font of its own instead of a token."""
    bad = []
    for selector, declarations in rules(css):
        for name, value in declarations:
            left = re.sub(r"color-mix\(in srgb, (var\(--sl-color-[a-z-]+\)) \d+%, transparent\)", r"\1", value)
            left = re.sub(r"var\(--sl-[a-z0-9-]+\)", " ", left)
            left = re.sub(r"calc\(-?\d \*", " ", left)
            left = re.sub(r"\b(100%|(90|180)deg|\d+fr)", " ", left)
            if PROPORTIONS.fullmatch(name):
                left = re.sub(r"-?\d+", " ", left)
            wrong = (re.search(r"#|\b(rgb|hsl|hwb|lab|lch|oklab|oklch|color|color-mix|env|attr|url)a?\(|[1-9]|\bfont\b", left)
                     or name == "font"
                     or (name in FROM_TOKENS and not re.fullmatch(FROM_TOKENS[name], value))
                     or (re.match(r"color|background|border|box-shadow|outline|fill|stroke|text-(shadow|decoration-)", name)
                         and set(re.findall(r"[a-z][a-z-]*", left.lower())) - COLOR_WORDS))
            if wrong:
                bad.append("%s { %s: %s }" % (selector, name, value))
    return bad


class Sections(unittest.TestCase):
    def test_a1_the_group_is_the_fixed_list(self):
        ids = _json(DESIGN, "blocks", "BLOCK-IDS.json")["blocks"]
        self.assertEqual(list(story.BLOCKS), [b["id"] for b in ids if b["group"] == "story"])
        known = {t["id"] for t in RULES["treatments"]}
        for block, spec in story.BLOCKS.items():
            self.assertLessEqual({p["treatment"] for p in spec["pictures"].values()}, known, block)
            self.assertRegex(spec["drawing"], r"\A[^\n#]{80,}\Z", block)

    def test_a1_each_section_renders_with_its_marks(self):
        for block, words, pictures in cases():
            for ground in story.BLOCKS[block]["grounds"]:
                page = Page(story.render_section(block, "2A", words, pictures, SLOTS, ground))
                tag, attrs = page.tags[0]
                self.assertEqual((tag, attrs["data-block"], attrs["data-section"], attrs["data-ground"]),
                                 ("section", block, "2A", ground))
                images = [attrs for tag, attrs in page.tags if tag == "img"]
                self.assertEqual([[i["data-image-slot"]] for i in images], list(pictures.values()))
                self.assertEqual([i["data-treatment"] for i in images],
                                 [p["treatment"] for p in story.BLOCKS[block]["pictures"].values()])
                self.assertTrue(all(i["alt"] and i["src"].startswith("https://") for i in images))
                self.assertEqual([tag for tag, _ in page.tags if re.fullmatch(r"h\d|section", tag)], ["section", "h2"])
                self.assertNotIn("id", {name for _tag, attrs in page.tags for name in attrs})

    def test_a1_both_brands_dress_every_section_in_their_own_colors(self):
        seen = {}
        for name in ("test_alpha", "test_beta"):
            brand = _json(DESIGN, "tests", "fixtures", "brand_%s.json" % name)
            resolved = tokens.resolve_tokens(brand, foundation=True, design_style="C")
            css = tokens.page_css(resolved)
            values = dict(re.findall(r"^  (--sl-[a-z0-9-]+): (.*);$", css, re.M))
            dressed = CSS
            while "var(" in dressed:
                dressed = re.sub(r"var\((--sl-[a-z0-9-]+)\)", lambda m: values[m.group(1)], dressed)
            self.assertLessEqual(set(re.findall(r"#[0-9A-Fa-f]{6}", dressed)), set(brand["palette"].values()))
            for color in brand["palette"].values():
                self.assertIn(color, dressed)
            seen[name] = dressed
            for block, words, pictures in cases():
                text = story.render_section(block, "2", words, pictures, SLOTS)
                self.assertNotRegex(text, r"style=|#[0-9A-Fa-f]{6}", block)
                for ground in story.BLOCKS[block]["grounds"]:
                    self.assertIsNotNone(resolved["foundation"]["readable_text"][ground], block)
        self.assertNotEqual(*seen.values())


class Stylesheet(unittest.TestCase):
    def test_a2_every_color_size_and_gap_is_a_token(self):
        self.assertGreater(len(rules(CSS)), 40)
        self.assertEqual(raw_values(CSS), [])

    def test_a2_the_check_fails_on_any_raw_value(self):
        for line in ("color: #101828", "color: white", "background: rgba(0, 0, 0, 0.5)", "border-top: 1px solid red",
                     "background: linear-gradient(90deg, black, transparent)", "font-size: 18px", "font-size: 1.2em",
                     "font-size: large", "font-family: Georgia, serif", "font: 700 18px Georgia", "gap: 1rem",
                     "padding: 0 24px", "max-width: 60ch", "line-height: 1.5", "margin-top: calc(-1 * 2rem)",
                     "background: color-mix(in srgb, black 80%, transparent)", "box-shadow: 0 4px 8px var(--sl-color-accent)"):
            self.assertEqual(len(raw_values(".sl-story { %s }" % line)), 1, line)

    def test_a5_no_global_selector_font_face_or_important(self):
        for selector, _ in rules(CSS):
            for one in selector.split(","):
                self.assertRegex(one.strip(), r"\A\.sl-(story|pain|solution|why)[a-z-]*(?![\w*])", selector)
                self.assertNotIn("*", one)
        self.assertNotIn("!", CSS)
        self.assertEqual(set(re.findall(r"@[a-z-]+[^{]*", CSS)), {"@media (min-width: 60rem) "})

    def test_a_picture_with_no_words_on_it_keeps_its_own_shape(self):
        """An owner's wide photo stood in a tall frame, and its left side was gone."""
        for block in (".sl-pain-split .sl-story-photo", ".sl-solution-split .sl-story-photo"):
            said = [line for selector, lines in rules(CSS) if block in [one.strip() for one in selector.split(",")] for line in lines]
            self.assertIn(("height", "auto"), said, block)
            self.assertEqual({value for name, value in said if name == "aspect-ratio"}, {"auto"}, block)

    def test_no_section_has_a_fixed_height_or_hides_a_word(self):
        for selector, declarations in rules(CSS):
            for name, value in declarations:
                self.assertFalse(name in ("height", "max-height") and value not in ("100%", "auto"), selector)
                self.assertFalse(name == "min-height" and ".sl-cta" not in selector, selector)
                self.assertNotIn(name, ("text-transform", "overflow", "visibility", "opacity", "text-indent"), selector)
                self.assertNotEqual((name, value), ("display", "none"), selector)


class Words(unittest.TestCase):
    def test_a3_the_copy_and_only_the_copy_in_its_own_order(self):
        for block, words, pictures in cases():
            page = Page(story.render_section(block, "2", words, pictures, SLOTS))
            self.assertEqual(page.words(), " ".join(in_order(words)).split(), block)
        self.assertEqual({value for _, d in rules(CSS) for name, value in d if name == "content"}, {'""', "none"})

    def test_markup_in_the_copy_is_shown_as_words(self):
        tag = "<b>$photo</b>"
        words = {"headline": tag, "body": [tag], "closing": [tag], "cta": {"label": tag, "microcopy": tag, "popup": 'x" y="'}}
        page = Page(story.render_section("pain-split", '2" id="', words, {"photo": ["IMG-002"]}, SLOTS))
        self.assertEqual(page.words(), [tag] * 5)
        self.assertNotIn("b", [name for name, _attrs in page.tags])
        self.assertEqual({name for _tag, attrs in page.tags for name in attrs} & {"id", "y"}, set())

    def test_the_button_leads_where_the_copy_says(self):
        words, pictures = FIXTURE["long"], {"photo": ["IMG-002"]}
        tags = dict(Page(story.render_section("pain-split", "2", words, pictures, SLOTS)).tags)
        self.assertEqual((tags["a"]["class"], tags["a"]["href"]), ("sl-cta", words["cta"]["href"]))
        tags = dict(Page(story.render_section("pain-split", "2", FIXTURE["short"], pictures, SLOTS)).tags)
        self.assertEqual(tags["button"], {"class": "sl-cta", "type": "button", "data-sl-popup-open": "sl-interest"})


class Refusals(unittest.TestCase):
    def refused(self, *names, block="pain-split", section="2", words=None, pictures=None, slots=SLOTS, ground=None):
        words = FIXTURE["long"] if words is None else words
        pictures = {"photo": ["IMG-002"]} if pictures is None else pictures
        with self.assertRaises(story.SectionError) as caught:
            story.render_section(block, section, words, pictures, slots, ground)
        for name in (block,) + names:
            self.assertIn(name, str(caught.exception))

    def test_a4_undeclared_or_missing_is_refused_by_name_and_nothing_is_written(self):
        def files(folder):
            return {os.path.join(d, f): os.stat(os.path.join(d, f)).st_mtime_ns
                    for d, _s, names in os.walk(folder) for f in names if not f.endswith(".pyc")}
        before, home = files(STORY), os.getcwd()
        with tempfile.TemporaryDirectory() as empty:
            os.chdir(empty)
            try:
                for block, words, pictures in cases():
                    spec = story.BLOCKS[block]
                    self.refused("does not declare", "'steps'", block=block, words=dict(words, steps=["One"]), pictures=pictures)
                    self.refused("does not declare", "'logo'", block=block, words=words, pictures=dict(pictures, logo=["IMG-002"]))
                    for name in (n for n, rule in spec["copy"].items() if rule["required"]):
                        for nothing in ({}, {name: None}, {name: []}):
                            some = dict({k: v for k, v in words.items() if k != name}, **nothing)
                            self.refused("needs the copy block", repr(name), block=block, words=some, pictures=pictures)
                    for name in spec["pictures"]:
                        self.refused("needs the picture slot", repr(name), block=block, words=words, pictures={})
                self.assertEqual(os.listdir(empty), [])
            finally:
                os.chdir(home)
        self.assertEqual(files(STORY), before)

    def test_every_problem_is_named_at_once(self):
        self.refused("'steps'", "'body'", "'photo'", words={"steps": ["One"]}, pictures={})

    def test_a_value_that_cannot_be_shown_is_refused_by_name(self):
        long = FIXTURE["long"]
        self.refused("'headline'", words=dict(long, headline="  "))
        self.refused("'body'", words=dict(long, body="one string"))
        self.refused("'body'", words=dict(long, body=["Words.", " "]))
        self.refused("'label'", words=dict(long, cta={"href": "#join"}))
        self.refused("'price'", words=dict(long, cta={"label": "Go", "href": "#join", "price": "9"}))
        self.refused("href or popup", words=dict(long, cta={"label": "Go"}))
        self.refused("href or popup", words=dict(long, cta={"label": "Go", "href": "#join", "popup": "sl-interest"}))
        self.refused("javascript:", words=dict(long, cta={"label": "Go", "href": "javascript:alert(1)"}))
        self.refused("'photo'", pictures={"photo": ["IMG-002", "IMG-003"]})
        self.refused("'photo'", pictures={"photo": "IMG-002"})
        self.refused("IMG-009", pictures={"photo": ["IMG-009"]})
        self.refused("ground_dark", block="solution-light-field", pictures={"field": ["IMG-003"]}, ground="ground_dark")
        self.refused("section id", section="")
        with self.assertRaisesRegex(story.SectionError, "hero-circle"):
            story.render_section("hero-circle", "1", long, {}, SLOTS)


class WordsOnAPhoto(unittest.TestCase):
    def test_a6_the_limits_are_the_composition_library_s_own(self):
        self.assertEqual(story.MAX_WORDS_ON_PHOTO, RULES["thresholds"]["long_copy_words"])
        self.assertEqual(RULES["thresholds"]["overlay_scrim_min_opacity"], 0.55)

    def test_a6_never_more_than_60_words_and_always_inside_the_scrim(self):
        for block, words, pictures in cases():
            spec = story.BLOCKS[block]
            on_photo = {p["treatment"] for p in spec["pictures"].values()} & story.OVER_PHOTO
            texts = [words]
            if "body" in spec["copy"]:
                for count in (59, 60, 61, 200):
                    texts.append({"headline": "Four words stand here", "body": ["word " * (count - 6) + "end"],
                                  "cta": {"label": "Go", "href": "#join"}})
            for text in texts:
                page = Page(story.render_section(block, "2", text, pictures, SLOTS))
                self.assertEqual(page.words(inside="sl-story-stage", outside="sl-story-scrim"), [], block)
                self.assertEqual(page.words(inside="sl-story-scrim"), page.words(inside="sl-story-stage"), block)
                shown = len(page.words(inside="sl-story-stage"))
                self.assertLessEqual(shown, 60, block)
                self.assertEqual(shown > 0, bool(on_photo), block)
                self.assertEqual(page.words(), " ".join(in_order(text)).split(), block)

    def test_a6_a_short_text_stays_on_the_photo_whole_and_a_long_one_leaves_its_heading(self):
        def shown(count):
            text = {"headline": "Four words stand here", "body": ["word " * (count - 5) + "end"]}
            page = Page(story.render_section("why-dark-photo", "5", text, {"photo": ["IMG-002"]}, SLOTS))
            return len(page.words(inside="sl-story-scrim")), len(page.words(inside="sl-story-beneath"))
        self.assertEqual(shown(60), (60, 0))
        self.assertEqual(shown(61), (4, 57))

    def test_a6_a_heading_over_60_words_is_refused_where_it_would_sit_on_a_photo(self):
        for block, _words, pictures in cases():
            name = "5A" if "5A" in story.BLOCKS[block]["copy"] else "body"
            words = dict(FIXTURE["beats" if name == "5A" else "short"], **{name: ["word " * 60 + "end"]})
            if "photo" not in pictures or story.BLOCKS[block]["pictures"]["photo"]["treatment"] not in story.OVER_PHOTO:
                continue
            with self.assertRaisesRegex(story.SectionError, "%s has 61 words .*'%s'" % (block, name)):
                story.render_section(block, "5", words, pictures, SLOTS)

    def test_a6_every_scrim_is_55_percent_or_more_of_the_brand_dark(self):
        scrims = [value for selector, d in rules(CSS) if re.search(r"\.sl-story-scrim$", selector)
                  for name, value in d if name.startswith("background")]
        self.assertGreater(len(scrims), 3)
        dark = r"color-mix\(in srgb, var\(--sl-color-ground-dark\) (\d+)%, transparent\)"
        for value in scrims:
            self.assertTrue(all(int(one) >= 55 for one in re.findall(dark, value)), value)
            stops = re.sub(dark, "var(--sl-color-ground-dark)", value)
            self.assertRegex(stops, r"\A(linear-gradient\(\d+deg, )?var\(--sl-color-ground-dark\)"
                                    r"(, var\(--sl-color-ground-dark\)\))?\Z")
        base = dict(dict(rules(CSS))[".sl-story-scrim"])
        self.assertIn("background", base)
        self.assertEqual(base["color"], "var(--sl-color-on-ground-dark)")

    def test_a6_the_lightest_scrim_keeps_body_words_readable_on_a_white_photo(self):
        lightest = min(int(one) for one in re.findall(r"ground-dark\) (\d+)%, transparent", CSS)) / 100
        for name in ("test_alpha", "test_beta"):
            palette = _json(DESIGN, "tests", "fixtures", "brand_%s.json" % name)["palette"]
            behind = "#" + "".join("%02X" % round(int(palette["navy"][i:i + 2], 16) * lightest + 255 * (1 - lightest))
                                   for i in (1, 3, 5))
            self.assertGreaterEqual(tokens.contrast(palette["cream"], behind), 4.5, name)

    def test_a6_words_on_a_card_or_a_light_field_are_never_bare_body_words(self):
        card = dict(dict(rules(CSS))[".sl-story-card"])
        self.assertEqual((card["background"], card["color"]),
                         ("var(--sl-color-ground-light)", "var(--sl-color-on-ground-light)"))
        for block, field in (("solution-light-field", "field"), ("pain-overlap-card", "photo")):
            words = FIXTURE["long"]
            page = Page(story.render_section(block, "2A", words, {field: ["IMG-003"]}, SLOTS))
            outside = " ".join(page.words(outside="sl-story-card"))
            self.assertEqual(outside, words["headline"] if field == "field" else "", block)


if __name__ == "__main__":
    unittest.main()
