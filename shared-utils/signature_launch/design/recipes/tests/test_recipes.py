"""Deterministic tests for the ten layouts and the layout chooser (D07).

Every brand and every intake here is fictional and TEST-ONLY.
"""

import copy
import importlib.util
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DESIGN = os.path.abspath(os.path.join(HERE, "..", ".."))
SKILL71 = os.path.abspath(os.path.join(DESIGN, "..", "..", "..", "71-blackceo-signature-page"))


def _load(name, *parts):
    spec = importlib.util.spec_from_file_location(name, os.path.join(*parts))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as handle:
        return json.load(handle)


recipes = _load("sl_recipes", DESIGN, "recipes", "recipes.py")
art = _load("sl_art_direction", DESIGN, "art_direction", "art_direction.py")
composition = _load("s71_composition", SKILL71, "scripts", "composition.py")
design_style = _load("s71_design_style", SKILL71, "scripts", "design_style.py")

DOCUMENT = recipes.load()
LAYOUTS = DOCUMENT["layouts"]
BY_ID = {layout["id"]: layout for layout in LAYOUTS}
IDS = _json(DESIGN, "blocks", "BLOCK-IDS.json")
DIRECTIONS = {d["id"]: d for d in art.load_directions()}
SEQUENCE = {form: _json(SKILL71, "references", "copy-specs", form + "-v6.json")["sequence"]
            for form in ("standard", "long-form")}
ALPHA = _json(DESIGN, "tests", "fixtures", "brand_test_alpha.json")
PAGES = [(kind, form) for kind, forms in DOCUMENT["page_kinds"].items() for form in forms]


def brand(**cues):
    return dict(copy.deepcopy(ALPHA), composition_cues=cues)


def intake(kind="sales", form="standard", style="A"):
    return {"run_id": "TEST-ONLY", "page_kind": kind, "copy_version": form, "design_style": style}


def used(layout, form):
    return {row["treatment"] for row in layout["forms"][form]} - {None}


def differing(one, two, form, leave_out=()):
    return sum(a["block"] != b["block"] for a, b in zip(one["forms"][form], two["forms"][form])
               if a["section"] not in leave_out)


def plan(rows, bands_are_pictures):
    """The section plan the wireframe stage writes for these rows, for Skill 71's own budget reader.

    A light field or band behind a section can be planned as a picture slot or as the
    section's backdrop; the budget must hold both ways.
    """
    out = []
    for row in rows:
        section, treatment = {"section_id": row["section"]}, row["treatment"]
        if treatment and "band" in composition.counts_as(treatment) and not bands_are_pictures:
            section["treatment"] = treatment
        elif treatment:
            slot = "IMG-" + row["section"]
            section.update(image_slot_ids=[slot], slot_labels={slot: {"treatment": treatment}})
        out.append(section)
    return out


def budget(layout, form, style, brand_file=None):
    cues = composition.composition_cues(brand_file or {}, style)
    return [line for bands_are_pictures in (True, False) for line in composition.budget_failures(
        composition.plan_sections(plan(layout["forms"][form], bands_are_pictures)), cues)]


