"""Page assembler: build a design system 2 page from one run, with no model and no hand typing.

Owner: S71, design system 2 (spec piece D13). One build makes all three outputs:

    responsive-html/index.html          the responsive page (a full HTML document)
    responsive-html/page.txt            the paste-ready text Skill 6 installs, in code blocks
    final-mockups/mockup.html           the mockup page (the same build's page)
    responsive-html/design-record.json  what the page was made from (the design_record shape)

It runs only for design system 2 (`intake.json` -> `design_system: 2`). For design system 1, or
no value, it refuses and writes nothing.

What it reads, all under the run folder:

    intake.json                       design_system, page_kind, copy_version, design_style,
                                      brand_file (or --brand), answers_file (optional),
                                      traffic_temperature, ad_match, funnel_handoff / checkout_url,
                                      last_layout (the client's last layout id; the picture
                                      prompts read it here too, so a flag on its own, or one
                                      that disagrees, is refused)
    brand file                        the client's brand file (brand_file in intake.json)
    copy/public-copy.md               the approved words (copy parity is checked against it)
    copy/copy-manifest.json           the copy stage's manifest, plus the keys D13 reads:
        copy                          {section id: {copy block: words}}  (a section's copy for
                                      its design in blocks.json; a `cta` block for a section
                                      with no plan button is passed as given)
        pictures                      {section id: {picture slot: image-map id or [ids]}}
        parts                         {"footer": {...}, "closing": {"headline": ...}}
                                      (footer: name, links, small_print; closing: headline)
        ctas, cta_destination         the copy stage's CTA inventory (artifact-contracts.md);
                                      exactly one primary, its handoff_type matching the page kind
    image-map-upload/image-map.json   (or image-map.json) the image map: entries with id,
                                      ghl_media_url, alt_text, width and height (or a D10
                                      `derivatives` list, each row with its own ghl_media_url)
    conversion-plan.json              D08's plan; the page kind, buttons, extra parts and
                                      sticky button come from it
    font-action-plan/font-map.json    the run's font map: each role's css2_request is loaded with
                                      an @import, and its fonts fill the ones the brand file left
                                      missing (only under font_policy derive-document)
    answers file                      when intake.json names answers_file, merged under
                                      intake.json for art_direction.choose() (D02 README)

The art direction (D02) and the layout (D07) are chosen here unless `layout` is given. The design
record holds the layout id; a later run writes it into its intake.json as `last_layout`. Version B
(D15) may pass a layout entry with one row's block changed.

Shared style parts come first in the paste-ready text (one <style> part), then the parts and
sections in page order, then the scripts (the interest popup script and the motion kit script
with data-sl-motion). Every part is one top-level element, separated by a newline. An id is
never used twice. The build checks all three on its own output and stops, naming the trouble.

Pictures: every <img src> is the approved picture's own Convert & Flow media address from the
image map (what image_slots.py accepts). D10's web copies ride in <source> lines of a <picture>
around it (desktop copies at 768px and wider, phone copies below), WebP first and the fall-back
format after it. Every picture carries width and height: the phone copy's when copies exist, the
map entry's width and height for the logo.

design.css carries two functional fallback literals (#b00020, rgba(0,0,0,0.55)) that are not
brand tokens, and validate_page.py's authored-color check refuses any non-brand hex or rgb() in
a page's CSS. The page keeps design.css as written except those fallback defaults become bare
var() reads, and the page's own :root sets the two variables from the brand's dark color.

Refusals raise BuildError naming the section, block, copy block, picture slot or rule at fault,
and nothing is written: assemble() is pure and write() runs only after it returns.

Deterministic, standard library only.
"""

import hashlib
import html
import importlib.util
import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SKILL71 = REPO / "71-blackceo-signature-page"
if not (SKILL71 / "scripts" / "page_kinds.py").is_file():
    SKILL71 = next((p for p in (REPO.parent / "71-blackceo-signature-page",
                                SKILL71, REPO / ".claude" / "skills" / "blackceo-signature-page")
                    if (p / "scripts" / "page_kinds.py").is_file()), SKILL71)

PAGE_FILE = "responsive-html/index.html"
PASTE_FILE = "responsive-html/page.txt"
MOCKUP_FILE = "final-mockups/mockup.html"
DESIGN_RECORD_FILE = "responsive-html/design-record.json"
POPUP_PREFIX = "sl-interest"
POPUP_ID_FIELD = "data-form-id"
POPUP_LAST_STEP = "One last step: check your details below, then press the button once more."
POPUP_SENT = "Thank you. Your details are in."
DESKTOP_MEDIA = "(min-width: 768px)"

# The list names the section groups ask the brand's layout_thresholds.card_grid_allowlist to hold.
CARD_GRID_ALLOWLIST = (
    "div.sl-story-body", "div.sl-story-inner.sl-story-beneath",
    "ul.sl-offer-list", "ol.sl-offer-list", "div.sl-offer-words", "div.sl-offer-panel.sl-offer-words",
    "div.sl-letter-body", "ul.sl-levels", "section.sl-trust",
)

# design.css fallback defaults that are not brand tokens (see the module docstring).
_DESIGN_CSS_FALLBACKS = (
    ("var(--sl-color-error, #b00020)", "var(--sl-color-error)"),
    ("var(--sl-color-scrim, rgba(0, 0, 0, 0.55))", "var(--sl-color-scrim)"),
    ("var(--sl-color-ground-light, #ffffff)", "var(--sl-color-ground-light)"),
)
_ROOT_OVERRIDES = (
    ":root {\n"
    "  --sl-color-error: var(--sl-color-ground-dark);\n"
    "  --sl-color-scrim: color-mix(in srgb, var(--sl-color-ground-dark) 55%, transparent);\n"
    "}\n"
    "body {\n  margin: 0;\n}\n"  # the browser's own margin would take 16 pixels of every line on a phone; the page in the funnel has none
)

