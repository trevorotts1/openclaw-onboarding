#!/usr/bin/env python3
"""Skill 71 wireframe build spec: which style reference a wireframe request
sends, and the annotated build-spec prompt block it carries.

Owner reading (Trevor, 2026-10-19): the Drive wireframes the owner likes are
files 1, 3 and 4 (the `chatgpt-wireframe-1`, `-3`, `-4` sheets in
assets/visual-standards/wireframes/). The greyscale Set for Life sheet is not
a style target; only its annotation conventions survive, as written rules in
references/wireframe-build-spec.json.

What this module owns (everything is data in that JSON file):
  - reference_urls(stage, request): the one style reference a desktop or
    mobile wireframe job attaches, chosen by stage and by the request's form
    (standard, long-form or upsell, or a page type's own form such as the thank-you
    page, read from its copy spec through scripts/page_role.py). It refuses by name a request that still lists the
    greyscale sheet.
  - prompt_block(...): the annotated build-spec block (section chip and name
    tab, inline type specs, labelled image plates, filled CTA, contiguous
    bands, widths header strip, behaviour note, pair rules, founder-letter
    rule, example flaws not to copy). It names no hex colour: the client's
    colours come from the BRAND COLORS line (scripts/brand_colors.py).
  - refuse_colourless_prose(text): a request template that asks for "warm grey
    line work ... no colour fill" contradicts the SOP and is refused.
  - layout_line(stage, section, request): D14. For design system 2 only, the one
    LAYOUT line (references/wireframe-build-spec.json `layout_line`) carrying the
    section design's own `drawing` text for the section from the chosen layout
    (D07); empty for design system 1, so its prompts stay byte-identical.

It never calls a provider and never reads a secret. scripts/stage_executor.py
is the only caller.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brand_colors  # noqa: E402  the one resolved client brand file
import copy_forms  # noqa: E402  the one registry of copy forms
import page_role  # noqa: E402  a page type's own form: sections, layout, style references
import page_kinds  # noqa: E402  SPF030: signature sales page vs signature landing (opt-in) page

SKILL_ROOT = Path(__file__).resolve().parents[1]
SPEC_FILE = SKILL_ROOT / "references" / "wireframe-build-spec.json"
STANDARDS = SKILL_ROOT / "assets" / "visual-standards"
WIREFRAME_STAGES = ("desktop-wireframe", "mobile-tablet")
LAYOUT_STAGES = WIREFRAME_STAGES + ("visual-mockup", "final-mockups")  # D14: picture prompts that name the layout
LAYOUT_MARK = "LAYOUT — "
FORMS = copy_forms.FORMS
FORM_LABEL = {"standard": "Standard", "long-form": "Long-Form", "product-selection": "Product Selection",
              "upsell": "Upsell", "downsell": "Downsell"}
# The utility page's multi-button line (finding 15): separate actions keep their own labels and
# treatments instead of borrowing the package-card grammar. The treatment sentence is the spec's
# own `cta.note` (one per access card; support filled with manage purchase outlined). Same
# white-capitals treatment the other CTA blocks use, so the client's brand colours still come
# only from the BRAND COLORS line.
UTILITY_CTA_BLOCK = ("4. CTA — utility actions only on this page, one button per action; {treatment} "
                     "Each reads exactly one of these labels in white capitals: {labels}. No offer button, "
                     "no link row and no sticky bar.")


class SpecError(Exception):
    """A named refusal; stage_executor.py re-raises it as ExecutorError."""


_SPEC = None


def spec() -> dict:
    global _SPEC
    if _SPEC is None:
        try:
            _SPEC = json.loads(SPEC_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SpecError(f"cannot read {SPEC_FILE.name}: {exc}")
    return _SPEC


def canon(value) -> str:
    """Canonical section tag: "S02A", "02A", "2a" -> "2A"; anything else as given."""
    text = re.sub(r"^S(?=\d)", "", str(value).strip().upper())
    match = re.fullmatch(r"0*(\d+)([A-Z]?)", text)
    return f"{int(match.group(1))}{match.group(2)}" if match else str(value).strip()


def section_tag(section: dict, index: int) -> str:
    tag = canon(section.get("section_id", ""))
    return tag if re.fullmatch(r"\d+[A-Z]?", tag) else str(index)


# ---- D14: the chosen layout named in the design system 2 picture prompts -------------------------
def design_system(run_dir) -> int:
    """The run's design system: 1 for no value or 1, 2 for 2, anything else refused (the same
    reading scripts/visual_check.py and scripts/web_images.py give intake.json)."""
    try:
        intake = json.loads((Path(run_dir) / "intake.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        intake = {}
    value = intake.get("design_system") if isinstance(intake, dict) else None
    if value in (None, 1, "1"):
        return 1
    if value in (2, "2"):
        return 2
    raise SpecError(f"intake.json design_system is {value!r}; it is 1 or 2")


def _shared_design() -> Path:
    """The shared design folder shared-utils/signature_launch/design, found from this skill up
    through the repository (onboarding checkout and installed layout alike)."""
    for base in SKILL_ROOT.parents:
        candidate = base / "shared-utils" / "signature_launch" / "design"
        if (candidate / "recipes" / "recipes.py").is_file():
            return candidate
    raise SpecError(
        "the shared design folder shared-utils/signature_launch/design (the D07 layouts and the "
        "section library blocks) was not found beside this skill; design system 2 cannot name the layout")


_MODULES = {}


def _design_module(name: str, *parts):
    key = (name,) + parts
    if key not in _MODULES:
        path = _shared_design().joinpath(*parts)
        try:
            spec_obj = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec_obj)
            spec_obj.loader.exec_module(module)
        except (OSError, AttributeError, ImportError) as exc:
            raise SpecError(f"cannot load {path.name}: {exc}")
        _MODULES[key] = module
    return _MODULES[key]


_BLOCK_DRAWINGS = None


def block_drawings() -> dict:
    """{block id: its `drawing` line} from the section library's blocks files (blocks/<group>/blocks.json)."""
    global _BLOCK_DRAWINGS
    if _BLOCK_DRAWINGS is None:
        root = _shared_design() / "blocks"
        files = sorted(root.glob("*/blocks.json"))
        if not files:
            raise SpecError(f"no section library blocks file found under {root}")
        found = {}
        for path in files:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise SpecError(f"cannot read {path.name}: {exc}")
            for block in (data or {}).get("blocks") or []:
                if isinstance(block, dict) and block.get("id") and isinstance(block.get("drawing"), str):
                    found[block["id"]] = block["drawing"]
        if not found:
            raise SpecError(f"no block drawing found under {root}")
        _BLOCK_DRAWINGS = found
    return _BLOCK_DRAWINGS


