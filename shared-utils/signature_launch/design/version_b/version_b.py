"""Version B of a design system 2 page: one named idea, one record, a checked diff (D15).

Skill 71 owns this one builder. A request names exactly one idea from the written list
(B0 to B8), a one-sentence reason and the one number it should move. The builder applies
only that idea to the run's approved copy, conversion plan, layout or image map, builds
the second page with the shared assembler (D13), refuses when comparing A and B shows a
difference outside the part the idea names, writes version-b.json and the diff receipt,
and answers whether the pair may be offered (only with passing measured checks and looks
for both versions).

Outputs, written in the run folder only after every check passed:
    responsive-html/index.html, responsive-html/page.txt, responsive-html/paste-ready.html
    responsive-html/design-record.json, final-mockups/mockup.html
    version-b.json        idea, reason, number_to_move, unchanged (the version_b_record body)
    version-b-diff.json   the D15 diff receipt naming the idea and every changed part
and the run's own inputs (copy manifest, public copy, conversion plan, image map) become
Version B's inputs, so Skill 71's own checks and look run on Version B.

A request may be given as a dict, or written to <run_dir>/version-b-request.json. Approved
second-angle words are named in `approved_copy` (or copy/version-b-approved-copy.md); no idea
adds a word that is not approved copy. No idea orders a paid picture without the recorded
approval. Deterministic, standard library only; calls no model, no browser, no provider.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parent
REPO = HERE.parents[3]
ENGINE = REPO / "86-ultimate-funnel-ai"


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ASSEMBLE = _module("sl_version_b_assemble", DESIGN / "assemble.py")
CP = ASSEMBLE.cp
RECIPES = ASSEMBLE.recipes
TRUST = CP.trust_block

PAGE = ASSEMBLE.PAGE_FILE
PASTE = ASSEMBLE.PASTE_FILE
MOCKUP = ASSEMBLE.MOCKUP_FILE
DESIGN_RECORD = ASSEMBLE.DESIGN_RECORD_FILE
VERSION_B_FILE = "version-b.json"
DIFF_FILE = "version-b-diff.json"
REQUEST_FILE = "version-b-request.json"

IDEA_ORDER = ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8")
IDEAS = {
    "B0": {"name": "Second angle",
           "changes": "the words of the hero, one statement band and the form headline"},
    "B1": {"name": "Hero layout", "changes": "a different hero section from the library"},
    "B2": {"name": "Hero picture", "changes": "the hero picture (one paid picture, with its approval)"},
    "B3": {"name": "Opening claim", "changes": "the opening claim"},
    "B4": {"name": "Button words", "changes": "a second approved button label"},
    "B5": {"name": "Offer strip", "changes": "the offer strip, on against off"},
    "B6": {"name": "Stay-on-screen phone button", "changes": "the stay-on-screen phone button, on against off"},
    "B7": {"name": "Layout", "changes": "a different layout from the ten"},
    "B8": {"name": "Proof strip place", "changes": "the proof strip, only with real proof and allowed"},
}
HERO_BLOCKS = ("hero-bright-photo", "hero-dark-photo", "hero-split-offset",
               "hero-portrait-break", "hero-circle", "hero-type-led")
CHANGE_KEYS = ("copy", "form_headline", "hero_block", "picture", "picture_entry", "picture_approval_id",
               "claim", "opening_claim", "button_label", "button_labels", "offer_lines", "layout",
               "proof", "proof_allowed", "after_section")
ALLOWED_CHANGES = {
    "B0": {"copy", "form_headline"},
    "B1": {"hero_block"},
    "B2": {"picture", "picture_entry", "picture_approval_id"},
    "B3": {"claim", "opening_claim"},
    "B4": {"button_label", "button_labels"},
    "B5": {"offer_lines"},
    "B6": set(),
    "B7": {"layout"},
    "B8": {"proof", "proof_allowed", "after_section"},
}
TEXT_KINDS = ("text", "paragraphs")


class VersionBError(ValueError):
    """A named refusal; nothing is written."""


# ---- small helpers --------------------------------------------------------------------------------
def _contracts():
    if str(ENGINE) not in sys.path:
        sys.path.insert(0, str(ENGINE))
    from ufa.core.contracts import interfaces, records, validate
    return interfaces, records, validate


def _sha256(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _json_text(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _read_json(path, what):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise VersionBError(f"cannot read {what} ({Path(path).name}): {exc}")
    if not isinstance(data, dict):
        raise VersionBError(f"{what} is not a JSON object")
    return data


def _read_text(path, what):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise VersionBError(f"cannot read {what}: {exc}")


def _check_id(value, what):
    _, _, validate = _contracts()
    found = validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")
    if found:
        raise VersionBError(f"{what} is not an id: {found[0]}")
    return value


def _one_sentence(reason):
    if not isinstance(reason, str) or not reason.strip():
        raise VersionBError("the Version B request needs a one-sentence reason")
    if "\n" in reason or "\r" in reason:
        raise VersionBError("the reason is one sentence on one line")
    flat = CP.norm(reason)
    if len(flat) > 300:
        raise VersionBError("the reason is longer than 300 characters")
    if len(CP.sentences(flat)) != 1:
        raise VersionBError("the reason must be exactly one sentence")
    return flat


def _one_idea(ideas):
    candidates = []
    if "idea" in ideas and ideas.get("idea") is not None:
        candidates.append(ideas["idea"])
    if "ideas" in ideas and ideas.get("ideas") is not None:
        value = ideas.get("ideas")
        if isinstance(value, str) or not isinstance(value, (list, tuple)):
            raise VersionBError("ideas is a list naming exactly one idea")
        candidates.extend(item for item in value if item is not None)
    if len(candidates) != 1:
        raise VersionBError(f"a Version B request names {len(candidates)} ideas; it names exactly one")
    idea = candidates[0]
    if not isinstance(idea, str) or idea not in IDEA_ORDER:
        raise VersionBError(f"idea {idea!r} is not one of {', '.join(IDEA_ORDER)}")
    return idea


def _merge_request(run_dir, request):
    request = dict(request) if isinstance(request, dict) else {}
    file_request = {}
    path = Path(run_dir) / REQUEST_FILE
    if path.is_file():
        file_request = _read_json(path, REQUEST_FILE)
    merged = copy.deepcopy(file_request)
    merged.update(request)
    if "idea" in request or "ideas" in request:
        merged.pop("idea", None) if "idea" not in request else None
        merged.pop("ideas", None) if "ideas" not in request else None
    idea_source = request if ("idea" in request or "ideas" in request) else merged
    return merged, idea_source


def _changes_of(merged, idea):
    raw = merged.get("changes")
    if raw is not None and not isinstance(raw, dict):
        raise VersionBError("changes is an object")
    changes = copy.deepcopy(raw or {})
    for key in CHANGE_KEYS:
        if key in merged and key not in changes:
            changes[key] = merged[key]
    for key in changes:
        if key not in ALLOWED_CHANGES[idea]:
            raise VersionBError(
                f"idea {idea} ({IDEAS[idea]['name']}) has no change called {key!r}; "
                f"it changes only {IDEAS[idea]['changes']}")
    return changes


# ---- approved copy --------------------------------------------------------------------------------
def _approved_from_text(text):
    lines = CP.validate_page.copy_candidates(text)
    lines = [CP.sentences(CP.validate_copy_structure.strip_formatting(line)) for line in lines]
    return {" ".join(line[start:end]) for line in lines
            for start in range(len(line)) for end in range(start + 1, len(line) + 1)}


def _approved_set(run_dir, merged):
    approved = _approved_from_text(_read_text(Path(run_dir) / "copy" / "public-copy.md", "copy/public-copy.md"))
    extra = merged.get("approved_copy") or []
    if isinstance(extra, str):
        extra = [extra]
    if not isinstance(extra, list) or any(not isinstance(item, str) for item in extra):
        raise VersionBError("approved_copy is a list of approved lines")
    if extra:
        approved |= _approved_from_text("\n\n".join(item for item in extra if item.strip()))
    extra_file = Path(run_dir) / "copy" / "version-b-approved-copy.md"
    if extra_file.is_file():
        approved |= _approved_from_text(extra_file.read_text(encoding="utf-8"))
    return approved


def _check_approved(value, approved, what):
    if isinstance(value, str):
        if not value.strip():
            raise VersionBError(f"{what}: the words are empty")
        if CP.norm(value) not in approved:
            raise VersionBError(f"{what}: {value!r} is not in approved copy")
        return
    if isinstance(value, list):
        if not value:
            raise VersionBError(f"{what}: the list is empty")
        for item in value:
            _check_approved(item, approved, what)
        return
    raise VersionBError(f"{what}: the words are a text or a list of approved lines")


def _text_value(value, what):
    if not isinstance(value, str) or not value.strip():
        raise VersionBError(f"{what}: a non-empty line of words is needed")
    return value


def _paragraphs(value, what):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item.strip() for item in value):
        raise VersionBError(f"{what}: a non-empty list of approved lines is needed")
    return value


# ---- public copy followed from A to B -------------------------------------------------------------
def _replace_once(text, old, new):
    if not isinstance(old, str) or not old or old == new:
        return text, old == new
    if old in text:
        return text.replace(old, "" if new is None else new, 1), True
    lines = text.splitlines()
    for index, line in enumerate(lines):
        plain = CP.validate_copy_structure.strip_formatting(line)
        if CP.norm(plain) == CP.norm(old) or CP.norm(line) == CP.norm(old):
            if new is None:
                del lines[index]
            else:
                lines[index] = new
            joined = "\n".join(lines)
            return joined + ("\n" if text.endswith("\n") else ""), True
    return text, False


def _apply_public_changes(text, replacements, append_lines):
    extras = []
    for old, new in replacements:
        if old is None:
            if new:
                extras.append(new)
            continue
        text, found = _replace_once(text, old, new)
        if not found and new is not None:
            extras.append(new)
    extras += [new for _old, new in append_lines if new]
    present = {CP.norm(item) for item in CP.validate_page.copy_candidates(text)}
    for line in extras:
        line = line.strip()
        if not line or CP.norm(line) in present or line in text:
            continue
        if not text.endswith("\n"):
            text += "\n"
        text += "\n" + line + "\n"
        present.add(CP.norm(line))
    return text


def _pairs(old, new):
    if isinstance(old, str) and isinstance(new, str):
        return [(old, new)]
    if isinstance(old, list) or isinstance(new, list):
        left = old if isinstance(old, list) else ([old] if old is not None else [])
        right = new if isinstance(new, list) else ([new] if new is not None else [])
        out = []
        for index in range(max(len(left), len(right))):
            out.append((left[index] if index < len(left) else None,
                        right[index] if index < len(right) else None))
        return out
    return [(old, new)]


# ---- reading the run and A ------------------------------------------------------------------------
def _find_image_map(run_dir):
    for rel in ("image-map-upload/image-map.json", "image-map.json"):
        path = Path(run_dir) / rel
        if path.is_file():
            return rel, _read_json(path, "image map")
    raise VersionBError("image map not found (image-map-upload/image-map.json)")


def _block_info(layout, form, section):
    rows = layout.get("forms", {}).get(form) or []
    row = next((item for item in rows if str(item.get("section")) == str(section)), None)
    if row is None:
        raise VersionBError(f"section {section} is not in layout {layout.get('id')!r}")
    try:
        group, spec = ASSEMBLE._block(row.get("block"))
    except ASSEMBLE.BuildError as exc:
        raise VersionBError(str(exc))
    return row, group, spec


def _statement_section(layout, form):
    rows = layout.get("forms", {}).get(form) or []
    for row in rows:
        if str(row.get("block", "")).startswith("why-"):
            return str(row["section"])
    for row in rows:
        if str(row.get("block", "")).startswith("solution-"):
            return str(row["section"])
    return None


def _check_approval_record(record, approval_id):
    _, records, _ = _contracts()
    try:
        checked = records.check_shape("approval", record)
    except records.ContractError as exc:
        raise VersionBError(f"the picture approval is not a valid approval: {exc}") from None
    if checked.get("approval_id") != approval_id:
        raise VersionBError("the picture approval record is for another approval")
    if checked.get("status") != "approved":
        raise VersionBError(f"the picture approval is {checked.get('status')!r}, not approved")
    request = checked.get("request") or {}
    if request.get("kind") != "paid_asset_budget":
        raise VersionBError("the recorded approval is not a paid-asset budget approval")
    if (checked.get("decided_by") or {}).get("kind") != "owner":
        raise VersionBError("the picture approval was not decided by the owner")


# ---- the nine ideas -------------------------------------------------------------------------------
def _idea_b0(ctx, changes):
    manifest, layout, form = ctx["manifest"], ctx["layout"], ctx["form"]
    plan = ctx["plan"]
    hero = str(plan["sections"][0])
    statement = _statement_section(layout, form)
    if statement is None:
        raise VersionBError("idea B0 changes one statement band; this layout has no why or solution band")
    copy_patch = changes.get("copy")
    form_headline = changes.get("form_headline")
    if copy_patch is None and form_headline is None:
        raise VersionBError("idea B0 needs the second-angle words: the hero, one statement band and the form headline")
    allowed = {hero, statement}
    if copy_patch is not None:
        if not isinstance(copy_patch, dict) or not copy_patch:
            raise VersionBError("idea B0: copy is an object of {section: {block: words}}")
        for section, blocks in copy_patch.items():
            section = str(section)
            if section not in allowed:
                raise VersionBError(
                    f"idea B0 changes the words of the hero (section {hero}) and one statement band "
                    f"(section {statement}) only; section {section} is neither")
            if not isinstance(blocks, dict) or not blocks:
                raise VersionBError(f"idea B0: section {section} needs a non-empty block map")
            _row, _group, spec = _block_info(layout, form, section)
            text_blocks = [name for name, rule in spec["copy"].items() if rule["kind"] in TEXT_KINDS]
            for block, value in blocks.items():
                if block not in text_blocks:
                    raise VersionBError(
                        f"idea B0 section {section} has no words block {block!r} to reword "
                        f"(the block declares {', '.join(text_blocks) or 'no words'})")
                old = manifest.setdefault("copy", {}).get(section, {}).get(block)
                if old is None:
                    raise VersionBError(f"idea B0: section {section} has no approved {block!r} block")
                if spec["copy"][block]["kind"] == "text":
                    new = _text_value(value, f"idea B0 section {section} {block}")
                else:
                    new = _paragraphs(value, f"idea B0 section {section} {block}")
                _check_approved(new, ctx["approved"], f"idea B0 section {section} {block}")
                manifest["copy"][section][block] = new
                ctx["replacements"].extend(_pairs(old, new))
    if form_headline is not None:
        new = _text_value(form_headline, "idea B0 form headline")
        _check_approved(new, ctx["approved"], "idea B0 form headline")
        parts = manifest.setdefault("parts", {})
        closing = parts.setdefault("closing", {})
        if not isinstance(closing, dict):
            raise VersionBError("the copy manifest's closing part is not an object")
        old = closing.get("headline")
        closing["headline"] = new
        ctx["replacements"].extend([(old, new)] if isinstance(old, str) else [(None, new)])


def _idea_b1(ctx, changes):
    layout, form = ctx["layout"], ctx["form"]
    hero = str(ctx["plan"]["sections"][0])
    row, _group, spec = _block_info(layout, form, hero)
    current = row.get("block")
    new_block = changes.get("hero_block")
    if new_block is None:
        new_block = next((block for block in HERO_BLOCKS if block != current), None)
    if not isinstance(new_block, str) or new_block not in HERO_BLOCKS:
        raise VersionBError(f"idea B1: hero_block must be one of {', '.join(HERO_BLOCKS)}")
    if new_block == current:
        raise VersionBError("idea B1 needs a different hero section from the library")
    new_spec = ASSEMBLE.GROUPS["opening"].BLOCKS.get(new_block)
    if new_spec is None:
        raise VersionBError(f"idea B1: the library has no hero section {new_block!r}")
    if set(new_spec["copy"]) != set(spec["copy"]):
        raise VersionBError(f"idea B1: {new_block} takes other words than {current}; the words must stay the same")
    if set(new_spec["pictures"]) != set(spec["pictures"]):
        raise VersionBError(f"idea B1: {new_block} takes other pictures than {current}; the picture must stay the same")
    treatment = new_spec["pictures"]["photo"]["treatment"]
    ground = row.get("ground") if row.get("ground") in new_spec["grounds"] else new_spec["grounds"][0]
    row["block"], row["treatment"], row["ground"] = new_block, treatment, ground


def _idea_b2(ctx, changes, merged):
    manifest, layout, form = ctx["manifest"], ctx["layout"], ctx["form"]
    approval = changes.get("picture_approval_id", merged.get("picture_approval_id"))
    if not isinstance(approval, str) or not approval.strip():
        raise VersionBError(
            "idea B2 makes one paid picture, which needs the recorded approval (picture_approval_id)")
    approval = _check_id(approval.strip(), "picture_approval_id")
    if merged.get("allow_paid") is False:
        raise VersionBError("idea B2 orders a paid picture only with --allow-paid and its recorded approval")
    record = changes.get("picture_approval") or merged.get("picture_approval")
    if record is not None:
        _check_approval_record(record, approval)
    hero = str(ctx["plan"]["sections"][0])
    _row, _group, spec = _block_info(layout, form, hero)
    slot = "photo" if "photo" in spec["pictures"] else next(iter(spec["pictures"]))
    current = (manifest.get("pictures") or {}).get(hero, {}).get(slot)
    current_id = current[0] if isinstance(current, list) and current else current
    if not isinstance(current_id, str) or not current_id:
        raise VersionBError(f"idea B2: version A has no hero picture in slot {slot!r} to change")

    pic = ctx["map"]
    entry = changes.get("picture_entry")
    pic_id = changes.get("picture")
    added = None
    if entry is not None:
        if not isinstance(entry, dict):
            raise VersionBError("idea B2: picture_entry is an image-map entry object")
        entry = copy.deepcopy(entry)
        if not isinstance(entry.get("id"), str) or not entry["id"].strip():
            raise VersionBError("idea B2: picture_entry needs an id")
        entry["id"] = entry["id"].strip()
        if pic_id is not None and pic_id != entry["id"]:
            raise VersionBError("idea B2: picture and picture_entry name different pictures")
        pic_id = entry["id"]
        known = {str(e.get("id")) for e in (pic.get("images") or []) + (pic.get("brand_assets") or [])
                 if isinstance(e, dict) and e.get("id")}
        if pic_id not in known:
            pic.setdefault("images", []).append(entry)
            added = pic_id
    elif pic_id is not None:
        pic_id = _check_id(pic_id, "picture") if isinstance(pic_id, str) else pic_id
    else:
        candidates = [str(e["id"]) for e in (pic.get("images") or [])
                      if isinstance(e, dict) and e.get("id") and str(e["id"]) != current_id]
        if not candidates:
            raise VersionBError("idea B2 needs a second approved picture in the image map, or picture_entry")
        pic_id = candidates[0]
    if not isinstance(pic_id, str) or not pic_id:
        raise VersionBError("idea B2 needs a hero picture id")
    if pic_id == current_id:
        raise VersionBError("idea B2 needs a hero picture different from version A's")
    known = {str(e.get("id")) for e in (pic.get("images") or []) + (pic.get("brand_assets") or [])
             if isinstance(e, dict) and e.get("id")}
    if pic_id not in known:
        raise VersionBError(f"picture {pic_id!r} is not in the run's image map")
    manifest.setdefault("pictures", {}).setdefault(hero, {})[slot] = pic_id
    ctx["paid_approval"] = approval
    ctx["new_picture"] = pic_id
    ctx["new_map_id"] = added


def _idea_b3(ctx, changes):
    manifest, layout, form = ctx["manifest"], ctx["layout"], ctx["form"]
    hero = str(ctx["plan"]["sections"][0])
    claim = changes.get("claim")
    other = changes.get("opening_claim")
    if claim is not None and other is not None and claim != other:
        raise VersionBError("idea B3: claim and opening_claim name different words")
    claim = claim if claim is not None else other
    if claim is None:
        raise VersionBError("idea B3 needs the opening claim: the second claim the copy stage wrote")
    claim = _text_value(claim, "idea B3 opening claim")
    _check_approved(claim, ctx["approved"], "idea B3 opening claim")
    _row, _group, spec = _block_info(layout, form, hero)
    if "headline" not in spec["copy"] or spec["copy"]["headline"]["kind"] != "text":
        raise VersionBError(f"idea B3: the hero section {hero} has no opening claim (headline) block")
    blocks = manifest.setdefault("copy", {}).setdefault(hero, {})
    old = blocks.get("headline")
    if old is None:
        raise VersionBError(f"idea B3: section {hero} has no approved headline to reword")
    if CP.norm(old) == CP.norm(claim):
        raise VersionBError("idea B3 needs a second opening claim, not the one version A already shows")
    blocks["headline"] = claim
    ctx["replacements"].extend([(old, claim)])


def _idea_b4(ctx, changes):
    manifest, plan = ctx["manifest"], ctx["plan"]
    labels = {}
    raw_map = changes.get("button_labels")
    if raw_map is not None:
        if not isinstance(raw_map, dict) or not raw_map:
            raise VersionBError("idea B4: button_labels is an object of {section: approved label}")
        for section, label in raw_map.items():
            labels[str(section)] = _text_value(label, f"idea B4 button label for section {section}")
    raw_one = changes.get("button_label")
    if raw_one is not None:
        raw_one = _text_value(raw_one, "idea B4 button label")
        for button in plan.get("buttons") or []:
            labels.setdefault(str(button["section"]), raw_one)
    if not labels:
        raise VersionBError("idea B4 needs a second approved button label")
    buttons = plan.get("buttons") or []
    if not buttons:
        raise VersionBError("idea B4: the conversion plan has no buttons to reword")
    sections = {str(button["section"]) for button in buttons}
    for section in labels:
        if section not in sections:
            raise VersionBError(f"idea B4 changes button words; section {section} has no button in the plan")
    ctas = manifest.get("ctas")
    if not isinstance(ctas, list):
        raise VersionBError("idea B4: the copy manifest carries no ctas inventory")
    changed = False
    for button in buttons:
        section = str(button["section"])
        if section not in labels:
            continue
        new = labels[section]
        _check_approved(new, ctx["approved"], f"idea B4 button label for section {section}")
        old = button.get("label")
        if not isinstance(old, str) or not old:
            raise VersionBError(f"idea B4: the plan button in section {section} has no label to change")
        if CP.norm(old) == CP.norm(new):
            raise VersionBError(f"idea B4: section {section} already uses the button label {old!r}")
        button["label"] = new
        ctx["replacements"].extend([(old, new)])
        for entry in ctas:
            if isinstance(entry, dict) and str(entry.get("section")) == section:
                entry_old = entry.get("label")
                entry["label"] = new
                if isinstance(entry_old, str) and entry_old and entry_old != old:
                    ctx["replacements"].extend([(entry_old, new)])
        changed = True
    if not changed:
        raise VersionBError("idea B4 changes nothing")


def _all_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _all_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _all_strings(item)


def _idea_b5(ctx, changes, run_dir):
    plan, manifest = ctx["plan"], ctx["manifest"]
    if plan.get("offer_strip"):
        elsewhere = {CP.norm(item) for item in _all_strings({"copy": manifest.get("copy"),
                                                             "parts": manifest.get("parts")})}
        for line in (plan["offer_strip"].get("lines") or []):
            if isinstance(line, str) and line.strip() and CP.norm(line) not in elsewhere:
                ctx["replacements"].append((line, None))
        plan["offer_strip"] = None
        return
    raw = changes.get("offer_lines")
    if raw is None:
        try:
            units, _warnings, _errors = CP.validate_copy_structure.parse_manuscript(
                _read_text(Path(run_dir) / "copy" / "internal-manuscript.md", "copy/internal-manuscript.md"))
            lines = CP.default_offer_lines(units, manifest.get("offer_name"), plan["sections"][0],
                                           ctx["approved"])
        except Exception as exc:
            raise VersionBError(f"idea B5 needs approved offer strip words: {exc}") from None
    else:
        if isinstance(raw, str):
            lines = [raw]
        elif isinstance(raw, list) and raw and all(isinstance(item, str) and item.strip() for item in raw):
            lines = list(raw)
        else:
            raise VersionBError("idea B5: offer_lines is one approved sentence or a list of them")
    lines = [item.strip() for item in lines]
    _check_approved(lines, ctx["approved"], "idea B5 offer strip")
    plan["offer_strip"] = {"after_section": plan["sections"][0], "lines": lines}
    ctx["append_lines"].extend((None, line) for line in lines)


def _idea_b6(ctx, changes):
    plan = ctx["plan"]
    if plan.get("sticky_button"):
        plan["sticky_button"] = None
        return
    buttons = plan.get("buttons") or []
    if not buttons:
        raise VersionBError("idea B6 needs a button label to keep on screen")
    kind, temperature = str(plan.get("page_kind") or ""), str(plan.get("temperature") or "cold")
    rule = ((CP.RULES.get("additions", {}).get(kind, {}) or {}).get(temperature, {}) or {}).get("sticky_button") or {}
    appears = rule.get("appears") or "after_first_screen"
    plan["sticky_button"] = {"appears": appears, "label": buttons[0]["label"]}


def _idea_b7(ctx, changes, a_inputs, direction):
    layout = ctx["layout"]
    requested = changes.get("layout")
    layouts = RECIPES.load()["layouts"]
    if requested is not None:
        if not isinstance(requested, str):
            raise VersionBError("idea B7: layout is one of the ten layout ids")
        chosen = next((entry for entry in layouts if entry["id"] == requested), None)
        if chosen is None:
            raise VersionBError(f"idea B7: layout {requested!r} is not one of the ten")
        if chosen["id"] == layout["id"]:
            raise VersionBError("idea B7 needs a different layout from the ten")
        ctx["layout_candidates"] = [chosen]
        ctx["layout_explicit"] = True
        return
    candidates = []
    try:
        chosen, _why = RECIPES.choose(a_inputs["brand"], a_inputs["merged"], direction, last_layout=layout["id"])
    except ValueError:
        chosen = None
    if chosen and chosen["id"] != layout["id"]:
        candidates.append(chosen)
    for entry in layouts:
        if entry["id"] != layout["id"] and all(seen["id"] != entry["id"] for seen in candidates):
            candidates.append(entry)
    if not candidates:
        raise VersionBError("idea B7: there is no other layout of the ten")
    ctx["layout_candidates"] = candidates
    ctx["layout_explicit"] = False


def _ids_in(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def _pick_image(map_data, used, slot, section):
    """An approved picture of this run for a slot a different layout needs."""
    images = [entry for entry in (map_data.get("images") or [])
              if isinstance(entry, dict) and entry.get("id")]
    if not images:
        return None

    def rank(entry):
        return (0 if str(entry["id"]) not in used else 1,
                0 if str(entry.get("slot") or "") == slot else 1,
                0 if str(entry.get("section") or "") == section else 1)
    return str(min(images, key=rank)["id"])


def _adapt_layout_pictures(manifest, map_data, layout, form):
    """Keep the pictures a new layout declares; fill a needed slot from the run's approved pictures."""
    pictures = manifest.setdefault("pictures", {})
    used = {item for slots in pictures.values() if isinstance(slots, dict)
            for value in slots.values() for item in _ids_in(value)}
    for row in (layout.get("forms") or {}).get(form) or []:
        section = str(row["section"])
        _group, spec = ASSEMBLE._block(row.get("block"))
        declared = spec.get("pictures") or {}
        existing = pictures.get(section) if isinstance(pictures.get(section), dict) else {}
        kept = {name: value for name, value in existing.items() if name in declared}
        for name, rule in declared.items():
            needed = rule.get("required") or rule.get("treatment") == row.get("treatment")
            if name in kept:
                continue
            if not needed:
                continue
            chosen = _pick_image(map_data, used, name, section)
            if chosen is None:
                raise VersionBError(
                    f"section {section} ({row.get('block')}) needs an approved picture in slot {name!r}; "
                    "the image map holds none")
            kept[name] = chosen
            used.add(chosen)
        if kept:
            pictures[section] = kept
        else:
            pictures.pop(section, None)
    return manifest