# The picture id that stands for the light field this builder draws itself, in the brand's own colors, where nobody made a picture
# of one. It is what composition-treatments.json asks of the picture: hairlines on the brand's light ground, no focal point.
DRAWN_FIELD = "drawn-light-field"
_FIELD_CSS = (
    ".sl-field-drawn {\n"
    "  --sl-field-line: color-mix(in srgb, var(--sl-color-ground-dark) %g%%, var(--sl-color-ground-light));\n"
    "  background-image:\n"
    "    radial-gradient(circle, var(--sl-field-line) 2px, transparent 3px 17px, var(--sl-field-line) 18px 19px,"
    " transparent 20px 29px, var(--sl-field-line) 30px 31px, transparent 32px),\n"
    "    linear-gradient(var(--sl-field-line) 1px, transparent 1px),\n"
    "    linear-gradient(90deg, var(--sl-field-line) 1px, transparent 1px);\n"
    "  background-size: 96px 96px, 48px 48px, 48px 48px;\n"
    "}\n"
    # A section seldom starts on a whole pixel, and the page check samples from the pixel it starts in: that one is the band's too.
    'section[data-treatment="band-light-field"] {\n'
    "  box-shadow: 0 -1px 0 var(--sl-color-ground-light);\n"
    "}\n"
    # A portrait that breaks out of the next section stands on plain ground under the band, never with its shadow on the band.
    'section[data-treatment="band-light-field"]:has(+ .sl-letter-portrait) {\n'
    "  margin-bottom: var(--sl-space-10);\n"
    "  box-shadow: 0 -1px 0 var(--sl-color-ground-light), 0 var(--sl-space-10) 0 var(--sl-color-ground-light);\n"
    "}\n"
)
LEAD_MOST_EM = 0.41  # an average letter wider than this leaves a phone's lead text under the fewest characters of a line

VOID = set("area base br col embed hr img input link meta source track wbr".split())
VALUE_KEYS = {"href", "popup", "src", "srcset", "id", "class"}
_MIME = {"webp": "image/webp", "jpeg": "image/jpeg", "jpg": "image/jpeg", "png": "image/png"}


class BuildError(ValueError):
    """The run cannot be assembled; the message names what is missing or broken."""


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tokens = _module("sl_assemble_tokens", HERE / "tokens" / "tokens.py")
art_direction = _module("sl_assemble_art_direction", HERE / "art_direction" / "art_direction.py")
recipes = _module("sl_assemble_recipes", HERE / "recipes" / "recipes.py")
image_slots = _module("sl_assemble_image_slots", HERE / "image_slots.py")
interest_popup = _module("sl_assemble_interest_popup", HERE / "interest_popup" / "interest_popup.py")
cp = _module("sl_assemble_conversion_plan", HERE / "conversion" / "conversion_plan.py")
validate_page = cp.validate_page
composition = validate_page.composition
GROUPS = {
    "opening": _module("sl_assemble_opening", HERE / "blocks" / "opening" / "opening.py"),
    "story": _module("sl_assemble_story", HERE / "blocks" / "story" / "story.py"),
    "offer": _module("sl_assemble_offer", HERE / "blocks" / "offer" / "offer.py"),
    "close": _module("sl_assemble_close", HERE / "blocks" / "close" / "close.py"),
}
GROUP_OF = {block_id: group for group, module in GROUPS.items() for block_id in module.BLOCKS}


# ---- small helpers -------------------------------------------------------------------------------
def _norm(value):
    return " ".join(str(value).split())


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_json(path, what):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BuildError("cannot read %s (%s): %s" % (what, path, exc))
    if not isinstance(data, dict):
        raise BuildError("%s is not a JSON object: %s" % (what, path))
    return data


def _is_ghl_media_url(url):
    """The GHL media-storage rule of 06-ghl-install-pages/tools/ghl_rest_canvas.is_ghl_media_url."""
    if not isinstance(url, str) or not url.strip():
        return False
    text = url.strip()
    parsed = urlsplit(("https:" + text) if text.startswith("//") else text)
    host = (parsed.netloc or "").lower()
    host = host.split("@", 1)[-1].split(":", 1)[0]
    if not host:
        return False
    if host == "leadconnectorhq.com" or host.endswith(".leadconnectorhq.com"):
        return True
    return (host == "storage.googleapis.com" and parsed.scheme == "https"
            and (parsed.path or "").startswith("/msgsndr/"))


def _design_system_2(intake):
    value = intake.get("design_system")
    if value in (2, "2"):
        return True
    if value in (None, "", 1, "1"):
        raise BuildError("design system 1: the page assembler runs only for design system 2 "
                         "(intake.json has no design_system: 2)")
    raise BuildError("design_system is %r; it is 1 or 2" % (value,))


# ---- reading the run -----------------------------------------------------------------------------
def _load_inputs(run_dir, answers=None):
    run_dir = Path(run_dir)
    if not run_dir.is_dir():
        raise BuildError("run folder not found: %s" % run_dir)
    intake = _read_json(run_dir / "intake.json", "intake.json")
    _design_system_2(intake)
    answer_file = answers or intake.get("answers_file")
    answer_doc = {}
    if answer_file:
        path = Path(answer_file)
        answer_doc = _read_json(path if path.is_absolute() else run_dir / path, "answers file")
    merged = dict(answer_doc)
    merged.update(intake)
    style = (merged.get("design_style")
             or ((merged.get("answers") or {}).get("design_style") or {}).get("value"))
    if style not in ("A", "B", "C"):
        raise BuildError("design_style %r is not A, B or C; the client chooses it at intake" % (style,))
    merged["design_style"] = style
    brand_ref = intake.get("brand_file")
    if not isinstance(brand_ref, str) or not brand_ref.strip():
        raise BuildError("intake.json names no brand_file")
    brand_path = Path(brand_ref)
    brand = _read_json(brand_path if brand_path.is_absolute() else run_dir / brand_path, "brand file")
    plan = _read_json(run_dir / cp.PLAN_FILE, "conversion plan (run conversion_plan.py first)")
    public_path = run_dir / "copy" / "public-copy.md"
    try:
        public_copy = public_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BuildError("cannot read copy/public-copy.md: %s" % exc)
    manifest = _read_json(run_dir / "copy" / "copy-manifest.json", "copy manifest")
    map_path = next((p for p in (run_dir / "image-map-upload" / "image-map.json", run_dir / "image-map.json")
                     if p.is_file()), None)
    if map_path is None:
        raise BuildError("image map not found (image-map-upload/image-map.json)")
    map_data = json.loads(map_path.read_text(encoding="utf-8"))
    try:
        slots = image_slots.build_slots(map_data, (map_path.parent, run_dir))
        entries = image_slots.load_entries(map_data)
    except image_slots.ImageSlotError as exc:
        raise BuildError("image map: %s" % exc)
    raw_entries = {str(e["id"]).strip(): e for e in entries if isinstance(e, dict) and e.get("id")}
    font_map = _read_json(run_dir / "font-action-plan" / "font-map.json",
                          "font map (run the font-action-plan stage first)")
    return {"font_map": font_map, "run_dir": run_dir, "intake": intake, "merged": merged, "style": style,
            "brand": brand, "plan": plan, "public_copy": public_copy, "manifest": manifest,
            "map_data": map_data, "slots": slots, "raw_entries": raw_entries}