def _answers_document(run_dir: Path, raw) -> dict:
    """The client's answers file named by intake.json `answers_file`, or {} when none is named."""
    if not raw:
        return {}
    named = Path(str(raw))
    candidates = [named] if named.is_absolute() else [run_dir / named, named, SKILL_ROOT / named]
    path = next((c for c in candidates if c.is_file()), None)
    if path is None:
        raise SpecError(f"intake.json answers_file {raw!r} cannot be found; design system 2 needs "
                        "the client's answers to choose the layout")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SpecError(f"cannot read answers file {raw!r}: {exc}")
    if not isinstance(doc, dict):
        raise SpecError(f"answers file {raw!r} is not a JSON object")
    return doc


def layout_lines(run_dir, request: dict) -> dict:
    """The chosen layout's drawing for each section: {canonical section id: drawing text}.

    D07's choose() picks the layout and D02's choose() the art direction, given the client's brand
    file and the answers file merged under intake.json (intake.json wins). The drawing is the
    library block's own text; 5A, 5B and 5C are drawn by why-three-beats in long-form."""
    run_dir = Path(run_dir)
    try:
        intake = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SpecError(f"design system 2 needs a readable intake.json: {exc}")
    if not isinstance(intake, dict):
        raise SpecError("intake.json is not a JSON object")
    merged = {**_answers_document(run_dir, intake.get("answers_file")), **intake}
    metadata = request.get("metadata") if isinstance(request.get("metadata"), dict) else {}
    for key, value in (("page_kind", request.get("page_kind")),
                       ("copy_version", request.get("copy_version") or metadata.get("copy_version")),
                       ("design_style", request.get("design_style"))):
        if value:
            merged[key] = value
    if merged.get("page_kind"):
        merged["page_kind"] = page_kinds.normalize(merged["page_kind"])
    if merged.get("copy_version"):
        merged["copy_version"] = copy_forms.norm(merged["copy_version"]) or merged["copy_version"]
    res = brand_colors.resolve(run_dir)
    if not res.ok:
        raise SpecError("design system 2 needs the client's resolved brand file to choose the layout: "
                        + brand_colors.failure(run_dir))
    art = _design_module("sl_art_direction", "art_direction", "art_direction.py")
    recipes = _design_module("sl_recipes", "recipes", "recipes.py")
    try:
        direction, _why = art.choose(res.brand, merged)
        layout, _reason = recipes.choose(res.brand, merged, direction, merged.get("last_layout"))
    except (OSError, ValueError, TypeError) as exc:
        raise SpecError(f"design system 2 layout: {exc}")
    form = merged.get("copy_version")
    rows = (layout.get("forms") or {}).get(form)
    if not rows:
        raise SpecError(f"design system 2: the {layout.get('name')} layout has no {form!r} copy form rows")
    drawings = block_drawings()
    lines = {}
    for row in rows:
        drawing = drawings.get(row.get("block"))
        if not drawing:
            raise SpecError(f"design system 2: the block {row.get('block')!r} of layout "
                            f"{layout.get('id')!r} has no drawing in the section library")
        lines[canon(row.get("section"))] = drawing
    if form == "long-form":  # D07 README: 5A, 5B and 5C are drawn with why-three-beats
        drawing = drawings.get("why-three-beats")
        if not drawing:
            raise SpecError("design system 2: the why-three-beats block has no drawing in the section library")
        for tag in ("5A", "5B", "5C"):
            lines[tag] = drawing
    if not lines:
        raise SpecError(f"design system 2: the {layout.get('id')!r} layout has no sections")
    return lines


