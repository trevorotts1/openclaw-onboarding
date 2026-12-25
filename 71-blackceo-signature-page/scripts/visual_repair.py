#!/usr/bin/env python3
"""The look's repair loop for design system 2 (D16).

  visual_repair.py <run_dir> [--look-only | --live] [--picture ROLE=PATH ...]
                   [--builder-session ID] [--reviewer-cmd TEMPLATE] [--runtime NAME]
                   [--paid-picture-approval ID] [--remake-cmd TEMPLATE]
                   [--reviewer-timeout SECONDS]

First removes what an earlier run recorded for the same stage (packet, sight test, result,
rounds, repair report), so an old look never counts for this run.

Runs the look at most three rounds. Round 1 looks at every line of the written standard;
after a failed round the named lines are mapped to one allowed repair each:

  swap_section_design   another section design that takes the same copy and picture slots
  move_token_step       one design token moved one step along its own scale
  recrop_picture        the picture's object-position moved one step (no new picture)
  change_ground         the section's ground role changed to its other allowed ground
  remake_picture        only with a recorded paid-picture approval; never otherwise

A repair never writes under copy/: the copy hashes are taken before and after and a
change refuses the round. After a repair only the failed lines (and the lines behind any
automatic fail) are scored again; the average still covers every line, the others with their
scores from the round before. A page that has not passed in three rounds stops:
round-3.json reads "blocked" (with the visual_check status kept as "reported_status"),
the repair report names the exact lines still failing, and the run emits one item_blocked
event for item id visual-check on every failed round (one item_closed on a pass) so
Command Center shows the look and moves the linked board card to blocked.

A reviewer that stopped before its first score, a misread sight-test word included, is followed
once in that round by a second reviewer in a session of its own, on a new packet with a new word.
There is one try for each packet, and a second stop ends the look.

A reviewer that fails after it wrote visual-check-1 is followed once by a fresh reviewer in a
session of its own that finishes only the missing visual-check-2 on the same packet; visual-check-1
stays byte for byte what the first session wrote.

A reader whose reasons alone are refused (too short, or naming no place on the page) is asked for
those reasons once more, with why. Its marks stand: a receipt that moved one is put back.

The reviewer is a different session: an OpenClaw reviewer session, or a claude-nine
reviewer subagent (its model routed through 9Router). Both get the same packet, take the
same sight test first, and write the same Review Receipt v2 files through
scripts/write_review.py. A reviewer command is chosen from --reviewer-cmd,
SKILL71_REVIEWER_CMD, or the runtime template (--runtime / SKILL71_RUNTIME, else
claude-nine when a Claude Code session is set, else openclaw).

Design system 1 runs print "not applicable" and exit 0 without changing anything else.
Exit codes: 0 the look passed; 1 did not pass (blocked, refused, no sight, no reviewer),
2 usage error, or an earlier run's records could not be removed.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openclaw_worker  # noqa: E402
import stage_gate  # noqa: E402
import visual_check  # noqa: E402
import write_review  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parents[1]
MAX_ROUNDS = 3
LOOK_ITEM_ID = "visual-check"
REPORT_SCHEMA = "skill71-repair-report/v1"
LOOK_STAGES = ("responsive-html", "ghl-install-test")

# The only repairs a failed look may map to (spec D16).
SWAP_DESIGN = "swap_section_design"
MOVE_TOKEN = "move_token_step"
RECROP = "recrop_picture"
CHANGE_GROUND = "change_ground"
REMAKE = "remake_picture"
ALLOWED_REPAIRS = (SWAP_DESIGN, MOVE_TOKEN, RECROP, CHANGE_GROUND, REMAKE)

# One repair for every line of references/visual-standard.json.
LINE_REPAIRS = {
    "first_impression": SWAP_DESIGN,
    "type": MOVE_TOKEN,
    "spacing_alignment": MOVE_TOKEN,
    "colour_contrast": CHANGE_GROUND,
    "pictures": RECROP,
    "depth_layering": SWAP_DESIGN,
    "variety_one_family": SWAP_DESIGN,
    "phone_design": MOVE_TOKEN,
    "polish": MOVE_TOKEN,
    "not_a_template": SWAP_DESIGN,
    "promise_in_five_seconds": SWAP_DESIGN,
    "first_button": MOVE_TOKEN,
    "path_down": SWAP_DESIGN,
    "offer_clear": SWAP_DESIGN,
    "doubts_answered": MOVE_TOKEN,
    "form_short_safe": MOVE_TOKEN,
    "ad_match": SWAP_DESIGN,
    "one_action": SWAP_DESIGN,
}
# One repair for every automatic fail of the written standard.
AUTO_FAIL_REPAIRS = {
    "unreadable_text": CHANGE_GROUND,
    "face_under_words": RECROP,
    "broken_or_empty_picture": REMAKE,
    "no_button_first_phone_screen": SWAP_DESIGN,
    "sideways_scroll": MOVE_TOKEN,
    "private_labels_showing": SWAP_DESIGN,
    "garbled_word": REMAKE,
}
# The standard line a failed automatic check makes us score again.
AUTO_LINE_FALLBACK = {
    "unreadable_text": "colour_contrast",
    "face_under_words": "pictures",
    "broken_or_empty_picture": "pictures",
    "no_button_first_phone_screen": "first_button",
    "sideways_scroll": "phone_design",
    "private_labels_showing": "polish",
    "garbled_word": "polish",
}
LINE_TOKEN_TARGET = {
    "type": "--sl-text-lead",
    "spacing_alignment": "--sl-space-4",
    "phone_design": "--sl-text-body",
    "polish": "--sl-space-4",
    "first_button": "--sl-text-lead",
    "doubts_answered": "--sl-space-3",
    "form_short_safe": "--sl-space-3",
    "sideways_scroll": "--sl-space-4",
}
TYPE_STEPS = ("small", "body", "lead", "subheading", "heading", "opening", "display", "numeral")
REPAIR_PRIORITY = {SWAP_DESIGN: 0, CHANGE_GROUND: 1, MOVE_TOKEN: 2, RECROP: 3, REMAKE: 4}
PAID_APPROVAL_KINDS = ("paid_asset_budget", "paid_picture", "picture")
PAID_APPROVAL_ACTIONS = ("picture.make", "picture.remake")
PICTURE_POSITIONS = ("50% 35%", "50% 65%", "40% 50%", "60% 50%", "50% 50%")
PAGE_FILES = ("responsive-html/index.html", "responsive-html/page.txt",
              "responsive-html/paste-ready.html", "final-mockups/mockup.html")
_SECTION_RE = re.compile(r"\bsections?\s+([0-9]+[a-z]?)\b", re.I)
_START_PLACES = ("hero", "first screen", "first phone screen", "first desktop screen",
                 "top of the page", "header", "masthead", "logo bar", "first button")
_END_PLACES = ("footer", "bottom of the page", "foot of the page", "closing band",
               "closing panel", "checkout panel", "registration strip")
_FORM_PLACES = ("open form", "form popup", "form heading", "form button")
_REVIEWER_BRIEF_SENTINEL = "__SKILL71_BRIEF_TEXT__"


class RepairRefused(Exception):
    """A named reason a repair cannot be applied; nothing is written."""


class RepairBlocked(RepairRefused):
    """A repair that needs a recorded owner approval that is not there."""


# ---- small helpers ---------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_full():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def design_system(run_dir):
    intake = load_json(Path(run_dir) / "intake.json", {}) or {}
    value = intake.get("design_system") if isinstance(intake, dict) else None
    if value in (2, "2"):
        return 2
    return 1 if value in (None, 1, "1", "") else value


def packet_folder(run_dir, stage):
    return Path(run_dir) / "private" / "visual-check" / stage


def copy_hashes(run_dir):
    """Every file under copy/, by relative path and hash (the public copy is the first)."""
    root = Path(run_dir) / "copy"
    found = {}
    if root.is_dir():
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            found[str(path.relative_to(run_dir))] = sha256_file(path)
    return found


def public_copy_sha(run_dir):
    path = Path(run_dir) / "copy" / "public-copy.md"
    return sha256_file(path) if path.is_file() else None


def scope_of_role(role):
    """The shared design folder beside this skill (onboarding or the 999 tree)."""
    for base in [SKILL_ROOT.parent, *SKILL_ROOT.parents]:
        cand = Path(base) / "shared-utils" / "signature_launch" / "design"
        if (cand / "assemble.py").is_file():
            return cand
    return None


def shared_design_file(*parts):
    root = scope_of_role("design")
    if root is None:
        raise RepairRefused("the shared design folder (shared-utils/signature_launch/design) is not beside this skill")
    return root.joinpath(*parts)


def page_files(run_dir):
    return [Path(run_dir) / rel for rel in PAGE_FILES if (Path(run_dir) / rel).is_file()]


def rewrite_page_files(run_dir, replacer, *, required=True):
    """Run `replacer(text)` on every page file; returns (changed files, total changed)."""
    changed = []
    for path in page_files(run_dir):
        text = path.read_text(encoding="utf-8")
        new = replacer(text, path)
        if new is not None and new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(str(path.relative_to(run_dir)))
    if required and "responsive-html/index.html" not in changed:
        return changed, False
    return changed, bool(changed)


# ---- the defect -> repair mapping ------------------------------------------------------------
def repair_for(defect_id):
    """The one allowed repair a named defect maps to, or None for a name we do not know."""
    if defect_id in LINE_REPAIRS:
        return LINE_REPAIRS[defect_id]
    return AUTO_FAIL_REPAIRS.get(defect_id)


def _standard_line_ids():
    path = visual_check.STANDARD
    doc = load_json(path, {}) or {}
    return [x["id"] for x in doc.get("lines", []) if isinstance(x, dict) and x.get("id")]


def failed_line_ids(result):
    """The lines to score again after this failed look (failed criteria plus the lines
    behind any automatic fail). None means no narrower set: score every line."""
    wanted = []
    for item in result.get("failing_lines") or []:
        name = item.get("line") if isinstance(item, dict) else item
        if isinstance(name, str) and name not in wanted:
            wanted.append(name)
    for item in result.get("automatic_fails") or []:
        fail = item.get("fail") if isinstance(item, dict) else item
        line = AUTO_LINE_FALLBACK.get(fail)
        if line and line not in wanted:
            wanted.append(line)
    known = _standard_line_ids()
    wanted = [x for x in wanted if not known or x in known]
    return wanted or None


def failing_line_texts(result):
    """The exact failing lines and automatic fails, as plain strings for the report/events."""
    out = []
    for item in result.get("failing_lines") or []:
        if isinstance(item, str):
            out.append(item)
            continue
        if not isinstance(item, dict):
            continue
        name = item.get("line") or "line"
        score = item.get("score")
        reason = str(item.get("reason") or "").strip()
        text = f"{name} is {score:g}" if isinstance(score, (int, float)) and not isinstance(score, bool) else str(name)
        out.append(f"{text}: {reason}" if reason else text)
    for item in result.get("automatic_fails") or []:
        fail = item.get("fail") if isinstance(item, dict) else item
        if fail:
            out.append(f"automatic fail: {fail}")
    if not out:
        for reason in result.get("reasons") or []:
            if isinstance(reason, str) and reason.strip():
                out.append(" ".join(reason.split())[:300])
    return out[:24]


# ---- layout and blocks -----------------------------------------------------------------------
def layout_context(run_dir):
    """The run's chosen layout entry and its rows for the copy form, or None pieces."""
    run_dir = Path(run_dir)
    record = load_json(run_dir / "responsive-html" / "design-record.json", None) \
        or load_json(run_dir / "design-record.json", None) or {}
    layout_id = record.get("layout") if isinstance(record, dict) else None
    plan = load_json(run_dir / "conversion-plan.json", {}) or {}
    intake = load_json(run_dir / "intake.json", {}) or {}
    form = plan.get("copy_version") or intake.get("copy_version")
    try:
        doc = load_json(shared_design_file("recipes", "layouts.json"), {}) or {}
    except RepairRefused:
        return {"layout": None, "rows": [], "form": form, "layout_id": layout_id}
    layout = next((one for one in doc.get("layouts", []) if one.get("id") == layout_id), None)
    if layout is None and doc.get("layouts"):
        layout = doc["layouts"][0]
    rows = ((layout or {}).get("forms") or {}).get(form) or []
    return {"layout": layout, "rows": rows, "form": form,
            "layout_id": (layout or {}).get("id") or layout_id}