# ---- the style part ------------------------------------------------------------------------------
def _font_imports(font_map):
    """One @import line for each role's web font request, first in the style part (an @import must come first)."""
    families = font_map.get("families") if isinstance(font_map, dict) else None
    families = families if isinstance(families, dict) else {}
    lines = []
    for role in ("display", "body", "accent"):
        entry = families.get(role)
        request = entry.get("css2_request") if isinstance(entry, dict) else None
        if not isinstance(request, str) or not request.startswith("https://fonts.googleapis.com/css2?"):
            raise BuildError("font map: font-action-plan/font-map.json families.%s has no Google Fonts "
                             "css2_request starting https://fonts.googleapis.com/css2?" % role)
        bad = sorted({char for char in request
                      if char in "\"'\\<>" or ord(char) <= 32 or ord(char) == 127})
        if bad:
            raise BuildError("font map: font-action-plan/font-map.json families.%s css2_request carries %r, "
                             "which could break out of the style part" % (role, "".join(bad)))
        line = '@import url("%s");' % request
        if line not in lines:
            lines.append(line)
    return "\n".join(lines) + "\n"


def _font_stacks(font_map):
    """{role: fallback_stack} from the run's font map.

    A role with no fallback_stack is left out and writes its family alone: the font map
    schema (71-blackceo-signature-page/references/artifact-contracts.md, "Font map") does
    not make fallback_stack required. A stack that is present but malformed is refused.
    """
    families = font_map.get("families") if isinstance(font_map, dict) else None
    families = families if isinstance(families, dict) else {}
    stacks = {}
    for role in ("display", "body", "accent"):
        entry = families.get(role)
        if not isinstance(entry, dict):
            continue  # _font_imports names the role and its missing css2_request
        stack = entry.get("fallback_stack")
        if stack is None or stack == []:
            continue
        stacks[role] = stack
    return stacks


_FONT_RULE = re.compile(r"font-family:\s*var\((--sl-font-display|--sl-font-body|--sl-font-accent)\)\s*;")


def _rule_font_fallbacks(text, lists):
    """Give every font-family rule that reads a font variable the fall-back list of its role."""
    def swap(match):
        var = match.group(1)
        return "font-family: var(%s, %s);" % (var, lists[var.rsplit("-", 1)[-1]])
    return _FONT_RULE.sub(swap, text)


def _brand_with_fonts(brand, font_map):
    """The brand with each missing font taken from the run's font map, only under derive-document."""
    if (brand.get("font_policy") or {}).get("when_brand_fonts_missing") != "derive-document":
        return brand
    fonts = dict(brand.get("fonts") or {})
    mapped = font_map.get("fonts") if isinstance(font_map, dict) else None
    mapped = mapped if isinstance(mapped, dict) else {}
    for role in ("display", "body", "accent"):
        if tokens.is_missing(fonts.get(role)):
            fonts[role] = mapped.get(role)
    return dict(brand, fonts=fonts)


def _label_color(resolution):
    """The words on the accent, never in a color that is only the logo's: the page check refuses that color outside the logo."""
    own, foundation = {str(value).upper() for value in resolution["colors"]["palette"].values()}, resolution["foundation"]
    if str(foundation["readable_text"]["accent"]).upper() not in own:
        safe = [row["text_color"] for row in foundation["safe_pairs"] if row["ground"] == "accent" and row["use"] == "body"
                and row["text"] in ("ground_dark", "ground_light")]
        foundation["readable_text"]["accent"] = safe[0] if safe else foundation["readable_text"]["accent"]


def _field_css(colors):
    """The drawn light field, its lines as dark as composition.line_color lets the page check accept."""
    surface, ink = (composition._hex_rgb(colors.get(role)) for role in ("ground_light", "ground_dark"))
    if not surface or not ink:
        return ""
    line = composition.line_color(surface, ink)
    widest = max(range(3), key=lambda n: abs(ink[n] - surface[n]))
    return _FIELD_CSS % round(100 * (line[widest] - surface[widest]) / ((ink[widest] - surface[widest]) or 1), 1)


def _dark_ground_css(resolution):
    """A brand whose main color is also its dark one, or close to it: on the dark ground its rules and tiles take the light
    ground's color, or nobody would see them there. A light card on a dark ground keeps the main color. The buttons look the same all
    over the page, as the page check asks: a line in the color of their words shows them on the dark ground too."""
    colors, on_accent = resolution["colors"], resolution["foundation"]["readable_text"]["accent"]
    if not on_accent or not any(row["text"] == "accent" and row["ground"] == "ground_dark" and row["use"] == "never"
                                for row in resolution["foundation"]["safe_pairs"]):
        return ""
    return ('[data-ground="ground_dark"],\n.sl-story-scrim {\n'
            "  --sl-color-accent: var(--sl-color-ground-light);\n  --sl-color-on-accent: var(--sl-color-ground-dark);\n}\n"
            '[data-ground="ground_light"],\n.sl-story-card,\n.sl-level,\n.sl-cta {\n'
            "  --sl-color-accent: %s;\n  --sl-color-on-accent: %s;\n}\n"
            ".sl-cta {\n  outline: 2px solid var(--sl-color-on-accent);\n}\n" % (colors["accent"], on_accent))


def _measure_css(font_map, limits):
    """The line lengths for the page's own body typeface, when the font map says how wide its letters are.

    A line is set in `ch`, the width of the typeface's 0, and holds more characters the narrower its letters are beside it."""
    body = (font_map.get("families") or {}).get("body") or {}
    zero, letter = body.get("zero_em"), body.get("average_em")
    if not zero or not letter:
        return ""
    lines = "".join("  --sl-measure-%s: %gch;\n" % (device, round(min(float(limits[device]["css"][:-2]),
                                                                   (limits[device]["max_characters"] - spare) * letter / zero), 1))
                    for device, spare in (("phone", 3), ("desktop", 5)))
    lead = "@media (max-width: 47.99rem) {\n  :root {\n    --sl-text-lead: var(--sl-text-body);\n  }\n}\n" if letter > LEAD_MOST_EM else ""
    return ":root {\n%s}\n%s" % (lines, lead)