def _idea_b8(ctx, changes):
    plan = ctx["plan"]
    if not changes.get("proof_allowed"):
        raise VersionBError("idea B8 places a proof strip only when real proof exists and the launch allows it")
    proof = changes.get("proof")
    if not isinstance(proof, dict):
        raise VersionBError("idea B8 needs a supplied proof record")
    rendered = TRUST.render_trust_block(proof)
    if rendered.get("state") != "present":
        raise VersionBError("idea B8 needs real, substantiated proof; the supplied record holds none")
    kept = {kind: [copy.deepcopy(item) for item in (proof.get(kind) or [])
                   if isinstance(item, dict) and item.get("source_ref")]
            for kind in ("testimonials", "credentials", "counts")}
    if not any(kept.values()):
        raise VersionBError("idea B8 needs real proof with a source_ref for each item")
    after = changes.get("after_section") or CP.RULES["proof_strip"]["after_section"]
    after = str(after)
    sections = [str(item) for item in plan.get("sections") or []]
    if after not in sections:
        raise VersionBError(f"idea B8: the proof strip place {after!r} is not a section of this page")
    wanted = {"after_section": after, "proof": kept}
    if plan.get("proof_strip") == wanted:
        raise VersionBError("idea B8 changes nothing: the page already carries this proof strip in this place")
    plan["proof_strip"] = wanted
    plan["proof_strip_reason"] = "supplied proof, asked for by the launch"