def block_specs():
    """{block id: spec} and the fixed id order from blocks/BLOCK-IDS.json + blocks files."""
    try:
        root = shared_design_file("blocks")
    except RepairRefused:
        return {}, []
    ids_doc = load_json(root / "BLOCK-IDS.json", {}) or {}
    order = [row.get("id") for row in ids_doc.get("blocks", []) if isinstance(row, dict) and row.get("id")]
    specs = {}
    for group in ("opening", "story", "offer", "close"):
        doc = load_json(root / group / "blocks.json", {}) or {}
        for entry in doc.get("blocks", []):
            if isinstance(entry, dict) and entry.get("id"):
                specs[entry["id"]] = entry
    return specs, order


def _match_section(raw, rows):
    wanted = str(raw).strip().upper()
    for row in rows:
        if str(row.get("section", "")).upper() == wanted:
            return row.get("section")
    digits = re.match(r"\d+", wanted)
    if digits:
        for row in rows:
            candidate = re.match(r"\d+", str(row.get("section", "")))
            if candidate and candidate.group(0) == digits.group(0):
                return row.get("section")
    return None


def section_from_text(text, rows):
    """The layout section a failing line's reason names, or None."""
    rows = rows or []
    text = visual_check.place_words(str(text or ""))
    match = _SECTION_RE.search(text)
    if match and rows:
        found = _match_section(match.group(1), rows)
        if found is not None:
            return found
    if rows:
        for place in _START_PLACES + _FORM_PLACES:
            if visual_check.place_words(place) in text:
                return rows[0].get("section")
        for place in _END_PLACES:
            if visual_check.place_words(place) in text:
                footer = next((r for r in rows if r.get("block") == "footer"), None)
                return (footer or rows[-1]).get("section")
    return None


