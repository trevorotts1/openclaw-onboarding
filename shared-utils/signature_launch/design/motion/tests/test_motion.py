"""Motion kit (spec piece D09, rows A1 to A5)."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MOTION = os.path.dirname(HERE)
DESIGN = os.path.dirname(MOTION)
TOOLS = os.path.abspath(os.path.join(DESIGN, "..", "..", "..", "06-ghl-install-pages", "tools"))
WAIT = ".sl-motion-wait"
NO_PREFERENCE = "(prefers-reduced-motion: no-preference)"
MOVES = {"transition", "translate", "rotate", "scale", "transform", "scroll-behavior", "offset"}
# All a rule may set without the waiting class. None of these can hide a word or fade it.
SAFE = {"box-shadow", "outline", "text-decoration", "text-decoration-thickness", "text-underline-offset",
        "transition"}


def _read(*relpath):
    with open(os.path.join(*relpath), encoding="utf-8") as handle:
        return handle.read()


def _load(name, folder, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(folder, filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # ghl_method.py's dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


CSS = _read(MOTION, "motion.css")
JS = _read(MOTION, "motion.js")


def css_rules(css, media=()):
    """[(the @ lines around the rule, its selectors, {property: value})], in file order."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules, at = [], 0
    while "{" in css[at:]:
        opened = css.index("{", at)
        head, depth, end = css[at:opened].strip(), 1, opened + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        body = css[opened + 1:end - 1]
        if head.startswith("@"):
            rules += css_rules(body, media + (head,))
        else:
            pairs = [line.split(":", 1) for line in body.split(";") if line.strip()]
            rules.append((media, [s.strip() for s in head.split(",")],
                          {name.strip(): value.strip() for name, value in pairs}))
        at = end
    return rules


RULES = css_rules(CSS)


def wrongly_hiding(rules):
    """Selectors that could hide or fade something no script has marked."""
    return [selector for _, selectors, body in rules for selector in selectors
            if WAIT not in selector.replace(":not(%s)" % WAIT, "") and not set(body) <= SAFE
            # The lively button's lift is a move of two pixels on hover, not a hiding rule.
            and not (selector.endswith(":hover") and body == {"translate": "0 -2px"})]


def moving_under_reduce(rules):
    """Rules that still move something for a visitor who asked for less motion."""
    return [selectors for media, selectors, body in rules
            if any(name in MOVES or name.startswith(("animation", "transition-")) for name in body)
            and not any(NO_PREFERENCE in line for line in media)]


class WordsFirst(unittest.TestCase):
    def test_a1_a_hiding_rule_applies_only_under_the_class_the_script_adds(self):
        self.assertEqual(wrongly_hiding(RULES), [])
        hiding = [body for _, selectors, body in RULES if any(WAIT in s for s in selectors)]
        self.assertTrue(any(body.get("opacity") == "0" for body in hiding))
        self.assertTrue(any(body.get("visibility") == "hidden" for body in hiding))
        self.assertIn('"%s"' % WAIT[1:], JS)

    def test_a1_the_reader_catches_a_rule_that_hides_without_the_class(self):
        for bad in ("[data-section] { opacity: 0; }", ".sl-motion-soft { opacity: .9 }",
                    "@media screen { .x%s, .y { visibility: hidden; } }" % WAIT, ".x:not(%s) { opacity: 0; }" % WAIT,
                    ".sl-cta:hover { translate: 0 -999px; }", ".a { box-shadow: none; clip-path: inset(50%) }"):
            self.assertEqual(len(wrongly_hiding(css_rules(CSS + bad))), 1, bad)

    def test_a1_a_printed_page_hides_no_section(self):
        for media, selectors, body in RULES:
            if "opacity" in body:
                self.assertIn("@media screen", media[0], selectors)


class LessMotion(unittest.TestCase):
    def test_a4_everything_that_moves_is_off_under_reduce_motion(self):
        self.assertEqual(moving_under_reduce(RULES), [])
        self.assertNotIn("@keyframes", CSS)
        self.assertNotIn(".style", JS)
        self.assertNotIn("animate(", JS)

    def test_a4_the_reader_catches_a_rule_that_still_moves(self):
        for bad in (".x { transition: opacity 1s; }", ".x { animation-name: spin; }",
                    "@media screen and (prefers-reduced-motion: reduce) { .x { translate: 0 1px; } }"):
            self.assertEqual(len(moving_under_reduce(css_rules(CSS + bad))), 1, bad)

    def test_a4_no_section_waits_unseen_under_reduce_motion(self):
        left = [selectors for media, selectors, body in RULES
                if any(WAIT in s for s in selectors) and not any(NO_PREFERENCE in line for line in media)]
        self.assertEqual(left, [['[data-block="sticky-phone-button"]' + WAIT]])