# ---- the part map and the diff gate ---------------------------------------------------------------
def _flatten(prefix, value):
    if isinstance(value, dict):
        for key in sorted(value):
            yield from _flatten(prefix + ":" + str(key), value[key])
    else:
        yield prefix, value


def page_parts(manifest, plan, map_data, layout, form):
    """Every part of one page build, keyed by its place, as canonical text for comparison."""
    parts = {}

    def put(key, value):
        parts[key] = _canonical(value)

    for section, blocks in sorted((manifest.get("copy") or {}).items(), key=lambda item: str(item[0])):
        if isinstance(blocks, dict):
            for block, value in sorted(blocks.items()):
                put(f"copy:{section}:{block}", value)
    for section, slots in sorted((manifest.get("pictures") or {}).items(), key=lambda item: str(item[0])):
        if isinstance(slots, dict):
            for slot, value in sorted(slots.items()):
                put(f"pictures:{section}:{slot}", value)
    for key, value in _flatten("parts", manifest.get("parts") or {}):
        put(key, value)
    for index, entry in enumerate(manifest.get("ctas") or []):
        if isinstance(entry, dict):
            put(f"cta:{index}:{entry.get('section')}", entry)
    for key in ("title", "offer_name", "copy_version", "cta_destination"):
        if key in manifest:
            put(f"manifest:{key}", manifest[key])
    for key in sorted(plan):
        if key == "buttons":
            continue
        put(f"plan:{key}", plan[key])
    for index, button in enumerate(plan.get("buttons") or []):
        put(f"plan:button:{index}:{button.get('section')}", button)
    put("layout:id", layout.get("id"))
    for row in (layout.get("forms") or {}).get(form) or []:
        section = str(row.get("section"))
        for field in ("block", "treatment", "ground"):
            put(f"layout:{section}:{field}", row.get(field))
    seen = set()
    for entry in (map_data.get("images") or []) + (map_data.get("brand_assets") or []):
        if isinstance(entry, dict) and entry.get("id") and str(entry["id"]) not in seen:
            seen.add(str(entry["id"]))
            put(f"image_map:{entry['id']}", entry)
    return parts