def plan_repairs(result, run_dir, used_blocks=None):
    """Map every named defect of a failed look to one allowed repair intent."""
    ctx = layout_context(run_dir)
    rows = ctx["rows"]
    intents = []
    defects = []
    for item in result.get("failing_lines") or []:
        if isinstance(item, dict):
            defects.append({"kind": "line", "id": item.get("line"), "reason": item.get("reason"),
                            "score": item.get("score")})
        elif isinstance(item, str):
            defects.append({"kind": "line", "id": item, "reason": "", "score": None})
    for item in result.get("automatic_fails") or []:
        fail = item.get("fail") if isinstance(item, dict) else item
        if fail:
            defects.append({"kind": "auto", "id": fail, "reason": "", "score": None})
    if not defects:
        defects.append({"kind": "general", "id": "general",
                        "reason": "; ".join(str(x) for x in (result.get("reasons") or [])), "score": None})
    for defect in defects:
        kind = repair_for(defect["id"]) if defect["id"] != "general" else MOVE_TOKEN
        if kind not in ALLOWED_REPAIRS:
            continue
        section = section_from_text(defect.get("reason"), rows)
        if section is None and rows and kind in (SWAP_DESIGN, CHANGE_GROUND):
            section = rows[0].get("section")
        key = (kind, section)
        found = next((x for x in intents if (x["repair"], x["section"]) == key), None)
        if found is None:
            found = {"repair": kind, "section": section, "defects": [], "reasons": [],
                     "token": LINE_TOKEN_TARGET.get(defect["id"]) if kind == MOVE_TOKEN else None}
            intents.append(found)
        found["defects"].append(defect["id"])
        if defect.get("reason"):
            found["reasons"].append(str(defect["reason"]))
    intents.sort(key=lambda x: REPAIR_PRIORITY.get(x["repair"], 99))
    return intents


# ---- the five repairs ------------------------------------------------------------------------
def _choose_swap(rows, index, used_blocks):
    specs, order = block_specs()
    current = rows[index]
    current_id = current.get("block")
    current_spec = specs.get(current_id) or {}
    ids_doc = load_json(shared_design_file("blocks", "BLOCK-IDS.json"), {}) or {}
    roles = {row.get("id"): row.get("role") for row in ids_doc.get("blocks", []) if isinstance(row, dict)}
    same_role = roles.get(current_id)
    current_copy = set((current_spec.get("copy") or {}).keys())
    current_pics = set((current_spec.get("pictures") or {}).keys())
    tried = set((used_blocks or {}).get(str(current.get("section")), ()))
    for candidate in order:
        if candidate == current_id or candidate in tried:
            continue
        spec = specs.get(candidate)
        if spec is None or roles.get(candidate) != same_role:
            continue
        if set((spec.get("copy") or {}).keys()) != current_copy:
            continue
        if set((spec.get("pictures") or {}).keys()) != current_pics:
            continue
        grounds = spec.get("grounds") or []
        ground = current.get("ground")
        if grounds and ground not in grounds:
            ground = grounds[0]
        treatments = {rule.get("treatment") for rule in (spec.get("pictures") or {}).values()
                      if isinstance(rule, dict) and rule.get("treatment")}
        if len(treatments) == 0:
            treatment = None
        elif len(treatments) == 1:
            treatment = next(iter(treatments))
        else:
            treatment = current.get("treatment") if current.get("treatment") in treatments else sorted(treatments)[0]
        return {"block": candidate, "treatment": treatment, "ground": ground}
    return None


