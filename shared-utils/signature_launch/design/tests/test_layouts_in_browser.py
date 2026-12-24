"""Every layout, in every style it suits and both copy forms, in a real browser: each passes Skill 71's own layout and composition
checks with the light fields the builder draws, and with UFA_FACES (a folder of typeface files named as Google Fonts names the
family, such as Lora.ttf) the lines of each typeface stay within the line length check. Needs Playwright and UFA_HEADLESS_SHELL
(a headless Chromium). Played: the pictures, and Google Fonts."""
import importlib.util
import io
import itertools
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

import test_assemble as made

assemble, validate_page = made.assemble, made.validate_page
SHELL = os.environ.get("UFA_HEADLESS_SHELL")
FACES = sorted(Path(os.environ.get("UFA_FACES") or os.devnull).glob("*.ttf"))
TEXT = ("In section %s you read what changes for the person this page is written for, in the plain words of the owner, one thought after the "
        "other. Nothing here is hurried, and every sentence says one thing that is true and can be checked by whoever reads it at home.")


@unittest.skipUnless(SHELL and importlib.util.find_spec("playwright"), "needs Playwright and UFA_HEADLESS_SHELL")
class LayoutsInABrowser(unittest.TestCase):
    maxDiff = None

    def page_of(self, folder, layout, form, face=None, style="A"):
        """One page of this layout with copy of a real length, its light fields left to the builder."""
        run = made.Fixture(folder, form=form, layout_id=layout["id"], style=style,
                           brand=dict(made.WARM_BRAND if style == "B" else made.BRAND, fonts=made.FONT_FAMILIES))
        gone, new = set(), []
        for row in run.rows:
            spec, words = made._block(row["block"]), run.copy_map[row["section"]]
            for name, rule in spec["copy"].items():
                if rule["kind"] == "paragraphs" and name != "closing" and row["block"] in assemble.GROUPS["story"].BLOCKS:
                    gone.update(words[name])
                    words[name] = [TEXT % row["section"]] * (3 if row["block"] == "solution-light-field" else 1)
                    new += words[name]
            for slot, rule in spec["pictures"].items():
                if rule["treatment"] == "band-light-field":
                    run.pictures[row["section"]][slot] = assemble.DRAWN_FIELD
        public = [line for line in run.public if line not in gone] + new
        run.write("copy/copy-manifest.json", run.manifest)
        run.write("copy/public-copy.md", "\n\n".join(public) + "\n")
        if face:
            from PIL import ImageFont
            fonts, drawn = json.loads(json.dumps(made.FONT_MAP)), ImageFont.truetype(str(face), 1000)
            fonts["families"]["body"].update(zero_em=drawn.getlength("0") / 1000, average_em=drawn.getlength(TEXT) / len(TEXT) / 1000)
            run.write("font-action-plan/font-map.json", fonts)
        run.build_and_write()
        return (Path(folder) / "responsive-html/index.html").as_uri()

    def play(self, face=None):
        from PIL import Image
        kept = io.BytesIO()
        Image.new("RGB", (1600, 900), "#b08d57").save(kept, "PNG")

        def answer(route):
            address = route.request.url
            if "fonts.googleapis.com" in address and face:
                family = address.split("family=")[1].split(":")[0].split("&")[0].replace("+", " ")
                return route.fulfill(content_type="text/css", body='@font-face { font-family: "%s"; src: url(https://fonts.gstatic.com/face); }' % family)
            if "fonts.gstatic.com" in address and face:
                return route.fulfill(content_type="font/ttf", body=face.read_bytes(), headers={"Access-Control-Allow-Origin": "*"})
            return route.fulfill(content_type="image/png", body=kept.getvalue()) if "/media/" in address else route.abort()
        return answer

    def each_page(self, look, faces=(None,), every_style=False):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright, tempfile.TemporaryDirectory() as folder:
            browser = playwright.chromium.launch(executable_path=SHELL)
            for face in faces:
                context = browser.new_context(reduced_motion="reduce")
                context.route(re.compile("^https?://"), self.play(face))
                page = context.new_page()
                for layout in assemble.recipes.load()["layouts"]:
                    for style, form in itertools.product(layout["suits_styles"] if every_style else layout["suits_styles"][:1], ("standard", "long-form")):
                        name = f"{layout['id']}-{style}-{form}-{face.stem.replace(' ', '-') if face else 'plain'}"
                        look(page, self.page_of(Path(folder) / name, layout, form, face, style), name)
                context.close()
            browser.close()

    def test_every_layout_passes_the_page_checks_of_its_layout(self):
        refused, drawn = [], []

        def look(page, address, name):  # validate_page.py's own checks 10 and composition, at the width it asks them
            brand = json.loads((Path(address.removeprefix("file://")).parents[1] / "private/brand.json").read_text())
            style = json.loads((Path(address.removeprefix("file://")).parents[1] / "intake.json").read_text())["design_style"]
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(address)
            page.evaluate(validate_page.EAGER_JS)
            page.evaluate(validate_page.SCROLL_JS)
            page.wait_for_function(validate_page.ALL_IMAGES_LOADED_JS)
            page.evaluate("document.fonts.ready.then(() => true)")
            drawn.append(page.locator(".sl-field-drawn").count())
            seen = page.evaluate(validate_page.LAYOUT_JS)
            found = validate_page.compute_layout_metrics(seen, validate_page.load_layout_thresholds(brand), reference_width=1440)["failures"]
            found += made.composition.page_failures(seen, made.composition.composition_cues(brand, style))
            refused.extend(f"{name}: {line}" for line in found + validate_page.composition_pixel_failures(page))

        self.each_page(look, FACES[:1] or (None,), every_style=True)
        self.assertGreaterEqual(sum(drawn), 34)
        self.assertEqual(refused, [])

    @unittest.skipUnless(FACES, "needs UFA_FACES")
    def test_the_lines_of_each_typeface_are_as_long_as_the_page_check_asks(self):
        design = made._load("sl_validate_design_lines", made.SCRIPTS / "validate_design.py")
        rules, refused = design.design_rules(made.BRAND), []

        def look(page, address, name):
            screens = {}
            for device, width in rules["widths"].items():  # validate_design.py's measure_screen, without the pictures of the page
                page.set_viewport_size({"width": width, "height": design.PHONE_HEIGHT})
                page.goto(address)
                page.evaluate("document.fonts.ready.then(() => true)")
                self.assertIn("loaded", page.evaluate("Array.from(document.fonts, one => one.status)"), "the typeface is on the page")
                screens[device] = page.evaluate(design.MEASURE_JS, design.GAPS)
                screens[device]["sections"] = [section["rect"] for section in page.evaluate(validate_page.LAYOUT_JS)["sections"]]
                for text in screens[device]["texts"]:
                    text["behind"] = [(255, 255, 255)] * 2
            refused.extend(f"{name}: {line}" for line in design.measured_failures(screens, {}, rules, [])
                           if line.startswith(("line length", "gap")))

        self.each_page(look, FACES)
        self.assertEqual(refused, [])


if __name__ == "__main__":
    unittest.main()