def layout_line(stage: str, section: dict, request: dict) -> str:
    """The one LAYOUT line a design system 2 wireframe or mockup prompt carries: the chosen layout's
    drawing text for this section. Design system 1 and every other stage return "", so their
    prompts are unchanged byte for byte."""
    if stage not in LAYOUT_STAGES or not isinstance(request, dict):
        return ""
    lines = request.get("_layout_lines")
    if not lines:
        metadata = request.get("metadata") if isinstance(request.get("metadata"), dict) else {}
        if request.get("design_system") in (2, "2") or metadata.get("design_system") in (2, "2"):
            raise SpecError(
                "design system 2: the chosen layout's lines are not on this request; they are resolved "
                "from the run's intake.json when the request is loaded (scripts/stage_executor.py "
                "resolve_design_style)")
        return ""
    tag = canon(section.get("section_id", ""))
    drawing = lines.get(tag)
    if not drawing:
        raise SpecError(f"design system 2: section {section.get('section_id')!r} is not in the chosen "
                        f"layout's sections ({', '.join(sorted(lines))})")
    mark = spec().get("layout_line") or (LAYOUT_MARK + "{drawing}")
    return mark.replace("{drawing}", drawing)


_NOTED = set()


def profile_of(request: dict):
    """The page profile (references/wireframe-build-spec.json page_profiles) of a
    non-landing page role, or None. stage_executor.load_request stamps the role
    into request["page_role"]; a request built with the role in metadata works too."""
    metadata = request.get("metadata") if isinstance(request.get("metadata"), dict) else {}
    role = request.get("page_role") or metadata.get("page_role")
    return (spec().get("page_profiles") or {}).get(role) if role and role != "landing" else None