class Layouts(unittest.TestCase):
    """D07-A1, D07-A2 and D07-A3: the data."""

    def test_the_ten_layouts_are_the_fixed_ones(self):
        self.assertEqual([{"id": one["id"], "name": one["name"]} for one in LAYOUTS], IDS["layouts"])
        self.assertEqual(len(BY_ID), 10)
        kinds = _json(SKILL71, "references", "page-kinds.json")["kinds"]
        self.assertEqual(DOCUMENT["page_kinds"], {kind: kinds[kind]["copy_versions"] for kind in kinds})

    def check_order(self, layout):
        self.assertEqual({form: [row["section"] for row in rows] for form, rows in layout["forms"].items()},
                         SEQUENCE)

    def test_every_layout_has_every_section_in_the_copy_specs_order(self):
        self.assertEqual({form: len(ids) for form, ids in SEQUENCE.items()}, {"standard": 12, "long-form": 15})
        for layout in LAYOUTS:
            with self.subTest(layout["id"]):
                self.check_order(layout)

    def test_a_missing_an_extra_or_a_moved_section_fails(self):
        def missing(rows):
            rows.pop(4)

        def extra(rows):
            rows.insert(5, dict(rows[4], section="5A"))

        def moved(rows):
            rows.insert(3, rows.pop(7))

        for break_it, form in itertools.product((missing, extra, moved), SEQUENCE):
            layout = copy.deepcopy(LAYOUTS[0])
            break_it(layout["forms"][form])
            with self.subTest(break_it.__name__, form=form), self.assertRaises(AssertionError):
                self.check_order(layout)

    def test_every_row_names_a_real_design_for_its_section_a_treatment_and_a_ground(self):
        role = {block["id"]: block["role"] for block in IDS["blocks"]}
        grounds = art.tokens.resolve_tokens(ALPHA)["colors"]
        drawn = {}
        for layout, form in itertools.product(LAYOUTS, SEQUENCE):
            for row in layout["forms"][form]:
                with self.subTest(layout["id"], form=form, section=row["section"]):
                    self.assertEqual(role[row["block"]], composition.section_role(row["section"]))
                    self.assertIn(row["ground"], grounds)
                    self.assertIn(row["treatment"], composition.treatment_ids() + [None])
                    # one section design always carries its picture the same way
                    self.assertEqual(drawn.setdefault(row["block"], row["treatment"]), row["treatment"])
                    if row["treatment"] in ("overlay-dark-scrim", "band-over-texture"):
                        self.assertEqual(row["ground"], "ground_dark")
                    if row["treatment"] in ("overlay-light", "band-light-field"):
                        self.assertEqual(row["ground"], "ground_light")

    def test_no_three_sections_in_a_row_share_a_ground(self):
        for layout, form in itertools.product(LAYOUTS, SEQUENCE):
            grounds = [row["ground"] for row in layout["forms"][form]]
            for three in zip(grounds, grounds[1:], grounds[2:]):
                self.assertEqual(len(set(three)), 2, (layout["id"], form))

    def test_every_layout_passes_the_budget_for_every_style_it_claims(self):
        for layout, form in itertools.product(LAYOUTS, SEQUENCE):
            self.assertTrue(layout["suits_styles"])
            for style in layout["suits_styles"]:
                with self.subTest(layout["id"], form=form, style=style):
                    self.assertEqual(budget(layout, form, style), [])
                    # Skill 71's own limit on round photos, with the fewest personas section 6 may hold
                    slots = [{"shape": "circle" if row["treatment"] == "mask-circle" else "rect"}
                             for row in layout["forms"][form] if row["treatment"]
                             for _ in range(3 if row["section"] == "6" else 1)]
                    self.assertEqual(design_style.slot_failures(style, slots), [])

    def test_a_style_a_layout_does_not_claim_would_fail_its_budget(self):
        for layout, form in itertools.product(LAYOUTS, SEQUENCE):
            for style in {"A", "B", "C"} - set(layout["suits_styles"]):
                self.assertTrue(budget(layout, form, style), (layout["id"], form, style))

    def test_skill_71_keeps_every_treatment_a_layout_declares(self):
        for layout, form in itertools.product(LAYOUTS, SEQUENCE):
            rows = [row for row in layout["forms"][form] if row["treatment"]]
            resolved = composition.assign_treatments(
                [{"section_id": row["section"], "slots": [{"treatment": row["treatment"]}]} for row in rows])
            self.assertEqual([[(s["treatment"], s["source"]) for s in entry["slots"]] for entry in resolved],
                             [[(row["treatment"], "declared")] for row in rows])

    def test_every_pair_differs_in_at_least_half_of_its_sections(self):
        for (one, two), form in itertools.product(itertools.combinations(LAYOUTS, 2), SEQUENCE):
            with self.subTest(one["id"], other=two["id"], form=form):
                # Section 5 is left out of the count: copy written as 5A, 5B and 5C is drawn with
                # one shared design, and the pair must still differ by half.
                self.assertGreaterEqual(differing(one, two, form, ("5",)) * 2, len(SEQUENCE[form]))

    def test_every_art_direction_has_two_layouts_in_every_style_it_suits(self):
        for direction in DIRECTIONS.values():
            for style in direction["suits_styles"]:
                fits = [one["id"] for one in LAYOUTS
                        if style in one["suits_styles"] and direction["id"] in one["art_directions"]]
                self.assertGreaterEqual(len(fits), 2, (direction["id"], style))
        self.assertLessEqual({d for one in LAYOUTS for d in one["art_directions"]}, set(DIRECTIONS))

    def test_a_cut_photo_is_never_offered_to_a_direction_that_avoids_it(self):
        avoids = {d["id"] for d in DIRECTIONS.values() if "cut" in " ".join(d["avoid"])}
        self.assertEqual(avoids, {"warm-community", "heritage-classic"})
        for layout in LAYOUTS:
            if "mask-diagonal" in used(layout, "standard") | used(layout, "long-form"):
                self.assertFalse(avoids & set(layout["art_directions"]), layout["id"])


