"""Page assembler (spec piece D13, rows A1 to A7).

Every company, person and address here is fictional and TEST-ONLY. No test opens a browser: the
checks that need measurements stand in for them, and the pure checks of validate_page.py,
composition.py, conversion_check.py, compare_sheet.py, stage_gate.py and Skill 6 run for real.
No test reads a credential, calls a provider or touches the network."""

import copy
import hashlib
import html
import importlib.util
import json
import re
import sys
import types
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ASSEMBLE_FILE = HERE.parent / "assemble.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assemble = _load("sl_assemble_under_test", ASSEMBLE_FILE)
cp = assemble.cp
validate_page = assemble.validate_page
composition = assemble.composition
image_slots = assemble.image_slots
SKILL = assemble.SKILL71
SCRIPTS = SKILL / "scripts"
TOOLS = ASSEMBLE_FILE.parents[3] / "06-ghl-install-pages" / "tools"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TOOLS))
import compare_sheet  # noqa: E402
import ghl_method  # noqa: E402
import ghl_rest_canvas  # noqa: E402
import stage_gate  # noqa: E402
import validate_handoff  # noqa: E402
conversion_check = _load("sl_conversion_check_test", HERE.parent / "conversion" / "conversion_check.py")

PAY = "https://checkout.steadystudio.com/steady-week"
FORM_ID = "frm-fixture-steady-1"
OFFER = "Own Your Week"
REASSURANCE = "No card needed today."
FORM_NAME = "Own Your Week registration"
BRAND = {
    "brand_id": "fixture-own-your-week",
    "source": "Fictional fixture brand for the page assembler tests; never a production brand file.",
    "palette": {"gold": "#AA8800", "navy": "#101828", "cream": "#FAF6ED"},
    "logo_only_colors": {"black": "#000000", "white": "#FFFFFF"},
    "fonts": {"display": "Fixture Serif", "body": "Fixture Sans", "accent": "Fixture Script"},
    "banned_fonts": ["Inter", "Arial", "Helvetica"],
    "font_policy": {"when_brand_fonts_missing": "derive-document"},
    "logo": {"files": "brand/logo.png", "masthead_files": "brand/logo.png"},
    "founder_photos": "brand/founder.png",
    "people_rule": "Fictional people rule for the fixture brand.",
    "page_design_rules": ["This page is an editorial-feeling launch."],
    "layout_thresholds": {
        "single_cta_design": True,
        "card_grid_allowlist": list(assemble.CARD_GRID_ALLOWLIST),
    },
}
WARM_BRAND = dict(BRAND, page_design_rules=["A warm community feeling for a small circle."])
FONT_FAMILIES = {"display": "Playfair Display", "body": "Source Sans 3", "accent": "Jost"}
FONT_MAP = {
    "fonts": dict(FONT_FAMILIES),
    "families": {role: {"family": name, "css2_request":
                        "https://fonts.googleapis.com/css2?family=%s&display=swap" % name.replace(" ", "+")}
                 for role, name in FONT_FAMILIES.items()},
}
# D13FU3: the same map in the shape the font map schema shows, each family with its fall-back stack.
FALLBACK_STACKS = {
    "display": ["Playfair Display", "Georgia", "Times New Roman", "serif"],
    "body": ["Source Sans 3", "Verdana", "Geneva", "sans-serif"],
    "accent": ["Jost", "Trebuchet MS", "sans-serif"],
}
STACKED_FONT_MAP = {
    "fonts": dict(FONT_MAP["fonts"]),
    "families": {role: dict(FONT_MAP["families"][role], fallback_stack=list(FALLBACK_STACKS[role]))
                 for role in ("display", "body", "accent")},
}
SPEC = {}
for _form in ("standard", "long-form"):
    SPEC[_form] = json.loads((SKILL / "references" / "copy-specs" / ("%s-v6.json" % _form))
                             .read_text(encoding="utf-8"))


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _block(block_id):
    group = assemble.GROUP_OF[block_id]
    return assemble.GROUPS[group].BLOCKS[block_id]