def form_of(request: dict, strict: bool = False) -> str:
    """The selected form: request copy_version, metadata.copy_version, the
    section check the executor recorded, else inferred from the section ids
    (a lettered id means long-form, exactly 12 plain ids means standard).
    Undeterminable: a paid run (strict) is refused; a free run uses standard
    and says so once on stderr."""
    profile = profile_of(request)
    if profile:  # a page role's own sheet form, never inferred from its section count
        return profile["sheet_form"]
    pspec = page_role.request_spec(request)
    if pspec:  # a page type is its own form, never inferred from its section ids
        return pspec["copy_version"]
    metadata = request.get("metadata") if isinstance(request.get("metadata"), dict) else {}
    check = request.get("_section_check")
    declared = [request.get("copy_version"), metadata.get("copy_version"),
                check[0] if isinstance(check, (tuple, list)) and check else None]
    for value in declared:
        form = copy_forms.norm(value)
        if form:
            return form
    tags = [canon((s or {}).get("section_id", "")) for s in request.get("sections") or []]
    if any(re.fullmatch(r"\d+[A-Z]", t) for t in tags):
        return "long-form"
    if len(tags) == 12 and all(re.fullmatch(r"\d+", t) for t in tags):
        return "standard"
    if strict:
        raise SpecError(
            f"the wireframe form is not known: declare copy_version ({', '.join(FORMS)}) "
            "in the production request, so the right style reference and form rules are used "
            "(a paid run never guesses the form)")
    if "form" not in _NOTED:
        _NOTED.add("form")
        print("NOTE wireframe_form: copy_version is not declared; the free run used the "
              "standard form (a paid run refuses)", file=sys.stderr)
    return "standard"


def _role(form: str):
    """The page type's copy spec when `form` is a page type's own form (e.g. thank-you)."""
    return page_role.role_specs().get(form)


def style_reference(stage: str, form: str) -> dict:
    try:
        role = _role(form)
        entry = role["wireframe"]["style_references"][stage] if role else spec()["style_references"][form][stage]
    except KeyError:
        raise SpecError(f"no wireframe style reference for stage {stage!r}, form {form!r}")
    rel = entry["file"]
    path = STANDARDS / rel
    if not path.is_file():
        raise SpecError(f"the bundled wireframe style reference {rel} is missing")
    return {"name": Path(rel).stem, "path": path, "label": entry["label"],
            "url": spec()["reference_base_url"] + rel, "form": form,
            "extra_rule": entry.get("extra_rule", "")}


def _is_greyscale_sheet(ref: str) -> bool:
    never = spec()["never_style_references"]
    low = Path(str(ref).split("?")[0]).name.lower()
    if any(token in low for token in never["match"]):
        return True
    path = Path(str(ref))
    if path.is_file():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return digest in never["sha256"]
    return False


def reference_urls(stage: str, request: dict, strict: bool = False) -> list:
    """The style reference a wireframe job attaches, first in attach order.
    Refuses by name a request-level reference that is the greyscale sheet."""
    if stage not in WIREFRAME_STAGES:
        return []
    for ref in request.get("references") or []:
        if _is_greyscale_sheet(ref):
            raise SpecError(
                f"{stage}: the request lists the greyscale Set for Life wireframe as a "
                f"reference ({Path(str(ref)).name}); it is no longer a wireframe style "
                "reference. Remove it: the stage attaches "
                f"{style_reference(stage, form_of(request, strict))['name']} itself "
                "(references/wireframe-build-spec.json)")
    return [style_reference(stage, form_of(request, strict))["url"]]


_NEGATED = re.compile(r"\b(never|not|no|don'?t|do not|avoid|without|isn'?t|is not)\b", re.I)
_PLATE_SUBJECT = re.compile(
    r"^\W*(?:image\s+|photo\s+)?(plates?|placeholders?|photos?|photography|images?|portraits?)\b", re.I)


def refuse_colourless_prose(stage: str, text: str) -> None:
    """Refuse prose that asks for a colourless sheet. Tested sentence by
    sentence: a phrase negated earlier in its sentence ("never grey line work")
    or in a sentence whose subject is the image plates ("plates are neutral grey
    with no colour fill") restates the build spec and passes. A plate word later
    in a sentence about the layout does not exempt it: the run-002 template
    "Draw the layout only: ... type placeholders and image boxes in warm grey
    line work on ivory, no photography, no colour fill." is refused."""
    for sentence in re.split(r"(?<=[.!?;])\s+|\n", text):
        if _PLATE_SUBJECT.search(sentence):
            continue
        for pattern in spec()["colourless_prose"]:
            match = re.search(pattern, sentence, re.I)
            if match and not _NEGATED.search(sentence[:match.start()]):
                raise SpecError(
                    f"{stage}: the request's prompt asks for a colourless sheet "
                    f"({match.group(0)!r}). A wireframe is an annotated build spec in the "
                    "client's brand colors (SOP Stage 4A); remove that instruction")


