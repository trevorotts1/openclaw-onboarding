#!/usr/bin/env python3
"""Write <run_dir>/intake.json, the intake stage artifact stage_gate.py reads.

image_engine is "kie" (default) or "agnes". stage_gate.py accepts the Agnes route on
image-generation-qc only when intake.json says "agnes" (references/kie-generation-route.md).
copy_version ("standard", "long-form", "product-selection", "upsell", or a page type's own form such as "thank-you") is a required intake decision (fix plan
Amendment 6, Items 18/19): it selects the ONE copy guide, copy spec, and
emotional-quality extract the copy stage reads (see the copy stage's
copy_selection block in references/stage-contract.json and the selection
record in references/artifact-contracts.md). The flag stays optional at
this writer so older invocations keep working; a run whose intake.json has
no copy_version cannot pass the copy stage's structure validation.
Layout waivers (Item 13/14, S3 Request 3): --brand-fonts-waived and
--layout-references-waived, each with its own reason argument, are recorded
in intake.json as layout_waivers entries the gate's layout gate consumes;
an unrecorded absence is never a waiver.
Page kind (SPF030): --page-kind sales|opt_in records which landing-role page this
run is, the signature sales page (Standard 12 sections by default, Long-Form
allowed; buttons go to checkout) or the signature landing (opt-in) page (Long-Form
15 sections; buttons open the form). The kind decides the canonical section
sequence, the wireframe closing band and the Design Board label
(references/page-kinds.json, scripts/page_kinds.py). A production run cannot close
intake without it (gate:intake_page_kind); test runs are exempt.
Answers file (lane intake): --answers-file FILE reads the one client intake answers file
(shared-utils/client_intake, schema client-intake-answers/v1) so the same questions asked in
claude-nine, Claude Code or OpenClaw feed this writer. It fills --brand-owner (business_name),
--image-cap, --page-version AND --copy-version (one copy_profile, both selectors), --page-kind
(a page_kind answer, read before the length it constrains), --design-style and --image-engine
whenever the flag is not given, writes the run's client brand file (colors as roles, fonts, logo,
photos; see scripts/brand_colors.py record-answers) and records answers_file, answers_file_sha256
and the to_confirm list in intake.json so the delivery report can name every default. A flag on the
command line always wins over the answers file. Without --answers-file nothing changes.
Exit 0 written, 2 invalid input.

Visual direction records (IMG-07/08/09): intake.json carries creative_direction with its
creative_direction_source (client_choice for --creative-direction or an answers-file direction,
house_look_accepted when the answers file records the explicit "house look" choice, not_asked
for an answers-file run that names neither; a bare invocation records no source),
design_style_source (--design-style-source, or derived from the answers file's own
status for the style) and palette_status (provided, suggested or default_to_confirm, from the
answers file or the brand file). A design style whose source is default_to_confirm is an
unconfirmed default: a test run records it, a production run is refused at intake. The image
stages that spend money refuse a proposal palette on a production run (scripts/brand_colors.py).

Delivery fields (Item 31, Amendment 4): the intake also records the publish
target, the automation scope, and the PRESENCE of the three delivery
credentials (booleans and variable names only; values are never read into
the record and never printed). Refusals are written, at intake:

- automation_scope "workflows" with a non-GHL publish target is refused:
  workflows live where the forms live;
- a GHL publish target without the Private Integration Token or the
  location ID present is refused, naming what to supply in this install's
  own secrets.env;
- automation scope without the Firebase refresh token requires a recorded
  choice (--firebase-choice): supply the token, record that the automation
  falls back to the browser sign-in, or drop the automation scope. The page
  job may proceed; the workflows may not pretend to exist.

The credential, page-kind, page-length and launch-context refusals print
two registers on two separate lines: a plain summary line (REFUSED:) that an
operator may relay to a client unchanged, and a NEXT line naming the exact
recovery action and the role responsible for it. Registry names,
provisioning topology and tier backstops appear in neither.

Credential presence defaults to the process environment; the --*-present /
--*-absent flags override it (for provisioning records written before the
secrets.env exists).

Launch-context import (S71-02, profile signature_launch_landing):
--launch-context <page-request.json> imports the approved Signature
Launch context for the run. The page-request (and, when supplied, the
launch record, the route graph, and the popup consent statements) are
validated against the frozen 1.0 schemas vendored in references/ by
scripts/launch_context.py; on any violation the import is refused with
the violation named and nothing is written. On success the context's
fields are mapped into intake.json (launch_profile plus the launch
block), the validated documents are placed in the run where the S71-05
handoff reads them, and the interest popup config is emitted at
launch/popup-config.json. Without --launch-context this writer's
behavior is unchanged.

Founder photo entry forms (update plan Item 10): when the brand file the
intake records can be resolved, every founder_photos entry in it is checked
at intake against the forms scripts/validate_page.py's
founder_allowed_hashes accepts, classified by that module's own
founder_photo_entry_form so the two cannot drift. An entry in none of the
accepted forms (the run-recorded failure mode: a prose string of path plus
description plus hash) refuses intake, naming the entry and the accepted
forms, instead of surfacing at the first page validation. Entries still
carrying an unsupplied marker are not form errors; the must-supply gate
owns that state.

Supplied-asset size check (Update Plan Item 19): --supplied-assets names a
JSON file declaring the run's supplied assets (the same supplied entries
Item 3's record defines: an id, a source beginning with "supplied", and the
asset file), each with its slot: either an explicit slot_px {width, height}
(the rendered size), or a slot_ratio ("47:50") with a
slot_layout_width_px (the slot's layout width; the rendered size is the
layout size scaled by DISPLAY_DENSITY_FACTOR). --section-plan may name a
section plan JSON whose slot_aspect_ratios / slot_layout_widths fill any
ratio or width a declaration omits. Every declared asset's true pixel
dimensions are measured from the file bytes (never from prose), compared
against its slot's rendered size, and recorded in intake.json under
supplied_asset_size_checks as asset_px / slot_px / verdict (OK or
UNDERSIZED, with the shortfall). An UNDERSIZED verdict prints as a named
line here, in REPORT.md, and in the evidence of every stage that places
the asset (scripts/stage_gate.py). The check never blocks a run by itself
and never substitutes, upscales, or regenerates the asset; an asset file
that cannot be read or measured, or a declaration with no determinable
slot, is invalid input (exit 2), like any other malformed intake input.

Funnel handoff (update plan Item 32): the intake also records the signature
page's own handoff contract: the Convert and Flow form's identity (its name
AND its object id, --handoff-form-name / --handoff-form-id), the pop
behavior, and the step order (signature page, then product selection page,
then order form page). A run with no form identity records the handoff as
an explicit missing input (--handoff-missing-reason) instead: a placeholder
destination is never written as if it were a handoff. The record is what
scripts/validate_handoff.py checks the built page against and what the
funnel-completion receipt proves live at install.

Design system 2 (D16): --design-system 1|2, --traffic-temperature cold|warm|hot and
--ad-match FILE record the switch, the visitor temperature and the ad match brief in
intake.json. A run called without --design-system records none of the three and behaves
exactly as before (design system 1). For design system 2 the intake carries brand_flags
{"layout_thresholds": {"single_cta_design": true}} and the run-local brand file gets the
same flag, so the one-button-treatment page passes validate_page.py's CTA sameness check."""
import argparse
import hashlib
import json
import os
import struct
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import copy_forms
import design_style
import launch_context
import page_role
import page_kinds