def _assembler_module():
    path = shared_design_file("assemble.py")
    import importlib.util
    spec = importlib.util.spec_from_file_location("skill71_visual_repair_assembler", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def apply_swap(run_dir, section, used_blocks):
    ctx = layout_context(run_dir)
    rows, layout, form = ctx["rows"], ctx["layout"], ctx["form"]
    if not rows or not layout or not form:
        raise RepairRefused("swap_section_design: the run's layout or copy form could not be read")
    index = next((i for i, row in enumerate(rows) if str(row.get("section")) == str(section)), None)
    if index is None:
        raise RepairRefused(f"swap_section_design: section {section!r} is not in the layout")
    choice = _choose_swap(rows, index, used_blocks)
    if choice is None:
        raise RepairRefused(f"swap_section_design: no other section design fits section {section}")
    modified = copy.deepcopy(layout)
    row = modified["forms"][form][index]
    row.update(choice)
    assembler = _assembler_module()
    try:
        built = assembler.assemble(run_dir, layout=modified)
        written = assembler.write(run_dir, built)
    except Exception as exc:
        raise RepairRefused(f"swap_section_design: the page could not be rebuilt: {exc}")
    used_blocks = used_blocks if used_blocks is not None else {}
    used_blocks.setdefault(str(section), set()).update((rows[index].get("block"), choice["block"]))
    return {"section": section, "from": rows[index].get("block"), "to": choice["block"],
            "ground": choice["ground"], "files": [str(Path(p).relative_to(run_dir)) for p in written]}


def _rewrite_section_tag(text, section, attr, value=None, toggle=None):
    pattern = re.compile(r"(<section\b[^>]*\bdata-section=\"%s\"[^>]*>)" % re.escape(str(section)), re.I)
    match = pattern.search(text)
    if not match:
        return None
    tag = match.group(1)
    attr_re = re.compile(r"\b%s=\"([^\"]*)\"" % re.escape(attr), re.I)
    found = attr_re.search(tag)
    if found:
        old = found.group(1)
        new = toggle(old) if toggle else value
        new_tag = tag[:found.start()] + f'{attr}="{new}"' + tag[found.end():]
    elif value is not None:
        new_tag = tag[:-1].rstrip() + f' {attr}="{value}">'
    else:
        return None
    return text[:match.start(1)] + new_tag + text[match.end(1):]


def apply_change_ground(run_dir, section):
    ctx = layout_context(run_dir)
    rows = ctx["rows"]
    row = next((r for r in rows if str(r.get("section")) == str(section)), None)
    specs, _order = block_specs()
    html_path = Path(run_dir) / "responsive-html" / "index.html"
    try:
        html = html_path.read_text(encoding="utf-8")
    except OSError:
        html = ""
    found = re.search(r'<section\b[^>]*\bdata-section="%s"[^>]*\bdata-ground="([^"]*)"' % re.escape(str(section)),
                      html, re.I)
    current_ground = found.group(1) if found else (row.get("ground") if row else None)
    allowed = (specs.get(row.get("block")) or {}).get("grounds") or [] if row else []
    others = [g for g in allowed if g != current_ground]
    if allowed and not others:
        raise RepairRefused(f"change_ground: section {section}'s design stands on one ground only")
    if others:
        new_ground = others[0]
    else:
        new_ground = "ground_dark" if current_ground == "ground_light" else "ground_light"

    def replacer(text, _path):
        return _rewrite_section_tag(text, section, "data-ground", value=new_ground)

    changed, ok = rewrite_page_files(run_dir, replacer)
    if not ok:
        raise RepairRefused(f"change_ground: section {section} carries no data-ground to change")
    try:
        html = html_path.read_text(encoding="utf-8")
    except OSError:
        html = ""
    m = re.search(r'<section\b[^>]*\bdata-section="%s"[^>]*\bdata-ground="([^"]*)"' % re.escape(str(section)),
                  html, re.I)
    actual = m.group(1) if m else new_ground
    return {"section": section, "from": current_ground, "to": actual, "files": changed}


def _token_step(text, token):
    """(target token, old value, new value) moved one step along its own scale."""
    if token.startswith("--sl-text-"):
        names = [f"--sl-text-{step}" for step in TYPE_STEPS]
        decls = {}
        for name in names:
            m = re.search(re.escape(name) + r"\s*:\s*([^;]+);", text)
            if m:
                decls[name] = m.group(1).strip()
        if not decls:
            return None
        target = token if token in decls else next(iter(decls))
        ordered = [n for n in names if n in decls]
    else:
        number_match = re.match(r"--sl-space-(\d+)$", token)
        decls = {}
        for m in re.finditer(r"(--sl-space-(\d+))\s*:\s*([^;]+);", text):
            decls[m.group(1)] = m.group(3).strip()
        if not decls:
            return None
        target = token if token in decls else next(iter(sorted(decls, key=lambda n: int(n.rsplit("-", 1)[1]))))
        if target not in decls:
            target = next(iter(sorted(decls, key=lambda n: int(n.rsplit("-", 1)[1]))))
        ordered = sorted(decls, key=lambda n: int(n.rsplit("-", 1)[1]))
    if not ordered:
        return None
    old = decls[target]
    pos = ordered.index(target) if target in ordered else 0
    candidates = ordered[pos + 1:] + list(reversed(ordered[:pos]))
    for candidate in candidates:
        value = decls[candidate]
        if value and value != old:
            return target, old, value
    return None


def apply_move_token(run_dir, token):
    token = token or "--sl-space-4"
    first = Path(run_dir) / "responsive-html" / "index.html"
    try:
        sample = first.read_text(encoding="utf-8") if first.is_file() else ""
    except OSError:
        sample = ""
    if not sample:
        for path in page_files(run_dir):
            sample = path.read_text(encoding="utf-8")
            first = path
            break
    if not sample:
        raise RepairRefused("move_token_step: there is no built page to move a token on")
    step = _token_step(sample, token)
    if step is None:
        # try the other family if the named token is absent from the page's scale
        alt = "--sl-space-4" if token.startswith("--sl-text-") else "--sl-text-lead"
        step = _token_step(sample, alt)
    if step is None:
        raise RepairRefused(f"move_token_step: no token scale to move ({token})")
    target, old, new = step

    def replacer(text, _path):
        pattern = re.compile(r"(" + re.escape(target) + r"\s*:\s*)([^;]+)(;)")
        return pattern.sub(lambda m: m.group(1) + new + m.group(3), text, count=1)

    changed, ok = rewrite_page_files(run_dir, replacer)
    if not ok:
        raise RepairRefused(f"move_token_step: {target} is not declared in the built page")
    return {"token": target, "from": old, "to": new, "files": changed}


def resolve_picture_slot(run_dir, section):
    """The picture slot (image map id) for a section, from the image map or the page."""
    map_doc = load_json(Path(run_dir) / "image-map-upload" / "image-map.json", None) \
        or load_json(Path(run_dir) / "image-map.json", None)
    if isinstance(map_doc, dict):
        entries = map_doc.get("images") or map_doc.get("entries") or []
        for entry in entries:
            if isinstance(entry, dict) and section is not None and str(entry.get("section")) == str(section):
                slot = entry.get("id") or entry.get("slot_id") or entry.get("slot")
                if slot:
                    return str(slot)
    html_path = Path(run_dir) / "responsive-html" / "index.html"
    try:
        html = html_path.read_text(encoding="utf-8")
    except OSError:
        return None
    if section is not None:
        block = re.search(r"(<section\b[^>]*\bdata-section=\"%s\"[^>]*>.*?</section>)" % re.escape(str(section)),
                          html, re.I | re.S)
        if block:
            found = re.search(r'data-image-slot="([^"]+)"', block.group(1))
            if found:
                return found.group(1)
    found = re.search(r'data-image-slot="([^"]+)"', html)
    return found.group(1) if found else None


def _set_object_position(tag, position):
    style = re.search(r'(\bstyle=")([^"]*)(")', tag, re.I)
    declaration = f"object-position: {position}"
    if style:
        existing = style.group(2).strip().rstrip(";")
        new_style = (existing + "; " if existing else "") + declaration
        return tag[:style.start()] + style.group(1) + new_style + style.group(3) + tag[style.end():]
    stripped = tag.rstrip()
    return stripped[:-1].rstrip() + f' style="{declaration};">'


def apply_recrop(run_dir, section):
    slot = resolve_picture_slot(run_dir, section)
    if not slot:
        raise RepairRefused("recrop_picture: there is no picture slot to re-crop")
    tag_pattern = re.compile(r'<img\b[^>]*\bdata-image-slot="%s"[^>]*>' % re.escape(slot), re.I)
    html_path = Path(run_dir) / "responsive-html" / "index.html"
    try:
        html = html_path.read_text(encoding="utf-8")
    except OSError:
        raise RepairRefused("recrop_picture: there is no built page")
    found = tag_pattern.search(html)
    if not found:
        raise RepairRefused(f"recrop_picture: no picture slot {slot} on the page")
    current = re.search(r"object-position:\s*([^;\"]+)", found.group(0), re.I)
    current_pos = current.group(1).strip() if current else None
    position = PICTURE_POSITIONS[0]
    if current_pos in PICTURE_POSITIONS:
        position = PICTURE_POSITIONS[(PICTURE_POSITIONS.index(current_pos) + 1) % len(PICTURE_POSITIONS)]

    def replacer(text, _path):
        return tag_pattern.sub(lambda m: _set_object_position(m.group(0), position), text, count=1)

    changed, ok = rewrite_page_files(run_dir, replacer)
    if not ok:
        raise RepairRefused(f"recrop_picture: picture slot {slot} could not be changed")
    return {"slot": slot, "section": section, "object_position": position, "files": changed}


# ---- paid picture approval and remake --------------------------------------------------------
def _approval_records(run_dir):
    run_dir = Path(run_dir)
    found = []

    def add_doc(doc):
        if isinstance(doc, dict):
            if isinstance(doc.get("approvals"), list):
                found.extend(x for x in doc["approvals"] if isinstance(x, dict))
            else:
                found.append(doc)
        elif isinstance(doc, list):
            found.extend(x for x in doc if isinstance(x, dict))

    for directory in (run_dir / "private" / "approvals", run_dir / "private" / "receipts"):
        if directory.is_dir():
            for path in sorted(directory.glob("*.json")):
                if directory.name == "receipts" and "approval" not in path.name.lower():
                    continue
                add_doc(load_json(path))
    add_doc(load_json(run_dir / "private" / "approvals.json"))
    return found  # never intake.json: the builder writes it, so it cannot be the owner's yes


def _approval_is_current(record, approval_id, slot):
    if not isinstance(record, dict):
        return False
    if record.get("revoked"):
        return False
    marks = {str(record.get(key) or "").strip().lower() for key in ("status", "decision", "state")}
    if marks & {"revoked", "revoke", "withdrawn", "withdraw", "cancelled", "canceled"}:
        return False
    decision = None
    for key in ("status", "decision", "state"):
        if isinstance(record.get(key), str) and record[key].strip():
            decision = record[key].strip().lower()
            break
    if decision not in ("approved", "approve", "yes"):
        return False
    kind = record.get("kind")
    if str(kind or "").strip().lower() not in PAID_APPROVAL_KINDS:
        return False
    action = record.get("action")
    if action is not None and str(action).strip().lower() not in PAID_APPROVAL_ACTIONS:
        return False
    expires = False
    for key in ("expires_at", "valid_until"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            try:
                when = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError:
                return False
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when <= datetime.now(timezone.utc):
                return False
            expires = True
    if not expires:
        return False
    rid = record.get("approval_id") or record.get("id") or record.get("grant_id")
    if not rid or (approval_id and str(rid) != str(approval_id)):
        return False
    if slot:
        named = {str(record[key]) for key in ("slot", "slot_id", "object_id") if record.get(key) is not None}
        if named != {str(slot)}:  # none named, or another picture named
            return False
    return True


def recorded_paid_approval(run_dir, approval_id=None, slot=None):
    for record in _approval_records(run_dir):
        if _approval_is_current(record, approval_id, slot):
            return record
    return None


def _remake_argv(template, values):
    tokens = shlex.split(template)
    argv = []
    for tok in tokens:
        out = tok
        for key, val in values.items():
            out = out.replace("{" + key + "}", str(val))
        argv.append(out)
    return argv


def apply_remake(run_dir, section, approval_id=None, remake_cmd=None):
    if not approval_id:
        raise RepairBlocked("remake_picture: a paid picture needs the id of its recorded paid-picture approval "
                            "(--paid-picture-approval), and none was given")
    slot = resolve_picture_slot(run_dir, section)
    if not slot:
        raise RepairRefused("remake_picture: there is no picture slot to remake")
    approval = recorded_paid_approval(run_dir, approval_id, slot)
    if approval is None:
        raise RepairBlocked(
            "remake_picture: a paid picture needs a recorded paid-picture approval "
            + (f"for approval {approval_id!r} " if approval_id else "")
            + f"(none approved for slot {slot})")
    aid = approval.get("approval_id") or approval.get("id") or approval.get("grant_id") or approval_id or "recorded"
    command = remake_cmd or os.environ.get("SKILL71_PICTURE_REMAKE_CMD")
    request = {"schema": "skill71-picture-remake/v1", "slot": slot, "section": section,
               "approval_id": str(aid), "requested_at": now_full()}
    safe_slot = re.sub(r"[^A-Za-z0-9_.-]", "_", str(slot))
    record_path = Path(run_dir) / "private" / "repairs" / f"remake-picture-{safe_slot}.json"
    if not command:
        write_json(record_path, {**request, "status": "route_unavailable",
                                 "note": "no paid picture route is configured on this machine; the approved request is recorded only"})
        return {"slot": slot, "section": section, "approval_id": str(aid), "applied": False,
                "request": str(record_path.relative_to(run_dir)),
                "note": "provider action stays switched off: no paid picture route is configured"}
    argv = _remake_argv(command, {"slot": slot, "run_dir": str(run_dir), "approval_id": str(aid), "section": section})
    try:
        proc = subprocess.run(argv, cwd=str(run_dir), text=True, capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RepairRefused(f"remake_picture: the paid picture route could not start ({type(exc).__name__}: {exc})")
    if proc.returncode != 0:
        raise RepairRefused(f"remake_picture: the paid picture route exited {proc.returncode}: "
                            f"{(proc.stdout or proc.stderr or '').strip()[:200]}")
    write_json(record_path, {**request, "status": "requested", "exit_code": proc.returncode})
    return {"slot": slot, "section": section, "approval_id": str(aid), "applied": True,
            "request": str(record_path.relative_to(run_dir))}


# ---- applying a round's repairs ---------------------------------------------------------------
def apply_repairs(run_dir, intents, *, approval_id=None, remake_cmd=None, used_blocks=None):
    """Apply each planned repair once, then prove copy/ has not changed."""
    before = copy_hashes(run_dir)
    records = []
    used_blocks = used_blocks if used_blocks is not None else {}
    for intent in sorted(intents, key=lambda x: REPAIR_PRIORITY.get(x["repair"], 99)):
        kind = intent["repair"]
        section = intent.get("section")
        entry = {"repair": kind, "section": section, "defects": list(intent.get("defects") or []),
                 "applied": False, "detail": None, "error": None}
        try:
            if kind == SWAP_DESIGN:
                entry["detail"] = apply_swap(run_dir, section, used_blocks)
                entry["applied"] = True
            elif kind == CHANGE_GROUND:
                entry["detail"] = apply_change_ground(run_dir, section)
                entry["applied"] = True
            elif kind == MOVE_TOKEN:
                entry["detail"] = apply_move_token(run_dir, intent.get("token"))
                entry["applied"] = True
            elif kind == RECROP:
                entry["detail"] = apply_recrop(run_dir, section)
                entry["applied"] = True
            elif kind == REMAKE:
                detail = apply_remake(run_dir, section, approval_id, remake_cmd)
                entry["detail"] = detail
                entry["applied"] = bool(detail.get("applied"))
            else:
                raise RepairRefused(f"repair {kind!r} is not one of the allowed repairs")
        except RepairBlocked as exc:
            entry["error"] = str(exc)
            entry["blocked"] = True
        except RepairRefused as exc:
            entry["error"] = str(exc)
        except Exception as exc:  # a broken repair never becomes a pass
            entry["error"] = f"{type(exc).__name__}: {exc}"
        records.append(entry)
    after = copy_hashes(run_dir)
    if after != before:
        raise RepairRefused("a repair changed a file under copy/; the copy hash must stay equal before and after")
    return records, before, after


# ---- the reviewer session ---------------------------------------------------------------------
def reviewer_session_id(stage, round_no, builder_session, template="", second=False):
    """The session of one reviewer start: a readable name, or a new random UUID where the command
    asks for {session_uuid} (claude takes nothing else, and refuses a UUID it has used before)."""
    if "{session_uuid}" in template:
        session = str(uuid.uuid4())
        while session == str(builder_session).strip().lower():
            session = str(uuid.uuid4())
        return session
    base = f"skill71-look-{stage}-r{round_no}" + ("-second" if second else "")
    if builder_session and base.strip() == str(builder_session).strip():
        return base + "-reviewer"
    return base


def reviewer_template(args):
    if args.reviewer_cmd:
        return args.reviewer_cmd
    if os.environ.get("SKILL71_REVIEWER_CMD"):
        return os.environ["SKILL71_REVIEWER_CMD"]
    runtime = args.runtime or os.environ.get("SKILL71_RUNTIME")
    if runtime is None:
        runtime = "claude-nine" if (os.environ.get("CLAUDE_CODE_SESSION_ID")
                                    or os.environ.get("CLAUDE_SESSION_ID")) else "openclaw"
    if runtime == "openclaw":
        return openclaw_worker.command("{session}")
    if runtime in ("claude-nine", "claude-code"):
        return "claude --print --session-id {session_uuid} {brief_text}"
    return None


def reviewer_argv(template, values):
    argv = []
    for token in shlex.split(template):
        if token == "{brief_text}":
            argv.append(values["brief_text"])
            continue
        out = token
        for key, val in values.items():
            if key == "brief_text":
                continue
            out = out.replace("{" + key + "}", str(val))
        if "{brief_text}" in out:
            out = out.replace("{brief_text}", values["brief_text"])
        argv.append(out)
    return argv


def build_brief(run_dir, stage, round_no, packet, flag, follow_up=False, new_session=False, notes=None,
                finish_second=False):
    folder = packet_folder(run_dir, stage)
    steps = packet.get("steps") or []
    if finish_second and len(steps) >= 6:
        steps = [*steps[:4], steps[4].replace("visual-check-1", "visual-check-2"), steps[-1]]
    if notes:
        steps = [*(steps[:3] if new_session else []),
                 "These reasons were refused. Your scores, verdict, automatic failures and defects stand: "
                 + json.dumps(notes, ensure_ascii=False),
                 f"Write each of these receipts (private/reviews/{stage}/) again with scripts/write_review.py, with the same values and a new "
                 "reason for each line named here. A reason has 40 characters or more and names a place: 'section 4', 'part 2' or one of: "
                 + ", ".join(packet["standard"]["places"]) + "."]
    lines = [
        f"# Skill 71 look, round {round_no} of {MAX_ROUNDS} ({stage})",
        "",
        "You are the independent reviewer: a different session from the builder.",
        "Never edit the page, its copy, its pictures or any other run file; write only the review receipts your steps name.",
        "Send no message to anyone.",
        "The sight test comes first: read the word on sight_test.picture and run the sight-test command before scoring anything.",
        "",
        f"<run_dir> is {Path(run_dir).resolve()}. The packet is {(folder / 'packet.json').resolve()}, and every path in it "
        f"is inside <run_dir>. Start each script by its full path, in {Path(__file__).resolve().parent}.",
        "",
        "Follow the packet steps:",
    ]
    lines += [f"{n}. {step}" for n, step in enumerate(steps, 1)]
    if notes:
        lines += ["", "Then run the verify command. You are finished."]
    elif finish_second:
        lines += ["", "visual-check-1 is another session's: do not open it and leave it exactly as it is. "
                      "Write only the missing visual-check-2."]
    elif new_session:
        lines += ["", "visual-check-1 and visual-check-2 are another session's: leave them as they are."]
    if follow_up:
        lines += ["", "The verify command asked for a third look: write visual-check-3 with scripts/write_review.py "
                      "against the same packet, then run the verify command once more."]
    elif not notes:
        lines += ["", "After visual-check-2 and the verify command: if it asks for a third look, write visual-check-3 "
                      "with scripts/write_review.py and run verify once more. Otherwise you are finished."]
    text = "\n".join(lines) + "\n"
    path = folder / (f"reviewer-brief-round-{round_no}{'-third' if follow_up else ''}"
                     f"{'-second' if finish_second else ''}{'-reasons' if notes else ''}.md")
    path.write_text(text, encoding="utf-8")
    return path, text


def spawn_reviewer(template, values, run_dir, timeout):
    argv = reviewer_argv(template, values)
    env = os.environ.copy()
    for name in write_review.SESSION_ENV_VARS:
        env.pop(name, None)
    env["OPENCLAW_SESSION_ID"] = values["session"]
    env["SKILL71_REVIEWER_SESSION"] = values["session"]
    env["SKILL71_REVIEWER_ROUND"] = str(values["round"])
    env["SKILL71_REVIEWER_TASK"] = values.get("task", "look")  # "reasons": only the refused reasons of result.json
    try:
        proc = subprocess.run(argv, cwd=str(run_dir), env=env, text=True, capture_output=True, timeout=timeout)
        return {"exit": proc.returncode, "stdout": proc.stdout or "", "stderr": proc.stderr or "", "argv": argv}
    except subprocess.TimeoutExpired:
        return {"exit": None, "stdout": "", "stderr": f"reviewer timed out after {timeout}s", "argv": argv, "timed_out": True}
    except OSError as exc:
        return {"exit": None, "stdout": "", "stderr": f"reviewer could not start: {exc}", "argv": argv}


# ---- events to Command Center -----------------------------------------------------------------
def emit_look_event(run_dir, stage, event_type, failures=None, artifact_hash=None):
    """One item event for the look; look-only is not a stage in the frozen event schema."""
    if stage not in LOOK_STAGES:
        return False
    event = {"event_type": event_type, "stage": stage, "item_id": LOOK_ITEM_ID}
    if event_type == "item_closed":
        event["closed_at"] = now_iso()
        if artifact_hash:
            event["artifact_hash"] = artifact_hash
    else:
        event["failures"] = list(failures or [])[:24]
        event["blocked_at"] = now_iso()
    try:
        stage_gate.emit_event(Path(run_dir), event)
    except Exception as exc:
        print(f"WARN: the look event could not be emitted ({exc}); the look continues", file=sys.stderr)
        return False
    return True


# ---- packets and verify -----------------------------------------------------------------------
def clear_earlier_run(run_dir, stage):
    """Remove every record an earlier run left for this stage; readers take the last round they find."""
    for folder in (packet_folder(run_dir, stage), Path(run_dir) / "private" / "repairs" / stage):
        for path in sorted(folder.glob("*.json")):
            path.unlink()


def _save_round_files(folder):
    saved = {}
    if folder.is_dir():
        for path in sorted(folder.glob("round-*.json")):
            saved[path.name] = path.read_bytes()
    return saved


def _restore_round_files(folder, saved):
    if not saved:
        return
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in saved.items():
        (folder / name).write_bytes(data)


def make_packet(run_dir, stage, flags, args, restrict_lines):
    folder = packet_folder(run_dir, stage)
    saved = _save_round_files(folder)
    argv = ["packet", str(run_dir), *flags]
    if args.look_only:
        for picture in args.picture:
            argv += ["--picture", picture]
    if args.builder_session:
        argv += ["--builder-session", args.builder_session]
    code = visual_check.main([str(a) for a in argv])
    _restore_round_files(folder, saved)
    if code != 0:
        return None
    packet_path = folder / "packet.json"
    packet = load_json(packet_path)
    if not isinstance(packet, dict):
        return None
    if restrict_lines:
        allowed = list(packet.get("lines_to_score") or [])
        wanted = [line for line in restrict_lines if line in allowed]
        if wanted and wanted != allowed:
            packet["lines_to_score"] = wanted
            write_json(packet_path, packet)
    return packet


def run_verify(run_dir, flags):
    code = visual_check.main(["verify", str(run_dir), *flags])
    folder = packet_folder(run_dir, "ghl-install-test" if "--live" in flags else
                           "look-only" if "--look-only" in flags else "responsive-html")
    result = load_json(folder / "result.json")
    if not isinstance(result, dict):
        result = {"status": "refused", "reasons": [f"visual_check.py verify exited {code} and wrote no result"],
                  "failing_lines": [], "automatic_fails": []}
    result = dict(result)
    result["verify_exit"] = code
    return result, code


def written_looks(run_dir, stage, packet_sha):
    """{look number: path} of the receipts written for this packet."""
    run_dir = Path(run_dir)
    packet_rel = (packet_folder(run_dir, stage) / "packet.json").relative_to(run_dir).as_posix()
    found = {}
    for path in (run_dir / "private" / "reviews" / stage).glob("visual-check-*.review.json"):
        receipt = load_json(path)
        if (isinstance(receipt, dict) and receipt.get("artifact") == packet_rel
                and receipt.get("artifact_sha256") == packet_sha):
            number = path.name[len("visual-check-"):].split(".", 1)[0]
            if number.isdigit():
                found[int(number)] = path
    return found


def stopped_before_a_score(run_dir, stage, spawn, result):
    """True when this packet's reviewer ended with no score written; a score that was given stands."""
    if spawn.get("exit") == 0 and result.get("status") != "no_sight":
        return False
    packet_sha = sha256_file(packet_folder(run_dir, stage) / "packet.json")
    return not written_looks(run_dir, stage, packet_sha)


def marks(receipt):
    """What a reader decided, without its reasons."""
    receipt = receipt or {}
    return (receipt.get("verdict"), receipt.get("automatic_failures"), len(receipt.get("specific_defects") or []),
            {line: entry.get("score") for line, entry in (receipt.get("criteria") or {}).items()})


def reasons_once_more(run_dir, stage, result, ask):
    """Let the reader write its refused reasons again; every receipt that differs in more than that is put back."""
    kept = {path: path.read_bytes() for path in (Path(run_dir) / "private" / "reviews" / stage).glob("visual-check-*.review.json")}
    ask(result["notes_to_write_again"])
    for path, before in kept.items():
        if path.name.removesuffix(".review.json") not in result["notes_to_write_again"] or marks(load_json(path)) != marks(json.loads(before)):
            path.write_bytes(before)


def write_report(run_dir, stage, report):
    path = Path(run_dir) / "private" / "repairs" / stage / "report.json"
    write_json(path, report)
    return path


def _round_summary(round_no, result, lines_scored, repairs=None):
    summary = {"round": round_no, "status": result.get("status"),
               "lines_scored": lines_scored, "failing_lines": failing_line_texts(result)}
    if repairs is not None:
        summary["repairs"] = repairs
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="The look's repair loop for Skill 71 design system 2 (D16).")
    parser.add_argument("run_dir", type=Path)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--look-only", action="store_true")
    which.add_argument("--live", action="store_true")
    parser.add_argument("--picture", action="append", default=[], metavar="ROLE=PATH")
    parser.add_argument("--builder-session")
    parser.add_argument("--reviewer-cmd")
    parser.add_argument("--runtime", choices=("openclaw", "claude-nine", "claude-code"))
    parser.add_argument("--paid-picture-approval")
    parser.add_argument("--remake-cmd")
    parser.add_argument("--reviewer-timeout", type=int, default=900)
    args = parser.parse_args(argv)
    run_dir = args.run_dir.resolve()
    if not run_dir.is_dir():
        print(f"ERROR: run_dir does not exist: {args.run_dir}")
        return 2
    if args.look_only:
        stage, flags = "look-only", ["--look-only"]
    elif args.live:
        stage, flags = "ghl-install-test", ["--live"]
    else:
        stage, flags = "responsive-html", []
    try:
        clear_earlier_run(run_dir, stage)
    except OSError as exc:  # not exit 1: a caller would read the old records as this run's
        print(f"ERROR: an earlier run's look could not be removed: {exc}")
        return 2
    try:
        if design_system(run_dir) != 2:
            print("not applicable: this run does not use design system 2")
            return 0
    except Exception as exc:
        print(f"FAIL: {exc}")
        return 1

    copy_before = copy_hashes(run_dir)
    public_before = public_copy_sha(run_dir)
    report = {"schema": REPORT_SCHEMA, "stage": stage, "status": "running", "rounds": [],
              "failing_lines": [], "public_copy_sha256_before": public_before,
              "public_copy_sha256_after": public_before, "copy_unchanged": True,
              "copy_files_before": copy_before, "copy_files_after": copy_before,
              "stopped_after_round": 0}
    prior_lines = None
    used_blocks = {}
    no_reviewer = "no reviewer command is configured for this runtime"
    try:
        template = reviewer_template(args)
    except openclaw_worker.TooOld as exc:
        template, no_reviewer = None, str(exc)
    for round_no in range(1, MAX_ROUNDS + 1):
        packet = make_packet(run_dir, stage, flags, args, prior_lines)
        if packet is None:
            report.update(status="refused", failing_lines=["the look packet could not be made"],
                          stopped_after_round=round_no - 1)
            report["public_copy_sha256_after"] = public_copy_sha(run_dir)
            report["copy_files_after"] = copy_hashes(run_dir)
            report["copy_unchanged"] = report["copy_files_after"] == copy_before
            write_report(run_dir, stage, report)
            return 1
        builder = str(packet.get("builder_session") or "")
        if template is None:
            report.update(status="refused", failing_lines=[no_reviewer],
                          stopped_after_round=round_no - 1)
            write_report(run_dir, stage, report)
            print(f"FAIL: {no_reviewer} (or set SKILL71_REVIEWER_CMD or pass --reviewer-cmd)")
            return 1
        sessions = []  # one for every start of this round, in order
        for second in (False, True):
            finish_second, first_look = False, None
            if second:  # once a round, and never on the packet the first one was given
                packet_sha = sha256_file(packet_folder(run_dir, stage) / "packet.json")
                written = written_looks(run_dir, stage, packet_sha)
                if stopped_before_a_score(run_dir, stage, spawn, result):
                    fresh = make_packet(run_dir, stage, flags, args, prior_lines)
                    if fresh is None:
                        break
                    packet = fresh
                elif 1 in written and 2 not in written:
                    # The model died in the second look: a fresh reviewer writes only visual-check-2 on the
                    # same packet, and visual-check-1 stays byte for byte what the first session wrote.
                    finish_second, first_look = True, (written[1], written[1].read_bytes())
                else:
                    break
            session = reviewer_session_id(stage, round_no, builder, template, second)
            sessions.append(session)
            brief_path, brief_text = build_brief(run_dir, stage, round_no, packet, " ".join(flags),
                                                 finish_second=finish_second)
            values = {"brief": str(brief_path), "brief_text": brief_text, "stage": stage,
                      "round": round_no, "session": session, "session_uuid": session, "run_dir": str(run_dir),
                      "packet": str(packet_folder(run_dir, stage) / "packet.json")}
            spawn = spawn_reviewer(template, values, run_dir, args.reviewer_timeout)
            print(f"REVIEWER round {round_no}: exit {spawn.get('exit')} (session {session})")
            if spawn.get("exit") not in (0,):
                if spawn.get("stderr"):
                    print(spawn["stderr"].strip()[:500])
            if first_look:
                first_look[0].parent.mkdir(parents=True, exist_ok=True)
                first_look[0].write_bytes(first_look[1])
            result, verify_code = run_verify(run_dir, flags)

        def for_reasons(notes):
            session = reviewer_session_id(stage, round_no, builder, template, second=len(sessions) > 1)
            path, text = build_brief(run_dir, stage, round_no, packet, " ".join(flags), new_session=session != sessions[-1], notes=notes)
            sessions.append(session)
            asked = spawn_reviewer(template, {**values, "brief": str(path), "brief_text": text, "task": "reasons",
                                              "session": session, "session_uuid": session}, run_dir, args.reviewer_timeout)
            print(f"REASONS round {round_no}: asked once more for {', '.join(notes)}: exit {asked.get('exit')}")

        if result.get("notes_to_write_again"):
            reasons_once_more(run_dir, stage, result, for_reasons)
            result, verify_code = run_verify(run_dir, flags)
        if result.get("status") == "third_look_needed":
            session = reviewer_session_id(stage, round_no, builder, template, second=len(sessions) > 1)
            follow_path, follow_text = build_brief(run_dir, stage, round_no, packet, " ".join(flags), follow_up=True,
                                                   new_session=session != sessions[-1])
            sessions.append(session)
            values.update({"brief": str(follow_path), "brief_text": follow_text,
                           "session": session, "session_uuid": session})
            keep_first = written[1].read_bytes() if 1 in written else None
            spawn_reviewer(template, values, run_dir, args.reviewer_timeout)
            if keep_first is not None:
                written[1].write_bytes(keep_first)
            result, verify_code = run_verify(run_dir, flags)
            if set(result.get("notes_to_write_again") or {}) == {"visual-check-3"}:
                reasons_once_more(run_dir, stage, result, for_reasons)
                result, verify_code = run_verify(run_dir, flags)
        packet = load_json(packet_folder(run_dir, stage) / "packet.json", packet) or packet
        lines_scored = list(packet.get("lines_to_score") or [])
        round_doc = dict(result)
        round_doc.update({"round": round_no, "lines_scored": lines_scored,
                          "repair_attempts_before": round_no - 1, "reviewer_sessions": sessions})
        status = result.get("status")
        if round_no == MAX_ROUNDS and status == "failed":
            round_doc["reported_status"] = "failed"
            round_doc["status"] = "blocked"
            status = "blocked"
        round_path = packet_folder(run_dir, stage) / f"round-{round_no}.json"
        write_json(round_path, round_doc)
        if status == "passed":
            emit_look_event(run_dir, stage, "item_closed", artifact_hash=sha256_file(round_path))
            report["rounds"].append(_round_summary(round_no, result, lines_scored))
            report.update(status="passed", failing_lines=[], stopped_after_round=round_no)
            report["public_copy_sha256_after"] = public_copy_sha(run_dir)
            report["copy_files_after"] = copy_hashes(run_dir)
            report["copy_unchanged"] = report["copy_files_after"] == copy_before
            write_report(run_dir, stage, report)
            print(f"PASS: the look passed in round {round_no} of {MAX_ROUNDS}")
            return 0
        failures = failing_line_texts(result)
        if status in ("failed", "blocked"):
            emit_look_event(run_dir, stage, "item_blocked", failures=failures)
            if round_no == MAX_ROUNDS:
                report["rounds"].append(_round_summary(round_no, result, lines_scored))
                report.update(status="blocked", failing_lines=failures, stopped_after_round=round_no)
                report["public_copy_sha256_after"] = public_copy_sha(run_dir)
                report["copy_files_after"] = copy_hashes(run_dir)
                report["copy_unchanged"] = report["copy_files_after"] == copy_before
                write_report(run_dir, stage, report)
                print(f"BLOCKED: the look failed three rounds; still failing: "
                      f"{'; '.join(failures) if failures else 'no line was named'}")
                return 1
            intents = plan_repairs(result, run_dir, used_blocks)
            try:
                repairs, copy_after_round_before, copy_after_round = apply_repairs(
                    run_dir, intents, approval_id=args.paid_picture_approval,
                    remake_cmd=args.remake_cmd, used_blocks=used_blocks)
            except RepairRefused as exc:
                repairs = [{"repair": "refused", "applied": False, "error": str(exc)}]
                copy_after_round_before = copy_after_round = copy_hashes(run_dir)
                print(f"FAIL: {exc}")
            repair_doc = {"round": round_no, "intents": intents, "repairs": repairs,
                          "public_copy_sha256_before": public_before,
                          "public_copy_sha256_after": public_copy_sha(run_dir),
                          "copy_unchanged": copy_after_round_before == copy_after_round,
                          "copy_files_before": copy_after_round_before,
                          "copy_files_after": copy_after_round}
            write_json(Path(run_dir) / "private" / "repairs" / stage / f"round-{round_no}-repair.json", repair_doc)
            report["rounds"].append(_round_summary(round_no, result, lines_scored, repairs=[
                {k: r.get(k) for k in ("repair", "section", "applied", "error", "detail")} for r in repairs]))
            prior_lines = failed_line_ids(result)
            continue
        # no_sight / refused / third_look_needed / no_result: no score, no pass, stop here
        report["rounds"].append(_round_summary(round_no, result, lines_scored))
        reasons = result.get("reasons") or [f"the look is {status}"]
        report.update(status=status if status else "refused", failing_lines=failures, stopped_after_round=round_no)
        report["public_copy_sha256_after"] = public_copy_sha(run_dir)
        report["copy_files_after"] = copy_hashes(run_dir)
        report["copy_unchanged"] = report["copy_files_after"] == copy_before
        write_report(run_dir, stage, report)
        print(f"FAIL: the look is {str(status).replace('_', ' ')}")
        for reason in reasons[:12]:
            print(f"- {reason}")
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