class Fixture:
    """One TEST-ONLY run folder for the assembler, built from the real layout and block files."""

    def __init__(self, root, kind="sales", form="standard", style="A", temperature=None,
                 layout_id=None, brand=None, media="ghl"):
        self.root = Path(root)
        self.kind, self.form, self.style = kind, form, style
        self.brand = copy.deepcopy(brand or (WARM_BRAND if style == "B" else BRAND))
        self.intake = {"design_system": 2, "page_kind": kind, "copy_version": form,
                       "design_style": style, "brand_file": "private/brand.json", "test_run": False}
        if temperature:
            self.intake["traffic_temperature"] = temperature
        if kind == "sales":
            self.intake["checkout_url"] = PAY
            self.intake["funnel_handoff"] = {
                "behavior": "form_pop",
                "step_order": ["signature_page", "product_selection_page", "order_form_page"],
                "checkout_attestation": {"url": PAY, "attested_by": "Fixture Owner",
                                         "product": OFFER,
                                         "price": {"amount": 97, "currency": "USD"}},
                "approved_price": {"amount": 97, "currency": "USD"},
            }
        else:
            self.intake["funnel_handoff"] = {
                "behavior": "form_pop",
                "step_order": ["signature_page", "product_selection_page", "order_form_page"],
                "form": {"name": FORM_NAME, "form_id": FORM_ID},
            }
        merged = dict(self.intake)
        self.direction = assemble.art_direction.choose(self.brand, merged)[0]
        if layout_id:
            self.layout = next(one for one in assemble.recipes.load()["layouts"] if one["id"] == layout_id)
        else:
            self.layout = assemble.recipes.choose(self.brand, merged, self.direction)[0]
        self.rows = self.layout["forms"][form]
        self.media = media
        self.build()

    # -- files -----------------------------------------------------------------------------------
    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not isinstance(value, str):
            value = json.dumps(value, indent=2) + "\n"
        path.write_text(value, encoding="utf-8")

    def build(self):
        rows = self.rows
        required = SPEC[self.form]["cta_map"]["required_in_sections"]
        self.buttons = [{"section": s, "label": "Begin step %s" % s, "reassurance": REASSURANCE}
                        for s in required]
        primary_section = self.buttons[0]["section"]
        self.public = []
        self.copy_map = {}
        self.pictures = {}
        self.map_entries = []
        self.portrait_count = 0
        number = 0
        for row in rows:
            section, block = row["section"], row["block"]
            declared = _block(block)["copy"]
            section_copy = {}
            entries_by_block = {}
            for name, rule in declared.items():
                if rule["kind"] == "button":
                    continue
                if rule["kind"] == "text":
                    section_copy[name] = "Section %s %s words." % (section, name)
                elif rule["kind"] == "paragraphs":
                    section_copy[name] = ["Section %s %s line one." % (section, name)]
                elif rule["kind"] == "items":
                    count = max(rule.get("min", 1), 1)
                    items = []
                    for i in range(1, count + 1):
                        entry = {}
                        for field, field_rule in rule["fields"].items():
                            if field_rule["required"]:
                                entry[field] = ("%d." % i) if field == "number" else (
                                    "Section %s %s item %d." % (section, name, i))
                        items.append(entry)
                    section_copy[name] = items
                    entries_by_block[name] = items
            self.portrait_count = len(section_copy.get("personas") or []) or 1
            self.copy_map[section] = section_copy
            for name, value in section_copy.items():
                rule = declared[name]
                if rule["kind"] == "text":
                    self.public.append(value)
                elif rule["kind"] == "paragraphs":
                    self.public.extend(value)
                elif rule["kind"] == "items":
                    for entry in value:
                        if "number" in entry:
                            self.public.append(entry["number"] + " " + entry["text"])
                        else:
                            self.public.append(" ".join(v for v in entry.values() if v))
            # pictures: one picture per declared slot; the manifest maps each slot to its map id
            mapping = {}
            for slot, rule in _block(block)["pictures"].items():
                number += 1
                slot_id = "IMG-%03d" % number
                mapping[slot] = slot_id
                self.map_entries.append(self.entry(slot_id, section, slot))
            if mapping:
                self.pictures[section] = mapping

        for button in self.buttons:
            url = PAY if self.kind == "sales" else "#" + assemble.POPUP_PREFIX
            self.public.append("[%s](%s)" % (button["label"], url))
        self.public.append(REASSURANCE)

        self.offer_line = None
        if self.kind == "sales" and self.intake.get("traffic_temperature") in ("warm", "hot"):
            self.offer_line = "%s opens its doors for one steady week." % OFFER
            self.public.append(self.offer_line)
        closing = {"headline": "One last invitation to %s." % OFFER.lower()}
        self.public.append(closing["headline"])
        footer = {"name": OFFER + " Studio",
                  "links": [{"label": "Privacy policy", "href": "https://example.test/privacy"},
                            {"label": "Terms of use", "href": "https://example.test/terms"}],
                  "small_print": ["Fixture small print line one."]}
        self.public.append(footer["name"])
        for link in footer["links"]:
            self.public.append(link["label"])
        self.public.extend(footer["small_print"])

        ctas = []
        for button in self.buttons:
            entry = {"section": button["section"], "label": button["label"],
                     "handoff_type": "external_link" if self.kind == "sales" else "form_pop"}
            if button["section"] == primary_section:
                entry["primary"] = True
            ctas.append(entry)
        manifest = {
            "copy_version": self.form, "page_version": self.form, "offer_name": OFFER,
            "title": OFFER + " page", "cta_destination": PAY if self.kind == "sales" else None,
            "sections": [row["section"] for row in rows],
            "ctas": ctas, "copy": self.copy_map, "pictures": self.pictures,
            "parts": {"closing": closing, "footer": footer},
        }
        self.manifest = manifest
        self.write("private/brand.json", self.brand)
        self.write("intake.json", self.intake)
        self.write("copy/copy-manifest.json", manifest)
        self.write("copy/public-copy.md", "\n\n".join(self.public) + "\n")
        manuscript = []
        for row in rows:
            section = row["section"]
            manuscript += ["## Section %s: Section %s" % (section, section), "Body line for section %s." % section]
            button = next((b for b in self.buttons if b["section"] == section), None)
            if button:
                manuscript += ["**[CTA BUTTON: %s]**" % button["label"],
                               "[CTA MICROCOPY: %s]" % button["reassurance"]]
        self.write("copy/internal-manuscript.md", "\n\n".join(manuscript) + "\n")
        self.write("font-action-plan/font-map.json", FONT_MAP)
        self.write("image-map-upload/image-map.json",
                   {"images": self.map_entries,
                    "brand_assets": [self.logo_entry()]})
        options = {"offer_lines": [self.offer_line]} if self.offer_line else {}
        self.plan = cp.build_plan(self.root, **options)
        assert not self.plan["needs"], self.plan["needs"]
        self.write(cp.PLAN_FILE, self.plan)

    def entry(self, slot_id, section, slot):
        base = "https://storage.googleapis.com/msgsndr/fixture-location/media/" if self.media == "ghl" \
            else "https://media.example.test/fixture/"
        approved_url = base + slot_id + ".png"
        derivatives = []
        for device, width, height in (("desktop", 1600, 900), ("mobile", 780, 900)):
            for fmt in ("webp", "jpeg"):
                derivatives.append({
                    "device": device, "format": fmt,
                    "file": "image-generation-qc/web/%s-%s.%s" % (slot_id, device, fmt),
                    "width": width, "height": height, "bytes": 1000,
                    "sha256": _sha(("copy:%s:%s:%s" % (slot_id, device, fmt)).encode()),
                    "made_from": _sha(("approved:%s" % slot_id).encode()),
                    "ghl_media_url": base + "%s-%s.%s" % (slot_id, device, fmt),
                })
        return {"id": slot_id, "section": section, "slot": slot, "alt_text": "Picture for section %s." % section,
                "ghl_media_url": approved_url, "sha256": _sha(("approved:%s" % slot_id).encode()),
                "asset_file": "image-generation-qc/%s.png" % slot_id,
                "width": 1600, "height": 900, "desktop_slot_px": 1180, "desktop_slot_h_px": 600,
                "derivatives": derivatives}

    def logo_entry(self):
        return {"id": "LOGO-1", "alt_text": OFFER + " logo",
                "ghl_media_url": "https://storage.googleapis.com/msgsndr/fixture-location/media/logo.png",
                "sha256": _sha(b"approved:logo"), "asset_file": "brand/logo.png",
                "width": 240, "height": 64}

    # -- reading the built page -----------------------------------------------------------------
    def built(self, **options):
        options.setdefault("layout", self.layout)
        return assemble.assemble(self.root, **options)

    def build_and_write(self, **options):
        options.setdefault("layout", self.layout)
        return assemble.run(self.root, **options)


def img_slots_and_src(page_html):
    """Every <img> tag's data-image-slot and src, and every <source srcset> URL."""
    imgs, sources = [], []

    class _Read(HTMLParser):
        def handle_starttag(self, tag, attrs):
            data = {k.lower(): (v or "") for k, v in attrs}
            if tag.lower() == "img":
                imgs.append((data.get("data-image-slot"), data.get("src")))
            elif tag.lower() == "source" and data.get("srcset"):
                sources.append(data["srcset"])

        handle_startendtag = handle_starttag

    parser = _Read()
    parser.feed(page_html)
    parser.close()
    return imgs, sources


def declared_treatments(page):
    """(data-section, [treatments]) for each numbered top-level section in page order."""
    tree = assemble._Tree()
    tree.feed(page)
    tree.close()
    out = []
    unnumbered = set(cp.RULES["unnumbered_blocks"])
    for section in tree.sections:
        sid = section.attrs.get("data-section", "")
        if not re.search(r"\d", sid) or section.attrs.get("data-block") in unnumbered:
            continue
        found = []
        for kid in section.descendants():
            if kid.tag == "img":
                treatment = kid.treatment()
                if treatment and treatment not in found:
                    found.append(treatment)
        own = section.attrs.get("data-treatment")
        if own and own not in found:
            found.append(own)
        out.append((sid, found))
    return out