SKILL_ROOT = Path(__file__).resolve().parents[1]

ENGINES = ("kie", "agnes")
# default_to_confirm: the style is a default the client has not confirmed; a test run may
# record it, a production run is refused (IMG-08).
DESIGN_STYLE_SOURCES = ("client_choice", "recommended_accepted", "default_to_confirm")
DESIGN_SYSTEMS = (1, 2)
TRAFFIC_TEMPERATURES = ("cold", "warm", "hot")
BRAND_FLAGS_DESIGN_SYSTEM_2 = {"layout_thresholds": {"single_cta_design": True}}

# Item 19: supplied assets are measured against the slot's RENDERED size:
# the layout size scaled by this display-density factor (a 2x retina
# rendering of the slot is the smallest honest target for a placed photo).
DISPLAY_DENSITY_FACTOR = 2

HANDOFF_BEHAVIOR = "form_pop"
HANDOFF_STEP_ORDER = ("signature_page", "product_selection_page", "order_form_page")

CREDENTIALS = (
    ("pit", "ghl_pit", "GHL_PRIVATE_INTEGRATION_TOKEN"),
    ("location_id", "ghl_location", "GHL_LOCATION_ID"),
    ("firebase_refresh_token", "ghl_firebase", "GHL_FIREBASE_REFRESH_TOKEN"),
)


def print_refusal(text):
    """A refusal in two registers (finding 24), printed on two lines: the
    summary before the NEXT marker is the plain blocker an operator may
    relay to a client unchanged; the NEXT line names the exact recovery
    action and the role responsible for it, for the operator. Registry
    names, provisioning topology and tier backstops belong in neither
    line. A text with no NEXT marker prints as one summary line."""
    head, sep, tail = str(text).partition("NEXT (operator")
    print(f"REFUSED: {head.strip()}")
    if sep:
        print(f"NEXT (operator{tail}")
    return 2


def refuse(summary, recovery, role):
    """A refusal in two registers (finding 24): `summary` is the plain
    blocker an operator may relay to a client unchanged; the NEXT line is
    the exact recovery action and the role responsible for it, for the
    operator. Registry names, provisioning topology and tier backstops
    belong in neither line."""
    return print_refusal(f"{summary} NEXT (operator, role: {role}): {recovery}")


def parse_money(text):
    """{"amount", "currency"} from AMOUNT:CURRENCY, or None when the amount is not a positive
    finite number or the currency is empty."""
    amount, _, currency = str(text).partition(":")
    try:
        value = Decimal(amount.strip())
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0 or not currency.strip():
        return None
    return {"amount": amount.strip(), "currency": currency.strip()}


def brand_record_module():
    """The shared F16 brand record module (one style vocabulary, the brand digest, the creative-
    direction precedence), loaded from the repository beside this skill. None when this skill is
    installed without it: the caller then refuses anything that would need a second copy."""
    path = Path(__file__).resolve().parents[2] / "shared-utils" / "client_intake" / "brand_record.py"
    if not path.is_file():
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("intake_brand_record", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_json_object(path):
    """The JSON object in `path`, or None when it is unreadable or not an object."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def read_ad_match(path, run_dir):
    """The ad match brief as a JSON object from --ad-match FILE, or None when it is not one."""
    candidate = Path(path)
    if not candidate.is_absolute() and not candidate.exists():
        candidate = Path(run_dir) / candidate
    return read_json_object(candidate)


def apply_single_cta_brand_flag(run_dir, brand_file):
    """Set layout_thresholds.single_cta_design on the run-local brand file (design system 2).

    Only a brand file inside the run folder is changed; a shared or bundled brand file is
    never rewritten. Returns the file changed, or None when nothing run-local was readable."""
    try:
        import brand_colors
        path = brand_colors.brand_path(run_dir)
    except Exception:
        path = resolve_brand_file(brand_file, run_dir)
    if path is None:
        return None
    candidate = Path(path)
    if not candidate.is_file():
        return None
    try:
        resolved, root = candidate.resolve(), Path(run_dir).resolve()
    except OSError:
        return None
    if root not in resolved.parents:
        return None
    doc = read_json_object(resolved)
    if doc is None:
        return None
    thresholds = doc.get("layout_thresholds")
    thresholds = dict(thresholds) if isinstance(thresholds, dict) else {}
    if thresholds.get("single_cta_design") is True:
        return resolved
    thresholds["single_cta_design"] = True
    doc["layout_thresholds"] = thresholds
    try:
        resolved.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    except OSError:
        return None
    return resolved


def checkout_records(a):
    """CHK-28 production recording path: (funnel_handoff keys, refusal or None) from
    --approved-price, --approved-bump, --checkout-attestation-json and --checkout-result-json,
    under the keys scripts/validate_handoff.py checkout_proof() reads."""
    records = {}
    if a.approved_bump is not None and a.approved_price is None:
        return {}, "--approved-bump needs --approved-price: the bump is recorded beside the approved price."
    for flag, text in (("--approved-price", a.approved_price), ("--approved-bump", a.approved_bump)):
        if text is None:
            continue
        money = parse_money(text)
        if money is None:
            return {}, (f"{flag} {text!r} is not AMOUNT:CURRENCY with a positive number and a currency "
                        "code (for example 97:USD).")
        if flag == "--approved-price":
            records["approved_price"] = money
        else:
            records["approved_price"]["bump"] = money
    for flag, path, key in (("--checkout-attestation-json", a.checkout_attestation_json, "checkout_attestation"),
                            ("--checkout-result-json", a.checkout_result_json, "checkout_result")):
        if path is None:
            continue
        doc = read_json_object(path)
        if doc is None:
            return {}, f"{flag} {path} is not a readable JSON object."
        records[key] = doc
    return records, None


def image_pixel_dimensions(path):
    """An image file's true pixel dimensions, read from its bytes (PNG,
    JPEG, GIF, or WebP headers; standard library only), or None when the
    bytes carry no readable header. Never trusts a recorded dimension."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", data[16:24])
        return (width, height)
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        width, height = struct.unpack("<HH", data[6:10])
        return (width, height)
    if len(data) >= 30 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        kind = data[12:16]
        if kind == b"VP8X" and len(data) >= 30:
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            return (width, height)
        if kind == b"VP8L" and len(data) >= 25:
            bits = int.from_bytes(data[21:25], "little")
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        if kind == b"VP8 " and len(data) >= 30:
            width = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            height = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return (width, height)
        return None
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        # JPEG: walk segments to a start-of-frame marker.
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            if length < 2:
                return None
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height, width = struct.unpack(">HH", data[i + 5:i + 9])
                return (width, height)
            i += 2 + length
        return None
    return None