def short_direction(text: str, words: int = 8) -> str:
    """The plate label's art direction: the first clause, at most `words` words."""
    clause = re.split(r"\s[-–—]\s|[;,.]", str(text or ""), maxsplit=1)[0]
    return " ".join(clause.split()[:words]).strip(" -")


def _plates(section: dict) -> str:
    labels = []
    allowed = spec()["ratio_labels"]
    for slot in section.get("slots") or []:
        ratio = str(slot.get("aspect_ratio") or "").strip()
        if ratio and ratio != "auto" and ratio not in allowed:
            raise SpecError(
                f"section {section.get('section_id')}: slot {slot.get('slot_id', '?')} has "
                f"aspect_ratio {ratio!r}, which is not a valid ratio label "
                f"({', '.join(allowed)})")
        shown = ratio if ratio and ratio != "auto" else "the nearest listed ratio to the plate as drawn"
        direction = short_direction(slot.get("art_direction")) or "image to be generated"
        # three or more plates (one per package card) are numbered, so no phrase repeats word for word
        lead = f"plate {len(labels) + 1} labelled" if len(section.get("slots") or []) >= 3 else "one plate labelled"
        labels.append(f"{lead} \"IMAGE {shown} - {direction}\"")
    return "; ".join(labels)


def _type_elements(section: dict, closing=None) -> list:
    """The type roles this section's own copy carries, in the house scale's names. The copy's first
    line is its headline (H1 on the first section, H2 below it), an unnumbered line of twelve words or
    fewer under it is a subhead, longer lines are body, numbered steps are body, and a button adds CTA
    and CTA microcopy. A role the copy does not carry is never listed: a listed caption invites the
    model to draw an element for it, which is how a steps or letter section grew an invented headline."""
    lines = [l.strip() for l in str(section.get("copy") or "").splitlines() if l.strip()]
    if section.get("labels"):
        lines += [str(x).strip() for x in section["labels"] if str(x).strip()]
    words = lambda line: len(line.split())
    numbered = lambda line: bool(re.match(r"\d+\.\s", line))
    out = []
    first = section_tag(section, 1) == "1"
    if lines and not numbered(lines[0]) and words(lines[0]) <= 12:
        out.append("H1" if first else "H2")
        rest = lines[1:]
        if rest and not numbered(rest[0]) and words(rest[0]) <= 12:
            out.append("Subhead")
            rest = rest[1:]
    else:
        rest = lines
    if rest:
        out.append("Body")
    if _cta(section) or closing:
        out += ["CTA", "CTA microcopy"]
    return out or ["Body"]

def _type_specs(stage: str, section: dict, closing=None) -> str:
    given = section.get("type_specs")
    if isinstance(given, dict) and given:
        return "; ".join(f"{str(k).upper()} / {v}" for k, v in given.items())
    scale = {k.lower(): (k, v) for k, v in spec()["type_scale_default"][stage].items()}
    return "; ".join(f"{scale[e.lower()][0].upper()} / {scale[e.lower()][1]}"
                     for e in _type_elements(section, closing) if e.lower() in scale)


def _note(stage: str, section: dict, cta: str, role=None, closing: bool = False) -> str:
    entry = page_role.section_spec(role, section.get("section_id")) if role else None
    notes = section.get("behavior_notes") or (entry or {}).get("note")
    if isinstance(notes, str) and notes.strip():
        return notes.strip()
    if isinstance(notes, list) and any(isinstance(n, str) and n.strip() for n in notes):
        return next(n.strip() for n in notes if isinstance(n, str) and n.strip())
    if closing:
        return "Closing CTA panel"
    if not cta:
        return "No CTA"
    return "CTA full width below the copy" if stage == "mobile-tablet" else "CTA below the copy"


_cta = page_kinds.cta_label


def page_type_lines(form: str, section: dict, tag: str) -> list:
    """The page type's own build-spec lines for one section (references/
    wireframe-build-spec.json `page_type_blocks`): the lines every section of
    the form carries, then the section's own. A form with none returns []."""
    rules = spec().get("page_type_blocks", {}).get(form) or {}
    if not rules:
        return []
    return [rules[key].format(decline=section.get("decline") or "") for key in ("all", tag) if key in rules]