OVERLAY_TREATMENTS = {"overlay-light", "overlay-dark-scrim", "band-over-texture"}


def _rect(left, top, right, bottom):
    return {"left": left, "top": top, "right": right, "bottom": bottom,
            "x": left, "y": top, "width": right - left, "height": bottom - top}


def layout_model(page_html):
    """A LAYOUT_JS-shaped read of the markup: real structure and treatments, stand-in geometry.

    The browser measurement stands in (no browser runs in these tests); every treatment, shape
    and picture slot comes from the built page itself, so composition.page_failures and
    compare_sheet.compare_section_structures run on both pages of the one build."""
    body = page_html.split("<body>", 1)[1].rsplit("</body>", 1)[0] if "<body>" in page_html else page_html
    tree = assemble._Tree()
    tree.feed(body)
    tree.close()
    sections = []
    for idx, section in enumerate(tree.sections):
        top = idx * 1000
        kids = [kid for kid in section.descendants() if kid.tag == "img"]
        first = kids[0].treatment() if kids else None
        treatment = first or section.attrs.get("data-treatment")
        images = []
        for kid in kids:
            t = kid.treatment()
            left, width, height = 100, 600, 400
            if t == "split":
                width = 600
            if t == "mask-circle":
                width, height = 400, 400
            elif t == "mask-pill":
                width, height = 600, 300
            clip = "none"
            if t == "mask-diagonal":
                clip = "polygon(0 0, 100% 0, 85% 100%, 0 100%)"
            image_rect = _rect(left, top + 80, left + width, top + 80 + height)
            half = min(width, height) / 2
            radii = [0, 0, 0, 0]
            if t == "mask-circle" or t == "mask-pill":
                radii = [half, half, half, half]
            elif t == "mask-arch":
                radii = [half, half, 0, 0]
            images.append({"selector": "img", "rect": image_rect, "width": width, "height": height,
                           "slot": kid.attrs.get("data-image-slot"), "treatment": t,
                           "subjectZone": None, "clipPath": clip, "radii": radii,
                           "section": idx})
        has_head = section.attrs.get("data-block") != "proof-strip"
        head_rects = []
        if has_head:
            if treatment in OVERLAY_TREATMENTS and images:
                box = images[0]["rect"]
                head_rects.append(_rect(box["left"] + 40, box["top"] + 40,
                                        box["left"] + 440, box["top"] + 160))
            elif treatment == "split" and images:
                box = images[0]["rect"]
                head_rects.append(_rect(box["right"] + 80, box["top"] + 40,
                                        box["right"] + 480, box["top"] + 160))
            elif images:
                head_rects.append(_rect(760, top + 40, 1160, top + 160))
            else:
                head_rects.append(_rect(100, top + 40, 500, top + 160))
        sections.append({
            "index": idx, "selector": "section", "id": None,
            "rect": _rect(0, top, 1440, top + 900),
            "children": [], "display": "block", "gridColumns": "none", "flexDirection": "row",
            "images": images, "texts": [], "bgImages": [], "headRects": head_rects,
            "treatment": section.attrs.get("data-treatment"),
            "background": "rgb(250, 246, 237)",
            "headingFontSize": 32 if has_head else None,
            "bodyFontSize": 18 if has_head else None,
            "contentRects": [],
        })
    return {"sections": sections, "siblingGroups": [], "ctas": [], "contentImages": []}


def phone_for(plan, headline, offer_strip=False, sticky=False, top_extra=0):
    """A stand-in for the phone measurement: the opening headline and button are on screen."""
    def item(tag, text, top, block=None, stays=False, action=None):
        return {"tag": tag, "action": tag in ("a", "button") if action is None else action,
                "block": block, "text": text, "top": top, "bottom": top + 60, "left": 20,
                "right": 370, "stays": stays, "look": "gold"}

    items = [item("h1", headline, 90)]
    items += [item("a", button["label"], 300 + 900 * n) for n, button in enumerate(plan["buttons"])]
    if offer_strip and plan.get("offer_strip"):
        items.append(item("div", " ".join(plan["offer_strip"]["lines"]), 420, block="offer-strip"))
    if sticky and plan.get("sticky_button"):
        items.append(item("a", plan["sticky_button"]["label"], 780, stays=True))
    return {"width": 390, "height": 844, "items": items}