def _changed_keys(a_parts, b_parts):
    missing = object()
    keys = sorted(set(a_parts) | set(b_parts))
    return [key for key in keys if a_parts.get(key, missing) != b_parts.get(key, missing)]


def _key_allowed(idea, key, ctx):
    if idea == "B0":
        hero = str(ctx["plan"]["sections"][0])
        statement = _statement_section(ctx["layout"], ctx["form"])
        for section in (hero, statement):
            if section is None:
                continue
            _row, _group, spec = _block_info(ctx["layout"], ctx["form"], section)
            for block, rule in spec["copy"].items():
                if rule["kind"] in TEXT_KINDS and key == f"copy:{section}:{block}":
                    return True
        return key == "parts:closing:headline"
    if idea == "B1":
        hero = str(ctx["plan"]["sections"][0])
        return key in (f"layout:{hero}:block", f"layout:{hero}:treatment", f"layout:{hero}:ground")
    if idea == "B2":
        hero = str(ctx["plan"]["sections"][0])
        if key.startswith(f"pictures:{hero}:"):
            return True
        return ctx.get("new_map_id") is not None and key == f"image_map:{ctx['new_map_id']}"
    if idea == "B3":
        return key == f"copy:{ctx['plan']['sections'][0]}:headline"
    if idea == "B4":
        return key.startswith("plan:button:") or key.startswith("cta:")
    if idea == "B5":
        return key == "plan:offer_strip"
    if idea == "B6":
        return key == "plan:sticky_button"
    if idea == "B7":
        return key.startswith(("layout:", "pictures:"))
    if idea == "B8":
        return key in ("plan:proof_strip", "plan:proof_strip_reason")
    return False