def parse_aspect_ratio(text):
    """Parse a slot aspect ratio ("47:50" or "47x50") to (w, h), or None."""
    if not isinstance(text, str):
        return None
    parts = text.strip().lower().replace("x", ":").split(":")
    if len(parts) != 2:
        return None
    try:
        width, height = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    return (width, height)


def slot_rendered_px(decl, plan_entry):
    """The slot's rendered pixel size {width, height} for one supplied
    asset declaration, or None when no slot can be determined. An explicit
    slot_px is already the rendered size; otherwise the size is the layout
    width (the declaration's, else the section plan's) at the slot ratio,
    scaled by DISPLAY_DENSITY_FACTOR."""
    slot_px = decl.get("slot_px")
    if isinstance(slot_px, dict):
        try:
            width, height = int(slot_px["width"]), int(slot_px["height"])
        except (KeyError, TypeError, ValueError):
            return None
        if width > 0 and height > 0:
            return {"width": width, "height": height}
        return None
    ratio = parse_aspect_ratio(decl.get("slot_ratio") or decl.get("aspect_ratio")
                               or decl.get("ratio"))
    if ratio is None and plan_entry is not None:
        ratio = parse_aspect_ratio((plan_entry.get("slot_aspect_ratios") or {}).get(
            decl.get("id") or decl.get("image_id")))
    layout_width = decl.get("slot_layout_width_px") or decl.get("layout_width_px")
    if layout_width is None and plan_entry is not None:
        widths = plan_entry.get("slot_layout_widths") or {}
        layout_width = widths.get(decl.get("id") or decl.get("image_id"))
        if layout_width is None:
            layout_width = plan_entry.get("layout_width_px") or plan_entry.get("content_width_px")
    if ratio is None or layout_width is None:
        return None
    try:
        layout_width = int(layout_width)
    except (TypeError, ValueError):
        return None
    if layout_width <= 0:
        return None
    width = layout_width * DISPLAY_DENSITY_FACTOR
    height = round(width * ratio[1] / ratio[0])
    return {"width": width, "height": height}


def section_plan_index(plan_path):
    """Index a section plan JSON by image id: {id: section entry}. The
    plan is a list of section objects carrying image_slot_ids and
    slot_aspect_ratios (and, where recorded, slot_layout_widths)."""
    if plan_path is None:
        return {}
    try:
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(plan, dict):
        plan = plan.get("sections") or []
    index = {}
    if isinstance(plan, list):
        for section in plan:
            if not isinstance(section, dict):
                continue
            for image_id in section.get("image_slot_ids") or []:
                index[str(image_id)] = section
            for image_id in (section.get("slot_aspect_ratios") or {}):
                index.setdefault(str(image_id), section)
    return index


def supplied_size_check_records(declarations, base_dir, plan_index=None):
    """Item 19: measure every declared supplied asset against its slot.

    declarations: list of dicts naming id, source (must begin with
    "supplied", the Item 3 supplied-entry rule), file, and the slot (see
    slot_rendered_px). Returns (records, problems): one record per asset
    with asset_px / slot_px / verdict (and shortfall_px when UNDERSIZED);
    problems names any declaration that cannot be honestly measured."""
    records, problems = [], []
    plan_index = plan_index or {}
    for decl in declarations:
        if not isinstance(decl, dict):
            problems.append(f"supplied-asset declaration {decl!r} is not an object")
            continue
        image_id = decl.get("id") or decl.get("image_id")
        source = decl.get("source")
        rel = decl.get("file") or decl.get("path")
        who = image_id or rel or "unnamed asset"
        if not image_id:
            problems.append(f"supplied-asset declaration for {who} names no image id")
            continue
        if not (isinstance(source, str) and source.strip().lower().startswith("supplied")):
            problems.append(f"supplied-asset declaration for {image_id} carries source "
                            f"{source!r}; the size check runs over supplied entries "
                            "(a source beginning with \"supplied\", Item 3)")
            continue
        if not rel:
            problems.append(f"supplied-asset declaration for {image_id} names no asset file")
            continue
        asset_path = Path(rel)
        if not asset_path.is_absolute():
            asset_path = Path(base_dir) / asset_path
        dims = image_pixel_dimensions(asset_path)
        if dims is None:
            problems.append(f"supplied asset {image_id}: cannot measure the true pixel "
                            f"dimensions of {rel} from its bytes (missing, unreadable, "
                            "or an unrecognized image format); the size check records "
                            "measured bytes only, never intake prose")
            continue
        slot_px = slot_rendered_px(decl, plan_index.get(str(image_id)))
        if slot_px is None:
            problems.append(f"supplied asset {image_id}: no slot size can be determined "
                            "(declare slot_px, or slot_ratio with slot_layout_width_px, "
                            "or name a section plan carrying the slot's ratio and width)")
            continue
        asset_px = {"width": dims[0], "height": dims[1]}
        record = {"id": str(image_id), "source": source, "file": str(rel),
                  "asset_px": asset_px, "slot_px": slot_px,
                  "display_density_factor": DISPLAY_DENSITY_FACTOR}
        if dims[0] >= slot_px["width"] and dims[1] >= slot_px["height"]:
            record["verdict"] = "OK"
        else:
            record["verdict"] = "UNDERSIZED"
            record["shortfall_px"] = {
                "width": max(0, slot_px["width"] - dims[0]),
                "height": max(0, slot_px["height"] - dims[1])}
        records.append(record)
    return records, problems


def supplied_size_line(record):
    """The named one-line flag for one size-check record (printed at
    intake, in REPORT.md, and in placing stages' evidence)."""
    asset, slot = record["asset_px"], record["slot_px"]
    line = (f"SUPPLIED ASSET SIZE {record['id']} ({record.get('source')}): "
            f"asset {asset['width']}x{asset['height']} px, "
            f"slot {slot['width']}x{slot['height']} px: {record['verdict']}")
    if record["verdict"] == "UNDERSIZED":
        short = record["shortfall_px"]
        line += (f" (shortfall {short['width']}x{short['height']} px; "
                 "flagged, never substituted, upscaled, or regenerated)")
    return line