class CleanBuild(unittest.TestCase):
    """A clean run folder for each test, and the reads most tests share."""

    def setUp(self):
        self.tmp = __import__("tempfile").TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def make(self, **options):
        return Fixture(self.root / "run", **options)

    def headline_of(self, fixture):
        return fixture.copy_map["1"]["headline"]

    def page_texts(self, fixture):
        built = fixture.build_and_write()
        page = built["files"]["responsive-html/page.txt"]
        full = (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")
        return built, page, full


# ---- D13-A1 --------------------------------------------------------------------------------------
class SameInputsSameBytes(CleanBuild):
    def test_a1_two_runs_give_byte_identical_output(self):
        fixture = self.make()
        first = fixture.build_and_write()
        snapshot = {rel: (fixture.root / rel).read_bytes() for rel in first["files"]}
        second = fixture.build_and_write()
        self.assertEqual({rel: (fixture.root / rel).read_bytes() for rel in second["files"]}, snapshot)
        built = assemble.assemble(fixture.root)
        self.assertEqual(built["files"], fixture.built()["files"])
        self.assertEqual(built["design_record"], fixture.built()["design_record"])
        other = Fixture(self.root / "second copy")
        other_built = other.build_and_write()
        for rel, text in built["files"].items():
            self.assertEqual((other.root / rel).read_text(encoding="utf-8"), text, rel)
        self.assertEqual(other_built["design_record"], built["design_record"])
        record = built["design_record"]
        self.assertEqual(record["layout"], fixture.layout["id"])
        self.assertEqual(record["direction"], fixture.direction["id"])
        self.assertEqual(record["sections"], [row["section"] for row in fixture.rows])
        self.assertEqual(record["file"], "responsive-html/index.html")
        self.assertEqual(record["sha256"], hashlib.sha256(
            built["files"]["responsive-html/index.html"].encode("utf-8")).hexdigest())


# ---- D13-A2 --------------------------------------------------------------------------------------
class PassesThePageCheck(CleanBuild):
    def check_clean_page(self, fixture, kind="sales"):
        built, page, full = self.page_texts(fixture)
        brand, style, plan = fixture.brand, fixture.style, fixture.plan
        palette, logo_only = validate_page.brand_colors(brand)
        # authored CSS colors and lazy images: validate_page's own functions on the built document
        tokens = validate_page.authored_css_tokens(full, fixture.root / "responsive-html/index.html")
        self.assertEqual(validate_page.check_authored_tokens(tokens, palette, logo_only), [])
        self.assertEqual(validate_page.find_lazy_images(full), [])
        # page_css() with the foundation on: its own :root variables and its own rules
        self.assertIn("--sl-text-body:", page)
        self.assertIn("--sl-color-on-accent:", page)
        self.assertIn(".sl-cta, button.sl-cta", page)
        self.assertIn(".sl-popup .sl-popup-submit { color: var(--sl-color-on-accent); }", page)
        # copy parity: every public copy line is on the page (validate_page's copy_candidates)
        visible = assemble.visible_text(page)
        missing = [c for c in validate_page.copy_candidates(
            (fixture.root / "copy" / "public-copy.md").read_text(encoding="utf-8"))
            if validate_page.norm_text(c) not in visible]
        self.assertEqual(missing, [])
        # the picture contract: image_slots.check_page_images on every content image
        raw = json.loads((fixture.root / "image-map-upload" / "image-map.json").read_text(encoding="utf-8"))
        slots = image_slots.build_slots(raw)
        imgs, sources = img_slots_and_src(page)
        content = [{"src": src, "slot": slot} for slot, src in imgs if slot != "LOGO-1"]
        self.assertTrue(content)
        approved_bytes = {e["ghl_media_url"]: b"approved:" + e["id"].encode()
                          for e in raw["images"] if e["id"] in {c["slot"] for c in content}}
        self.assertEqual(image_slots.check_page_images(slots, content, lambda src: approved_bytes[src]), [])
        self.assertEqual(validate_page.image_contract_errors(
            content, raw["images"], (fixture.root / "image-map-upload", fixture.root),
            lambda src: approved_bytes[src], require_map=True), [])
        # composition budget: the page's own declared treatments, checked by Skill 71's budget
        rows = assemble.page_rows(page)
        cues = composition.composition_cues(brand, style)
        self.assertEqual(composition.budget_failures(rows, cues), [])
        self.assertEqual(composition.page_failures(layout_model(page), cues), [])
        expected = [(row["section"], [row["treatment"]] if row["treatment"] else [])
                    for row in fixture.rows]
        self.assertEqual(declared_treatments(page), expected)
        # layout thresholds: the brand file carries the names the section groups ask for
        thresholds = validate_page.load_layout_thresholds(brand)
        self.assertTrue(thresholds["single_cta_design"])
        for name in assemble.CARD_GRID_ALLOWLIST:
            self.assertIn(name, thresholds["card_grid_allowlist"])
        # D08's real conversion check, with a phone stand-in for the measurement
        phone = phone_for(plan, self.headline_of(fixture),
                          offer_strip=bool(plan.get("offer_strip")),
                          sticky=bool(plan.get("sticky_button")))
        failures, _notes = conversion_check.check_page(fixture.root, full, phone)
        self.assertEqual(failures, [])
        # the funnel handoff check on the built page
        self.assertEqual(validate_handoff.validate(fixture.root), [])
        # Skill 6 accepts the paste-ready text as one direct page
        self.assertEqual(ghl_rest_canvas.find_card_fields(page), [])
        self.assertEqual(ghl_rest_canvas.find_non_ghl_images(page), [])
        self.assertTrue(validate_page.load_layout_thresholds(brand)["single_cta_design"])
        return built, page, full, rows

    def test_a2_the_clean_sales_page_passes_the_checks(self):
        fixture = self.make()
        built, page, full, rows = self.check_clean_page(fixture)
        self.assertEqual(ghl_method.classify_page_from_html(full).method, ghl_method.PageMethod.DIRECT)

    def test_a2_the_clean_opt_in_page_passes_the_checks(self):
        fixture = self.make(kind="opt_in", form="long-form", temperature="hot")
        built, page, full, rows = self.check_clean_page(fixture, kind="opt_in")
        sticky = re.search(r'<div class="sl-opening-sticky"[^>]*>', page).group(0)
        self.assertIn('data-block="sticky-phone-button"', sticky)
        self.assertNotIn("data-section", sticky)
        self.assertNotIn("data-appears", sticky)  # opt_in hot: after the first screen
        self.assertIn('data-form-id="%s"' % FORM_ID, page)
        self.assertIn('data-sl-motion="%s"' % fixture.direction["motion"], page)
        self.assertIn('<form class="sl-popup-form"', page)
        # the dim layer behind the open form: a browser drops a color whose percent sign is doubled
        self.assertIn("--sl-color-scrim: color-mix(in srgb, var(--sl-color-ground-dark) 55%, transparent);", page)
        self.assertNotIn("%%", page)
        # the popup's entries go to the owner's own form, and nothing says they arrived before that form was sent
        self.assertIn((ASSEMBLE_FILE.parent / "native_form_delivery.js").read_text(encoding="utf-8").strip(), page)
        self.assertNotIn("Your details were received", page)
        self.assertEqual(ghl_method.classify_page_from_html(full).method, ghl_method.PageMethod.DIRECT)

    def test_a2_the_form_asks_only_for_what_the_owner_chose_and_passes_the_checks(self):
        fixture = self.make(kind="opt_in", form="long-form", temperature="hot")
        agreed = "By sending this form you agree that we may contact you by email."
        fixture.write("launch/popup-config.json", {"fields": ["first_name", "last_name", "email"], "consent": agreed})
        fixture.write(cp.PLAN_FILE, cp.build_plan(fixture.root))
        built, page, full, rows = self.check_clean_page(fixture, kind="opt_in")
        self.assertEqual(re.findall(r'<input id="sl-interest-(\w+)"', page), ["first_name", "last_name", "email"])
        self.assertIn('<p class="sl-popup-intro">%s</p>' % agreed, page)

    def test_a2_the_sign_up_popup_carries_its_own_heading_and_line(self):
        fixture = self.make(kind="opt_in", form="long-form", temperature="hot")
        heading, line = "Send me the kettle plan", "Your email gets the plan, and your phone only gets a question from us."
        manifest = json.loads((fixture.root / "copy/copy-manifest.json").read_text(encoding="utf-8"))
        manifest["parts"]["popup"] = {"heading": heading, "line": line}
        fixture.write("copy/copy-manifest.json", manifest)
        fixture.write("copy/public-copy.md", (fixture.root / "copy/public-copy.md").read_text(encoding="utf-8") + "\n" + heading + "\n\n" + line + "\n")
        fixture.plan = cp.build_plan(fixture.root)
        fixture.write(cp.PLAN_FILE, fixture.plan)
        built, page, full, rows = self.check_clean_page(fixture, kind="opt_in")
        self.assertIn('<h2 id="sl-interest-heading">%s</h2>' % heading, page)
        self.assertIn('<p class="sl-popup-intro">%s</p>' % line, page)

    def test_a2_a_warm_opt_in_page_gets_its_registration_strip_and_passes_the_checks(self):
        fixture = self.make(kind="opt_in", form="long-form", temperature="warm")
        built, page, full, rows = self.check_clean_page(fixture, kind="opt_in")
        self.assertEqual(page.count('data-block="closing-registration-strip"'), 2)
        first = page.index('data-block="closing-registration-strip"')
        self.assertIn('data-section="1"', page[first:first + 300])

    def test_a2_a_warm_sales_page_gets_its_offer_strip_and_passes_the_checks(self):
        fixture = self.make(temperature="warm")
        built, page, full, rows = self.check_clean_page(fixture)
        self.assertIn('data-block="offer-strip"', page)
        self.assertLess(page.index('data-section="1"'), page.index('data-block="offer-strip"'))
        self.assertLess(page.index('data-block="offer-strip"'), page.index('data-section="2"'))
        sticky = re.search(r'<div class="sl-opening-sticky"[^>]*>', page).group(0)
        self.assertNotIn("data-appears", sticky)

    def test_a2_a_gallery_walk_page_with_who_circles_passes_the_checks(self):
        fixture = self.make(style="B", layout_id="gallery-walk")
        self.assertEqual(fixture.rows[5]["block"], "who-circles")
        built, page, full, rows = self.check_clean_page(fixture)
        self.assertIn('data-block="who-circles"', page)
        self.assertIn('data-treatment="mask-circle"', page)

    def test_a2_the_built_page_is_clean_without_a_logo_bar_if_no_brand_asset(self):
        fixture = self.make()
        map_path = fixture.root / "image-map-upload" / "image-map.json"
        data = json.loads(map_path.read_text(encoding="utf-8"))
        data.pop("brand_assets")
        map_path.write_text(json.dumps(data), encoding="utf-8")
        built = fixture.build_and_write()
        self.assertNotIn('data-block="logo-bar"', built["files"]["responsive-html/page.txt"])


# ---- D13-A3 --------------------------------------------------------------------------------------
class ParityDriftTable(CleanBuild):
    def test_a3_mockup_and_responsive_page_are_one_build_and_drift_reports_pass(self):
        fixture = self.make()
        fixture.build_and_write()
        page = (fixture.root / "responsive-html/index.html").read_bytes()
        mockup = (fixture.root / "final-mockups/mockup.html").read_bytes()
        self.assertEqual(mockup, page)
        mockup_sections = layout_model(mockup.decode("utf-8"))["sections"]
        page_sections = layout_model(page.decode("utf-8"))["sections"]
        self.assertEqual(len(page_sections), len(fixture.rows) + 1)  # the closing band is a section too
        failures, table = compare_sheet.compare_section_structures(mockup_sections, page_sections)
        self.assertEqual(failures, [])
        self.assertTrue(table)
        self.assertEqual({row["status"] for row in table}, {"ok"})
        report = {"tool": "compare_sheet.py",
                  "drift": {"status": "pass" if not failures else "fail",
                            "widths": {str(width): {"failures": list(failures), "table": table}
                                       for width in (1440, 390)}}}
        compare = fixture.root / "responsive-html" / "compare"
        compare.mkdir(parents=True, exist_ok=True)
        (compare / "compare-report.json").write_text(json.dumps(report), encoding="utf-8")
        for width in (1440, 390):
            (compare / ("compare-%d-01.png" % width)).write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertEqual(stage_gate.check_parity_evidence(fixture.root), [])


# ---- D13-A4 --------------------------------------------------------------------------------------
class MissingThingsStopTheBuild(CleanBuild):
    def write_manifest(self, fixture, manifest):
        fixture.write("copy/copy-manifest.json", manifest)

    def test_a4_a_missing_copy_block_stops_by_name_and_writes_nothing(self):
        fixture = self.make()
        manifest = copy.deepcopy(fixture.manifest)
        del manifest["copy"]["2"]["body"]
        self.write_manifest(fixture, manifest)
        before = sorted(str(p.relative_to(fixture.root)) for p in fixture.root.rglob("*"))
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        self.assertIn("body", str(caught.exception))
        self.assertIn("pain-split", str(caught.exception))
        self.assertIn("section 2", str(caught.exception))
        self.assertEqual(sorted(str(p.relative_to(fixture.root)) for p in fixture.root.rglob("*")), before)

    def test_a4_a_missing_picture_slot_stops_by_name_and_keeps_earlier_files(self):
        fixture = self.make()
        manifest = copy.deepcopy(fixture.manifest)
        del manifest["pictures"]["1"]["photo"]
        self.write_manifest(fixture, manifest)
        out = fixture.root / "responsive-html"
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text("earlier page", encoding="utf-8")
        before = {str(p.relative_to(fixture.root)): p.read_bytes() for p in fixture.root.rglob("*") if p.is_file()}
        with self.assertRaises(assemble.BuildError) as caught:
            assemble.run(fixture.root)
        self.assertIn("photo", str(caught.exception))
        self.assertIn("hero-portrait-break", str(caught.exception))
        after = {str(p.relative_to(fixture.root)): p.read_bytes() for p in fixture.root.rglob("*") if p.is_file()}
        self.assertEqual(after, before)
        self.assertEqual((out / "index.html").read_text(encoding="utf-8"), "earlier page")

    def test_a4_a_picture_slot_naming_an_unknown_map_entry_stops_by_name(self):
        fixture = self.make()
        manifest = copy.deepcopy(fixture.manifest)
        manifest["pictures"]["1"]["photo"] = "IMG-999"
        self.write_manifest(fixture, manifest)
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        self.assertIn("IMG-999", str(caught.exception))
        self.assertIn("photo", str(caught.exception))

    def test_a4_section_6_needs_a_portrait_when_the_layout_uses_who_circles(self):
        fixture = self.make(style="B", layout_id="gallery-walk")
        manifest = copy.deepcopy(fixture.manifest)
        self.assertEqual(fixture.rows[5]["block"], "who-circles")
        manifest["pictures"].pop("6", None)
        self.write_manifest(fixture, manifest)
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        message = str(caught.exception)
        self.assertIn("portrait", message)
        self.assertIn("who-circles", message)
        self.assertIn("section 6", message)


# ---- D13FU2: the assembled page loads its fonts from the run's font map ---------------------------
class PageFontsFromTheRun(CleanBuild):
    def brand_with_missing_fonts(self, policy="derive-document", missing=("display", "body", "accent")):
        brand = copy.deepcopy(BRAND)
        brand["fonts"] = {role: ("CLIENT_MUST_SUPPLY" if role in missing else BRAND["fonts"][role])
                          for role in ("display", "body", "accent")}
        brand["font_policy"] = {"when_brand_fonts_missing": policy}
        return brand

    def font_map_lines(self):
        return ['@import url("%s");' % FONT_MAP["families"][role]["css2_request"]
                for role in ("display", "body", "accent")]

    def edit_font_map(self, fixture, change):
        path = fixture.root / "font-action-plan" / "font-map.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        change(doc)
        path.write_text(json.dumps(doc), encoding="utf-8")

    def test_d13fu2_a6_the_style_part_starts_with_the_font_map_import_lines(self):
        fixture = self.make()
        built = fixture.built()
        style = built["parts"][0]
        lines = self.font_map_lines()
        self.assertEqual("style", style["kind"])
        self.assertTrue(style["html"].startswith("<style>\n" + "\n".join(lines) + "\n"))
        page = built["files"][assemble.PASTE_FILE]
        style_body = page.split("<style>\n", 1)[1]
        self.assertEqual(style_body.splitlines()[:len(lines)], lines)
        self.assertLess(page.index("@import url("), page.index(":root"))

    def test_d13fu2_a6_a_brand_with_no_fonts_under_derive_document_carries_the_font_map_families(self):
        fixture = self.make(brand=self.brand_with_missing_fonts())
        style = fixture.built()["parts"][0]["html"]
        for role in ("display", "body", "accent"):
            self.assertIn('--sl-font-%s: "%s";' % (role, FONT_FAMILIES[role]), style)
        self.assertNotIn("CLIENT_MUST_SUPPLY", style)

    def test_d13fu2_a3_only_the_missing_role_is_taken_from_the_font_map(self):
        fixture = self.make(brand=self.brand_with_missing_fonts(missing=("accent",)))
        style = fixture.built()["parts"][0]["html"]
        self.assertIn('--sl-font-display: "%s";' % BRAND["fonts"]["display"], style)
        self.assertIn('--sl-font-body: "%s";' % BRAND["fonts"]["body"], style)
        self.assertIn('--sl-font-accent: "%s";' % FONT_FAMILIES["accent"], style)

    def test_d13fu2_a3_without_derive_document_a_missing_font_is_not_taken_and_the_role_is_named(self):
        fixture = self.make(brand=self.brand_with_missing_fonts(policy="require-client"))
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        message = str(caught.exception)
        self.assertIn("display", message)
        self.assertIn("font", message)

    def test_d13fu2_a6_a_missing_font_map_stops_the_build_naming_the_file(self):
        fixture = self.make()
        (fixture.root / "font-action-plan" / "font-map.json").unlink()
        before = sorted(str(p.relative_to(fixture.root)) for p in fixture.root.rglob("*"))
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        message = str(caught.exception)
        self.assertIn("font map", message)
        self.assertIn("font-action-plan", message)
        self.assertIn("font-map.json", message)
        self.assertEqual(sorted(str(p.relative_to(fixture.root)) for p in fixture.root.rglob("*")), before)

    def test_d13fu2_a6_a_role_with_no_font_stops_the_build_naming_the_role(self):
        fixture = self.make(brand=self.brand_with_missing_fonts())
        self.edit_font_map(fixture, lambda doc: doc["fonts"].pop("accent"))
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        self.assertIn("accent", str(caught.exception))

    def test_d13fu2_a2_a_font_request_outside_google_fonts_css2_stops_the_build_naming_the_role(self):
        fixture = self.make()
        self.edit_font_map(fixture, lambda doc: doc["families"]["body"].update(
            css2_request="https://example.test/font.css"))
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        message = str(caught.exception)
        self.assertIn("body", message)
        self.assertIn("css2_request", message)


# ---- D13FU3: every page font carries its fall-back family from the run's font map ----------------
class PageFontFallbacks(CleanBuild):
    def stacked(self, **options):
        fixture = self.make(**options)
        fixture.write("font-action-plan/font-map.json", STACKED_FONT_MAP)
        return fixture

    def brand_missing_all(self):
        brand = copy.deepcopy(BRAND)
        brand["fonts"] = {role: "CLIENT_MUST_SUPPLY" for role in ("display", "body", "accent")}
        brand["font_policy"] = {"when_brand_fonts_missing": "derive-document"}
        return brand

    def edit_map(self, fixture, change):
        path = fixture.root / "font-action-plan" / "font-map.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        change(doc)
        path.write_text(json.dumps(doc), encoding="utf-8")

    def test_d13fu3_a1_page_css_writes_each_font_variable_with_its_roles_fallback_stack(self):
        fixture = self.stacked()
        reads, real = [], assemble._read_json

        def counted(path, what):
            reads.append(what)
            return real(path, what)

        with mock.patch.object(assemble, "_read_json", counted):
            style = fixture.built()["parts"][0]["html"]
        self.assertIn('--sl-font-display: "Fixture Serif", "Playfair Display", Georgia, "Times New Roman", serif;',
                      style)
        self.assertIn('--sl-font-body: "Fixture Sans", "Source Sans 3", Verdana, Geneva, sans-serif;', style)
        self.assertIn('--sl-font-accent: "Fixture Script", Jost, "Trebuchet MS", sans-serif;', style)
        self.assertEqual(1, sum("font map" in what for what in reads), reads)

    def test_d13fu3_a2_no_font_family_rule_reads_a_variable_without_a_fallback_family(self):
        for missing in (False, True):
            with self.subTest(missing_brand_fonts=missing):
                page = self.stacked(brand=self.brand_missing_all() if missing else None
                                    ).built()["files"][assemble.PAGE_FILE]
                self.assertEqual(0, len(re.findall(r"font-family:\s*var\(--sl-font-[a-z]+\)\s*;", page)))
                rules = re.findall(r"font-family:\s*var\((?:--sl-font-[a-z]+)[^;]*\);", page)
                self.assertEqual(21, len(rules))
                first = FONT_FAMILIES["display"] if missing else BRAND["fonts"]["display"]
                self.assertIn('font-family: var(--sl-font-display, "%s", ' % first, page)

    def test_d13fu3_a4_a_font_map_without_a_fallback_stack_writes_the_family_alone(self):
        style = self.make().built()["parts"][0]["html"]  # the fixture map carries no fallback_stack
        for role, family in BRAND["fonts"].items():
            self.assertIn('--sl-font-%s: "%s";' % (role, family), style)

    def test_d13fu3_a4_the_family_is_written_once_when_the_stack_already_carries_it(self):
        style = self.stacked(brand=self.brand_missing_all()).built()["parts"][0]["html"]
        self.assertIn('--sl-font-display: "Playfair Display", Georgia, "Times New Roman", serif;', style)
        self.assertIn('--sl-font-body: "Source Sans 3", Verdana, Geneva, sans-serif;', style)
        self.assertIn('--sl-font-accent: "Jost", "Trebuchet MS", sans-serif;', style)
        for role in ("display", "body", "accent"):
            value = re.search(r"--sl-font-%s: ([^;]+);" % role, style).group(1)
            self.assertEqual(1, value.count('"%s"' % FONT_FAMILIES[role]), value)

    def test_d13fu3_a4_a_family_named_later_in_the_stack_is_not_repeated(self):
        resolution = assemble.tokens.resolve_tokens(BRAND, foundation=True)
        css = assemble.tokens.page_css(resolution, {
            "display": ["Georgia", "Fixture Serif", "serif"],
            "body": ["Verdana", "sans-serif"],
            "accent": ["Trebuchet MS", "sans-serif"],
        })
        self.assertIn('--sl-font-display: "Fixture Serif", Georgia, serif;', css)
        self.assertIn('--sl-font-body: "Fixture Sans", Verdana, sans-serif;', css)
        self.assertIn('--sl-font-accent: "Fixture Script", "Trebuchet MS", sans-serif;', css)

    def test_d13fu3_a4_a_font_map_value_cannot_break_out_of_the_style_part(self):
        bad_stacks = [
            'Georgia; } </style><script>alert(1)</script>',
            'Evil"Font',
            'Back\\slash',
            "Two\nLines",
            "Semi;colon",
        ]
        for bad in bad_stacks:
            with self.subTest(bad=bad):
                fixture = self.stacked()
                self.edit_map(fixture, lambda doc, bad=bad:
                              doc["families"]["display"].update(fallback_stack=[bad]))
                with self.assertRaises(assemble.BuildError) as caught:
                    fixture.built()
                message = str(caught.exception)
                self.assertIn("display", message)
                self.assertIn("fallback_stack", message)

    def test_d13fu3_a4_a_font_map_family_name_cannot_break_out_of_the_style_part(self):
        fixture = self.stacked(brand=self.brand_missing_all())
        self.edit_map(fixture, lambda doc: doc.update(
            fonts={"display": "Bad</style>Face", "body": "Source Sans 3", "accent": "Jost"}))
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        message = str(caught.exception)
        self.assertIn("display", message)
        self.assertIn("style", message)

    def test_d13fu3_a4_a_font_request_cannot_break_out_of_the_style_part(self):
        for bad in ('https://fonts.googleapis.com/css2?family=X"); } </style><script>',
                    "https://fonts.googleapis.com/css2?family=X'&display=swap",
                    'https://fonts.googleapis.com/css2?family=X\\&display=swap'):
            with self.subTest(bad=bad):
                fixture = self.stacked()
                self.edit_map(fixture, lambda doc, bad=bad: doc["families"]["body"].update(css2_request=bad))
                with self.assertRaises(assemble.BuildError) as caught:
                    fixture.built()
                message = str(caught.exception)
                self.assertIn("body", message)
                self.assertIn("css2_request", message)

    def test_d13fu3_a4_a_malformed_fallback_stack_stops_the_build_naming_the_role(self):
        for bad in ("Georgia, serif", {"first": "Georgia"}, [1], ["Georgia", ""], 7):
            with self.subTest(bad=bad):
                fixture = self.stacked()
                self.edit_map(fixture, lambda doc, bad=bad:
                              doc["families"]["accent"].update(fallback_stack=bad))
                with self.assertRaises(assemble.BuildError) as caught:
                    fixture.built()
                message = str(caught.exception)
                self.assertIn("accent", message)
                self.assertIn("fallback_stack", message)


# ---- D13-A5 --------------------------------------------------------------------------------------
class FragmentSkill6Accepts(CleanBuild):
    def test_a5_paste_ready_is_a_fragment_with_media_addresses_and_no_card_field(self):
        fixture = self.make()
        built, page, full = self.page_texts(fixture)
        self.assertNotIn("<html", page.lower())
        self.assertNotIn("<body", page.lower())
        fragment = ghl_rest_canvas.html_fragment(page, require_ghl_media=True)
        self.assertEqual(fragment, page)
        lint = ghl_rest_canvas.lint_ghl_fragment(page)
        self.assertTrue(lint["ok"], lint["errors"])
        self.assertEqual(ghl_rest_canvas.find_card_fields(page), [])
        raw = json.loads((fixture.root / "image-map-upload" / "image-map.json").read_text(encoding="utf-8"))
        known = {e["ghl_media_url"] for e in raw["images"] + raw["brand_assets"]}
        for entry in raw["images"]:
            known.update(row["ghl_media_url"] for row in entry["derivatives"])
        imgs, sources = img_slots_and_src(page)
        self.assertEqual(len(imgs), len(fixture.map_entries) + 1)  # every picture + the logo
        self.assertTrue(sources)
        for slot, src in imgs:
            self.assertIn(src, known, slot)
            self.assertTrue(ghl_rest_canvas.is_ghl_media_url(src), src)
        for src in sources:
            self.assertIn(src, known)
            self.assertTrue(ghl_rest_canvas.is_ghl_media_url(src), src)
        for slot, src in imgs:
            if slot == "LOGO-1":
                continue
            self.assertIn('src="%s"' % src, page)
        # every picture carries width and height
        for tag in re.findall(r"<img\b[^>]*>", page):
            self.assertRegex(tag, r'width="\d+"')
            self.assertRegex(tag, r'height="\d+"')
        # D10 copies ride in <source> lines; the approved address stays in <img src>
        self.assertIn('<picture>', page)
        # without this rule a section's grid places the wrapper, and the photo shrinks to its first column
        self.assertRegex(page, r'picture:has\(> ?img\[data-image-slot\]\)\s*\{\s*display: contents')
        self.assertIn('<source media="%s" type="image/webp"' % assemble.DESKTOP_MEDIA, page)

    def test_a5_a_non_media_picture_address_is_refused_by_name(self):
        fixture = self.make(media="other")
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        self.assertIn("Convert & Flow media address", str(caught.exception))
        self.assertIn("IMG-001", str(caught.exception))

    # D13FU1-A2 / D13FU1-A3: the media-address rule starts at /msgsndr/ and requires https.
    MEDIA_ADDRESSES = {
        "https://storage.googleapis.com/msgsndr/fixture-location/media/IMG-001.png": True,
        "//storage.googleapis.com/msgsndr/loc123/media/hero.png": True,
        "https://storage.googleapis.com/other-bucket/msgsndr/a.png": False,
        "https://storage.googleapis.com/other/x.png": False,
        "http://storage.googleapis.com/msgsndr/loc123/media/hero.png": False,
        "https://storage.googleapis.com/msgsndr": False,
        "https://images.leadconnectorhq.com/media/hero.png": True,
        "//images.leadconnectorhq.com/x.png": True,
        "https://media.example.test/fixture/IMG-001.png": False,
        "https://evil.example/msgsndr/a.png": False,
        "data:image/png;base64,AAAA": False,
        "": False,
    }

    def test_d13fu1_a2_the_assembler_and_skill_6_apply_one_media_address_rule(self):
        for address, expected in self.MEDIA_ADDRESSES.items():
            self.assertEqual(assemble._is_ghl_media_url(address),
                             ghl_rest_canvas.is_ghl_media_url(address), address)
            self.assertEqual(assemble._is_ghl_media_url(address), expected, address)

    def test_d13fu1_a3_a_msgsndr_path_below_another_gcs_bucket_stops_the_build_by_name(self):
        fixture = self.make()
        map_path = fixture.root / "image-map-upload" / "image-map.json"
        data = json.loads(map_path.read_text(encoding="utf-8"))
        entry = data["images"][0]
        entry["ghl_media_url"] = "https://storage.googleapis.com/other-bucket/msgsndr/a.png"
        map_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        self.assertIn("Convert & Flow media address", str(caught.exception))
        self.assertIn(entry["id"], str(caught.exception))


# ---- D13-A6 --------------------------------------------------------------------------------------
class DesignSystemOneRefuses(CleanBuild):
    def snapshot(self, root):
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}

    def test_a6_design_system_1_refuses_and_changes_nothing(self):
        fixture = self.make()
        (fixture.root / "responsive-html").mkdir(parents=True, exist_ok=True)
        (fixture.root / "responsive-html" / "keep.txt").write_text("keep", encoding="utf-8")
        for value in (1, "1", None):
            intake = dict(fixture.intake)
            if value is None:
                intake.pop("design_system", None)
            else:
                intake["design_system"] = value
            fixture.write("intake.json", intake)
            before = self.snapshot(fixture.root)
            with self.assertRaises(assemble.BuildError) as caught:
                fixture.built()
            self.assertIn("design system 1", str(caught.exception))
            self.assertEqual(self.snapshot(fixture.root), before)
            self.assertFalse((fixture.root / "final-mockups").exists())