def _unchanged_labels(changed):
    words = any(key.startswith(("copy:", "cta:", "plan:button:")) or key == "parts:closing:headline"
                for key in changed)
    layout = any(key.startswith("layout:") for key in changed)
    pictures = any(key.startswith(("pictures:", "image_map:")) for key in changed)
    form = any(key in ("plan:action", "plan:form") for key in changed)
    labels = ["the look"]
    if not words:
        labels.append("the words")
    if not layout:
        labels.append("the layout")
    if not form:
        labels.append("the form")
    if not pictures:
        labels.append("every picture")
    return labels


# ---- writing and the offer gate -------------------------------------------------------------------
def _write_all(root, files):
    root = Path(root)
    written, temps = [], []
    try:
        for rel, content in files.items():
            if rel.startswith("/") or rel.startswith("~") or ".." in Path(rel).parts:
                raise VersionBError(f"{rel!r} is not a path inside the run folder")
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(target.name + ".tmp-d15")
            temp.write_text(content, encoding="utf-8")
            temps.append((temp, target))
        for temp, target in temps:
            os.replace(temp, target)
            written.append(target.relative_to(root).as_posix())
    finally:
        for temp, _target in temps:
            if temp.exists():
                temp.unlink()
    return written


def _stage_run(run_dir, stage, intake, map_rel, manifest, plan, map_data, public_text):
    run_dir, stage = Path(run_dir), Path(stage)
    for name in ("copy", "launch", "font-action-plan"):
        source = run_dir / name
        if source.is_dir():
            shutil.copytree(source, stage / name)
    if map_rel.startswith("image-map-upload/"):
        source = run_dir / "image-map-upload"
        if source.is_dir():
            shutil.copytree(source, stage / "image-map-upload")
    shutil.copy2(run_dir / "intake.json", stage / "intake.json")
    for key in ("brand_file", "answers_file"):
        ref = intake.get(key)
        if isinstance(ref, str) and ref and not Path(ref).is_absolute():
            source = run_dir / ref
            if source.is_file() and not (stage / ref).exists():
                (stage / ref).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, stage / ref)
            elif source.is_dir() and not (stage / ref).exists():
                shutil.copytree(source, stage / ref)
    ad_match = intake.get("ad_match")
    if isinstance(ad_match, str) and ad_match and not Path(ad_match).is_absolute():
        source = run_dir / ad_match
        if source.is_file() and not (stage / ad_match).exists():
            (stage / ad_match).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, stage / ad_match)
    (stage / "copy").mkdir(parents=True, exist_ok=True)
    (stage / "copy" / "copy-manifest.json").write_text(_json_text(manifest), encoding="utf-8")
    (stage / "copy" / "public-copy.md").write_text(public_text, encoding="utf-8")
    (stage / CP.PLAN_FILE).write_text(_json_text(plan), encoding="utf-8")
    map_path = stage / map_rel
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(_json_text(map_data), encoding="utf-8")