def _style_text(resolution, font_map):
    design_css = (HERE / "design.css").read_text(encoding="utf-8")
    for old, new in _DESIGN_CSS_FALLBACKS:
        if old not in design_css:
            raise BuildError("design.css no longer carries the fallback %r the page rewrites" % old)
        design_css = design_css.replace(old, new)
    stacks = _font_stacks(font_map)
    try:
        lists = {role: tokens.font_stack_css(resolution["typography"][role], stacks.get(role), role)
                 for role in ("display", "body", "accent")}
    except ValueError as exc:
        raise BuildError("font map: %s" % exc)
    pieces = [_font_imports(font_map), tokens.page_css(resolution, stacks), _ROOT_OVERRIDES,
              _measure_css(font_map, resolution["foundation"]["line_length"]), design_css, _field_css(resolution["colors"]),
              _dark_ground_css(resolution)]
    for group in ("opening", "story", "offer", "close"):
        pieces.append((HERE / "blocks" / group / (group + ".css")).read_text(encoding="utf-8"))
    pieces.append((HERE / "motion" / "motion.css").read_text(encoding="utf-8"))
    text = "".join(piece if piece.endswith("\n") else piece + "\n" for piece in pieces)
    return _rule_font_fallbacks(text, lists)


# ---- pictures ------------------------------------------------------------------------------------
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
_SECTION_TAG = re.compile(r"<section\b[^>]*>", re.I)
_ATTR = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _attrs(tag):
    return {m.group(1).lower(): html.unescape(m.group(2) if m.group(2) is not None else m.group(3))
            for m in _ATTR.finditer(tag)}


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _picture_html(slot_id, raw, slot, css_tag):
    """The <img> (with width and height) and, when D10 copies exist, its <picture><source> lines."""
    approved = slot.get("url")
    if not approved:
        raise BuildError("picture slot %s has no ghl_media_url in the image map" % slot_id)
    if not _is_ghl_media_url(approved):
        raise BuildError("picture slot %s: %s is not a Convert & Flow media address" % (slot_id, approved))
    derivatives = raw.get("derivatives") or []
    if derivatives:
        rows = []
        for row in derivatives:
            if not isinstance(row, dict):
                continue
            url = row.get("ghl_media_url")
            if not url or not _is_ghl_media_url(url):
                raise BuildError("picture slot %s: its %s %s copy has no Convert & Flow media address "
                                 "(ghl_media_url)" % (slot_id, row.get("device"), row.get("format")))
            if not (_positive_int(row.get("width")) and _positive_int(row.get("height"))):
                raise BuildError("picture slot %s: its %s %s copy has no width and height"
                                 % (slot_id, row.get("device"), row.get("format")))
            rows.append(row)
        if not rows:
            raise BuildError("picture slot %s has an empty derivatives list" % slot_id)
        by_device = {"desktop": [], "mobile": []}
        for row in rows:
            if row.get("device") not in by_device:
                raise BuildError("picture slot %s: copy device %r is not desktop or mobile"
                                 % (slot_id, row.get("device")))
            by_device[row["device"]].append(row)
        for device in ("desktop", "mobile"):
            by_device[device].sort(key=lambda r: (0 if str(r.get("format")).lower() == "webp" else 1,
                                                  str(r.get("format")).lower()))
        sources = []
        for row in by_device["desktop"]:
            mime = _MIME.get(str(row.get("format")).lower())
            if mime:
                sources.append('<source media="%s" type="%s" srcset="%s">'
                               % (DESKTOP_MEDIA, mime, html.escape(row["ghl_media_url"], quote=True)))
        for row in by_device["mobile"]:
            mime = _MIME.get(str(row.get("format")).lower())
            if mime:
                sources.append('<source type="%s" srcset="%s">'
                               % (mime, html.escape(row["ghl_media_url"], quote=True)))
        shown = (by_device["mobile"] or by_device["desktop"])[0]
        width, height = shown["width"], shown["height"]
    else:
        width, height = raw.get("width"), raw.get("height")
        if not (_positive_int(width) and _positive_int(height)):
            raise BuildError("picture slot %s has no width and height (and no D10 copies to take them from)"
                             % slot_id)
        sources = []
    tag = css_tag.rstrip()
    if " width=" not in tag and " height=" not in tag:
        tag = tag[:-1] + ' width="%d" height="%d">' % (width, height)
    if not sources:
        return tag
    return "<picture>\n%s\n%s\n</picture>" % ("\n".join(sources), tag)


def enrich_pictures(text, slots, raw_entries, where):
    """Wrap every <img data-image-slot> in its <picture> and give it width and height."""
    def replace(match):
        tag = match.group(0)
        got = _attrs(tag)
        slot_id = got.get("data-image-slot")
        if not slot_id:
            raise BuildError("%s: a picture has no data-image-slot" % where)
        if slot_id == DRAWN_FIELD:
            return '<div class="%s sl-field-drawn" aria-hidden="true"></div>' % html.escape(got["class"], quote=True)
        if slot_id not in slots or slot_id not in raw_entries:
            raise BuildError("%s: picture slot %s is not in the image map" % (where, slot_id))
        return _picture_html(slot_id, raw_entries[slot_id], slots[slot_id], tag)
    text = _IMG_TAG.sub(replace, text)
    # The page check reads a band's treatment on a picture or on the section itself, and a drawn field is no picture.
    if "sl-field-drawn" in text and 'data-treatment="band-light-field"' not in _SECTION_TAG.search(text)[0]:
        text = text.replace("<section ", '<section data-treatment="band-light-field" ', 1)
    return text


# ---- reading what the section designs declare ------------------------------------------------------
def _block(block_id):
    group = GROUP_OF.get(block_id)
    if group is None:
        raise BuildError("no section library has the design %r" % (block_id,))
    return group, GROUPS[group].BLOCKS[block_id]