# ---- D13-A7 --------------------------------------------------------------------------------------
class CuttablePasteReady(CleanBuild):
    def test_a7_style_first_one_part_per_section_and_ids_used_once(self):
        fixture = self.make()
        built, page, full = self.page_texts(fixture)
        parts = built["parts"]
        parsed = assemble.check_paste_ready(parts, [row["section"] for row in fixture.rows])
        top = parsed.top
        style_index = [i for i, (tag, _a) in enumerate(top) if tag == "style"]
        first_section = next(i for i, (tag, attrs) in enumerate(top)
                             if assemble._is_numbered_section(tag, attrs))
        self.assertEqual(len(style_index), 1)
        self.assertLess(style_index[0], first_section)
        sections = [attrs["data-section"] for tag, attrs in top if assemble._is_numbered_section(tag, attrs)]
        self.assertEqual(sections, [row["section"] for row in fixture.rows])
        ids = re.findall(r'\bid="([^"]+)"', page)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(top), len(parts))

    def broken(self, fixture, label, fake_renderer):
        fake = types.SimpleNamespace(BLOCKS=assemble.GROUPS[label].BLOCKS, render_section=fake_renderer)
        groups = dict(assemble.GROUPS)
        groups[label] = fake
        with mock.patch.dict(assemble.GROUPS, groups, clear=True):
            with self.assertRaises(assemble.BuildError) as caught:
                fixture.built()
        return str(caught.exception)

    def test_a7_a_style_part_after_the_first_section_stops_the_build_by_name(self):
        fixture = self.make()
        real = assemble.GROUPS["story"].render_section

        def fake(block, section, *args, **kwargs):
            if section == "2":
                return "<style>.sl-cta { color: var(--sl-color-accent); }</style>"
            return real(block, section, *args, **kwargs)

        message = self.broken(fixture, "story", fake)
        self.assertIn("shared style part comes after the first section", message)

    def test_a7_a_section_that_is_two_top_level_parts_stops_the_build_by_name(self):
        fixture = self.make()
        real = assemble.GROUPS["story"].render_section

        def fake(block, section, *args, **kwargs):
            if section == "2":
                return real(block, section, *args, **kwargs) + '\n<div class="sl-extra">Extra words.</div>\n'
            return real(block, section, *args, **kwargs)

        message = self.broken(fixture, "story", fake)
        self.assertIn("section 2", message)
        self.assertIn("one top-level part", message)

    def test_a7_an_id_used_twice_stops_the_build_by_name(self):
        fixture = self.make()
        real = assemble.GROUPS["story"].render_section

        def fake(block, section, *args, **kwargs):
            text = real(block, section, *args, **kwargs)
            if section == "2":
                text = text.replace("</section>", '<div id="fixture-dupe"></div><div id="fixture-dupe"></div></section>')
            return text

        message = self.broken(fixture, "story", fake)
        self.assertIn("fixture-dupe", message)
        self.assertIn("used twice", message)