def _measure_reasons(label, measured):
    if not isinstance(measured, dict):
        return [f"{label} has no measured design check report"]
    reasons = []
    if measured.get("passed") is not True:
        reasons.append(f"{label} did not pass the measured design checks")
    failures = measured.get("failures")
    if failures:
        reasons.append(f"{label} measured checks failed: " + "; ".join(str(item) for item in list(failures)[:3]))
    if measured.get("not_measured"):
        reasons.append(f"{label} was not measured: {measured['not_measured']}")
    return reasons


def _look_reasons(label, look, records):
    if not isinstance(look, dict):
        return [f"{label} has no look receipt"]
    status = look.get("status")
    if status != "passed":
        return [f"{label} look is {status!r}, not passed"]
    reasons = []
    if any(key in look for key in ("round", "average")):
        fields = ("status", "round", "average", "failing_lines", "automatic_fails", "file", "sha256")
        try:
            checked = records.check_shape("look_receipt", {key: look.get(key) for key in fields})
        except records.ContractError as exc:
            return [f"{label} look receipt is not valid: {exc}"]
        if checked["status"] != "passed":
            reasons.append(f"{label} look is {checked['status']!r}, not passed")
        if checked["failing_lines"]:
            reasons.append(f"{label} look still fails: " + "; ".join(checked["failing_lines"][:3]))
        if checked["automatic_fails"]:
            reasons.append(f"{label} look has automatic fails: " + "; ".join(checked["automatic_fails"][:3]))
        return reasons
    failing = look.get("failing_lines")
    if failing:
        reasons.append(f"{label} look still fails: " + "; ".join(str(item) for item in list(failing)[:3]))
    automatic = look.get("automatic_fails")
    if automatic:
        reasons.append(f"{label} look has automatic fails: " + "; ".join(str(item) for item in list(automatic)[:3]))
    average = look.get("average")
    averages = look.get("averages")
    if average is not None:
        if isinstance(average, bool) or not isinstance(average, (int, float)) or average < 8.5:
            reasons.append(f"{label} look average {average!r} is under 8.5")
    elif isinstance(averages, dict) and averages:
        counted = look.get("counted") or list(averages)
        values = []
        for key in counted:
            value = averages.get(str(key), averages.get(key))
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                reasons.append(f"{label} look average {key!r} is not a number")
            else:
                values.append(float(value))
        if not values or any(value < 8.5 for value in values):
            reasons.append(f"{label} look averages {averages!r} are under 8.5")
    else:
        reasons.append(f"{label} look result carries no average")
    return reasons


