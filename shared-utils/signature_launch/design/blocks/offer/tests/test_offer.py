"""Section library, offer group (spec piece D05, rows A1 to A7).

Every brand, picture and word here is fictional and TEST-ONLY.
"""

import collections
import copy
import importlib.util
import json
import os
import re
import sys
import unittest
from html.parser import HTMLParser
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
OFFER = os.path.dirname(HERE)
DESIGN = os.path.abspath(os.path.join(OFFER, "..", ".."))
REPO = os.path.abspath(os.path.join(DESIGN, "..", "..", ".."))
SKILL71 = os.path.join(REPO, "71-blackceo-signature-page")
SKILL6_TOOLS = os.path.join(REPO, "06-ghl-install-pages", "tools")


def _load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(*path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _read(*path):
    with open(os.path.join(*path), encoding="utf-8") as handle:
        return handle.read()


offer = _load("sl_offer", OFFER, "offer.py")
tokens = _load("sl_offer_tokens", DESIGN, "tokens", "tokens.py")
validate_page = _load("s71_validate_page", SKILL71, "scripts", "validate_page.py")

IDS = [b for b in json.loads(_read(DESIGN, "blocks", "BLOCK-IDS.json"))["blocks"] if b["group"] == "offer"]
ROLE = {b["id"]: b["role"] for b in IDS}
COPY = json.loads(_read(HERE, "fixtures", "offer_copy.json"))
CSS = _read(OFFER, "offer.css")
BRANDS = {name: json.loads(_read(DESIGN, "tests", "fixtures", "brand_%s.json" % name))
          for name in ("test_alpha", "test_beta")}
SECTION = {"who": "6", "what": "7", "benefits": "9", "how-to": "11"}
SLOTS = offer.image_slots.build_slots([
    {"id": "IMG-%02d" % n, "alt_text": "Fixture picture %d" % n,
     "ghl_media_url": "https://storage.googleapis.com/msgsndr/test-only/media/picture-%d.png" % n} for n in range(1, 7)])
EMOJI = re.compile("[‼⁉←-⇿⌀-➿⤀-⥿⬀-⯿〰〽️\U0001f000-\U0001faff]")


def the_copy(block, form):
    return copy.deepcopy(COPY[ROLE[block]][form])


def entries_of(words):
    return next((words[name] for name in ("personas", "inclusions", "steps") if name in words), [])


def the_pictures(block, words, each=True):
    """One picture for each slot the design declares, or one for each entry."""
    found = {}
    for name, rule in offer.BLOCKS[block]["pictures"].items():
        count = len(entries_of(words)) if each and rule.get("per_entry") else 1
        found[name] = ["IMG-%02d" % n for n in range(1, count + 1)]
    return found


def render(block, form=1, words=None, each=True, **changed):
    words = the_copy(block, form) if words is None else words
    given = dict(section=SECTION[ROLE[block]], copy=words, pictures=the_pictures(block, words, each), slots=SLOTS)
    return offer.render_section(block, **dict(given, **changed))


def everything():
    """Every design, with both copy forms, with one picture for each entry and with one for the section."""
    for block in offer.BLOCKS:
        for form in (0, 1):
            for each in (True, False):
                yield block, form, render(block, form, each=each)


class Page(HTMLParser):
    """The tags of a fragment and its visible words, in order. Fails on a tag left open."""
    VOID = {"img", "path"}

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.tags, self.text, self._open = [], [], []
        self.feed(text)
        self.close()
        assert not self._open, self._open

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag not in self.VOID:
            self._open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        assert self._open and self._open.pop() == tag, tag

    def handle_data(self, data):
        self.text.append(data)

    @property
    def words(self):
        return " ".join(self.text).split()

    def named(self, css_class):
        return [a for _, a in self.tags if css_class in (a.get("class") or "").split()]


def words_of(words):
    """The words of a copy object in the order a reader meets them; where a button leads is not one of them."""
    said = []
    for name in ("headline", "intro", "body", "personas", "inclusions", "steps", "closing", "cta"):
        for one in [words[name]] if name in words and not isinstance(words[name], list) else words.get(name, []):
            said += [one] if isinstance(one, str) else [
                one[f] for f in ("number", "title", "text", "label", "microcopy") if one.get(f)]
    return " ".join(said).split()


def rules(css):
    """[(media query or '', selector, {property: value})] of a stylesheet with one level of @media."""
    found, media = [], ""
    for head, close in re.findall(r"([^{}]*)([{}])", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        head = head.strip()
        if close == "{" and head.startswith("@"):
            media = head
        elif close == "{":
            selector = head
        elif head:
            pairs = [line.split(":", 1) for line in head.split(";") if line.strip()]
            found.append((media, " ".join(selector.split()), {k.strip(): v.strip() for k, v in pairs}))
            selector = ""
        elif media:
            media = ""
    return found


KEYWORDS = set("""grid contents block none auto calc minmax repeat relative absolute start end center solid thin round cover pointer
border-box break-word polygon currentColor inherit""".split())
LENGTHS = re.compile(r"(font-size|line-height|letter-spacing|gap|(padding|margin|inset|border)\b.*|(max-|min-)?(width|height)"
                     r"|box-shadow)$")


def raw_values(css):
    """Every declaration that writes a color, a size, a gap or a font instead of taking it from a token."""
    bad = []
    for _, selector, declared in rules(css):
        for name, value in declared.items():
            rest = re.sub(r"var\(--sl-[a-z0-9-]+\)", " ", value)
            words = set(re.findall(r"[A-Za-z][\w-]*(?![\w%])", re.sub(r"[\d.]+(fr|%)?", " ", rest)))
            # Left over: a unit, a color name, a font name or a function that is not a layout keyword.
            wrong = "#" in rest or words - KEYWORDS
            if LENGTHS.match(name) and "calc(" not in rest:  # only nothing, all of it, or half of it (a circle)
                wrong = wrong or set(re.findall(r"[\d.]+%?", rest)) - {"0", "100%", "50%"}
            if name == "line-height" or name.startswith("font-family"):
                wrong = wrong or rest.strip()
            if wrong:
                bad.append("%s { %s: %s }" % (selector, name, value))
    return bad


class TheLibrary(unittest.TestCase):
    def test_the_designs_are_the_fixed_ids_in_order(self):
        self.assertEqual(list(offer.BLOCKS), [b["id"] for b in IDS])
        self.assertEqual(len(IDS), 13)

    def test_designs_of_one_role_take_the_same_copy_so_a_layout_can_swap_them(self):
        by_role = collections.defaultdict(list)
        for block, spec in offer.BLOCKS.items():
            by_role[ROLE[block]].append(spec["copy"])
        for role, copies in by_role.items():
            self.assertTrue(all(one == copies[0] for one in copies), role)

    def test_each_treatment_is_one_skill_71_allows_that_role(self):
        library = json.loads(_read(SKILL71, "references", "composition-treatments.json"))
        allowed = {r["role"]: {r["default"], *r["alternates"]} for r in library["roles"]}
        for block, spec in offer.BLOCKS.items():
            for picture in spec["pictures"].values():
                self.assertIn(picture["treatment"], allowed[ROLE[block]], block)

    def test_each_drawing_is_one_line_with_no_color_value(self):
        drawings = [spec["drawing"] for spec in offer.BLOCKS.values()]
        self.assertEqual(len(set(drawings)), 13)
        for drawing in drawings:
            self.assertNotRegex(drawing, r"\n|#[0-9A-Fa-f]{3}|\b(rgb|hsl)a?\(")
            self.assertGreater(len(drawing), 80)


class Marks(unittest.TestCase):
    def test_a1_every_section_renders_with_its_marks(self):
        for block, _, markup in everything():
            page = Page(markup)
            tag, root = page.tags[0]
            self.assertEqual((tag, root["data-block"], root["data-section"], root["data-ground"]),
                             ("section", block, SECTION[ROLE[block]], offer.BLOCKS[block]["grounds"][0]))
            self.assertEqual([t for t, _ in page.tags].count("section"), 1)
            self.assertFalse([a for _, a in page.tags if "id" in a], "an id could be used twice on a page")

    def test_a1_every_picture_carries_its_slot_and_its_treatment(self):
        for block, form, markup in everything():
            declared = [p["treatment"] for p in offer.BLOCKS[block]["pictures"].values()]
            pictures = [a for t, a in Page(markup).tags if t == "img"]
            self.assertEqual(bool(pictures), bool(declared), block)
            for picture in pictures:
                self.assertEqual(picture["data-treatment"], declared[0])
                self.assertEqual(picture["src"], SLOTS[picture["data-image-slot"]]["url"])
                self.assertTrue(picture["alt"])
            count = len({p["data-image-slot"] for p in pictures})
            self.assertEqual(count, len(pictures))

    def test_a1_a_who_photo_is_one_for_the_section_or_one_for_each_person(self):
        for block in ("who-circles", "who-pills"):
            for each, count in ((True, 4), (False, 1)):
                self.assertEqual(render(block, each=each).count("<img "), count)

    def test_a1_both_fixture_brands_supply_every_token_the_stylesheet_reads(self):
        read = set(re.findall(r"var\((--[\w-]+)", CSS)) - {"--sl-offer-rule"}
        self.assertGreater(len(read), 30)
        for name, brand in BRANDS.items():
            css = tokens.page_css(tokens.resolve_tokens(brand, foundation=True, design_style="B"))
            self.assertLessEqual(read, set(re.findall(r"^  (--sl-[\w-]+): ", css, re.M)), name)

    def test_a1_words_are_readable_on_both_grounds_of_both_brands(self):
        pairs = {(d["background"], d["color"]) for _, _, d in rules(CSS) if "background" in d}
        self.assertEqual(pairs, {("var(--sl-color-%s)" % g, "var(--sl-color-on-%s)" % g)
                                 for g in ("ground-light", "ground-dark", "accent")})
        for brand in BRANDS.values():
            found = tokens.resolve_tokens(brand, foundation=True)
            for ground, text in found["foundation"]["readable_text"].items():
                self.assertGreaterEqual(tokens.contrast(text, found["colors"][ground]), 4.5)


    def test_a1_each_shape_is_drawn_as_the_treatment_says(self):
        drawn = {}
        for media, selector, declared in rules(CSS):
            for one in re.findall(r'data-treatment="([\w-]+)"\]$', selector) if not media else []:
                drawn[one] = declared
        self.assertEqual((drawn["mask-circle"]["border-radius"], drawn["mask-circle"]["aspect-ratio"]), ("50%", "1"))
        self.assertEqual(drawn["mask-pill"]["border-radius"], "var(--sl-radius-pill)")
        self.assertEqual(drawn["mask-arch"]["border-radius"], "var(--sl-radius-pill) var(--sl-radius-pill) 0 0")
        self.assertRegex(drawn["mask-diagonal"]["clip-path"], r"^polygon\(")
        self.assertLessEqual({p["treatment"] for s in offer.BLOCKS.values() for p in s["pictures"].values()
                              if p["treatment"].startswith("mask-")}, set(drawn))


class Stylesheet(unittest.TestCase):
    def test_a2_every_color_size_and_gap_is_a_token(self):
        self.assertGreater(len(rules(CSS)), 50)
        self.assertEqual(raw_values(CSS), [])

    def test_a2_the_check_sees_every_kind_of_raw_value(self):
        for raw in ("color: #C9A227", "color: gold", "background: rgb(1, 2, 3)", "border: thin solid red",
                    "font-size: 18px", "font-size: 1.125rem", "font-family: Georgia, serif", "font-family: 'Lora'",
                    "line-height: 1.6", "gap: 1rem", "padding: 0 12px", "margin: 0 5%", "width: 30ch", "height: 40vh",
                    "max-width: 640px", "border-radius: 8px", "box-shadow: 0 1px 2px var(--sl-color-accent)",
                    "margin: calc(var(--sl-space-8) + 3px)", "color: var(--sl-color-accent, #000)"):
            self.assertEqual(len(raw_values(CSS + ".sl-offer { %s; }" % raw)), 1, raw)

    def test_a5_no_global_selector_no_font_face_no_important(self):
        for _, selector, _ in rules(CSS):
            for one in re.split(r",(?![^(]*\))", selector):
                self.assertRegex(one.strip(), r"^\.sl-offer(?![\w-])")
        self.assertNotIn("@font-face", CSS)
        self.assertNotIn("@import", CSS)
        self.assertNotIn("!important", CSS)

    def test_a5_skill_6_finds_nothing_to_fight_and_pastes_it_directly(self):
        with mock.patch.object(sys, "path", [SKILL6_TOOLS] + sys.path):
            method = _load("s06_ghl_method", SKILL6_TOOLS, "ghl_method.py")
            canvas = _load("s06_ghl_rest_canvas", SKILL6_TOOLS, "ghl_rest_canvas.py")
        page = "<style>\n%s</style>\n%s" % (CSS, "".join(markup for _, _, markup in everything()))
        self.assertNotIn("css_fighting", method.derive_page_signals(page))
        self.assertEqual(method.classify_page_from_html(page).score, 0)
        self.assertEqual(canvas.lint_ghl_fragment(page)["errors"], [])


class Words(unittest.TestCase):
    def test_a3_the_words_are_the_copy_word_for_word_in_order(self):
        for block, form, markup in everything():
            for ground in offer.BLOCKS[block]["grounds"]:
                words = the_copy(block, form)
                pictures = {k: v for k, v in the_pictures(block, words).items() if k != "field"}
                page = Page(render(block, form, ground=ground, pictures=pictures))
                self.assertEqual(page.words, words_of(words), block)
            self.assertEqual(Page(markup).words, words_of(the_copy(block, form)), block)

    def test_a3_nothing_else_puts_words_on_the_page_or_takes_them_off(self):
        for _, _, markup in everything():
            for _, attrs in Page(markup).tags:
                self.assertFalse({"title", "placeholder", "aria-label", "hidden", "style"} & set(attrs))
        written = {name for _, _, declared in rules(CSS) for name in declared}
        self.assertFalse(written & {"content", "text-transform", "text-overflow", "overflow", "opacity", "visibility",
                                    "max-height", "text-indent", "white-space", "-webkit-line-clamp", "counter-reset"})
        self.assertFalse([s for _, s, d in rules(CSS) if d.get("display") == "none"])

    def test_a3_the_page_check_finds_every_line_of_the_public_copy(self):
        for block, form, markup in everything():
            words, lines = the_copy(block, form), []
            lines += [words[n] for n in ("headline",) if n in words] + words.get("intro", []) + words.get("body", [])
            for one in entries_of(words):
                lead = "%s " % one["number"] if "number" in one else "- "
                lines.append(lead + ("**%s** " % one["title"] if "title" in one else "") + one["text"])
            lines += words.get("closing", [])
            if "cta" in words:
                lines += ["[%s](%s)" % (words["cta"]["label"], words["cta"].get("href", "#join")), words["cta"]["microcopy"]]
            page = " ".join(Page(markup).words)
            wanted = validate_page.copy_candidates("\n".join(lines))
            self.assertGreaterEqual(len(wanted), len(lines))
            self.assertEqual([c for c in wanted if validate_page.norm_text(c) not in page], [], block)

    def test_a3_copy_is_text_never_markup(self):
        said = 'Say <b>"yes" & mean it</b> {{headline}} \'now\'.'
        page = Page(render("benefit-arch", words={"headline": said, "body": [said]}))
        self.assertEqual(page.words, (said + " " + said).split())
        self.assertNotIn("b", [t for t, _ in page.tags])

    def test_the_caption_on_the_photo_is_the_headline_or_the_opening_sentence(self):
        def caption(words):
            return re.search(r"<figcaption.*?>\s*<(\w+).*?>(.*?)</\1>", render("benefit-caption", words=words), re.S).groups()
        self.assertEqual(caption(the_copy("benefit-caption", 1))[0], "h2")
        self.assertEqual(caption(the_copy("benefit-caption", 0)), ("p", "Hear the whole story at dinner."))
        self.assertEqual(caption({"body": ["Dr. Reed. Has time."]}), ("p", "Dr. Reed. Has time."))
        self.assertEqual(caption({"body": ["No stop at all", "More."]}), ("p", "No stop at all"))

    def test_the_button_goes_to_the_checkout_or_opens_the_popup(self):
        link = [t for t in Page(render("what-rule-rows")).tags if t[1].get("class") == "sl-cta"]
        self.assertEqual(link, [("a", {"class": "sl-cta", "href": COPY["what"][1]["cta"]["href"]})])
        button = [t for t in Page(render("benefit-arch")).tags if t[1].get("class") == "sl-cta"]
        self.assertEqual(button, [("button", {"class": "sl-cta", "type": "button", "data-sl-popup-open": "sl-interest"})])


class Refusals(unittest.TestCase):
    def refuses(self, message, block, error=offer.SectionError, **changed):
        words = dict(the_copy(block, 1), **changed.pop("words", {}))
        words = {name: value for name, value in words.items() if value is not None}
        given = dict(section="7", copy=words, pictures=the_pictures(block, words), slots=SLOTS)
        with mock.patch("builtins.open", side_effect=AssertionError("a refused section opened a file")):
            with self.assertRaisesRegex(error, message):
                offer.render_section(block, **dict(given, **changed))

    def test_a4_undeclared_or_missing_parts_are_refused_by_name(self):
        for block, spec in offer.BLOCKS.items():
            self.refuses(r"%s does not declare the copy block 'testimonial'" % block, block, words={"testimonial": "x"})
            self.refuses(r"%s does not declare the picture slot 'extra'" % block, block, pictures={"extra": ["IMG-01"]})
            for name, rule in spec["copy"].items():
                if rule["required"]:
                    self.refuses(r"%s needs the copy block '%s'" % (block, name), block, words={name: None})
            for name, rule in spec["pictures"].items():
                if rule["required"]:
                    self.refuses(r"%s needs the picture slot '%s'" % (block, name), block, pictures={})
                    self.refuses(r"%s needs the picture slot '%s'" % (block, name), block, pictures={name: []})
        self.refuses(r"who-circles does not declare the copy block 'cta'", "who-circles", words={"cta": {"label": "Go"}})
        with self.assertRaisesRegex(offer.SectionError, "no section 'hero-circle'"):
            offer.render_section("hero-circle", "1", {})

    def test_a4_a_part_of_the_wrong_shape_is_refused_by_name(self):
        five = the_copy("steps-rail", 1)["steps"][:5]
        self.refuses(r"'body' as a list", "benefit-arch", words={"body": "one string"})
        self.refuses(r"not words in 'body'", "benefit-arch", words={"body": ["fine", " "]})
        self.refuses(r"not words in 'headline'", "benefit-arch", words={"headline": 7})
        self.refuses(r"steps field 'text'", "steps-rail", words={"steps": five[:4] + [{"number": "5."}]})
        self.refuses(r"does not declare the steps field 'icon'", "steps-rail",
                     words={"steps": five[:4] + [dict(five[4], icon="star")]})
        self.refuses(r"has the number '4\.' where 'steps' needs 5", "steps-rail", words={"steps": five[:4] + [five[3]]})
        self.refuses(r"needs the cta field 'label'", "benefit-arch", words={"cta": {"href": "#join"}})
        self.refuses(r"one of href and popup", "benefit-arch", words={"cta": {"label": "Go"}})
        self.refuses(r"one of href and popup", "benefit-arch", words={"cta": {"label": "Go", "href": "#a", "popup": "b"}})
        self.refuses(r"refuses 'javascript:x' as 'cta\.href'", "benefit-arch",
                     words={"cta": {"label": "Go", "href": "javascript:x"}})
        self.refuses(r"the ground 'accent'", "benefit-arch", ground="accent")
        self.refuses(r"section id", "benefit-arch", section=" ")

    def test_a4_a_picture_it_cannot_show_is_refused_by_name(self):
        self.refuses(r"takes 1 or 4 picture", "who-circles", pictures={"portrait": ["IMG-01", "IMG-02"]})
        self.refuses(r"takes 1 picture", "benefit-arch", pictures={"photo": ["IMG-01", "IMG-02"]})
        self.refuses(r"slot IMG-99 is not in the image-map", "benefit-arch", offer.image_slots.ImageSlotError,
                     pictures={"photo": ["IMG-99"]})
        self.refuses(r"'field' only behind", "steps-rail", ground="ground_dark")
        self.refuses(r"'field' only behind", "steps-rail", words={"intro": None})

    def test_a_field_is_left_out_quietly_where_none_was_made(self):
        for block in ("what-icon-rows", "steps-rail", "steps-two-groups", "what-grouped-panels"):
            self.assertNotIn("<img", render(block, pictures={}))


class InFullOnAPhone(unittest.TestCase):
    LISTS = [b["id"] for b in IDS if b["role"] in ("what", "how-to")]

    def test_a6_five_to_ten_entries_all_render_in_full(self):
        self.assertEqual(len(self.LISTS), 6)
        for block in self.LISTS:
            words = the_copy(block, 1)
            name = "steps" if "steps" in words else "inclusions"
            for count in range(4, 12):
                words[name] = [dict((words[name] * 3)[n], text="Entry %d says all of this." % (n + 1),
                                    **({"number": "%d." % (n + 1)} if name == "steps" else {})) for n in range(count)]
                if count not in range(5, 11):
                    with self.assertRaisesRegex(offer.SectionError, "%s takes 5 to 10 entries .* not %d" % (block, count)):
                        render(block, words=words)
                    continue
                page = Page(render(block, words=words))
                self.assertEqual(page.words, words_of(words))
                self.assertEqual(len(page.named("sl-offer-item")), count)
                self.assertEqual(len(page.named("sl-offer-entry")), count)

    def test_a6_the_phone_shows_one_column(self):
        phone = {}
        for media, selector, declared in rules(CSS):
            if not media:
                for one in selector.split(", "):
                    phone.setdefault(one, {}).update(declared)
            else:
                self.assertRegex(media, r"^@media \(min-width: \d+rem\)$")
        for name in ("list", "groups", "inner", "words", "entry"):
            self.assertEqual(phone[".sl-offer .sl-offer-" + name]["grid-template-columns"], "minmax(0, 1fr)")
        side_by_side = {s: d["grid-template-columns"] for s, d in phone.items()
                        if d.get("grid-template-columns", "minmax(0, 1fr)") != "minmax(0, 1fr)"}
        self.assertEqual(side_by_side, {'.sl-offer[data-block="what-icon-rows"] .sl-offer-item': "auto minmax(0, 1fr)"})
        self.assertFalse([s for s, d in phone.items() if {"float", "grid-auto-flow", "columns"} & set(d)
                          or d.get("display") in ("flex", "inline-block", "inline")])

    def test_a6_no_height_is_fixed(self):
        tall = {d["height"] for _, _, d in rules(CSS) if "height" in d}
        self.assertEqual(tall, {"auto", "100%", "calc(100% + var(--sl-section-rhythm))", "var(--sl-space-8)"})
        self.assertEqual([s for _, s, d in rules(CSS) if d.get("height") == "var(--sl-space-8)"], [".sl-offer .sl-offer-icon"])

    def test_a6_an_icon_stands_beside_its_words_never_for_them(self):
        markup = render("what-icon-rows")
        page, count = Page(markup), len(COPY["what"][1]["inclusions"])
        self.assertEqual(len(page.named("sl-offer-icon")), count)
        self.assertTrue(all(i["aria-hidden"] == "true" for i in page.named("sl-offer-icon")))
        self.assertEqual(len(re.findall(r"</svg>\s*<div class=\"sl-offer-entry\">\s*<strong[^>]*>[^<]+</strong>\s*"
                                        r"<p[^>]*>[^<]+</p>", markup)), count)

    def test_the_icon_follows_the_words_of_the_entry(self):
        by_path = {icon["path"]: icon["id"] for icon in offer.ICONS}
        got = [by_path[offer._icon(entry)] for entry in COPY["what"][1]["inclusions"]]
        self.assertEqual(got, ["lens", "page", "page", "calendar", "speech", "book"])
        self.assertEqual(by_path[offer._icon({"text": "Something nobody drew."})], "check")

    def test_two_reading_groups_share_one_numbering(self):
        page = Page(render("steps-two-groups"))
        self.assertEqual([a["start"] for t, a in page.tags if t == "ol"], ["1", "4"])
        self.assertEqual([a["data-ground"] for a in page.named("sl-offer-panel")], ["ground_dark", "ground_light"])


class BannedPatterns(unittest.TestCase):
    def test_a7_no_emoji_and_no_circled_number(self):
        for sample in "✅★❶①➤\U0001f600":
            self.assertRegex(sample, EMOJI)
        for folder, _, names in os.walk(OFFER):
            for name in names:
                if name.endswith((".html", ".css", ".json", ".py")) and "tests" not in folder:
                    self.assertNotRegex(_read(folder, name), EMOJI, name)
        for block, _, markup in everything():
            self.assertNotRegex(markup, EMOJI, block)

    def test_a7_step_numbers_are_plain_type(self):
        for block in ("steps-rail", "steps-numbered-rows", "steps-two-groups"):
            page = Page(render(block))
            self.assertEqual(page.named("sl-offer-number"), [{"class": "sl-offer-number"}] * 7)
            self.assertFalse(page.named("sl-offer-icon"))
        for _, selector, declared in rules(CSS):
            if "sl-offer-number" in selector:
                self.assertLessEqual(set(declared), {"font-family", "font-size", "font-weight", "line-height"}, selector)
            self.assertFalse(re.search(r"::|:before|:after", selector), "a drawn badge")

    def test_a7_the_rail_is_broad_and_in_the_accent(self):
        rails = [d["border-inline-start"] for _, s, d in rules(CSS) if "border-inline-start" in d]
        self.assertEqual(rails, ["var(--sl-space-2) solid var(--sl-color-accent)"])
        steps = tokens.resolve_tokens(BRANDS["test_alpha"], foundation=True)["foundation"]["spacing_px"]
        self.assertGreaterEqual(steps[1], 8)


if __name__ == "__main__":
    unittest.main()