# ---- parts around the sections -------------------------------------------------------------------
class ExtraPartsFollowThePlan(CleanBuild):
    def test_offer_strip_sticky_button_and_motion_marks(self):
        fixture = self.make(temperature="hot")
        built, page, full = self.page_texts(fixture)
        self.assertEqual(fixture.plan["sticky_button"]["appears"], "from_start")
        self.assertTrue(fixture.plan["offer_strip"])
        sticky = re.search(r'<div class="sl-opening-sticky"[^>]*>', page).group(0)
        self.assertIn('data-block="sticky-phone-button"', sticky)
        self.assertIn('data-appears="from_start"', sticky)
        self.assertNotIn("data-section", sticky)
        self.assertIn('data-block="offer-strip"', page)
        self.assertLess(page.index('data-block="offer-strip"'), page.index('data-section="2"'))
        self.assertIn('<script data-sl-motion="%s">' % fixture.direction["motion"], page)
        phone = phone_for(fixture.plan, self.headline_of(fixture), offer_strip=True, sticky=True)
        failures, _notes = conversion_check.check_page(fixture.root, full, phone)
        self.assertEqual(failures, [])


class Wave(CleanBuild):
    def test_the_first_phone_screen_stand_in_passes_for_the_clean_sales_page(self):
        fixture = self.make()
        full = fixture.build_and_write()["files"]["responsive-html/index.html"]
        phone = phone_for(fixture.plan, self.headline_of(fixture))
        failures, _notes = conversion_check.check_page(fixture.root, full, phone)
        self.assertEqual(failures, [])

    def test_approved_copy_is_enforced_for_copy_blocks(self):
        fixture = self.make()
        manifest = copy.deepcopy(fixture.manifest)
        manifest["copy"]["1"]["headline"] = "A hand-typed headline nobody approved."
        fixture.write("copy/copy-manifest.json", manifest)
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built()
        self.assertIn("not approved copy", str(caught.exception))

    def test_with_no_layout_given_the_chooser_picks_it_and_the_record_holds_it(self):
        fixture = self.make()
        built = fixture.built(layout=None)
        self.assertEqual(built["layout"]["id"], fixture.layout["id"])
        self.assertEqual(built["design_record"]["layout"], fixture.layout["id"])
        self.assertEqual(built["design_record"]["direction"], fixture.direction["id"])
        self.assertEqual(len(built["design_record"]["sections"]), len(fixture.rows))

    def test_the_layout_is_checked_against_the_section_library(self):
        fixture = self.make()
        layout = copy.deepcopy(fixture.layout)
        layout["forms"]["standard"][0]["treatment"] = "mask-circle"
        with self.assertRaises(assemble.BuildError) as caught:
            fixture.built(layout=layout)
        self.assertIn("hero-portrait-break", str(caught.exception))
        self.assertIn("mask-circle", str(caught.exception))

    def test_answers_file_is_merged_under_intake_for_the_art_direction(self):
        fixture = self.make(style="B")
        brand = copy.deepcopy(fixture.brand)
        brand["page_design_rules"] = []
        fixture.write("private/brand.json", brand)
        fixture.write("client-answers.json", {"creative_direction": "a warm community circle for neighbours"})
        intake = dict(fixture.intake, answers_file="client-answers.json")
        fixture.write("intake.json", intake)
        built = fixture.built(layout=None)
        self.assertEqual(built["direction"]["id"], "warm-community")
        self.assertEqual(built["layout"]["id"], fixture.layout["id"])

    def test_layout_entry_with_a_swapped_block_builds_from_one_build(self):
        fixture = self.make()
        layout = copy.deepcopy(fixture.layout)
        layout["forms"]["standard"][0]["block"] = "hero-type-led"
        layout["forms"]["standard"][0]["treatment"] = "caption-over-photo"
        built = fixture.built(layout=layout)
        self.assertIn('data-block="hero-type-led"', built["files"]["responsive-html/page.txt"])
        self.assertEqual(built["design_record"]["layout"], layout["id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