def _check_layout(layout, form, plan):
    rows = layout.get("forms", {}).get(form) if isinstance(layout, dict) else None
    if not isinstance(rows, list) or not rows:
        raise BuildError("layout %r has no %r form" % (layout.get("id") if isinstance(layout, dict) else "?",
                                                       form))
    ids = [row.get("section") for row in rows]
    if ids != plan["sections"]:
        raise BuildError("layout %r draws sections %s for %s; the copy form's order is %s"
                         % (layout.get("id"), ids, form, plan["sections"]))
    for row in rows:
        group, spec = _block(row.get("block"))
        declared = {rule["treatment"] for rule in spec["pictures"].values()}
        if row.get("treatment") is None and declared:
            raise BuildError("layout %r section %s: block %s carries a picture treatment %s, but the "
                             "layout gives it none" % (layout.get("id"), row["section"], row["block"],
                                                       ", ".join(sorted(declared))))
        if row.get("treatment") is not None and row["treatment"] not in declared:
            raise BuildError("layout %r section %s: block %s declares no treatment %r (it declares %s)"
                             % (layout.get("id"), row["section"], row["block"], row["treatment"],
                                ", ".join(sorted(declared)) or "none"))
        grounds = spec.get("grounds") or []
        if grounds and row.get("ground") not in grounds:
            raise BuildError("layout %r section %s: block %s does not stand on ground %r (it stands on %s)"
                             % (layout.get("id"), row["section"], row["block"], row.get("ground"),
                                ", ".join(grounds)))


# ---- copy ------------------------------------------------------------------------------------------
def _strings(value, where, out):
    if isinstance(value, str):
        out.append((where, value))
    elif isinstance(value, list):
        for item in value:
            _strings(item, where, out)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in VALUE_KEYS:
                continue
            _strings(item, where + "." + str(key), out)


def _check_approved_text(manifest, approved, where_prefix):
    found = []
    _strings(manifest, where_prefix, found)
    for where, text in found:
        if not text.strip():
            continue
        for sentence in cp.sentences(text) or [cp.norm(text)]:
            if cp.norm(sentence) not in approved:
                raise BuildError("%s is not approved copy (a sentence of copy/public-copy.md): %r"
                                 % (where, sentence))


def _cta_for(plan, section, manifest_cta, target):
    """The cta copy block for one section, from the plan's button and the route's target."""
    given = dict(manifest_cta or {})
    button = next((b for b in plan.get("buttons") or [] if b.get("section") == section), None)
    if button is not None:
        given["label"] = button["label"]
        if button.get("reassurance"):
            given["microcopy"] = button["reassurance"]
        given.pop("href", None)
        given.pop("popup", None)
        given.update(target)
    return given


def _target_of(plan):
    action = plan.get("action") or {}
    kind, where = action.get("type"), action.get("target")
    if kind == "checkout":
        if not where:
            raise BuildError("the conversion plan has no checkout destination for the page's buttons")
        return {"href": where}
    if kind == "form":
        if not where:
            raise BuildError("the conversion plan has no form id for the page's buttons")
        return {"popup": POPUP_PREFIX}
    raise BuildError("the conversion plan's action type %r is neither checkout nor form" % (kind,))


def _check_manifest_ctas(manifest, plan, target):
    ctas = manifest.get("ctas")
    if not isinstance(ctas, list) or not ctas:
        raise BuildError("copy manifest carries no ctas: the CTA inventory names each button")
    primaries = [e for e in ctas if isinstance(e, dict) and e.get("primary") is True]
    if len(primaries) != 1:
        raise BuildError("copy manifest marks %d primary CTA entries; the page has exactly one primary CTA"
                         % len(primaries))
    want = "external_link" if "href" in target else "form_pop"
    if primaries[0].get("handoff_type") != want:
        raise BuildError("the copy manifest's primary CTA carries handoff_type %r; this page kind needs %r"
                         % (primaries[0].get("handoff_type"), want))
    by_section = {b["section"]: b for b in plan.get("buttons") or []}
    for entry in ctas:
        if not isinstance(entry, dict):
            raise BuildError("copy manifest ctas has an entry that is not an object")
        section = str(entry.get("section"))
        if section in by_section and entry.get("label") != by_section[section]["label"]:
            raise BuildError("copy manifest CTA for section %s says %r; the manuscript's button says %r"
                             % (section, entry.get("label"), by_section[section]["label"]))
    return primaries[0]


# ---- section rendering -----------------------------------------------------------------------------
def _render_section(group, block, section, copy, pictures, slots, ground):
    try:
        return GROUPS[group].render_section(block, section, copy, pictures, slots, ground)
    except ValueError as exc:  # SectionError and image_slots.ImageSlotError are both ValueErrors
        raise BuildError("section %s (%s): %s" % (section, block, exc))


def _pictures_for(section, spec, mapping, slots):
    """{slot: [ids]} for the picture slots the design declares and the layout shows."""
    declared = spec["pictures"]
    given = mapping if isinstance(mapping, dict) else {}
    for name in given:
        if name not in declared:
            raise BuildError("section %s (%s): the pictures map names slot %r, which the design does not declare"
                             % (section, spec["id"], name))
    out = {}
    for name, rule in declared.items():
        ids = given.get(name)
        if ids is None:
            continue
        if isinstance(ids, str):
            ids = [ids]
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i.strip() for i in ids):
            raise BuildError("section %s (%s): picture slot %r needs an image-map id or a list of ids"
                             % (section, spec["id"], name))
        for slot_id in ids:
            if slot_id == DRAWN_FIELD and rule["treatment"] != "band-light-field":
                raise BuildError("section %s (%s): picture slot %r needs a picture; the builder draws only a light field"
                                 % (section, spec["id"], name))
            if slot_id not in slots:
                raise BuildError("section %s (%s): picture slot %r names %r, which is not in the image map"
                                 % (section, spec["id"], name, slot_id))
        out[name] = list(ids)
    return out


def _part_html(kind, label, text):
    return {"kind": kind, "label": label, "html": text}