def _profile_lines(profile: dict, tag: str, mobile: bool, cta: str, request: dict) -> list:
    """A page role's own lines: page rules, this section's geometry for the platform,
    and, where the section has a button, the money-terms line and the decline button."""
    lines = [profile["page_rules"]]
    geometry = (profile.get("sections") or {}).get(tag)
    if geometry:
        lines.append(geometry["mobile" if mobile else "desktop"])
    if cta:
        lines.append(profile["money_terms"])
        decline = (request.get("decline_action") or {}).get("label")
        if not decline:
            raise SpecError(
                "the page profile needs the decline button: the production request carries no "
                "decline_action.label (a downsell band without its visible decline button is refused)")
        lines.append(profile["decline"].format(decline=str(decline).strip().rstrip(".")))
    return lines


def prompt_block(stage: str, section: dict, index: int, total: int, width: int,
                 request: dict) -> str:
    """The build-spec block for one wireframe slice, composed from the JSON."""
    if stage not in WIREFRAME_STAGES:
        return ""
    s = spec()
    blocks = s["blocks"]
    form = form_of(request)
    profile = profile_of(request)
    role = _role(form)  # a page type with its own wireframe wording (thank-you); None otherwise
    ref = style_reference(stage, form)
    tag = section_tag(section, index)
    name = str(section.get("section_name") or section.get("section_id") or tag)
    cta = _cta(section)
    mobile = stage == "mobile-tablet"
    scale = s["type_scale_default"][stage]
    strip = s["header_strip"][stage]
    long_form = form == "long-form"
    layouts = s.get("form_layouts", {}).get(form)  # a non-landing form carries its own per-section layout text
    rspec = request.get("_role_spec")  # a page with its own structure (references/copy-specs/roles/)
    over = (rspec or {}).get("wireframe_blocks") or {}  # replaces the landing-only wording below
    page_kind = (f"a {role['wireframe']['page_label']}" if role else
                 copy_forms.load_spec(form).get("wireframe", {}).get("page_kind", "a landing page"))
    lines = [line.format(form_label=role["wireframe"]["form_label"] if role else FORM_LABEL[form],
                         platform="mobile" if mobile else "desktop",
                         width=width, tag=tag, name=name, position=index, total=total, page_kind=page_kind,
                         page_label=(profile["page_label"] if profile else
                                     role["wireframe"]["page_label"] if role else "landing page"))
             for line in (profile["intro"] if profile else blocks["intro"])]
    if rspec:
        lines[0] = lines[0].replace("a landing page", f"a {rspec['page_role']} page")
    kind = request.get("page_kind")  # SPF030: a landing-role page only; no other page type carries a kind
    closing = None  # the last slice's closing-band label, when the section has no CTA of its own
    if kind:  # the page kind's head, and its closing band on the last slice
        try:
            label = page_kinds.closing_label(kind, section, request.get("sections"), index, total)
            lines += page_kinds.wireframe_lines(kind, FORM_LABEL[form], index, total, label,
                                                levels=request.get("folded_levels"))
        except page_kinds.KindError as exc:
            raise SpecError(str(exc))
        closing = label if label and not cta else None
    lines += [blocks["style_reference"]]
    if role:
        lines.append(role["wireframe"]["reference_note"])
    lines += [over.get("colour", blocks["colour"]), blocks["grammar_head"]]
    if rspec:  # the reference sheet is style only
        lines.insert(len(lines) - 1, (
            f"PAGE TYPE LAYOUT, {rspec['page_role']} page: {rspec['layout_reference']} The attached sheet "
            "shows the annotated build-spec style only; this page's sections and layout are the ones "
            "described here."))
    lines.append(blocks["chip"].format(tag=tag, name_caps=name.upper()))
    lines.append(blocks["type_specs"].format(type_specs=_type_specs(stage, section, closing)))
    plates = _plates(section)
    lines.append(blocks["plates_some"].format(plates=plates, ratio_list=", ".join(s["ratio_labels"]))
                 if plates else blocks["plates_none"])
    many = [str(x).strip().rstrip(".") for x in section.get("cta_labels") or [] if str(x).strip()]
    if len(many) > 1:
        if section.get("cta_layout") == "utility":
            # A utility page (thank-you) keeps its actions side by side or one per access card,
            # exactly as its spec's `cta.note` declares. The package-card grammar below belongs
            # to product-selection only.
            note = str(section.get("cta_note") or "").strip().rstrip(".")
            if not note:  # the spec states the treatment; a guessed one is a defect
                raise SpecError(
                    f"section {section.get('section_id')}: the utility actions carry no declared "
                    "treatment (cta_note); the spec states it, never a guess")
            treatment = note[0].lower() + note[1:] + "."
            lines.append(UTILITY_CTA_BLOCK.format(
                treatment=treatment, labels=" | ".join(f'"{x}"' for x in many)))
            cta = "utility actions"
        else:  # one button per package card (product-selection Section 3)
            shape = blocks["cta_shape_mobile" if mobile else "cta_shape_desktop"]
            lines.append(blocks["cta_cards"].format(
                cta_shape=shape, labels=" | ".join(f'"{x}"' for x in many)))
            cta = "per card"
    elif cta:
        shape = blocks["cta_shape_mobile" if mobile else "cta_shape_desktop"]
        solution = long_form and re.fullmatch(r"\d+[A-Z]", tag) is not None
        lines.append(blocks["cta_some"].format(
            cta_shape=shape, cta=cta, microcopy_size=scale["CTA microcopy"].upper(),
            cta_strip=blocks["cta_strip_long_form"] if solution and not mobile else ""))
    elif closing:  # the closing band's button replaces "no CTA" on the last slice
        lines.append(blocks["cta_closing"].format(
            cta_shape=blocks["cta_shape_mobile" if mobile else "cta_shape_desktop"], cta=closing,
            microcopy_size=scale["CTA microcopy"].upper()))
    else:
        lines.append(blocks["cta_none"])
    lines.append(over.get("bands", blocks["bands"]))
    lines.append(blocks["strip_first"].format(page=strip["page_px"], content=strip["content_px"])
                 if index == 1 else blocks["strip_other"])
    lines.append(blocks["behaviour"].format(note=_note(stage, section, cta, role, bool(closing))))
    if mobile:
        lines.append(blocks["mobile"].format(width=width))
        if ref["extra_rule"] and form != "long-form":
            lines.append(ref["extra_rule"])
    elif not layouts and not profile:
        lines.append(role["wireframe"]["desktop_block"] if role else
                     over.get("desktop") or blocks[form.replace("-", "_") + "_desktop"])
    if layouts:
        lines.append(layouts["mobile" if mobile else "desktop"][tag])
    if profile:
        lines += _profile_lines(profile, tag, mobile, cta, request)
        lines.append(blocks["do_not_copy"])
        return "\n".join(lines)
    if role:  # the page type's own section flags decide steps; landing section ids and names never apply
        entry = page_role.section_spec(role, section.get("section_id")) or {}
        if entry.get("steps"):
            lines.append(role["wireframe"]["steps_block"])
        lines.append(role["wireframe"]["do_not_copy"])
        return "\n".join(lines)
    lines += page_type_lines(form, section, tag)
    if long_form and tag in ("2", "3", "4"):
        lines.append(blocks["pain"])
    elif long_form and re.fullmatch(r"[234]A", tag):
        lines.append(blocks["solution"])
    label = f"{name} {section.get('section_id', '')}".lower()
    if tag == "11" or "step" in label:
        lines.append(blocks["steps"])
    if tag == "12" or "founder" in label or "letter" in label:
        lines.append(blocks["letter"].format(portrait_position="above it" if mobile else "beside it"))
    lines.append(blocks["do_not_copy"])
    return "\n".join(lines)


def describe_refs(refs) -> str:
    """One quotable line per reference, for --preflight."""
    out = []
    for n, ref in enumerate(refs, start=1):
        text = str(ref)
        out.append(f"{n}={text if text.startswith('http') else Path(text).name}")
    return " ".join(out)


if __name__ == "__main__":
    raise SystemExit("wireframe_spec.py is a library; run scripts/stage_executor.py --preflight")