def offer_gate(a_checks=None, b_checks=None):
    """Whether the pair may be offered: both versions pass the same measured checks and the same look."""
    _, records, _ = _contracts()
    reasons = []
    for label, checks in (("version A", a_checks), ("version B", b_checks)):
        if not isinstance(checks, dict):
            reasons.append(f"{label} has no check results")
            continue
        reasons += _measure_reasons(label, checks.get("measured"))
        reasons += _look_reasons(label, checks.get("look"), records)
    return {"offered": not reasons, "reasons": reasons}


def check_record(record):
    """The version_b_record itself, or VersionBError naming what is missing or wrong."""
    _, records, _ = _contracts()
    if not isinstance(record, dict):
        raise VersionBError("a Version B record is an object")
    missing = [field for field in ("idea", "reason", "number_to_move", "unchanged", "file", "sha256")
               if field not in record]
    if missing:
        raise VersionBError("the Version B record is missing: " + ", ".join(missing))
    if record["idea"] not in IDEA_ORDER:
        raise VersionBError(f"the Version B record names idea {record['idea']!r}, not one of {', '.join(IDEA_ORDER)}")
    _one_sentence(record["reason"])
    _check_id(record["number_to_move"], "number_to_move")
    if not isinstance(record["unchanged"], list) or not record["unchanged"]:
        raise VersionBError("the Version B record needs a non-empty list of what is unchanged")
    try:
        return records.check_shape("version_b_record", record)
    except records.ContractError as exc:
        raise VersionBError(f"the Version B record is refused: {exc}") from None