# ---- parsing the paste-ready text --------------------------------------------------------------------
class _Outline(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.top = []
        self.ids = []
        self.stray = []
        self.unclosed = False

    def _note(self, tag, attrs):
        data = {name.lower(): (value or "") for name, value in attrs}
        if data.get("id"):
            self.ids.append(data["id"])
        if self.depth == 0:
            self.top.append((tag.lower(), data))

    def handle_starttag(self, tag, attrs):
        self._note(tag, attrs)
        if tag.lower() not in VOID:
            self.depth += 1

    def handle_startendtag(self, tag, attrs):
        self._note(tag, attrs)

    def handle_endtag(self, tag):
        if tag.lower() in VOID:
            return
        if self.depth > 0:
            self.depth -= 1
        else:
            self.unclosed = True

    def handle_data(self, data):
        if self.depth == 0 and data.strip():
            self.stray.append(data.strip())


def outline(text):
    parser = _Outline()
    parser.feed(text)
    parser.close()
    if parser.depth:
        parser.unclosed = True
    return parser


def _is_numbered_section(tag, attrs):
    return (tag == "section" and bool(re.search(r"\d", attrs.get("data-section", "")))
            and attrs.get("data-block") not in set(cp.RULES["unnumbered_blocks"]))


def check_paste_ready(parts, section_ids):
    """Refuse paste-ready text that cannot be cut into code blocks; returns the outline."""
    for part in parts:
        if not part["html"].strip():
            raise BuildError("%s part %r is empty" % (part["kind"], part["label"]))
        one = outline(part["html"])
        if one.unclosed or len(one.top) != 1:
            raise BuildError("%s %s is not one top-level part (it opens/closes %d top-level element(s))"
                             % (part["kind"], part["label"], len(one.top)))
    full = "\n".join(part["html"] for part in parts)
    parsed = outline(full)
    if parsed.unclosed:
        raise BuildError("the paste-ready text has an unclosed element")
    if parsed.stray:
        raise BuildError("the paste-ready text has words outside any top-level part: %r" % parsed.stray[0][:60])
    if len(parsed.top) != len(parts):
        raise BuildError("the paste-ready text does not parse as one top-level part per part (%d elements for "
                         "%d parts)" % (len(parsed.top), len(parts)))
    first_section = next((i for i, (tag, attrs) in enumerate(parsed.top)
                          if _is_numbered_section(tag, attrs)), None)
    if first_section is None:
        raise BuildError("the paste-ready text carries no numbered section")
    for index, (tag, attrs) in enumerate(parsed.top):
        if tag in ("style", "link") and index > first_section:
            raise BuildError("a shared style part comes after the first section (top-level part %d is <%s>)"
                             % (index + 1, tag))
    for index, (part, (tag, attrs)) in enumerate(zip(parts, parsed.top), 1):
        if part["kind"] == "section" and not (tag == "section" and attrs.get("data-section") == part["label"]):
            raise BuildError("section %s must be one top-level <section data-section=%r> part; its part is <%s>"
                             % (part["label"], part["label"], tag))
    found = [attrs.get("data-section") for tag, attrs in parsed.top if _is_numbered_section(tag, attrs)]
    if found != list(section_ids):
        raise BuildError("the numbered sections are %s; each section must be one top-level part in the "
                         "layout's order %s" % (found, list(section_ids)))
    seen = set()
    for an_id in parsed.ids:
        if an_id in seen:
            raise BuildError("id %r is used twice on the page" % an_id)
        seen.add(an_id)
    return parsed


def visible_text(page_fragment):
    """The words a visitor sees: text data outside <script> and <style>, whitespace-normalized."""
    pieces = []

    class _Text(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.skip = 0

        def handle_starttag(self, tag, attrs):
            if tag.lower() in ("script", "style"):
                self.skip += 1

        def handle_endtag(self, tag):
            if tag.lower() in ("script", "style") and self.skip:
                self.skip -= 1

        def handle_data(self, data):
            if not self.skip and data.strip():
                pieces.append(data)

    parser = _Text()
    parser.feed(page_fragment)
    parser.close()
    return _norm(" ".join(pieces))


# ---- the composition budget, from the page's own markup -------------------------------------------
class _Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag, self.attrs, self.parent, self.kids = tag, attrs, parent, []

    def descendants(self):
        for kid in self.kids:
            yield kid
            yield from kid.descendants()

    def treatment(self):
        node = self
        while node is not None:
            if "data-treatment" in node.attrs:
                return node.attrs["data-treatment"]
            node = node.parent
        return None


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("page", {})
        self.at = self.root
        self.sections = []

    def handle_starttag(self, tag, attrs):
        data = {name.lower(): (value or "") for name, value in attrs}
        node = _Node(tag.lower(), data, self.at)
        self.at.kids.append(node)
        if tag.lower() == "section" and self.at is self.root:
            self.sections.append(node)
        if tag.lower() not in VOID:
            self.at = node

    def handle_startendtag(self, tag, attrs):
        data = {name.lower(): (value or "") for name, value in attrs}
        self.at.kids.append(_Node(tag.lower(), data, self.at))

    def handle_endtag(self, tag):
        node = self.at
        while node is not None:
            if node.tag == tag.lower() and node.parent is not None:
                self.at = node.parent
                return
            node = node.parent


def page_rows(paste_ready):
    """The composition budget rows of a built page, read from its own markup."""
    tree = _Tree()
    tree.feed(paste_ready)
    tree.close()
    rows = []
    for index, section in enumerate(tree.sections, 1):
        declared = []
        has_image = False
        for kid in section.descendants():
            if kid.tag != "img":
                continue
            has_image = True
            treatment = kid.treatment()
            if treatment and treatment not in declared:
                declared.append(treatment)
        own = section.attrs.get("data-treatment")
        if own and own not in declared:
            declared.append(own)
        rows.append((str(index), declared, bool(has_image or declared)))
    return rows


# ---- the build -------------------------------------------------------------------------------------
def _section_parts(inputs, layout, plan, target, approved, style):
    """The style part and every part after it, in page order, as [{kind,label,html}]."""
    brand, slots, raw, manifest = inputs["brand"], inputs["slots"], inputs["raw_entries"], inputs["manifest"]
    slots = dict(slots, **{DRAWN_FIELD: {"id": DRAWN_FIELD, "url": "https://drawn.invalid/", "alt_text": "light field"}})
    form = plan["copy_version"]
    rows = layout["forms"][form]
    try:
        resolution = tokens.resolve_tokens(_brand_with_fonts(brand, inputs["font_map"]),
                                           foundation=True, design_style=style)
    except (TypeError, ValueError) as exc:
        raise BuildError("design tokens: %s" % exc)
    _label_color(resolution)
    for role in ("display", "body", "accent"):
        if resolution["typography"][role] is None:
            raise BuildError("fonts: the page has no %s font (the brand file supplies none and "
                             "font-action-plan/font-map.json names none)" % role)
    style_text = _style_text(resolution, inputs["font_map"])
    parts = [_part_html("style", "shared style", "<style>\n%s</style>" % style_text.rstrip("\n"))]

    brand_assets = [e for e in (inputs["map_data"].get("brand_assets") if
                                isinstance(inputs["map_data"], dict) else None) or []
                    if isinstance(e, dict) and e.get("id")]
    if brand_assets:
        logo_id = str(brand_assets[0]["id"]).strip()
        html_text = _render_section("opening", "logo-bar", "logo", {}, {"logo": [logo_id]}, slots, "ground_light")
        parts.append(_part_html("part", "logo-bar", enrich_pictures(html_text, slots, raw, "logo-bar")))

    copy_map = manifest.get("copy")
    if not isinstance(copy_map, dict):
        raise BuildError("copy manifest carries no copy map ({section id: {copy block: words}})")
    picture_map = manifest.get("pictures") or {}
    parts_copy = manifest.get("parts") or {}
    if not isinstance(parts_copy, dict):
        raise BuildError("copy manifest parts must be an object")
    _check_approved_text(copy_map, approved, "copy manifest copy")
    _check_approved_text(parts_copy, approved, "copy manifest parts")

    def after(section):
        out = []
        if plan.get("offer_strip") and plan["offer_strip"].get("after_section") == section:
            text = _render_section("opening", "offer-strip", section,
                                   {"lines": plan["offer_strip"]["lines"]}, {}, slots, "ground_dark")
            out.append(_part_html("part", "offer-strip", enrich_pictures(text, slots, raw, "offer-strip")))
        if plan.get("registration_strip") and plan["registration_strip"].get("after_section") == section:
            strip = plan["registration_strip"]
            copy = {"cta": {"label": strip["label"], "microcopy": strip["reassurance"], "popup": POPUP_PREFIX}}
            headline = (parts_copy.get("closing") or {}).get("headline")
            if headline:
                copy["headline"] = headline
            text = _render_section("close", "closing-registration-strip", section, copy, {}, slots, "ground_dark")
            out.append(_part_html("part", "registration-strip", enrich_pictures(text, slots, raw, "registration-strip")))
        if plan.get("proof_strip") and plan["proof_strip"].get("after_section") == section:
            text = _render_section("close", "proof-strip", section, {"proof": plan["proof_strip"]["proof"]},
                                   {}, slots, "ground_light")
            out.append(_part_html("part", "proof-strip", enrich_pictures(text, slots, raw, "proof-strip")))
        return out

    last_section = rows[-1]["section"]
    for row in rows:
        section, block, ground = row["section"], row["block"], row.get("ground")
        group, spec = _block(block)
        if section not in copy_map or not isinstance(copy_map[section], dict):
            raise BuildError("section %s: copy block map for the section is missing from copy/copy-manifest.json"
                             % section)
        declared = spec["copy"]
        copy = {name: value for name, value in copy_map[section].items() if name in declared}
        if "cta" in declared:
            cta = _cta_for(plan, section, copy.get("cta"), target)
            if cta.get("label"):
                copy["cta"] = cta
            else:
                copy.pop("cta", None)
        mapping = picture_map.get(section)
        if mapping is not None and not isinstance(mapping, dict):
            raise BuildError("section %s: the pictures map entry must be object of slot to image-map id" % section)
        pictures = _pictures_for(section, spec, mapping or {}, slots)
        for name, rule in spec["pictures"].items():
            needed = rule["required"] or rule["treatment"] == row.get("treatment")
            if needed and name not in pictures:
                raise BuildError("section %s (%s) needs the picture slot %r for its treatment %r; it is missing "
                                 "from copy/copy-manifest.json pictures" % (section, block, name, rule["treatment"]))
        text = _render_section(group, block, section, copy, pictures, slots, ground)
        text = enrich_pictures(text, slots, raw, "section %s" % section)
        parts.append(_part_html("section", section, text))
        parts.extend(after(section))

    buttons = plan.get("buttons") or []
    if not buttons:
        raise BuildError("the conversion plan has no buttons")
    closing_copy = parts_copy.get("closing") or {}
    if "href" in target:
        band_block, band_ground = "closing-checkout-panel", "ground_dark"
    else:
        band_block, band_ground = "closing-registration-strip", "ground_dark"
    band = {"cta": {"label": buttons[-1]["label"], "microcopy": buttons[-1]["reassurance"]}}
    band["cta"].update(target)
    if closing_copy.get("headline"):
        band["headline"] = closing_copy["headline"]
    band_html = _render_section("close", band_block, last_section, band, {}, slots, band_ground)
    parts.append(_part_html("part", band_block, enrich_pictures(band_html, slots, raw, band_block)))

    footer = parts_copy.get("footer")
    if not isinstance(footer, dict):
        raise BuildError("the copy manifest parts carry no footer object")
    footer_html = _render_section("close", "footer", "footer", dict(footer), {}, slots, "ground_light")
    parts.append(_part_html("part", "footer", enrich_pictures(footer_html, slots, raw, "footer")))

    if "popup" in target:
        primary = inputs["primary_cta"]
        primary_button = next((b for b in buttons if b.get("section") == str(primary.get("section"))), None)
        if primary_button is None:
            raise BuildError("the primary CTA's section %r has no button in the conversion plan"
                             % primary.get("section"))
        intro = " ".join(one for one in (plan["form"].get("intro"), plan["form"].get("consent")) if one)
        popup = interest_popup.render_interest_popup({"id_prefix": POPUP_PREFIX,
                                                      "fields": plan["form"]["fields"], "heading": plan["form"].get("heading"),
                                                      "intro": intro or None,
                                                      "submit_label": primary_button["label"],
                                                      "pending_text": POPUP_LAST_STEP, "verified_text": POPUP_SENT})
        popup = popup.replace('<div class="sl-popup-overlay" id="%s-overlay"' % POPUP_PREFIX,
                              '<div class="sl-popup-overlay" id="%s-overlay" %s="%s"'
                              % (POPUP_PREFIX, POPUP_ID_FIELD, html.escape(_form_id(plan), quote=True)), 1)
        parts.append(_part_html("part", "interest-popup", popup))
        parts.append(_part_html("script", "interest-popup",
                                "<script>\n%s</script>" % (HERE / "interest_popup" / "interest_popup.js")
                                .read_text(encoding="utf-8").rstrip("\n")))
        parts.append(_part_html("script", "form-delivery", "<script>\n%s\n</script>"
                                % (HERE / "native_form_delivery.js").read_text(encoding="utf-8").rstrip("\n")))
    motion = inputs["direction"].get("motion") or "none"
    motion_js = (HERE / "motion" / "motion.js").read_text(encoding="utf-8").rstrip("\n")
    parts.append(_part_html("script", "motion", '<script data-sl-motion="%s">\n%s\n</script>'
                            % (html.escape(motion, quote=True), motion_js)))
    return parts, resolution


def _form_id(plan):
    return plan["action"]["target"]


def full_document(title, body_fragment):
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<title>%s</title>\n</head>\n<body>\n%s</body>\n</html>\n'
            % (html.escape(title), body_fragment))


def assemble(run_dir, *, last_layout=None, layout=None, answers=None):
    """Build the page in memory; returns {"files": {path: text}, "design_record": {...}, "parts": [...]}."""
    inputs = _load_inputs(run_dir, answers)
    intake, merged, style, brand, plan = (inputs["intake"], inputs["merged"], inputs["style"],
                                          inputs["brand"], inputs["plan"])
    try:
        direction, _why = art_direction.choose(brand, merged)
    except (TypeError, ValueError) as exc:
        raise BuildError("art direction: %s" % exc)
    inputs["direction"] = direction
    if layout is None:
        recorded = merged.get("last_layout")
        if last_layout and not recorded:
            raise BuildError('last layout: write last_layout into intake.json before the picture stages; '
                             'the picture prompts read it there')
        if last_layout and recorded and last_layout != recorded:
            raise BuildError("last layout: the flag says %s, intake.json says %s" % (last_layout, recorded))
        try:
            layout, _why = recipes.choose(brand, merged, direction, last_layout or recorded)
        except (TypeError, ValueError) as exc:
            raise BuildError("layout: %s" % exc)
    elif isinstance(layout, str):
        chosen = next((one for one in recipes.load()["layouts"] if one["id"] == layout), None)
        if chosen is None:
            raise BuildError("layout %r is not one of the ten layouts" % (layout,))
        layout = chosen
    elif not isinstance(layout, dict):
        raise BuildError("layout must be a layout entry, a layout id or None")
    form = plan.get("copy_version")
    _check_layout(layout, form, plan)
    target = _target_of(plan)
    approved = cp.approved_text(inputs["run_dir"])
    try:
        inputs["primary_cta"] = _check_manifest_ctas(inputs["manifest"], plan, target)
    except BuildError:
        raise
    parts, resolution = _section_parts(inputs, layout, plan, target, approved, style)
    parts = _place_sticky(parts, plan, target, layout, inputs)
    paste_ready = "\n".join(part["html"] if part["html"].endswith("\n") else part["html"] + "\n"
                            for part in parts)
    check_paste_ready(parts, [row["section"] for row in layout["forms"][form]])
    for candidate in validate_page.copy_candidates(inputs["public_copy"]):
        if validate_page.norm_text(candidate) not in visible_text(paste_ready):
            raise BuildError("copy parity: a public copy line is missing from the page: %r" % candidate)
    cues = composition.composition_cues(brand, style)
    failures = composition.budget_failures(page_rows(paste_ready), cues)
    if failures:
        raise BuildError("; ".join(failures))
    title = inputs["manifest"].get("title") or inputs["manifest"].get("offer_name") or "Page"
    full = full_document(title, paste_ready)
    record = {
        "layout": layout["id"],
        "direction": direction["id"],
        "token_version": tokens.TOKEN_VERSION,
        "sections": [row["section"] for row in layout["forms"][form]],
        "file": PAGE_FILE,
        "sha256": _sha256(full),
    }
    files = {
        PASTE_FILE: paste_ready,
        PAGE_FILE: full,
        MOCKUP_FILE: full,
        DESIGN_RECORD_FILE: json.dumps(record, indent=2, ensure_ascii=False) + "\n",
    }
    return {"files": files, "design_record": record, "parts": parts, "layout": layout,
            "direction": direction, "resolution": resolution}


def _place_sticky(parts, plan, target, layout, inputs):
    """Insert the stay-on-screen phone button when the plan has one; it carries no data-section."""
    sticky_plan = plan.get("sticky_button")
    if not sticky_plan:
        return parts
    row = layout["forms"][plan["copy_version"]][-1]
    cta = {"label": sticky_plan["label"]}
    cta.update(target)
    text = _render_section("opening", "sticky-phone-button", row["section"], {"cta": cta}, {},
                           inputs["slots"], "ground_light")
    text = re.sub(r'\s+data-section="[^"]*"', "", text, count=1)
    if sticky_plan.get("appears") == "from_start":
        text = text.replace('data-block="sticky-phone-button"',
                            'data-block="sticky-phone-button" data-appears="from_start"', 1)
    text = enrich_pictures(text, inputs["slots"], inputs["raw_entries"], "sticky-phone-button")
    out = list(parts)
    cut = next((i for i, part in enumerate(out) if part["label"] == "footer"), len(out))
    out.insert(cut, _part_html("part", "sticky-phone-button", text))
    return out


def write(run_dir, built):
    """Write a finished build's files, each through a temporary file, after everything is built."""
    run_dir = Path(run_dir)
    written, temps = [], []
    try:
        for relative, text in built["files"].items():
            target = run_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(target.name + ".tmp")
            temp.write_text(text, encoding="utf-8")
            temps.append((temp, target))
        for temp, target in temps:
            os.replace(temp, target)
            written.append(str(target))
    finally:
        for temp, _target in temps:
            if temp.exists():
                temp.unlink()
    return written


def run(run_dir, *, last_layout=None, layout=None, answers=None):
    """Build and write the page. Returns the build with the written paths under "written"."""
    built = assemble(run_dir, last_layout=last_layout, layout=layout, answers=answers)
    built["written"] = write(run_dir, built)
    return built
