"""The opening section group (spec piece D03, rows A1 to A6). Every brand and every word is TEST-ONLY."""

import collections
import copy
import importlib.util
import json
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUP = HERE.parent
DESIGN = GROUP.parents[1]
SKILL71 = DESIGN.parents[2] / "71-blackceo-signature-page"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


opening = _load("sl_opening", GROUP / "opening.py")
phone_screen = _load("sl_opening_phone_screen", HERE / "phone_screen.py")
tokens = _load("sl_tokens_for_opening", DESIGN / "tokens" / "tokens.py")

CSS = (GROUP / "opening.css").read_text(encoding="utf-8")
FIXTURE = _json(HERE / "fixture.json")
SLOTS = opening.image_slots.build_slots(FIXTURE["image_map"])
LIBRARY = _json(SKILL71 / "references" / "composition-treatments.json")
TREATMENTS = {t["id"]: t for t in LIBRARY["treatments"]}
BRANDS = {name: _json(DESIGN / "tests" / "fixtures" / ("brand_test_%s.json" % name)) for name in ("alpha", "beta")}
HEROES = [name for name in opening.BLOCKS if name.startswith("hero-")]


def given(block, copy_number=0):
    """The fixture's copy and pictures for a section, as the renderer takes them."""
    if block in HEROES:
        return {"copy": copy.deepcopy(FIXTURE["hero_copy"][copy_number]),
                "pictures": copy.deepcopy(FIXTURE["hero_pictures"])}
    return copy.deepcopy(FIXTURE["support"][block])


def render(block, **changes):
    return opening.render_section(block, "1", slots=SLOTS, **dict(given(block), **changes))


def page_css(brand, style="C"):
    return tokens.page_css(tokens.resolve_tokens(BRANDS[brand], foundation=True, design_style=style))


def words(value):
    """Every word of a copy value; a button's address is not a word on the page."""
    if isinstance(value, dict):
        return [w for key, v in value.items() if key not in ("href", "popup") for w in words(v)]
    if isinstance(value, list):
        return [w for v in value for w in words(v)]
    return value.split()


def shown(markup):
    return [w for element in phone_screen.read(markup).down() for w in element.text.split()]


# ---- what a stylesheet of this group may not hold ------------------------------------------------
COLOR_NAMES = """aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet
brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan
darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred
darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue
dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray
green greenyellow grey honeydew hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen
lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen lightgrey lightpink
lightsalmon lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime limegreen
linen magenta maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue
mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy
oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred papayawhip
peachpuff peru pink plum powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown
seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan teal
thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen""".split()
RAW_COLOR = re.compile(r"#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\s*\(|(?<![\w-])(?:%s)(?![\w-])"
                       % "|".join(COLOR_NAMES), re.I)
RAW_SIZE = re.compile(r"(?<![\w-])\d*\.?\d+(?!deg\b)[a-z]+\b", re.I)
SHARES = ("0%", "50%", "100%")


def not_tokens(css):
    """Each declaration that holds a color, a size, a gap or a font name of its own."""
    found = []
    for media, selector, style in phone_screen.rules(css):
        for name, value in style.items():
            rest = re.sub(r"var\(--sl-[a-z0-9-]+\)", " ", value)
            raw = RAW_COLOR.findall(rest)
            if name != "grid-template-columns":
                raw += RAW_SIZE.findall(rest)
            else:
                raw += [size for size in RAW_SIZE.findall(rest) if not size.endswith("fr")]
            if "gradient(" not in value:  # the stops of a scrim are shares of the photo
                raw += [p for p in re.findall(r"[\d.]+%", rest) if p not in SHARES]
            if name == "line-height":
                raw += re.findall(r"[\d.]+", rest)
            if name in ("font", "font-family"):
                raw += rest.split()
            if raw:
                found.append("%s { %s: %s }" % (selector, name, value))
    return found