class Choosing(unittest.TestCase):
    """D07-A4 and D07-A5: the chooser."""

    def every_case(self):
        """Every page, style and direction, with no treatment forbidden and with each one forbidden."""
        bans = [()] + [(one,) for one in composition.treatment_ids()]
        for (kind, form), direction, ban in itertools.product(PAGES, DIRECTIONS.values(), bans):
            for style in direction["suits_styles"]:
                fits = {one["id"] for one in LAYOUTS if style in one["suits_styles"]
                        and direction["id"] in one["art_directions"] and not used(one, form) & set(ban)}
                yield brand(forbidden=list(ban)), intake(kind, form, style), direction, fits

    def test_forbidden_and_last_layouts_are_never_returned_while_another_fits(self):
        only_one = refused = 0
        for client, page, direction, fits in self.every_case():
            form, style = page["copy_version"], page["design_style"]
            if not fits:
                refused += 1
                with self.assertRaisesRegex(ValueError, "the brand forbids"):
                    recipes.choose(client, page, direction)
                continue
            for last in [None] + list(BY_ID):
                got, reason = recipes.choose(client, page, direction, last)
                self.assertEqual((got, reason), recipes.choose(client, page, direction, last))
                self.assertIn(got["id"], fits)
                self.assertEqual(budget(got, form, style, client), [])
                if fits == {last}:
                    only_one += 1
                    self.assertIn("no other layout fits, so this client's last one is used again", reason)
                else:
                    self.assertNotEqual(got["id"], last)
                    self.assertEqual("this client's last layout, was left out" in reason, last in fits)
        self.assertTrue(only_one)
        self.assertTrue(refused)

    def test_a_client_never_gets_the_same_layout_twice_in_a_row(self):
        for direction in DIRECTIONS.values():
            for style in direction["suits_styles"]:
                last = None
                for _ in range(6):
                    got, _ = recipes.choose(ALPHA, intake(style=style), direction, last)
                    self.assertNotEqual(got["id"], last)
                    last = got["id"]

    def test_the_brands_own_preference_ranks_before_the_directions(self):
        direction = DIRECTIONS["bold-stage"]
        self.assertEqual(recipes.choose(brand(), intake(), direction)[0]["id"], "spotlight")
        got, reason = recipes.choose(brand(preferred=["overlay-light"]), intake(), direction)
        self.assertIn("overlay-light", used(got, "standard"))
        self.assertIn("a photo treatment the brand prefers (1 of 12)", reason)

    def test_only_the_layouts_that_lack_the_fewest_pictures_stay(self):
        direction = DIRECTIONS["bold-stage"]  # style A: Cover Story, Spotlight and Bold Bands
        choose = lambda short, last=None: recipes.choose(ALPHA, dict(intake(), pictures_short=short), direction, last)  # noqa: E731
        usual = recipes.choose(ALPHA, intake(), direction)
        self.assertEqual(choose({}), usual)
        got, reason = choose({"spotlight": 1, "bold-bands": 1}, "cover-story")
        self.assertEqual(got["id"], "cover-story", "a layout with no room is not taken in place of the last one")
        self.assertIn("it lacks the fewest pictures (0)", reason)
        self.assertEqual(choose({"cover-story": 2, "spotlight": 1, "bold-bands": 4})[0]["id"], "spotlight")

    def test_same_inputs_same_layout_same_printed_reason(self):
        inputs = (brand(forbidden=["mask-circle"]), intake(style="A"), DIRECTIONS["editorial-luxe"], "heirloom")
        before = copy.deepcopy(inputs)
        first = recipes.choose(*inputs)
        reordered = {key: inputs[1][key] for key in reversed(list(inputs[1]))}
        self.assertEqual(first, recipes.choose(copy.deepcopy(inputs[0]), reordered, *inputs[2:]))
        self.assertEqual(inputs, before)
        self.assertEqual(first[0]["id"], "cover-story")
        self.assertEqual(first[1], (
            "Cover Story, because it suits the page kind sales, the standard copy form, the client's style A and "
            "the Editorial Luxe direction and it uses no treatment the brand forbids (mask-circle) and it has the "
            "most sections in a photo treatment the direction favors (6 of 12) and Heirloom, this client's last "
            "layout, was left out."))

    def test_a_full_tie_takes_file_order_and_says_so(self):
        direction = dict(DIRECTIONS["editorial-luxe"], photo_treatments=[])
        got, reason = recipes.choose(ALPHA, intake(), direction)
        self.assertEqual(got["id"], "cover-story")
        self.assertTrue(reason.endswith("it comes first among the layouts still level."), reason)

    def test_an_unknown_or_missing_value_is_refused_by_name(self):
        good = intake()
        for field, value in (("page_kind", None), ("page_kind", "webinar"), ("copy_version", None),
                             ("copy_version", "thank-you"), ("design_style", None), ("design_style", "D")):
            with self.subTest(field, value=value), self.assertRaisesRegex(ValueError, field):
                recipes.choose(ALPHA, dict(good, **{field: value}), DIRECTIONS["bold-stage"])
        with self.assertRaisesRegex(ValueError, "copy_version 'standard' is not a copy form of the page kind opt_in"):
            recipes.choose(ALPHA, intake("opt_in"), DIRECTIONS["bold-stage"])
        with self.assertRaisesRegex(ValueError, "last_layout 'cover_story'"):
            recipes.choose(ALPHA, good, DIRECTIONS["bold-stage"], "cover_story")
        with self.assertRaisesRegex(ValueError, "style A with the art direction Warm Community"):
            recipes.choose(ALPHA, good, DIRECTIONS["warm-community"])