# ---- the builder ----------------------------------------------------------------------------------
def build_version_b(run_dir, request=None):
    """Build Version B from one run folder and one request. Returns the result; raises VersionBError."""
    run_dir = Path(run_dir)
    if not run_dir.is_dir():
        raise VersionBError(f"run folder not found: {run_dir}")
    merged, idea_source = _merge_request(run_dir, request)
    idea = _one_idea(idea_source)
    changes = _changes_of(merged, idea)
    if merged.get("design_system") is not None and str(merged.get("design_system")) != "2":
        raise VersionBError("design system 1: the Version B builder runs only for design system 2")
    reason = _one_sentence(merged.get("reason"))
    if "number_to_move" not in merged or merged.get("number_to_move") is None:
        raise VersionBError("the Version B request needs the one number to move (number_to_move)")
    number_to_move = _check_id(merged.get("number_to_move"), "number_to_move")

    intake = _read_json(run_dir / "intake.json", "intake.json")
    try:
        ASSEMBLE._design_system_2(intake)
    except ASSEMBLE.BuildError as exc:
        raise VersionBError(str(exc))

    a_manifest = _read_json(run_dir / "copy" / "copy-manifest.json", "copy manifest")
    a_plan = _read_json(run_dir / CP.PLAN_FILE, "conversion plan")
    map_rel, a_map = _find_image_map(run_dir)
    a_public = _read_text(run_dir / "copy" / "public-copy.md", "copy/public-copy.md")
    approved = _approved_set(run_dir, merged)

    try:
        a_inputs = ASSEMBLE._load_inputs(run_dir)
        direction, _why = ASSEMBLE.art_direction.choose(a_inputs["brand"], a_inputs["merged"])
        record_path = run_dir / "responsive-html" / "design-record.json"
        a_layout_arg = None
        if record_path.is_file():
            try:
                doc = _read_json(record_path, "design record")
                if isinstance(doc.get("layout"), str):
                    a_layout_arg = doc["layout"]
            except VersionBError:
                a_layout_arg = None
        if a_layout_arg is None:
            a_layout, _why_layout = RECIPES.choose(a_inputs["brand"], a_inputs["merged"], direction,
                                                   a_inputs["merged"].get("last_layout"))
        else:
            a_layout = next((entry for entry in RECIPES.load()["layouts"] if entry["id"] == a_layout_arg), None)
            if a_layout is None:
                raise VersionBError(f"the design record names layout {a_layout_arg!r}, not one of the ten")
        a_built = ASSEMBLE.assemble(run_dir, layout=a_layout)
    except (ASSEMBLE.BuildError, ValueError) as exc:
        raise VersionBError(f"version A cannot be built: {exc}")
    a_layout = copy.deepcopy(a_built["layout"])
    direction = a_built["direction"]
    form = a_plan.get("copy_version") or (a_layout.get("forms") and next(iter(a_layout["forms"]), None))
    if not isinstance(form, str) or form not in (a_layout.get("forms") or {}):
        raise VersionBError(f"the layout {a_layout.get('id')!r} has no copy form {form!r}")

    ctx = {
        "manifest": copy.deepcopy(a_manifest), "plan": copy.deepcopy(a_plan),
        "map": copy.deepcopy(a_map), "layout": copy.deepcopy(a_layout), "form": form,
        "approved": approved, "replacements": [], "append_lines": [],
        "paid_approval": None, "new_picture": None, "new_map_id": None,
    }
    if idea == "B0":
        _idea_b0(ctx, changes)
    elif idea == "B1":
        _idea_b1(ctx, changes)
    elif idea == "B2":
        _idea_b2(ctx, changes, merged)
    elif idea == "B3":
        _idea_b3(ctx, changes)
    elif idea == "B4":
        _idea_b4(ctx, changes)
    elif idea == "B5":
        _idea_b5(ctx, changes, run_dir)
    elif idea == "B6":
        _idea_b6(ctx, changes)
    elif idea == "B7":
        _idea_b7(ctx, changes, a_inputs, direction)
    elif idea == "B8":
        _idea_b8(ctx, changes)

    b_manifest, b_plan, b_map, b_layout = ctx["manifest"], ctx["plan"], ctx["map"], ctx["layout"]
    b_public = _apply_public_changes(a_public, ctx["replacements"], ctx["append_lines"])
    form = str(b_plan.get("copy_version") or form)

    temp = tempfile.TemporaryDirectory(prefix="ufa-version-b-")
    try:
        stage = Path(temp.name)
        _stage_run(run_dir, stage, intake, map_rel, b_manifest, b_plan, b_map, b_public)
        candidates = ctx.get("layout_candidates") or [b_layout]
        b_built, chosen_layout, last_error = None, None, None
        for candidate in candidates:
            try:
                candidate_manifest = b_manifest
                if idea == "B7":
                    candidate_manifest = _adapt_layout_pictures(copy.deepcopy(b_manifest), b_map, candidate, form)
                    (stage / "copy" / "copy-manifest.json").write_text(_json_text(candidate_manifest), encoding="utf-8")
                b_built = ASSEMBLE.assemble(stage, layout=candidate)
                chosen_layout = candidate
                b_manifest = candidate_manifest
                break
            except ASSEMBLE.BuildError as exc:
                last_error = exc
                if ctx.get("layout_explicit"):
                    break
            except VersionBError as exc:
                last_error = exc
                if ctx.get("layout_explicit"):
                    break
        if b_built is None:
            if idea == "B7":
                raise VersionBError(f"idea B7: no other layout of the ten fits this run ({last_error})")
            raise VersionBError(f"idea {idea}: the second page cannot be built: {last_error}")
        b_layout = chosen_layout
    finally:
        temp.cleanup()

    ctx["layout"] = b_layout
    a_parts = page_parts(a_manifest, a_plan, a_map, a_layout, form)
    b_parts = page_parts(b_manifest, b_plan, b_map, b_layout, form)
    changed = _changed_keys(a_parts, b_parts)
    unexpected = [key for key in changed if not _key_allowed(idea, key, ctx)]
    if unexpected:
        raise VersionBError(
            f"idea {idea} ({IDEAS[idea]['name']}) may differ only in the part it names; "
            f"comparing version A and version B also shows: {', '.join(unexpected)}")
    if not changed:
        raise VersionBError(f"idea {idea} ({IDEAS[idea]['name']}) changes nothing")
    unchanged = _unchanged_labels(changed)
    a_page = a_built["files"][PAGE]
    b_page = b_built["files"][PAGE]
    diff = {
        "schema": "skill71-version-b-diff/v1",
        "idea": idea,
        "idea_name": IDEAS[idea]["name"],
        "only_named_idea": True,
        "changed": changed,
        "unchanged": unchanged,
        "a_page_sha256": _sha256(a_page),
        "b_page_sha256": _sha256(b_page),
        "paid_picture_approval": ctx["paid_approval"],
        "new_picture": ctx["new_picture"],
    }
    body = {"idea": idea, "reason": reason, "number_to_move": number_to_move, "unchanged": unchanged}
    check_record({**body, "file": VERSION_B_FILE, "sha256": "0" * 64})
    body_text = _json_text(body)
    record = {**body, "file": VERSION_B_FILE, "sha256": _sha256(body_text)}
    check_record(record)
    checks = merged.get("checks") if isinstance(merged.get("checks"), dict) else {}
    offer = offer_gate(checks.get("a"), checks.get("b"))

    outputs = dict(b_built["files"])
    outputs["responsive-html/paste-ready.html"] = b_built["files"][PASTE]
    outputs[VERSION_B_FILE] = body_text
    outputs[DIFF_FILE] = _json_text(diff)
    outputs["copy/copy-manifest.json"] = _json_text(b_manifest)
    outputs["copy/public-copy.md"] = b_public
    outputs[CP.PLAN_FILE] = _json_text(b_plan)
    outputs[map_rel] = _json_text(b_map)
    written = _write_all(run_dir, outputs)
    return {
        "idea": idea,
        "ideas": [idea],
        "reason": reason,
        "number_to_move": number_to_move,
        "version": "B",
        "page_key": merged.get("page_key"),
        "from_revision": merged.get("from_revision"),
        "files": written,
        "html_file": PAGE,
        "paste_ready_file": "responsive-html/paste-ready.html",
        "design_record": b_built["design_record"],
        "version_b": record,
        "diff": diff,
        "diff_file": DIFF_FILE,
        "offer": offer,
        "offered": offer["offered"],
    }


build = build_version_b