def not_scoped(css):
    """Each rule that could reach outside this group, load a font or force its way over another style."""
    found = [at for at in re.findall(r"@[\w-]+[^{;]*", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
             if not re.fullmatch(r"@media \(min-width: \d+rem\)\s*", at)]
    if "!important" in css.replace(" ", ""):
        found.append("!important")
    one = r'\.sl-opening[\w-]*(?:\[data-ground="ground_(?:light|dark)"\])?'
    return found + [selector for _, selector, _ in phone_screen.rules(css)
                    if not re.fullmatch(r"%s(?: %s)*(?:::(?:before|after))?" % (one, one), selector)]


class Sections(unittest.TestCase):
    """D03-A1: every section, with both brands, carries its marks."""

    def test_the_group_is_the_fixed_list_and_every_section_has_a_template(self):
        wanted = [b["id"] for b in _json(DESIGN / "blocks" / "BLOCK-IDS.json")["blocks"] if b["group"] == "opening"]
        self.assertEqual(list(opening.BLOCKS), wanted)
        self.assertEqual(sorted(p.stem for p in (GROUP / "templates").iterdir()), sorted(wanted))
        self.assertEqual(len(HEROES), 6)

    def test_every_section_renders_and_carries_its_marks(self):
        for block, spec in opening.BLOCKS.items():
            for ground in spec["grounds"] or [None]:
                with self.subTest(block=block, ground=ground):
                    sections = phone_screen.read(render(block, ground=ground)).kids
                    self.assertEqual(len(sections), 1, "one top-level part")
                    root = sections[0]
                    self.assertEqual((root.attrs["data-block"], root.attrs["data-section"]), (block, "1"))
                    if ground:
                        self.assertEqual([e.attrs["data-ground"] for e in root.down() if "data-ground" in e.attrs],
                                         [ground])
                    pictures = [e for e in root.down() if e.tag == "img"]
                    self.assertEqual(
                        [(p.attrs["data-image-slot"], p.attrs["data-treatment"], p.attrs["src"]) for p in pictures],
                        [(ids[0], spec["pictures"][slot]["treatment"], SLOTS[ids[0]]["url"])
                         for slot, ids in given(block)["pictures"].items()])
                    self.assertTrue(all(p.attrs["alt"] for p in pictures))
                    # A frame around the words repeats its picture's treatment, so the page check can measure both.
                    self.assertLessEqual({e.attrs["data-treatment"] for e in root.down() if "data-treatment" in e.attrs},
                                         {p["treatment"] for p in spec["pictures"].values()})
                    self.assertEqual([e for e in root.down() if "id" in e.attrs], [])

    def test_each_brand_gives_every_token_the_group_uses(self):
        used = set(re.findall(r"var\((--sl-[a-z0-9-]+)\)", CSS))
        self.assertGreater(len(used), 20)
        pages = {}
        for brand, record in BRANDS.items():
            for style in "ABC":
                css = page_css(brand, style)
                self.assertLessEqual(used, set(re.findall(r"^\s*(--sl-[\w-]+): ", css, re.M)), (brand, style))
            pages[brand] = css + CSS + "".join(render(block) for block in opening.BLOCKS)
            own = list(record["palette"].values()) + list(record["fonts"].values())
            for value in own:
                self.assertIn(value, pages[brand])
                self.assertNotIn(value, pages[brand][len(css):], "a brand value outside the tokens")
        self.assertNotEqual(pages["alpha"], pages["beta"])

    def test_the_treatments_are_skill_71s_and_the_scrims_are_its_css_lines(self):
        for spec in opening.BLOCKS.values():
            for slot in spec["pictures"].values():
                self.assertIn(slot["treatment"], TREATMENTS)
        hero = next(r for r in LIBRARY["roles"] if r["role"] == "hero")
        self.assertLessEqual({hero["default"], *hero["alternates"]},
                             {opening.BLOCKS[h]["pictures"]["photo"]["treatment"] for h in HEROES})
        for treatment in ("overlay-light", "overlay-dark-scrim"):
            scrim = re.search(r"linear-gradient\(.*\)", TREATMENTS[treatment]["css"]).group()
            for brand, token in (("--brand-surface", "--sl-color-ground-light"), ("--brand-dark", "--sl-color-ground-dark")):
                scrim = scrim.replace(brand, token)
            self.assertIn("background: %s;" % scrim, CSS)

    def test_the_six_heroes_take_the_same_words_and_the_same_picture(self):
        first = opening.BLOCKS[HEROES[0]]
        for hero in HEROES:
            self.assertEqual(opening.BLOCKS[hero]["copy"], first["copy"])
            self.assertEqual(set(opening.BLOCKS[hero]["pictures"]), set(first["pictures"]))

    def test_each_drawing_is_one_plain_line(self):
        drawings = [spec["drawing"] for spec in opening.BLOCKS.values()]
        self.assertEqual(len(set(drawings)), len(drawings))
        for line in drawings:
            self.assertTrue(line.strip() and "\n" not in line)
            self.assertNotRegex(line, RAW_COLOR)


class Styles(unittest.TestCase):
    """D03-A2 and D03-A5: the stylesheet."""

    def test_every_color_size_and_gap_is_a_token(self):
        self.assertEqual(not_tokens(CSS), [])

    def test_a_raw_value_is_caught(self):
        for bad in ("color: #fff", "color: rgb(1 2 3)", "color: Navy", "background: hsla(1, 2%, 3%, 1)",
                    "font-size: 18px", "font-size: 1.125rem", "gap: 1.5rem", "margin: 0 auto 3%", "width: 60ch",
                    "border-left: 1px solid var(--sl-color-accent)", "padding: calc(var(--sl-space-1) + 2px)",
                    "box-shadow: 0 1px 2px var(--sl-color-accent)", "font-family: Georgia",
                    'font-family: var(--sl-font-body), "Test Serif"', "grid-template-columns: 200px 1fr",
                    "line-height: 1.3"):
            self.assertEqual(len(not_tokens(".sl-opening { %s; }" % bad)), 1, bad)

    def test_nothing_reaches_outside_the_group(self):
        self.assertEqual(not_scoped(CSS), [])

    def test_a_global_rule_is_caught(self):
        for bad in ("* { margin: 0; }", "body { margin: 0; }", "h1 { margin: 0; }", ".sl-opening h1 { margin: 0; }",
                    ":root { --x: 0; }", ".sl-cta { margin: 0; }", ".sl-opening, p { margin: 0; }",
                    "@font-face { font-family: x; }", "@import 'x';", ".sl-opening { margin: 0 !important; }"):
            self.assertTrue(not_scoped(bad), bad)

    def test_the_styles_are_phone_first_with_no_fixed_section_height_and_no_words(self):
        for media, selector, style in phone_screen.rules(CSS):
            self.assertRegex(media or "@media (min-width: 0)", r"^@media \(min-width: ")
            self.assertNotIn("max-height", style)
            self.assertNotIn("text-transform", style)  # the copy check compares letter case
            self.assertEqual(style.get("content", '""'), '""')
            if "height" in style:
                self.assertTrue(selector.endswith(".sl-opening-image"), selector)
            if "color" in style:
                self.assertRegex(style["color"], r"^var\(--sl-color-on-ground-(light|dark)\)$")


class Words(unittest.TestCase):
    """D03-A3: the approved words, all of them and no others."""

    def test_every_word_of_the_copy_is_shown_and_no_other(self):
        for block in opening.BLOCKS:
            for number in range(3 if block in HEROES else 1):
                with self.subTest(block=block, copy=number):
                    source = given(block, number)
                    markup = opening.render_section(block, "1", slots=SLOTS, **source)
                    self.assertEqual(collections.Counter(shown(markup)), collections.Counter(words(source["copy"])))
                    self.assertNotIn("<!--", markup)
                    self.assertNotIn("title=", markup)

    def test_a_block_that_was_not_given_leaves_nothing_behind(self):
        for hero in HEROES:
            markup = render(hero, copy={"headline": "Only this", "cta": {"label": "Start", "href": "#register"}})
            self.assertEqual(shown(markup), ["Only", "this", "Start"])
            for name in ("eyebrow", "support", "microcopy", "caption"):
                self.assertNotIn("sl-opening-" + name, markup)

    def test_the_words_are_shown_as_written(self):
        said = "Save $5 & <b>keep</b> \"${headline}\" $support"
        for element in phone_screen.read(render("offer-strip", copy={"lines": [said]})).down():
            if element.tag == "li":
                self.assertEqual(element.text, said)

    def test_the_button_is_a_link_or_opens_the_popup_and_its_line_is_right_under_it(self):
        for number, (tag, name, value) in enumerate((("button", "data-sl-popup-open", "sl-interest"),
                                                     ("a", "href", "https://checkout.example.com/own-your-week"),
                                                     ("a", "href", "#register"))):
            for hero in HEROES:
                markup = opening.render_section(hero, "1", slots=SLOTS, **given(hero, number))
                column = next(e for e in phone_screen.read(markup).down() if "sl-opening-words" in e.classes).kids
                at = next(i for i, e in enumerate(column) if "sl-cta" in e.classes)
                self.assertEqual((column[at].tag, column[at].attrs[name]), (tag, value))
                self.assertEqual(column[at + 1].text, FIXTURE["hero_copy"][number]["cta"]["microcopy"])


class Refusals(unittest.TestCase):
    """D03-A4: what is not declared, or is missing, is refused by name and nothing comes back."""

    def refused(self, block, *names, **changes):
        before = sorted((p.name, p.stat().st_mtime_ns) for p in GROUP.rglob("*") if p.is_file())
        got = None
        with self.assertRaises(ValueError) as caught:
            got = render(block, **changes)
        for name in (block,) + names:
            self.assertIn(name, str(caught.exception))
        self.assertIsNone(got)
        self.assertEqual(sorted((p.name, p.stat().st_mtime_ns) for p in GROUP.rglob("*") if p.is_file()), before)

    def test_every_section_refuses_what_it_does_not_declare(self):
        for block in opening.BLOCKS:
            source = given(block)
            self.refused(block, "'testimonial'", copy=dict(source["copy"], testimonial="Great!"))
            self.refused(block, "'background'", pictures=dict(source["pictures"], background=["IMG-001"]))

    def test_every_section_refuses_when_something_it_requires_is_missing(self):
        for block, spec in opening.BLOCKS.items():
            for kind, declared in (("copy", spec["copy"]), ("pictures", spec["pictures"])):
                for name, rule in declared.items():
                    source = given(block)[kind]
                    for nothing in ([], "", "  ", None):
                        if rule["required"]:
                            self.refused(block, repr(name), **{kind: dict(source, **{name: nothing})})
                    source.pop(name)
                    if rule["required"]:
                        self.refused(block, repr(name), **{kind: source})
                    else:
                        self.assertTrue(render(block, **{kind: source}))

    def test_everything_undeclared_and_missing_is_named_at_once(self):
        self.refused("hero-circle", "'headline'", "'cta'", "'photo'", "'price'", copy={"price": "x"}, pictures={})

    def test_a_button_needs_a_label_and_one_safe_place_to_go(self):
        for cta, name in (({"href": "#register"}, "'label'"),
                          ({"label": "Go"}, "href or popup"),
                          ({"label": "Go", "href": "#a", "popup": "b"}, "href or popup"),
                          ({"label": "Go", "href": "javascript:alert(1)"}, "javascript:alert(1)"),
                          ({"label": "Go", "href": "#"}, "href"),
                          ({"label": "Go", "href": "//elsewhere.example.com"}, "elsewhere"),
                          ({"label": "Go", "popup": 7}, "'cta'"),
                          ({"label": "Go", "href": "#a", "price": "9"}, "'price'"),
                          ("Go", "cta")):
            for block in ("hero-type-led", "sticky-phone-button"):
                self.refused(block, name, copy=dict(given(block)["copy"], cta=cta))
        self.refused("sticky-phone-button", "'microcopy'",
                     copy={"cta": {"label": "Go", "href": "#a", "microcopy": "It is free."}})

    def test_words_of_the_wrong_kind_are_refused(self):
        source = given("hero-circle")["copy"]
        self.refused("hero-circle", "'headline'", copy=dict(source, headline=["One", "Two"]))
        self.refused("hero-circle", "'support'", copy=dict(source, support="One paragraph"))
        self.refused("offer-strip", "'lines'", copy={"lines": ["One", " "]})
        self.refused("hero-circle", "copy blocks", copy=["headline"])

    def test_a_picture_the_map_cannot_give_is_refused(self):
        with self.assertRaisesRegex(opening.image_slots.ImageSlotError, "IMG-404"):
            render("hero-circle", pictures={"photo": ["IMG-404"]})
        self.refused("hero-circle", "'photo'", pictures={"photo": ["IMG-001", "LOGO"]})
        self.refused("hero-circle", "'photo'", pictures={"photo": "IMG-001"})

    def test_an_unknown_section_ground_or_place_is_refused(self):
        with self.assertRaisesRegex(opening.SectionError, "'pain-split'"):
            opening.render_section("pain-split", "1", {})
        self.refused("hero-bright-photo", "'ground_dark'", ground="ground_dark")
        self.refused("reassurance-line", "'ground_light'", ground="ground_light")
        with self.assertRaisesRegex(opening.SectionError, "section id"):
            opening.render_section("hero-circle", " ", slots=SLOTS, **given("hero-circle"))


class FirstPhoneScreen(unittest.TestCase):
    """D03-A6, on the stand-in of phone_screen.py: 390 by 844."""

    def test_the_headline_and_the_button_are_on_the_first_screen_of_every_hero(self):
        for brand in BRANDS:
            phone = phone_screen.Phone(CSS, page_css(brand))
            for hero in HEROES:
                for number, source in enumerate(FIXTURE["hero_copy"]):
                    with self.subTest(brand=brand, hero=hero, copy=number):
                        self.assertGreaterEqual(len(words(source)), 60, "a full-length opening")
                        phone.show(opening.render_section(hero, "1", slots=SLOTS, **given(hero, number)))
                        self.assertEqual(phone.off_screen("h1", "sl-cta"), [])

    def test_they_still_are_with_the_logo_bar_above(self):
        phone = phone_screen.Phone(CSS, page_css("alpha"))
        for hero in HEROES:
            for number in range(3):
                phone.show(render("logo-bar") + opening.render_section(hero, "1", slots=SLOTS, **given(hero, number)))
                self.assertEqual(phone.off_screen("sl-opening-logo", "h1", "sl-cta"), [], (hero, number))

    def test_the_words_come_before_the_photo_and_every_box_stays_inside_the_width(self):
        phone = phone_screen.Phone(CSS, page_css("beta"))
        for block in opening.BLOCKS:
            phone.show(render(block))
            for element, top, right, bottom, left in phone.boxes:
                self.assertTrue(0 <= left <= right <= phone_screen.WIDTH, (block, element.tag, left, right))
            if block in HEROES:
                place = {name: (top, bottom) for e, top, _, bottom, _ in phone.boxes for name in e.classes}
                self.assertGreaterEqual(place["sl-opening-photo"][0], place["sl-opening-words"][1])
                self.assertGreater(place["sl-opening-image"][1] - place["sl-opening-image"][0], 150)

    def test_every_button_is_at_least_56_high(self):
        phone = phone_screen.Phone(CSS, page_css("alpha"))
        for block in HEROES:
            phone.show(render(block))
            top, bottom = next((t, b) for e, t, _, b, _ in phone.boxes if "sl-cta" in e.classes)
            self.assertGreaterEqual(bottom - top, 56)

    def test_the_stand_in_reads_the_real_styles(self):
        markup, was = render("hero-circle"), "font-size: var(--sl-text-opening)"
        self.assertIn(was, CSS)
        larger = CSS.replace(was, "font-size: var(--sl-text-numeral)")
        self.assertNotEqual(phone_screen.Phone(larger, page_css("alpha")).show(markup).off_screen("h1", "sl-cta"), [])
        photo, column = re.search(r"<figure.*</figure>", markup, re.S).group(), '<div class="sl-opening-words">'
        photo_first = markup.replace(photo, "").replace(column, photo + column)
        self.assertNotEqual(phone_screen.Phone(CSS, page_css("alpha")).show(photo_first).off_screen("h1", "sl-cta"), [])
        with self.assertRaisesRegex(ValueError, "columns"):
            phone_screen.Phone(CSS + ".sl-opening-words { columns: 2; }", page_css("alpha")).show(markup)


if __name__ == "__main__":
    unittest.main()
