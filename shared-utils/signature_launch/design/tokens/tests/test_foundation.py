"""Design system 2 foundation tokens (spec piece D01, rows A1 to A7)."""

import copy
import hashlib
import importlib.util
import json
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DESIGN = os.path.abspath(os.path.join(HERE, "..", ".."))


def _load(name, *relpath):
    spec = importlib.util.spec_from_file_location(name, os.path.join(DESIGN, *relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read(*relpath):
    with open(os.path.join(DESIGN, *relpath), "r", encoding="utf-8") as handle:
        return handle.read()


def _brand(name, **extra):
    return dict(json.loads(_read("tests", "fixtures", "brand_%s.json" % name)), **extra)


tokens = _load("sl_tokens_foundation", "tokens", "tokens.py")

# SHA-256 of resolution_to_json() and page_css() at the commit before the foundation. With foundation=False the
# output is that output plus one line, --sl-color-on-accent; without the line it hashes to the old value.
BEFORE = {
    "test_alpha": ("a6d5b0c915d7641c6550c02e356811d87cba5ccb0f6e9fc1e30a47d2c2e6e86b",
                   "2bf75305c1011012177fa0e3ef49a98eef0d2e8fa8f166b8bfea1000cc70b767"),
    "test_beta": ("0c628b9d1ffcd5b891d027a5d023b8592b6586acbc1c998b1829a090c241ea69",
                  "3b76b1921a828dd9f3f91ee73fa9901c190be29a45814ca17dff24482d2aec92"),
}
OLD_GOLDEN = {"test_alpha": "bd3fdc76714b6f83f5c9eecd13943038774e1500d6d9bb9c6fb5b04297526fb8",
              "test_beta": "d0fe5d73ff2a1468a41c49af0eec6f533c6709ab440e7a08319f0e04e12b4112"}
OLD_PAGE_CSS = {"test_alpha": "6c94d786e0f35e06e3062972252b0c21fee06337e2b51ac09d50d1ea9cbef223",
                "test_beta": "e63902213789db7a34aa2aa8272779d96b5bd1dc55e0375964e8d1f7a1d3f436"}


def _without_label_line(css):
    lines = css.splitlines(True)
    kept = [line for line in lines if not re.fullmatch(r"  --sl-color-on-accent: #[0-9A-Fa-f]{6};\n", line)]
    assert len(lines) - len(kept) == 1, css
    return "".join(kept)


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _variables(css):
    return dict(re.findall(r"^  (--sl-[a-z0-9-]+): (.*);$", css, re.M))


def _pair(resolution, text, ground):
    rows = [r for r in resolution["foundation"]["safe_pairs"]
            if (r["text"], r["ground"]) == (text, ground)]
    assert len(rows) == 1, (text, ground, rows)
    return rows[0]


class DefaultIsUnchanged(unittest.TestCase):
    def test_a1_css_is_the_output_before_the_foundation_plus_only_the_label_line(self):
        for name in BEFORE:
            css = tokens.tokens_to_css(tokens.resolve_tokens(_brand(name), foundation=False))
            golden = _read("tokens", "tests", "golden", "brand_%s.css" % name)
            self.assertEqual(css, golden)
            self.assertEqual(_sha(_without_label_line(golden)), OLD_GOLDEN[name], name)

    def test_a1_document_is_unchanged_and_page_css_differs_by_only_that_line(self):
        for name, (json_before, page_before) in BEFORE.items():
            res = tokens.resolve_tokens(_brand(name))
            now = [_sha(tokens.resolution_to_json(res)), _sha(tokens.page_css(res))]
            self.assertEqual(now, [json_before, page_before], name)
            self.assertEqual(_sha(_without_label_line(tokens.page_css(res))), OLD_PAGE_CSS[name], name)


class BrandOwnsTheValues(unittest.TestCase):
    def test_a2_two_brands_give_two_documents_from_their_own_values(self):
        alpha, beta = (tokens.resolve_tokens(_brand(n), foundation=True)["foundation"] for n in BEFORE)
        self.assertNotEqual(alpha["safe_pairs"], beta["safe_pairs"])
        self.assertNotEqual(alpha["readable_text"], beta["readable_text"])

    def test_a2_no_color_or_font_value_in_the_code(self):
        fonts = set()
        for name in ("test_alpha", "test_beta", "incomplete"):
            brand = _brand(name)
            fonts.update(brand["banned_fonts"], brand["fonts"].values())
        fonts.discard("CLIENT_MUST_SUPPLY")
        self.assertGreater(len(fonts), 10)
        for path in (("tokens", "tokens.py"), ("foundation.json",), ("blocks", "BLOCK-IDS.json")):
            text = _read(*path)
            self.assertEqual(re.findall(r"#[0-9A-Fa-f]{3,8}\b|\b(?:rgb|hsl)a?\(\s*\d", text), [], path)
            self.assertEqual([f for f in fonts if f.lower() in text.lower()], [], path)


class SafePairs(unittest.TestCase):
    def test_a3_never_and_large_type_only(self):
        alpha = tokens.resolve_tokens(_brand("test_alpha"), foundation=True)
        white_on_light = _pair(alpha, "logo_white", "ground_light")
        self.assertLess(white_on_light["contrast"], 3)
        self.assertEqual(white_on_light["use"], "never")
        light_on_accent = _pair(alpha, "ground_light", "accent")
        self.assertTrue(3 <= light_on_accent["contrast"] < 4.5)
        self.assertEqual(light_on_accent["use"], "large type only")
        self.assertEqual(_pair(alpha, "ground_dark", "ground_light")["use"], "body")

    def test_every_text_color_is_judged_on_every_ground(self):
        brand = _brand("test_alpha")
        # An extra palette key may carry a role's name; it must not replace that role.
        brand["palette"] = dict(brand["palette"], accent="#123456")
        pairs = tokens.resolve_tokens(brand, foundation=True)["foundation"]["safe_pairs"]
        grounds = {"accent", "ground_dark", "ground_light", "palette.accent"}
        self.assertEqual({(p["text"], p["ground"]) for p in pairs},
                         {(t, g) for g in grounds for t in grounds | {"logo_black", "logo_white"}})
        self.assertEqual(len(pairs), 24)
        self.assertEqual({p["ground_color"] for p in pairs if p["ground"] == "accent"}, {"#AA8800"})

    def test_the_ratio_is_the_wcag_ratio_and_is_never_rounded_up_to_a_limit(self):
        self.assertAlmostEqual(tokens.contrast("#000000", "#FFFFFF"), 21)
        self.assertAlmostEqual(tokens.contrast("#777777", "#FFFFFF"), 4.478, places=3)
        brand = _brand("test_alpha")
        brand["palette"] = dict(brand["palette"], gold="#6D6D6D", cream="#EFEFEF")  # 4.4999 to 1
        row = _pair(tokens.resolve_tokens(brand, foundation=True), "ground_light", "accent")
        self.assertEqual((row["contrast"], row["use"]), (4.49, "large type only"))

    def test_a_color_that_is_not_hex_is_refused_by_name(self):
        brand = _brand("test_alpha")
        brand["palette"] = dict(brand["palette"], secondary="teal")
        with self.assertRaisesRegex(ValueError, r"palette\.secondary"):
            tokens.resolve_tokens(brand, foundation=True)


class TypeScale(unittest.TestCase):
    def test_a4_eight_sizes_from_one_ratio_never_under_the_floors(self):
        for name in BEFORE:
            res = tokens.resolve_tokens(_brand(name), foundation=True)
            steps = res["foundation"]["type_scale"]
            self.assertEqual(len(steps), 8)
            floors = {"small": 16, "opening": 40}
            css = _variables(tokens.tokens_to_css(res))
            for step in steps:
                floor = floors.get(step["name"], 18)
                smallest = float(re.search(r"[\d.]+(?=rem)", css["--sl-text-" + step["name"]]).group()) * 16
                self.assertGreaterEqual(step["phone_px"], floor)
                self.assertGreaterEqual(smallest, floor)
                self.assertGreaterEqual(step["desktop_px"], step["phone_px"])
                self.assertEqual(css["--sl-leading-" + step["name"]], str(step["line_height"]))
            for one, two in zip(steps[1:], steps[2:]):  # small print is held up by its floor
                self.assertAlmostEqual(two["phone_px"] / one["phone_px"], 1.25, places=2)
                self.assertAlmostEqual(two["desktop_px"] / one["desktop_px"], 1.333, places=2)

    def test_a4_the_fluid_size_meets_both_ends(self):
        body = _variables(tokens.tokens_to_css(
            tokens.resolve_tokens(_brand("test_alpha"), foundation=True)))["--sl-text-body"]
        low, start, slope, high = map(float, re.fullmatch(
            r"clamp\(([\d.]+)rem, ([\d.]+)rem \+ ([\d.]+)vw, ([\d.]+)rem\)", body).groups())
        self.assertAlmostEqual(start * 16 + slope * 3.90, low * 16, places=1)
        self.assertAlmostEqual(start * 16 + slope * 14.40, high * 16, places=1)

    def test_a4_a_brand_size_under_its_floor_is_refused_by_name(self):
        for step, under in (("body", 17), ("small", 15.9), ("opening", 39), ("body", "18"), ("body", float("nan"))):
            with self.assertRaisesRegex(ValueError, r"type_sizes\.%s" % step):
                tokens.resolve_tokens(_brand("test_alpha", type_sizes={step: under}), foundation=True)
        with self.assertRaisesRegex(ValueError, r"type_sizes\.tiny"):
            tokens.resolve_tokens(_brand("test_alpha", type_sizes={"tiny": 30}), foundation=True)

    def test_a_brand_size_on_or_over_its_floor_is_used(self):
        steps = tokens.resolve_tokens(_brand("test_alpha", type_sizes={"body": 22, "small": 17}),
                                      foundation=True)["foundation"]["type_scale"]
        sizes = {s["name"]: (s["phone_px"], s["desktop_px"]) for s in steps}
        self.assertEqual(sizes["body"], (22, 22))
        self.assertEqual(sizes["small"][0], 17)
        self.assertEqual(sizes["lead"][0], 27.5)

    def test_line_lengths(self):
        limits = tokens.resolve_tokens(_brand("test_alpha"), foundation=True)["foundation"]["line_length"]
        got = {d: (v["min_characters"], v["max_characters"]) for d, v in limits.items()}
        self.assertEqual(got, {"phone": (30, 45), "desktop": (45, 75)})


class ColorMixes(unittest.TestCase):
    def test_a5_absent_unless_the_brand_file_says_true(self):
        for extra in ({}, {"allow_own_color_mixes": False}, {"allow_own_color_mixes": "true"}):
            res = tokens.resolve_tokens(_brand("test_alpha", **extra), foundation=True)
            self.assertNotIn("color_mixes", res["foundation"])
            self.assertNotIn("--sl-mix-", tokens.page_css(res))

    def test_a5_each_mix_lists_its_two_brand_colors_and_strength(self):
        res = tokens.resolve_tokens(_brand("test_alpha", allow_own_color_mixes=True), foundation=True)
        mixes = res["foundation"]["color_mixes"]
        css = _variables(tokens.tokens_to_css(res))
        self.assertEqual({k for k in css if k.startswith("--sl-mix-")}, {"--sl-mix-" + m["name"] for m in mixes})
        self.assertGreater(len(mixes), 1)
        for mix in mixes:
            self.assertEqual(mix["color_value"], res["colors"][mix["color"]])
            self.assertEqual(mix["over_value"], res["colors"][mix["over"]])
            self.assertNotEqual(mix["color"], mix["over"])
            self.assertEqual(css["--sl-mix-" + mix["name"]],
                             "color-mix(in srgb, var(--sl-color-%s) %d%%, var(--sl-color-%s))" % (
                                 mix["color"].replace("_", "-"), mix["strength_pct"], mix["over"].replace("_", "-")))


class MissingValues(unittest.TestCase):
    def test_a6_a_missing_color_gives_no_variable_and_is_named(self):
        res = tokens.resolve_tokens(_brand("incomplete", allow_own_color_mixes=True), foundation=True)
        css = tokens.page_css(res)
        self.assertNotIn("None", css)
        self.assertNotIn("accent", css)
        self.assertNotIn("ground-light", css)
        self.assertEqual(res["foundation"]["color_mixes"], [])
        self.assertLessEqual({"palette.gold", "palette.cream"}, {m["field"] for m in res["missing"]})
        self.assertFalse(res["complete"])

    def test_a6_without_the_dark_color_there_is_no_depth(self):
        brand = _brand("test_alpha")
        brand["palette"] = dict(brand["palette"], navy="CLIENT_MUST_SUPPLY")
        res = tokens.resolve_tokens(brand, foundation=True)
        css = tokens.tokens_to_css(res)
        self.assertNotIn("--sl-shadow", css)
        self.assertNotIn("--sl-hairline", css)
        self.assertNotIn("ground-dark", css)
        self.assertIn({"field": "palette.navy", "state": "must_supply"}, res["missing"])


class ReadableLabel(unittest.TestCase):
    POPUP_RULE = ".sl-popup .sl-popup-submit { color: var(--sl-color-on-accent); }"

    def test_a7_the_popup_label_reads_the_safe_pairs_choice(self):
        popup = _load("sl_popup_foundation", "interest_popup", "interest_popup.py")
        markup = popup.render_interest_popup({})
        self.assertLess(markup.index('class="sl-popup"'), markup.index('class="sl-popup-submit"'))
        # design.css sets the label with one class, so this rule wins before or after it.
        self.assertRegex(_read("design.css"), r"(?m)^\.sl-popup-submit \{[^}]*[^-]color: ")
        for name in BEFORE:
            on, off = (tokens.page_css(tokens.resolve_tokens(_brand(name), foundation=f)) for f in (True, False))
            self.assertIn(self.POPUP_RULE, on.splitlines())
            self.assertNotIn("sl-popup", off)
            # Without the foundation the variable still reaches design.css's label rule.
            self.assertEqual(_variables(tokens.tokens_to_css(tokens.resolve_tokens(_brand(name))))["--sl-color-on-accent"],
                             tokens.resolve_tokens(_brand(name), foundation=True)["foundation"]["readable_text"]["accent"])

    def test_a7_white_fails_on_alpha_so_the_label_is_the_brand_dark(self):
        alpha = tokens.resolve_tokens(_brand("test_alpha"), foundation=True)
        self.assertNotEqual(_pair(alpha, "logo_white", "accent")["use"], "body")
        self.assertEqual(_variables(tokens.tokens_to_css(alpha))["--sl-color-on-accent"],
                         alpha["colors"]["ground_dark"])
        beta = tokens.resolve_tokens(_brand("test_beta"), foundation=True)
        self.assertEqual(_pair(beta, "logo_white", "accent")["use"], "body")
        self.assertEqual(_variables(tokens.tokens_to_css(beta))["--sl-color-on-accent"],
                         beta["colors"]["logo_white"])

    def test_a7_the_page_button_uses_the_same_choice(self):
        css = tokens.page_css(tokens.resolve_tokens(_brand("test_beta"), foundation=True))
        self.assertRegex(css, r"\.sl-cta \{[^}]*[^-]color: var\(--sl-color-on-accent\);")

    def test_no_readable_label_is_named_and_never_guessed(self):
        brand = _brand("test_alpha")
        brand["palette"] = dict(brand["palette"], gold="#808080", navy="#6E6E6E", cream="#8A8A8A")
        res = tokens.resolve_tokens(brand, foundation=True)
        self.assertIsNone(res["foundation"]["readable_text"]["accent"])
        self.assertNotIn("--sl-color-on-accent", tokens.page_css(res))
        self.assertIn({"field": "readable_text.accent", "state": "no_safe_pair"}, res["missing"])
        self.assertFalse(res["complete"])
        self.assertNotIn("--sl-color-on-accent", tokens.page_css(tokens.resolve_tokens(brand)))

    def test_an_old_black_page_with_gold_accent_gets_the_readable_label(self):
        # BlackCEO-like: gold #C9A227 fails against white (2.42 to 1); the brand's dark reads on it.
        brand = _brand("test_alpha")
        brand["palette"] = dict(brand["palette"], gold="#C9A227", navy="#1A1A2E")
        res = tokens.resolve_tokens(brand)
        self.assertEqual(_variables(tokens.tokens_to_css(res))["--sl-color-on-accent"], "#1A1A2E")
        self.assertGreaterEqual(tokens.contrast("#1A1A2E", "#C9A227"), 4.5)
        self.assertLess(tokens.contrast("#FFFFFF", "#C9A227"), 3)
        # Without the foundation the readable color is the one design system 2 picks, and nothing new is missing.
        new = tokens.resolve_tokens(brand, foundation=True)
        self.assertEqual(_variables(tokens.tokens_to_css(new))["--sl-color-on-accent"],
                         new["foundation"]["readable_text"]["accent"])
        self.assertEqual(res["missing"], tokens.resolve_tokens(brand, foundation=True)["missing"])
        # A missing accent or a color that is not #RRGGBB writes no line; an old page is never refused.
        self.assertNotIn("--sl-color-on-accent", tokens.tokens_to_css(tokens.resolve_tokens(_brand("incomplete"))))
        odd = _brand("test_alpha")
        odd["palette"] = dict(odd["palette"], gold="gold")
        self.assertNotIn("--sl-color-on-accent", tokens.tokens_to_css(tokens.resolve_tokens(odd)))


class SpaceCornersDepthMotion(unittest.TestCase):
    def test_ten_spacing_steps_hold_every_old_step(self):
        res = tokens.resolve_tokens(_brand("test_alpha"), foundation=True)
        steps = res["foundation"]["spacing_px"]
        self.assertEqual(len(set(steps)), 10)
        self.assertEqual(steps, sorted(steps))
        self.assertTrue(all(px % 4 == 0 for px in steps))
        old = {float(v[:-3]) * 16 for v in tokens.LIBRARY_SPACING.values()}
        self.assertLessEqual(old, set(steps))
        self.assertEqual(_variables(tokens.tokens_to_css(res))["--sl-space-10"], "6rem")

    def test_section_rhythm_is_56_on_a_phone_and_112_on_desktop(self):
        rhythm = tokens.resolve_tokens(_brand("test_alpha"), foundation=True)["foundation"]["section_rhythm"]
        self.assertEqual((rhythm["phone"], rhythm["desktop"]), (56, 112))
        self.assertRegex(rhythm["css"], r"^clamp\(3\.5rem, .*, 7rem\)$")

    def test_corners_follow_the_client_style(self):
        def corners(style):
            css = _variables(tokens.tokens_to_css(
                tokens.resolve_tokens(_brand("test_alpha"), foundation=True, design_style=style)))
            return {k: css["--sl-radius-" + k] for k in ("sm", "md", "lg", "button")}
        self.assertEqual(set(corners("A").values()), {"0"})
        self.assertEqual(corners("B")["button"], "999px")
        self.assertTrue(all(0 < float(corners("C")[k][:-2]) < float(corners("B")[k][:-2]) for k in corners("C")))
        self.assertEqual(corners(None)["md"], tokens.LIBRARY_RADII["md"])
        with self.assertRaisesRegex(ValueError, "design_style"):
            corners("D")

    def test_depth_is_four_levels_and_a_hairline_of_the_brand_dark(self):
        res = tokens.resolve_tokens(_brand("test_alpha"), foundation=True)
        depth = res["foundation"]["shadows"] + [res["foundation"]["hairline"]]
        self.assertEqual(len(set(depth)), 5)
        for value in depth:
            self.assertIn("var(--sl-color-ground-dark)", value)

    def test_three_durations_and_two_easings(self):
        motion = tokens.resolve_tokens(_brand("test_alpha"), foundation=True)["foundation"]["motion"]
        self.assertEqual((len(motion["durations"]), len(motion["easings"])), (3, 2))

    def test_the_page_check_accepts_every_color_the_foundation_writes(self):
        # validate_page.py refuses a page whose CSS holds rgba(), hsl() or a hex the brand does not own.
        brand = _brand("test_alpha", allow_own_color_mixes=True)
        css = tokens.page_css(tokens.resolve_tokens(brand, foundation=True, design_style="C"))
        owned = {v.upper() for v in list(brand["palette"].values()) + list(brand["logo_only_colors"].values())}
        found = re.findall(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\([^()]*\)", css)
        self.assertLessEqual({v.upper() for v in found}, owned)


class Contracts(unittest.TestCase):
    def test_the_documents_match_the_schema(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema is not installed")
        schema = json.loads(_read("tokens", "tokens.schema.json"))
        dark_missing = _brand("test_alpha")
        dark_missing["palette"] = dict(dark_missing["palette"], navy="CLIENT_MUST_SUPPLY")
        banned = _brand("test_alpha", banned_fonts=["Test Sans Body"])
        for brand in (_brand("test_alpha"), _brand("test_beta", allow_own_color_mixes=True),
                      _brand("incomplete"), dark_missing, banned):
            for options in ({}, {"foundation": True}, {"foundation": True, "design_style": "B"}):
                jsonschema.validate(tokens.resolve_tokens(copy.deepcopy(brand), **options), schema)

    def test_the_id_list_is_unique_and_covers_every_section_role(self):
        ids = json.loads(_read("blocks", "BLOCK-IDS.json"))
        every = [entry["id"] for entry in ids["blocks"] + ids["layouts"]]
        self.assertEqual(len(every), len(set(every)))
        self.assertTrue(all(re.fullmatch(r"[a-z]+(-[a-z]+)*", one) for one in every))
        self.assertEqual(len(ids["layouts"]), 10)
        self.assertEqual({b["group"] for b in ids["blocks"]}, {"opening", "story", "offer", "close"})
        count = {}
        for block in ids["blocks"]:
            count[block["role"]] = count.get(block["role"], 0) + 1
        self.assertEqual(count, {"hero": 6, "pain": 4, "solution": 2, "why": 3, "who": 3, "what": 3,
                                 "benefits": 4, "how-to": 3, "founder-letter": 3, "closing-cta": 3, "support": 6})


if __name__ == "__main__":
    unittest.main()