class CommandLine(unittest.TestCase):
    """D07-A5: the reason is printed."""

    def run_it(self, client, page, *extra):
        with tempfile.TemporaryDirectory() as folder:
            files = {"brand": client, "intake": page, "answers": {"answers": {"audience": {
                "value": "Consultants who sell to corporate teams", "status": "provided"}}}}
            args = []
            for name, content in files.items():
                path = os.path.join(folder, name + ".json")
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(content, handle)
                args += ["--" + name, path]
            return subprocess.run([sys.executable, os.path.join(DESIGN, "recipes", "recipes.py"), *args, *extra],
                                  capture_output=True, text=True)

    def test_it_prints_the_choice_and_the_reason_the_same_way_twice(self):
        first, again = (self.run_it(ALPHA, intake(), "--last-layout", "spotlight") for _ in range(2))
        self.assertEqual((first.returncode, first.stderr), (0, ""))
        self.assertEqual(first.stdout, again.stdout)
        layout, reason = recipes.choose(ALPHA, intake(), DIRECTIONS["modern-authority"], "spotlight")
        lines = first.stdout.splitlines()
        self.assertEqual(lines[0], "direction: modern-authority")
        self.assertEqual(lines[2:], ["layout: " + layout["id"], "reason: " + reason])

    def test_a_refusal_prints_why_and_no_layout(self):
        refused = self.run_it(brand(forbidden=["caption-over-photo"]), intake())
        self.assertEqual((refused.returncode, refused.stdout), (1, ""))
        self.assertIn("REFUSED: every layout that suits style A", refused.stderr)
        self.assertIn("(caption-over-photo)", refused.stderr)


if __name__ == "__main__":
    unittest.main()