def credential_presence(a):
    out = {}
    for key, dest, default_var in CREDENTIALS:
        var = getattr(a, f"{dest}_var") or default_var
        override = getattr(a, f"{dest}_present")
        present = (var in os.environ and bool(os.environ[var])) if override is None else override
        out[key] = {"variable": var, "present": bool(present)}
    return out


SKILL_ROOT = Path(__file__).resolve().parent.parent


def resolve_brand_file(brand_file, run_dir):
    """Resolve the brand file the intake records: run-dir relative first
    (the resolution stage_gate.brand_path_for applies when it reads the
    intake back), then as given, then skill-root relative. Returns None when
    no candidate exists (nothing to check yet; invocations naming a
    not-yet-authored brand file keep working exactly as before)."""
    named = Path(brand_file)
    candidates = [named] if named.is_absolute() else [
        run_dir / named, named, SKILL_ROOT / named]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def founder_photo_form_problems(brand_path, run_dir):
    """Update plan Item 10: the founder_photos form check described in the
    module docstring. Returns refusal lines (empty when every entry is in an
    accepted form, carries an unsupplied marker, or the brand file cannot be
    read; an unreadable brand file is the must-supply gate's report, not
    this check's)."""
    try:
        data = json.loads(brand_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    photos = data.get("founder_photos")
    if photos is None:
        return []
    if isinstance(photos, str):
        photos = [photos]
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import validate_page
    except Exception as exc:  # the classifier must come from the validator itself
        return [f"could not import validate_page to check founder_photos forms: {exc}"]
    bases = (brand_path.parent, run_dir, SKILL_ROOT, Path.cwd())

    def path_exists(text):
        p = Path(text)
        if p.is_absolute():
            return p.exists()
        return any((base / p).exists() for base in bases)

    forms = ", ".join(validate_page.FOUNDER_PHOTO_FORMS)
    problems = []
    for entry in photos:
        if validate_page.founder_photo_entry_form(entry, path_exists=path_exists) is None:
            problems.append(
                f"brand founder_photos entry {str(entry).strip()!r} is not in a "
                f"form the page validator accepts; each entry must be one of: "
                f"{forms}. A prose entry (path plus description plus hash) "
                f"fails every page validation; record the bare hash, a "
                f"'sha256:' value, or the photo's file path instead.")
    return problems


def read_answers(path):
    """The answers file as (doc, defaults for this writer's flags). Refuses a file of another schema.

    Page kind is read before length (finding 17): the kind decides which
    lengths are allowed, so a client's recorded kind is imported and the
    length is checked against it instead of colliding at the copy stage.
    copy_profile fills BOTH copy selectors - page_version and copy_version -
    because the copy stage reads copy_version, and a run that records only
    page_version cannot close copy."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"--answers-file {path} is not readable JSON ({exc})")
    if not isinstance(doc, dict) or doc.get("schema") != "client-intake-answers/v1":
        raise ValueError(f"--answers-file {path} is not a client-intake-answers/v1 file")

    def entry(key):
        e = (doc.get("answers") or {}).get(key)
        return e if isinstance(e, dict) else {}

    def value(key):
        e = entry(key)
        return e.get("value") if e.get("status") != "unknown" else None

    defaults = {}
    if value("business_name"):
        defaults["brand_owner"] = value("business_name")
    if isinstance(value("image_cap"), int):
        defaults["image_cap"] = value("image_cap")
    kind = value("page_kind")
    if kind is not None:
        normalized = page_kinds.normalize(kind)
        if normalized not in page_kinds.kind_ids():
            raise ValueError(
                f"--answers-file {path} records page_kind {kind!r}, which is not "
                f"one of {', '.join(page_kinds.kind_ids())}. "
                "NEXT (operator, role: intake): record the client's answer as "
                "sales or opt_in in the answers file, then rerun")
        defaults["page_kind"] = normalized
    profile = value("copy_profile")
    if profile in ("standard", "long_form"):
        form = "standard" if profile == "standard" else "long-form"
        defaults["page_version"] = form
        defaults["copy_version"] = form
    style_entry = entry("design_style")
    if value("design_style") in design_style.STYLE_IDS:
        defaults["design_style"] = value("design_style")
        # F16 item 4: an accepted recommendation is NOT the client's own choice, and a proposal is
        # not a decision at all. The shared vocabulary decides; if it is not installed, an accepted
        # proposal is still never mislabelled - the safer `recommended_accepted` is refused below
        # only when it cannot be proven, so an unproven provided answer stays client_choice.
        brand_record = brand_record_module()
        defaults["design_style_source"] = (
            brand_record.style_source_from_entry(style_entry) if brand_record is not None
            else ("client_choice" if style_entry.get("status") == "provided"
                  and not style_entry.get("accepted_proposal") else "default_to_confirm"))
    provider = value("image_provider")
    if provider in ENGINES:
        defaults["image_engine"] = provider
    # IMG-07: the Creative Direction answer is a direction text, or the explicit "house look" choice
    direction = value("creative_direction")
    if isinstance(direction, dict):
        mode, text = direction.get("mode"), str(direction.get("text") or direction.get("reference") or "").strip()
    else:
        mode, text = None, ("" if direction is None else str(direction).strip())
    if mode == "house_look" or text.lower().replace("_", " ") == "house look":
        defaults["creative_direction_source"] = "house_look_accepted"
    elif text:
        defaults["creative_direction"] = text
    return doc, defaults


def main(argv=None):
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--answers-file", type=Path, default=None)
    # captured only to know what the command line itself names: one copy
    # selection on the command line fills both selectors and always wins
    # over the answers file's copy_profile (finding 17)
    pre.add_argument("--page-version", default=None)
    pre.add_argument("--copy-version", default=None)
    pre_args, _ = pre.parse_known_args(argv)
    answers_doc, from_answers = None, {}
    if pre_args.answers_file is not None:
        try:
            answers_doc, from_answers = read_answers(pre_args.answers_file)
        except ValueError as exc:
            return print_refusal(str(exc))
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("run_dir", type=Path)
    p.add_argument("--answers-file", type=Path, default=None,
                   help="the client intake answers file (client-intake-answers/v1); fills the flags it can")
    p.add_argument("--page-version", choices=list(copy_forms.FORMS), default=from_answers.get("page_version"),
                   help="standard or long-form for a landing page; a page type's own form "
                        "(thank-you) for that page, which also records its page_role")
    p.add_argument("--brand-owner", required="brand_owner" not in from_answers, default=from_answers.get("brand_owner"))
    p.add_argument("--brand-file", default="brand/client-brand.json" if answers_doc is not None else "assets/brand/blackceo-brand.json")
    p.add_argument("--creative-direction", default=from_answers.get("creative_direction"),
                   help="the one external Creative Direction the client named; recorded with its "
                        "source (client_choice, house_look_accepted from the answers file, or "
                        "not_asked) as creative_direction_source")
    p.add_argument("--brand-sha256", default=None,
                   help="the plan's brand hash (the producer's brand_file_sha256): when given, the "
                        "brand file this intake records must be that exact file or intake stops; "
                        "recorded in intake.json as brand_sha256 with its binding state")
    p.add_argument("--brand-version", default=None,
                   help="the brand version the plan recorded (monotonic per the answers file)")
    p.add_argument("--creative-direction-kind", default=None,
                   help="house_look | external_direction | own_reference | described; resolved with "
                        "--creative-direction-grade-mode through the shared precedence")
    p.add_argument("--creative-direction-grade-mode", choices=["FULL", "ADAPT", "SUPPRESS"], default=None,
                   help="the creative-direction precedence (F16 item 11): an approved blend supplies "
                        "the grade; without --creative-direction-approval-ref the house grade applies")
    p.add_argument("--creative-direction-approval-ref", default=None,
                   help="the scoped approval that binds an external FULL/ADAPT/SUPPRESS blend")
    p.add_argument("--image-cap", type=int, required="image_cap" not in from_answers, default=from_answers.get("image_cap"))
    p.add_argument("--image-engine", choices=ENGINES, default=from_answers.get("image_engine", "kie"))
    p.add_argument("--design-style", choices=design_style.STYLE_IDS, default=from_answers.get("design_style"),
                   help="the client's page design style: A Block, B Circle or C Hybrid "
                        "(references/design-styles.md); ask with `design_style.py question`")
    p.add_argument("--design-style-source", choices=DESIGN_STYLE_SOURCES,
                   default=from_answers.get("design_style_source"),
                   help="how the style was chosen (default client_choice when --design-style is given); "
                        "default_to_confirm records an unconfirmed default and is refused on a "
                        "production run")
    p.add_argument("--design-system", type=int, choices=list(DESIGN_SYSTEMS), default=None,
                   help="design system 2 switches on the new page design; a run without this "
                        "flag is design system 1 and behaves exactly as before (D16)")
    p.add_argument("--traffic-temperature", choices=list(TRAFFIC_TEMPERATURES), default=None,
                   help="how warm the visitors are (D08 conversion plan; nothing recorded "
                        "means cold)")
    p.add_argument("--ad-match", type=Path, default=None,
                   help="the ad match brief JSON (F62): the ad's promise in its own words, "
                        "recorded in intake.json as ad_match")
    p.add_argument("--copy-version", choices=list(copy_forms.FORMS), default=from_answers.get("copy_version"),
                   help="the run's copy selection (required intake decision, "
                        "Amendment 6 Items 18/19); selects the copy guide, spec, "
                        "and emotional-quality extract for the copy stage")
    p.add_argument("--page-kind", choices=page_kinds.kind_ids(), default=from_answers.get("page_kind"),
                   help="the landing-role page this run builds: sales (signature sales "
                        "page) or opt_in (signature landing opt-in page); decides the "
                        "canonical section sequence, wireframe closing band and Design "
                        "Board label (references/page-kinds.json)")
    p.add_argument("--test-run", action="store_true")
    p.add_argument("--supplied-assets", type=Path, default=None,
                   help="Item 19: JSON file declaring the run's supplied assets "
                        "(a list, or an object with an \"assets\" list); each entry "
                        "names id, source (beginning with \"supplied\"), file, and "
                        "its slot (slot_px, or slot_ratio + slot_layout_width_px). "
                        "Every asset is measured from its bytes and the verdict "
                        "recorded in intake.json; UNDERSIZED never blocks intake")
    p.add_argument("--section-plan", type=Path, default=None,
                   help="Item 19: section plan JSON whose slot_aspect_ratios / "
                        "slot_layout_widths fill slot data a supplied-asset "
                        "declaration omits")
    p.add_argument("--brand-fonts-waived", action="store_true",
                   help="record a waiver for the layout gate's brand-fonts check "
                        "(requires --brand-fonts-waiver-reason)")
    p.add_argument("--brand-fonts-waiver-reason", default=None)
    p.add_argument("--layout-references-waived", action="store_true",
                   help="record a waiver for the layout gate's reference-existence "
                        "check (requires --layout-references-waiver-reason)")
    p.add_argument("--layout-references-waiver-reason", default=None)
    # Launch-context import (S71-02).
    p.add_argument("--launch-context", type=Path, default=None,
                   help="Signature Launch page-request 1.0 document; validates "
                        "it against the frozen schemas in references/ and "
                        "imports the approved launch context, activating the "
                        "signature_launch_landing profile")
    p.add_argument("--launch-record", type=Path, default=None,
                   help="the launch record (launch.json 1.0) the request "
                        "belongs to; requires --launch-context")
    p.add_argument("--route-graph", type=Path, default=None,
                   help="the approved route graph (route-graph 1.0); its "
                        "SHA-256 must equal the request's route_graph_hash; "
                        "requires --launch-context")
    p.add_argument("--consent-statements", type=Path, default=None,
                   help="the approved popup consent statements as a JSON "
                        "list of {id, text, required} objects (the interest "
                        "popup component's config shape), carried verbatim "
                        "into launch/popup-config.json; requires "
                        "--launch-context")
    # Update plan Item 32: the funnel handoff record.
    p.add_argument("--handoff-form-name", default=None,
                   help="the Convert and Flow form the primary CTA pops: its "
                        "name (recorded with --handoff-form-id as the form's "
                        "identity in intake.json's funnel_handoff)")
    p.add_argument("--handoff-form-id", default=None,
                   help="the named form's object id (its identity is a name "
                        "AND an object id; one without the other is refused)")
    p.add_argument("--handoff-missing-reason", default=None,
                   help="record the handoff form identity as an explicit "
                        "missing input with this reason, instead of a form "
                        "identity; never combined with the form flags")
    # CHK-28: the checkout proof a sales page's primary CTA is verified against.
    p.add_argument("--approved-price", default=None, metavar="AMOUNT:CURRENCY",
                   help="the client-approved price, recorded as funnel_handoff.approved_price")
    p.add_argument("--approved-bump", default=None, metavar="AMOUNT:CURRENCY",
                   help="the client-approved order bump price, recorded inside approved_price; "
                        "requires --approved-price")
    p.add_argument("--checkout-attestation-json", type=Path, default=None,
                   help="JSON object {url, attested_by, product, price {amount, currency}, optional "
                        "bump}: the client's attestation of their own checkout")
    p.add_argument("--checkout-result-json", type=Path, default=None,
                   help="JSON object with read_back_url or native_page_url: the installed checkout")
    # Item 31 delivery fields (Amendment 4).
    p.add_argument("--publish-target", choices=["ghl", "vercel-embed", "vercel"])
    p.add_argument("--automation-scope", choices=["none", "workflows"], default="none")
    p.add_argument("--firebase-choice", choices=["supply", "backstop", "drop"])
    for _key, dest, _var in CREDENTIALS:
        flag = dest.replace("_", "-")
        p.add_argument(f"--{flag}-var")
        g = p.add_mutually_exclusive_group()
        g.add_argument(f"--{flag}-present", dest=f"{dest}_present",
                       action="store_const", const=True, default=None)
        g.add_argument(f"--{flag}-absent", dest=f"{dest}_present",
                       action="store_const", const=False, default=None)
    a = p.parse_args(argv)
    if a.image_cap < 0 or not a.run_dir.is_dir():
        print("FAIL: run_dir must exist and image_cap must be >= 0")
        return 2
    ad_match = None
    if a.ad_match is not None:
        ad_match = read_ad_match(a.ad_match, a.run_dir)
        if ad_match is None:
            print(f"REFUSED: --ad-match {a.ad_match} is not a readable JSON object.")
            return 2
    # One copy selection, two selectors (finding 17): whatever the command
    # line names is THE selection and fills the other selector, a flag on
    # the command line always wins over the answers file's copy_profile,
    # and two selectors that disagree are refused below - never recorded as
    # one run carrying two different copy selections.
    cli_page, cli_copy = pre_args.page_version, pre_args.copy_version
    if cli_page is not None and cli_copy is None:
        a.copy_version = cli_page
    elif cli_copy is not None and cli_page is None:
        a.page_version = cli_copy
    if a.page_version is None and a.copy_version is not None:
        a.page_version = a.copy_version
    if a.copy_version is None and a.page_version is not None:
        a.copy_version = a.page_version
    if a.page_version is None:
        return refuse(
            "the page length for this run was not recorded.",
            "rerun with --page-version standard|long-form (or --copy-version), "
            "or supply an answers file whose copy_profile answer records the "
            "client's choice.",
            "intake")

    # Launch-context import (S71-02): validate everything in memory before
    # anything is written; a refusal here leaves the run untouched.
    launch_prepared = None
    if a.launch_context is None:
        for flag, value in (("--launch-record", a.launch_record),
                            ("--route-graph", a.route_graph),
                            ("--consent-statements", a.consent_statements)):
            if value is not None:
                print(f"REFUSED: {flag} is a launch-context import input and "
                      f"requires --launch-context (the page-request it "
                      f"belongs to).")
                return 2
    else:
        try:
            launch_prepared = launch_context.prepare_import(
                SKILL_ROOT, a.run_dir, a.launch_context,
                launch_path=a.launch_record, graph_path=a.route_graph,
                consent_path=a.consent_statements, brand_file=a.brand_file)
        except launch_context.LaunchContextError as exc:
            # two registers, two lines (finding 24): the summary line stays
            # client-safe; the NEXT line carries the recovery and internals
            return print_refusal(f"launch context import: {exc}")
        mapped_copy = launch_prepared[0].get("copy_version")
        if (a.copy_version is not None and mapped_copy is not None
                and a.copy_version != mapped_copy):
            return refuse(
                "the copy selection recorded for this run is not the one the "
                "approved launch plan names, so intake stopped before writing "
                "anything.",
                f"rerun with the approved copy_profile {mapped_copy}: drop the "
                "conflicting --copy-version/--page-version flag (or correct the "
                "answers file's copy_profile answer), then rerun intake.",
                "launch dispatch")
    if a.page_version != a.copy_version:
        return refuse(
            f"the two copy selections given disagree: --page-version \"{a.page_version}\" "
            f"and --copy-version \"{a.copy_version}\"; one run records exactly one "
            "copy selection, so intake stopped before writing anything.",
            "rerun with one selection for both selectors. A page type's own form "
            "is both its page_version and its copy_version, and a page type is "
            "never forced into another page type's canonical sections.",
            "intake")

    # SPF030: only a landing-role page is a sales or an opt-in page; every
    # other page type has no kind. So the kind is checked against the length
    # only where it will be recorded - an answers file's kind must not block
    # a page type's own run (finding 17 collects the kind before the length).
    own_form = page_role.role_specs().get(a.copy_version or a.page_version)
    page_type = (own_form or {}).get("page_role") or (
        (launch_prepared[0].get("launch") or {}).get("page_role") if launch_prepared else None)
    kind_is_recorded = not (page_type and page_type != page_role.LANDING_ROLE)
    if a.page_kind and kind_is_recorded:
        effective_copy = a.copy_version or (
            launch_prepared[0].get("copy_version") if launch_prepared else None) or a.page_version
        try:
            page_kinds.check(a.page_kind, effective_copy)
        except page_kinds.KindError as exc:
            return refuse(
                "the page length recorded for this run does not fit the kind of "
                "page being built, so intake stopped before writing anything.",
                f"{exc}. Rerun with --copy-version long-form for an opt-in page "
                "(standard or long-form for a sales page), or correct --page-kind "
                "to the page the client chose.",
                "intake")

    brand_path = resolve_brand_file(a.brand_file, a.run_dir)
    if brand_path is not None:
        problems = founder_photo_form_problems(brand_path, a.run_dir)
        if problems:
            for line in problems:
                print(f"REFUSED: {line}")
            return 2

    # F16 item 6: the brand record. The plan's brand hash is the producer's own value
    # (engine.brand_provenance's brand_file_sha256); this binds the file the run records to it.
    brand_evidence = None
    if a.brand_sha256 is not None or a.brand_version is not None:
        record_module = brand_record_module()
        if record_module is None:
            print("REFUSED: --brand-sha256/--brand-version need the shared brand record module "
                  "(shared-utils/client_intake/brand_record.py), and it is not installed here.")
            return 2
        brand_evidence = record_module.brand_record(
            brand_path if brand_path is not None else a.brand_file,
            plan_brand_sha256=a.brand_sha256, version=a.brand_version, owner=a.brand_owner)
        if brand_evidence["state"] == "mismatch":
            return refuse(
                "the brand file this run would record is not the one the plan was built from, so "
                "intake stopped before writing anything.",
                f"record the plan's own brand file (its hash is {a.brand_sha256}); a stale pin or a "
                "substituted file is never drawn.",
                "intake")
        if brand_evidence["state"] == "unreadable" and a.brand_sha256:
            return refuse(
                "the brand file cannot be read, so the plan's brand hash cannot be matched, and "
                "intake stopped before writing anything.",
                "supply the readable brand file the plan records, then rerun.",
                "intake")

    intake = {"page_version": a.page_version, "brand_owner": a.brand_owner, "brand_file": a.brand_file,
              "creative_direction": a.creative_direction, "image_cap": a.image_cap,
              "image_engine": a.image_engine, "test_run": a.test_run,
              "copy_version": a.copy_version}
    if a.design_system is not None:
        intake["design_system"] = a.design_system
    if a.traffic_temperature is not None:
        intake["traffic_temperature"] = a.traffic_temperature
    if ad_match is not None:
        intake["ad_match"] = ad_match
    if a.design_system == 2:
        intake["brand_flags"] = json.loads(json.dumps(BRAND_FLAGS_DESIGN_SYSTEM_2))
    if brand_evidence is not None:
        intake["brand_sha256"] = brand_evidence["plan_brand_sha256"]
        intake["brand_record_state"] = brand_evidence["state"]
        if brand_evidence["version"] is not None:
            intake["brand_version"] = brand_evidence["version"]
    # a page type's own form records its role, so every stage (section count, wireframe prompt,
    # design board, gate) reads one declaration instead of guessing a landing page
    if own_form:
        intake["page_role"] = own_form["page_role"]
        intake["copy_version"] = own_form["copy_version"]  # a page type's page_version is its copy_version
    if not kind_is_recorded:
        if a.page_kind:
            print(f"NOTE page_kind: {a.page_kind} is a landing-page kind; this run "
                  f"builds the {page_type} page, which has no kind (SPF030), so the "
                  "kind was not recorded.")
    elif a.page_kind:
        intake["page_kind"] = a.page_kind
    else:
        print("NOTE page_kind: none recorded. Rerun with --page-kind sales|opt_in; a "
              "production run cannot close intake without it (test runs are exempt).")
        print("NEXT (operator, role: intake): ask the client which page this is (the "
              "signature sales page or the signature landing opt-in page) and rerun "
              "with --page-kind sales|opt_in, or record it as a page_kind answer in "
              "the answers file.")
    if a.design_style:
        source, status = a.design_style_source, None
        if answers_doc is not None and from_answers.get("design_style") == a.design_style:
            # F16 item 4: the answers entry decides, in the ONE vocabulary. A provided answer that
            # accepted our recommendation is recommended_accepted, never client_choice; a flagged
            # default stays default_to_confirm (IMG-08); no evidence stays unknown.
            style_entry = (answers_doc.get("answers") or {}).get("design_style") or {}
            status = style_entry.get("status")
            if not source:
                brand_record = brand_record_module()
                source = (brand_record.style_source_from_entry(style_entry) if brand_record is not None
                          else ("client_choice" if status == "provided"
                                and not style_entry.get("accepted_proposal") else "default_to_confirm"))
        intake["design_style"] = a.design_style
        intake["design_style_source"] = source or "client_choice"
        if status:
            intake["design_style_status"] = status  # the true status also stays in to_confirm
        if intake["design_style_source"] == "default_to_confirm" and not a.test_run:
            return refuse(
                "the page design style is still an unconfirmed default, so intake stopped "
                "before writing anything.",
                "ask the client with `python3 scripts/design_style.py question`, record the "
                "answer, and rerun with --design-style A|B|C (--design-style-source client_choice, "
                "or recommended_accepted once the client accepts the recommendation); "
                "a test run takes --test-run.",
                "intake")
    elif a.design_style_source:
        print("REFUSED: --design-style-source needs --design-style.")
        return 2
    else:
        print("NOTE design_style: none recorded. Ask the client with "
              "`python3 scripts/design_style.py question` and rerun with --design-style A|B|C; "
              "a production run cannot close intake without it (test runs are exempt).")

    # IMG-07: who chose the direction; a bare legacy invocation (no flag, no answers file) stays byte-identical
    direction_source = ("client_choice" if a.creative_direction else
                        from_answers.get("creative_direction_source", "not_asked"))
    if direction_source != "not_asked" or answers_doc is not None:
        intake["creative_direction_source"] = direction_source

    # F16 item 11: the ONE creative-direction precedence, resolved before any prompt is assembled.
    # The Image Guide allows an approved FULL/ADAPT/SUPPRESS blend; the later house order is the
    # default. Neither silently removes the other: an unapproved blend keeps the house grade, and
    # the resolved mode is recorded so the grade assembly reads one rule.
    if a.creative_direction_grade_mode is not None or a.creative_direction_kind is not None:
        record_module = brand_record_module()
        if record_module is None:
            print("REFUSED: the creative-direction policy needs the shared brand record module "
                  "(shared-utils/client_intake/brand_record.py), and it is not installed here.")
            return 2
        policy = record_module.creative_direction_policy(
            kind=a.creative_direction_kind, blend=a.creative_direction_grade_mode,
            approval_ref=a.creative_direction_approval_ref)
        intake["creative_direction_grade_mode"] = policy["grade_mode"]
        intake["creative_direction_grade_owner"] = policy["grade_owner"]
        for conflict in policy["conflicts"]:
            print(f"NOTE creative direction: {conflict}")

    # IMG-09 / F16 item 8: the palette status is carried in the ONE vocabulary. A missing or
    # unrecognized status is `unknown` - never omitted into an assumed `provided`.
    record_for_palette = brand_record_module()
    palette_normalizer = (record_for_palette.normalize_palette_status if record_for_palette is not None
                          else (lambda v: v if v in ("provided", "suggested", "default_to_confirm")
                                else "unknown"))
    if answers_doc is not None:
        import brand_colors  # lazy: a launch-context run copies only the scripts it needs
        if brand_colors._answer(answers_doc, "brand_primary"):
            intake["palette_status"] = palette_normalizer(
                brand_colors.brand_extras_from_answers(answers_doc)["palette_status"])
    if brand_path is not None and "palette_status" not in intake:
        try:
            palette_status = json.loads(brand_path.read_text(encoding="utf-8")).get("palette_status")
        except (OSError, ValueError, AttributeError):
            palette_status = None
        # An answers-file run records the true state, including `unknown`. A bare legacy invocation
        # keeps its byte-identical intake (test_launch_profile's legacy contract): no invented key.
        if answers_doc is not None:
            intake["palette_status"] = palette_normalizer(palette_status)
        elif palette_status:
            intake["palette_status"] = palette_normalizer(palette_status)

    waivers = []
    for flag, reason, gate_name in (
            (a.brand_fonts_waived, a.brand_fonts_waiver_reason, "brand-fonts"),
            (a.layout_references_waived, a.layout_references_waiver_reason, "layout-references")):
        if flag and not (reason and reason.strip()):
            print(f"REFUSED: the {gate_name} waiver requires its recorded reason "
                  f"argument; a waiver without a reason is not a waiver.")
            return 2
        if flag:
            waivers.append({"gate": gate_name, "reason": reason.strip()})
    if waivers:
        intake["layout_waivers"] = waivers

    if a.publish_target is not None:
        credentials = credential_presence(a)
        if a.automation_scope == "workflows" and a.publish_target != "ghl":
            print(f"REFUSED: automation_scope \"workflows\" requires publish_target "
                  f"\"ghl\" (workflows live where the forms live); got publish_target "
                  f"\"{a.publish_target}\". Drop the automation scope or target GHL.")
            return 2
        if a.publish_target == "ghl":
            missing = [credentials[k]["variable"] for k in ("pit", "location_id")
                       if not credentials[k]["present"]]
            if missing:
                return refuse(
                    "this page cannot be published to Convert and Flow yet: the "
                    "account access it needs is not set up for this install.",
                    "add the missing values to this install's own secrets.env and "
                    f"rerun intake: {', '.join(missing)}",
                    "account access")
        automation_scope = a.automation_scope
        extra = {}
        if automation_scope == "workflows" and not credentials["firebase_refresh_token"]["present"]:
            var = credentials["firebase_refresh_token"]["variable"]
            if a.firebase_choice is None:
                return refuse(
                    "the automation part of this job cannot be prepared yet: the "
                    "workflow sign-in it needs is not set up for this install. The "
                    "page itself can still be built.",
                    "rerun with one recorded choice: --firebase-choice supply (set "
                    "up the workflow sign-in, then rerun), --firebase-choice "
                    "backstop (record that the automation falls back to the "
                    "browser sign-in), or --firebase-choice drop (build the page "
                    "with no automation). The page job may proceed; the workflows "
                    "may not pretend to exist.",
                    "account access")
            if a.firebase_choice == "supply":
                return refuse(
                    "the automation part of this job still cannot be prepared: the "
                    "workflow sign-in is not present for this install.",
                    f"add {var} to this install's own secrets.env and rerun intake.",
                    "account access")
            if a.firebase_choice == "backstop":
                extra["firebase_backstop_declared"] = True
            elif a.firebase_choice == "drop":
                automation_scope = "none"
                extra["automation_scope_dropped"] = "workflows (Firebase token not supplied)"
        intake["publish_target"] = a.publish_target
        intake["automation_scope"] = automation_scope
        intake["credentials"] = credentials
        intake.update(extra)

    size_lines = []
    if a.supplied_assets is not None:
        try:
            declared = json.loads(a.supplied_assets.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"REFUSED: --supplied-assets {a.supplied_assets} is not readable "
                  f"JSON ({exc}); the Item 19 size check needs the declarations file.")
            return 2
        if isinstance(declared, dict):
            declared = declared.get("assets") or declared.get("supplied_assets") or []
        if not isinstance(declared, list):
            print("REFUSED: --supplied-assets must carry a list of supplied-asset "
                  "declarations (or an object with an \"assets\" list).")
            return 2
        records, problems = supplied_size_check_records(
            declared, a.run_dir, section_plan_index(a.section_plan))
        if problems:
            for problem in problems:
                print(f"REFUSED: {problem}")
            return 2
        intake["supplied_asset_size_checks"] = records
        size_lines = [supplied_size_line(r) for r in records]

    name_given = a.handoff_form_name is not None
    id_given = a.handoff_form_id is not None
    missing_given = a.handoff_missing_reason is not None
    if missing_given and (name_given or id_given):
        print("REFUSED: the funnel handoff takes either the form identity "
              "(--handoff-form-name and --handoff-form-id) or the explicit "
              "missing input (--handoff-missing-reason), never both.")
        return 2
    if name_given != id_given:
        got = "name" if name_given else "object id"
        print(f"REFUSED: the funnel handoff form identity is a name AND an "
              f"object id; only the {got} was given. Supply both, or record "
              f"the explicit missing input with --handoff-missing-reason.")
        return 2
    if name_given:
        if not a.handoff_form_name.strip() or not a.handoff_form_id.strip():
            print("REFUSED: the funnel handoff form name and object id must "
                  "both be non-empty; a blank identity is a placeholder, "
                  "not a handoff.")
            return 2
        intake["funnel_handoff"] = {
            "form": {"name": a.handoff_form_name.strip(),
                     "form_id": a.handoff_form_id.strip()},
            "behavior": HANDOFF_BEHAVIOR,
            "step_order": list(HANDOFF_STEP_ORDER)}
    elif missing_given:
        if not a.handoff_missing_reason.strip():
            print("REFUSED: --handoff-missing-reason requires the reason "
                  "text; a missing input without its reason is not recorded.")
            return 2
        intake["funnel_handoff"] = {
            "status": "missing_input",
            "missing": "form_identity",
            "reason": a.handoff_missing_reason.strip(),
            "behavior": HANDOFF_BEHAVIOR,
            "step_order": list(HANDOFF_STEP_ORDER)}

    checkout, why = checkout_records(a)
    if why:
        print(f"REFUSED: {why}")
        return 2
    if checkout:
        intake.setdefault("funnel_handoff", {}).update(checkout)

    if launch_prepared is not None:
        updates, _prepared_artifacts = launch_prepared
        intake.update(updates)

    if answers_doc is not None:
        intake["answers_file"] = str(a.answers_file)
        intake["answers_file_sha256"] = hashlib.sha256(a.answers_file.read_bytes()).hexdigest()
        intake["to_confirm"] = [{"id": t.get("id"), "value": t.get("value"), "reason": t.get("reason")}
                                for t in answers_doc.get("to_confirm") or []]

    # D14FU2: intake.json is rewritten whole, so keep the client's last layout a prior intake recorded
    # (the engine's page.build runs this writer again before every page build).
    previous = read_json_object(a.run_dir / "intake.json") or {}
    last_layout = previous.get("last_layout")
    if isinstance(last_layout, str) and last_layout.strip():
        intake["last_layout"] = last_layout
    (a.run_dir / "intake.json").write_text(json.dumps(intake, indent=2) + "\n", encoding="utf-8")
    if answers_doc is not None:
        try:
            brand_path = brand_colors.record_from_answers(a.run_dir, a.answers_file)
            print(f"wrote {brand_path} from the answers file (palette_status="
                  f"{(brand_colors._json(brand_path) or {}).get('palette_status')})")
        except ValueError as exc:
            print(f"NOTE brand colors: {exc}. No wireframe, mockup or image stage may start until the client "
                  f"gives colors or the safe default is applied (python3 scripts/brand_colors.py check).")
        for t in intake["to_confirm"]:
            print(f"TO CONFIRM {t['id']}: {t['reason']}")
    if a.design_system == 2:
        apply_single_cta_brand_flag(a.run_dir, a.brand_file)
    for line in size_lines:
        print(line)
    print(f"wrote {a.run_dir / 'intake.json'} (image_engine={intake['image_engine']})")
    if launch_prepared is not None:
        _updates, artifacts = launch_prepared
        launch_context.write_artifacts(a.run_dir, artifacts)
        print(f"launch profile {launch_context.PROFILE_NAME} imported: "
              f"{', '.join(sorted(artifacts))} written under {a.run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