class Looks(unittest.TestCase):
    def test_buttons_and_links_have_a_hover_and_a_keyboard_focus_look(self):
        looks = {selector: body for _, selectors, body in RULES for selector in selectors}
        for one in (".sl-cta", "[data-block] a", "[data-block] button"):
            self.assertIn("text-decoration", looks[one + ":hover"])
            self.assertIn("solid", looks[one + ":focus-visible"]["outline"])

    def test_every_variable_it_reads_is_one_the_foundation_writes(self):
        tokens = _load("sl_tokens_motion", os.path.join(DESIGN, "tokens"), "tokens.py")
        for name in ("alpha", "beta"):
            brand = json.loads(_read(DESIGN, "tests", "fixtures", "brand_test_%s.json" % name))
            page = tokens.page_css(tokens.resolve_tokens(brand, foundation=True))
            written = set(re.findall(r"^  (--sl-[a-z0-9-]+):", page, re.M))
            self.assertLessEqual(set(re.findall(r"var\((--sl-[a-z0-9-]+)", CSS)), written)

    def test_the_levels_are_the_ones_the_art_directions_use(self):
        directions = json.loads(_read(DESIGN, "art_direction", "directions.json"))["directions"]
        styled = set(re.findall(r"\.sl-motion-([a-z]+)", CSS)) - {"wait"}
        self.assertEqual({d["motion"] for d in directions}, styled | {"none"})


class SmallAndAlone(unittest.TestCase):
    def test_a2_the_script_is_under_2_kb(self):
        self.assertLess(os.path.getsize(os.path.join(MOTION, "motion.js")), 2048)

    def test_a2_the_kit_loads_nothing(self):
        for word in ("http", "//", "import", "require", "fetch", "XMLHttp", "Beacon", "WebSocket", "EventSource",
                     "createElement", "innerHTML", "src", "eval", "Function(", "jQuery", "$("):
            self.assertNotIn(word, JS)
        for word in ("url(", "@import", "@font-face"):
            self.assertNotIn(word, CSS)


@unittest.skipUnless(shutil.which("node"), "node executable not available")
class InAPage(unittest.TestCase):
    """The real motion.js on the stand-in page of page_stub.js."""

    def run_page(self, script):
        done = subprocess.run([shutil.which("node"), os.path.join(HERE, "page_stub.js"), script],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a2_a3_every_check_of_the_stand_in_page(self):
        results = self.run_page(os.path.join(MOTION, "motion.js"))
        self.assertEqual({name: got for name, got in results.items() if got is not True}, {})
        for part, least in (("start: ", 8), ("sections: ", 7), ("button: ", 5)):
            self.assertGreaterEqual(len([n for n in results if n.startswith(part)]), least)


@unittest.skipUnless(os.path.isdir(TOOLS), "Skill 6 is not beside this tree (the 999 copy)")
class InsideConvertAndFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.method = _load("sl_ghl_method", TOOLS, "ghl_method.py")
        cls.canvas = _load("sl_ghl_rest_canvas", TOOLS, "ghl_rest_canvas.py")
        tokens = _load("sl_tokens_motion", os.path.join(DESIGN, "tokens"), "tokens.py")
        brand = json.loads(_read(DESIGN, "tests", "fixtures", "brand_test_alpha.json"))
        cls.kit = '<style>\n%s</style>\n<script data-sl-motion="lively">\n%s</script>\n' % (CSS, JS)
        cls.page = "<style>\n%s%s</style>\n%s%s" % (
            tokens.page_css(tokens.resolve_tokens(brand, foundation=True)), _read(DESIGN, "design.css"), cls.kit,
            '<section data-section="1" data-block="hero-type-led"><h1>A clear first line</h1>'
            '<a class="sl-cta" href="#join">Save my seat</a></section>'
            '<div data-block="sticky-phone-button"><a class="sl-cta" href="#join">Save my seat</a></div>')

    def test_a5_a_page_carrying_the_kit_is_direct(self):
        decision = self.method.classify_page_from_html(self.page)
        self.assertEqual(decision.method.value, "direct", decision.reason)

    def test_a5_the_kit_adds_no_signal_of_its_own(self):
        # Three small signals move a page off Convert & Flow; the kit must not spend one.
        self.assertEqual(self.method.derive_page_signals(self.kit), {"html": self.kit})

    def test_a5_the_page_passes_the_fragment_check(self):
        result = self.canvas.lint_ghl_fragment(self.page)
        self.assertEqual((result["ok"], result["errors"], result["warnings"]), (True, [], []))
        self.assertEqual(self.canvas.html_fragment(self.page), self.page)
        self.assertEqual(self.canvas.normalize_entities(self.page), self.page)


if __name__ == "__main__":
    unittest.main()
