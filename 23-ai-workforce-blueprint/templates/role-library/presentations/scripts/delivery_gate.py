#!/usr/bin/env python3
"""
delivery_gate.py — MECHANICAL last-mile delivery enforcer (R9-F9 fix).

Until now the client-facing last mile (AF-DH1 seven-file whitelist, the GHL upload
record, and the SOP 9.4 ground-truth destination check) was DOCTRINE-ONLY: the codes
AF-DELIVER / AF-DH1 / AF-DELIVERY-COMPLETE are enforced_by "closeout_gate" with a
null py_symbol, and gate_integrity_check.py (Guard A) exempts non-build_deck codes.
So the only mechanical bundle gate was build_deck.py's AF-BUNDLE-COMPLETE over the
TEN-file operator build bundle in ~/Downloads — the actual client package
(delivery/[DECK_SLUG]-FINAL/, the SEVEN whitelisted files) had no coded enforcer and
relied on the Concierge agent obeying the SOPs. This script closes that gap.

It mechanically enforces, over a run dir:
  1. AF-DH1 — delivery/[DECK_SLUG]-FINAL/ contains EXACTLY the seven whitelisted,
     correctly-named client files and NOTHING else (no extras, no working/ dirs,
     no .md guide/speech, pptx/pdf carry the -FINAL suffix).
  2. GHL upload record — when the resolved delivery_plan.json carries a `ghl`
     destination, working/checkpoints/media_library.json must carry a non-null
     `pptx_ghl_media_id` (the upload actually happened, not just planned).
  3. SOP 9.4 ground-truth — every destination in delivery_plan.json is verified:
     a `mac_downloads` destination's `verify_anchor` file exists on disk; a `ghl`
     destination has its upload id; a `drive` destination has its file ids.

The in-pipeline run-dir helper delivery_gate(run_dir) DEFERS (pass, "not at delivery
stage") when neither the delivery package dir nor a delivery_plan.json exists — a
pre-delivery render must not be blocked. A delivery that was ATTEMPTED (plan present)
but is missing/partial FAILS.

================================================================================
OUT-OF-BAND DELIVERY BOUNDARY GATE (the #1 fix — fail-closed artifact inspection).
================================================================================
Every other enforcement gate lives INSIDE the pipeline, so an agent whose routing
fails can HAND-BUILD a deck (python-pptx / Pillow / Google-Slides, native overlaid
text, no kie.ai images) and SHIP it, bypassing everything. gate_delivered_artifact()
closes that hole by inspecting the SHIPPED ARTIFACT itself — regardless of how it was
produced — and is FAIL-CLOSED:

  (1) ARTIFACT PROVENANCE — open the delivered .pptx/.pdf. A canonical deck is
      full-bleed kie.ai images with the words BAKED IN, so it has NO selectable body
      text. Any SELECTABLE native on-slide text (a <a:t> run in a real slide part, or
      embedded fonts + text operators in the PDF) means the deck was hand-built /
      overlaid -> REJECT (AF-OVERLAY-DELIVERED). An unreadable artifact cannot be
      proven kie-baked -> REJECT (AF-NOT-KIE-RENDERED).
  (2) KIE PROVENANCE — require a real kie.ai taskId per slide in the process
      manifest's render record; no taskIds -> the images were not kie-rendered ->
      REJECT (AF-NOT-KIE-RENDERED).
  (3) NO-RUN-DIR FAIL-CLOSED — a deck with no governed run dir
      (working/checkpoints/process_manifest.json) was hand-built OUTSIDE
      run_signature_deck.py -> REJECT (AF-NO-RUN-DIR). (The legacy run-dir helper
      delivery_gate() still defers pre-delivery; the BOUNDARY gate never does.)
  (4) BUNDLE-COMPLETENESS — require the full deliverable set (deck + presenter speech
      + audio + presenter guide + teleprompter + GoHighLevel upload record) before
      delivery; missing siblings -> REJECT (AF-BUNDLE-COMPLETE). This is why a partial
      "1 of 12" delivery is impossible.

The ONLY bypass is an explicit, LOGGED owner_skip_approval token (reuse of the audited
canonical_render_guard token: owner_approved:true + approved_by + reason + gate=<AF
code> + a non-empty owner_msg_id that presentation_job.approvals.verify resolves to a
REAL owner-authored message) recorded in process_manifest.json of a GOVERNED run dir.
An owner_skip_approval.json beside the artifact is NOT read. AF-NO-RUN-DIR is never
waivable: a deck with no run folder cannot be delivered on a typed token (D-28). No
agent may self-approve.

ZERO third-party deps (stdlib json / re / os / sys / zipfile / zlib / pathlib /
argparse / tempfile only) so it runs identically in the repo and on a deployed client
box — it does NOT rely on python-pptx being installed.

PUBLIC API (imported by test_preflight.py + run_signature_deck.py):
    delivery_gate(run_dir: Path) -> tuple[bool, list[str]]
        in-pipeline run-dir helper (AF-DH1 / upload-record / destination). Defers
        pre-delivery; the CLI prints "DELIVERY GATE: NOT CHECKED — no package and no
        plan yet" and --json carries the field "deferred": true.
    gate_delivered_artifact(artifact_path, run_dir=None) -> tuple[bool, list[str]]
        the FAIL-CLOSED delivery boundary gate over the SHIPPED ARTIFACT.
    inspect_pptx_artifact(pptx_path) -> list[tuple[str, str]]
    inspect_pdf_artifact(pdf_path) -> list[tuple[str, str]]
    check_kie_provenance(run_dir) -> str
    check_af_dh1(package_dir: Path) -> str   # "" on pass, reason on fail
    find_client_package(run_dir: Path) -> Path | None

EXIT CODES (CLI):
    0 — delivery complete (or deferred: pre-delivery), gate clean.
    1 — one or more last-mile / boundary failures.
    2 — could not run (bad args / unreadable run dir).

USAGE:
    python3 delivery_gate.py <run_dir>
    python3 delivery_gate.py --artifact <deck.pptx> [--run-dir <dir>]
    python3 delivery_gate.py --selftest      # built-in pass + fail fixtures
"""

import argparse
import json
import os
import re
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

# ---------------------------------------------------------------------------
# W02-B4 (MASTER Part 8 FIX 3 + FIX 4 wiring): delivery_gate imports BOTH
# sibling single-source modules so its filename maps derive from the canon
# instead of being hand-maintained copies that drift:
#
#   * presentation_job.deliverable_floors — the ONE scaled presenter-guide
#     floor, guide_floor(n) = max(1600*n, 12000) (replaces any inline
#     max(51200*n//34, 8192) re-derivation in gate-side checks).
#   * presentation_job.deliverable_paths  — the ONE key -> canonical run-dir
#     relative path map (CANONICAL_PATHS / deliverable_path), cross-checked
#     against deliverables.DELIVERABLE_AUDIT_SPEC by that module's --audit.
#
# Both imports are GUARDED and both derive their runtime values through
# presentation_job.deliverables (the U05 whitelist canon): if a sibling has
# not landed on a mid-roll box the gate still runs on the spec-derived views
# below — never on a stale hand-copied literal.
# ---------------------------------------------------------------------------
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

try:
    from presentation_job.deliverable_floors import (  # noqa: F401
        BYTES_PER_SLIDE,
        MIN_BYTES_ABSOLUTE,
        guide_floor,
    )
except ImportError:  # pragma: no cover - mid-roll box without the floors module
    guide_floor = None
    BYTES_PER_SLIDE = None
    MIN_BYTES_ABSOLUTE = None

try:
    from presentation_job.deliverable_paths import (  # noqa: F401
        CANONICAL_PATHS,
        deliverable_path,
    )
except ImportError:  # pragma: no cover - mid-roll box without the paths module
    CANONICAL_PATHS = None
    deliverable_path = None


def gate_guide_floor(n_slides):
    """Gate-side scaled presenter-guide floor for an n-slide deck, from THE one
    source (deliverable_floors.guide_floor). Same fail-loud contract as
    deliverables.scaled_guide_floor: a gate that cannot compute the real floor
    must refuse, never silently fall back to the raw 51_200 reference value
    that made short decks structurally unpassable (F36/F43d)."""
    if guide_floor is None:
        raise RuntimeError(
            "presentation_job.deliverable_floors is unavailable — the scaled "
            "guide floor cannot be computed at the delivery gate. Restore the "
            "module (fleet roll incomplete).")
    return guide_floor(n_slides)


# ---------------------------------------------------------------------------
# CANONICAL delivery-gate rejection exception. Defined HERE (the gate module,
# stdlib-only, no dependency on ghl_media* — so no import cycle) and imported by
# BOTH the lowest GHL upload chokepoint (the Presentations `ghl_media.upload_media`
# gated wrapper) and the transport (`ghl_media_push.py`). A single class identity
# means `except DeliveryGateRejected` catches a rejection raised at EITHER layer.
# Fail-closed: when this is raised, NOTHING is uploaded.
# ---------------------------------------------------------------------------
class DeliveryGateRejected(RuntimeError):
    """Raised when the out-of-band delivery boundary gate rejects a DECK artifact at a
    transport / the lowest GHL upload chokepoint. Fail-closed: the upload does NOT
    happen. Carries the gate reasons."""

    def __init__(self, reasons):
        self.reasons = list(reasons)
        super().__init__("DELIVERY BOUNDARY GATE REJECTED the deck — refusing to upload "
                         "to GHL:\n  - " + "\n  - ".join(str(r) for r in self.reasons))

# Blocklist substrings/suffixes (belt-and-suspenders mirror of SOP 9.0 step 3b).
BLOCKLIST_SUFFIXES = (
    ".py", ".log", ".txt", "_manifest.json", "_qc_log.json", "_run.log",
    "QC-FINAL.md",
)
FORBIDDEN_SUBDIRS = frozenset({
    "working", "prompts", "images", "renders", "qc", "scripts", "checkpoints",
})

# ---------------------------------------------------------------------------
# Boundary-gate auto-fail codes — EXACT strings. AF-NO-RUN-DIR + AF-NOT-KIE-RENDERED
# are NEW codes registered in PIPELINE-MANIFEST.autofails (check_script -> this file)
# and the MASTER ruleset Section 5. AF-OVERLAY-DELIVERED + AF-BUNDLE-COMPLETE are
# REUSED (already registered) at the delivery boundary.
# ---------------------------------------------------------------------------
AF_NO_RUN_DIR = "AF-NO-RUN-DIR"
AF_NOT_KIE_RENDERED = "AF-NOT-KIE-RENDERED"
AF_OVERLAY_DELIVERED = "AF-OVERLAY-DELIVERED"
AF_BUNDLE_COMPLETE = "AF-BUNDLE-COMPLETE"

# ---------------------------------------------------------------------------
# U020 — C2 GHL upload gate staging. Three-stage rollout (Rule 3.5):
#   stage 1  UPLOAD_GATE_WARN_ONLY = True (default). The gate runs, its reasons are
#            printed and counted, and they are NOT appended to `reasons`. The count is
#            the work list.
#   stage 2  U012's P9.2-GHL-UPLOAD produces the ledger on every new run; drive the
#            count to zero.
#   stage 3  flip UPLOAD_GATE_WARN_ONLY to False. Now a missing upload REJECTS the
#            delivery. Exit criterion: U012 an ancestor of main, plus a zero warn count
#            across the golden corpus.
# ---------------------------------------------------------------------------
UPLOAD_GATE_WARN_ONLY = False

# sync_check.py LOCKSTEP — HOLE B / C1 emission registry. sync_check scans every
# script named in an autofails[].check_script for `"code": "AF-..."` emission dicts
# and FAILS (exit 4) if any emitted code is not registered in the manifest. This
# block makes the EXACT set of codes this gate can emit machine-discoverable. Every
# entry below MUST stay registered in PIPELINE-MANIFEST.autofails. Do NOT add a
# `"code": "AF-..."` literal anywhere else in this file for an unregistered code.
_EMITTED_AF_CODES = (
    {"code": "AF-NO-RUN-DIR"},        # no governed run dir -> hand-built outside pipeline
    {"code": "AF-NOT-KIE-RENDERED"},  # no kie.ai taskId per slide / unreadable artifact
    {"code": "AF-OVERLAY-DELIVERED"}, # selectable native on-slide text (overlay, not baked)
    {"code": "AF-BUNDLE-COMPLETE"},   # deliverable set incomplete (missing siblings)
)

# A taskId that is not a real kie.ai bake (mirrors build_deck.py's I14 gate).
_BAD_TASK_IDS = frozenset({None, "", "native", "placeholder", "none", "null", "n/a"})

# ---------------------------------------------------------------------------
# U019 — D02 (RATIFIED 2026-07-26) makes the teleprompter a sixth client-package
# file. `required` below already carries all six keys — the manifest's
# client_package_files set and this whitelist must never drift apart (Site 2 /
# Site 15). But every deck already delivered was packaged under the pre-D02
# whitelist (no teleprompter file), so flipping straight to a hard six-file
# requirement would reject every historical package dir on sight. Three-stage
# rollout (Rule 3.5), mirroring UPLOAD_GATE_WARN_ONLY:
#   stage 1  CLIENT_PACKAGE_WARN_ONLY = {"teleprompter_html"} (default, shipped
#            here). A missing teleprompter_html is reported as a WARNING
#            (printed, not appended to the failure reason) and check_af_dh1
#            still returns "" (pass). Count the warnings across the corpus.
#   stage 2  U012's P7-TELEPROMPTER produces the file on every new run, and the
#            delivery step copies it into the package dir. Drive the warning
#            count to zero.
#   stage 3  set CLIENT_PACKAGE_WARN_ONLY = frozenset(). A missing teleprompter
#            now REJECTS the delivery like every other required file. Exit
#            criterion: a zero warn count across the golden corpus.
# Land stage 1 only. Do NOT set this to frozenset() in the same commit that
# adds the sixth key — that is stage 3, and it is deliberately deferred.
# Feature L2-G (P9.6-WEBINAR-VIDEO) adds the webinar as a SEVENTH client-package key.
# It is warn-only at stage 1 for the same reason the teleprompter was: every deck
# already delivered predates the webinar, so a hard seven-file requirement would
# reject every historical package dir on sight. Drive the warning count to zero
# across the corpus, then promote to frozenset() in a separate change.
# ---------------------------------------------------------------------------
CLIENT_PACKAGE_WARN_ONLY = frozenset()

# ---------------------------------------------------------------------------
# W02-B4 (FIX 4): the client-package name -> key map is DERIVED from the U05
# canonical spec (presentation_job.deliverables.DELIVERABLE_AUDIT_SPEC), not
# hand-maintained. A spec entry is a client-package file iff its key is in
# CLIENT_PACKAGE_KEYS below; its package filename comes from the spec's
# filename_template — an exact name when the template carries no {deck_slug},
# otherwise an endswith() suffix match on the slug-stripped template
# ("{deck_slug}-FINAL.pptx" -> "-FINAL.pptx"). Changing a filename in the
# canon now automatically changes it here — the two can no longer drift.
# ---------------------------------------------------------------------------
CLIENT_PACKAGE_KEYS = frozenset({
    "deck_pptx", "deck_pdf", "guide_pdf", "speech_pdf", "audio_mp3",
    "teleprompter_html", "webinar_mp4",
})


def _client_package_name_map() -> dict:
    """Build the client-package filename map from the canonical spec.
    Returns {match_name_or_suffix: key}; suffix entries start with '-'."""
    from presentation_job.deliverables import DELIVERABLE_AUDIT_SPEC
    name_map = {}
    for spec in DELIVERABLE_AUDIT_SPEC:
        key = spec["key"]
        if key not in CLIENT_PACKAGE_KEYS:
            continue
        template = spec["filename_template"]
        if "{deck_slug}" in template:
            # The mp4 itself lives in GHL via the v3 tier; the client package
            # carries a reference copy as <deck_slug>-WEBINAR.mp4 (same rule
            # the old hand-written if-chain encoded for webinar_mp4).
            name_map[template.replace("{deck_slug}", "")] = key
        else:
            name_map[template] = key
    return name_map


try:
    _CLIENT_PACKAGE_NAME_MAP = _client_package_name_map()
except ImportError:  # pragma: no cover - canon module unreadable: fail loud, not stale
    raise


def _categorize(name: str) -> str:
    """Return the client-package category for a filename, or '' if not whitelisted.
    Derived from DELIVERABLE_AUDIT_SPEC (see _client_package_name_map)."""
    for match, key in _CLIENT_PACKAGE_NAME_MAP.items():
        if match.startswith("-"):
            if name.endswith(match):
                return key
        elif name == match:
            return key
    return ""


# ---------------------------------------------------------------------------
# PD-203 (1): a whitelisted NAME is not a deliverable. The U05 canon carries a
# byte floor AND the leading bytes each kind must start with; the gate now reads
# the floor from the canon and checks the head of every found file. Leading-byte
# rules are the canon's own magic_bytes/magic_offset where it carries them, plus
# the two the canon leaves to a content scan: audio accepts an MPEG frame sync
# (0xFF 0xEx) as well as ID3, and HTML must open a tag that says html/doctype.
# Stdlib only.
# ---------------------------------------------------------------------------
try:
    from presentation_job.deliverables import (
        DELIVERABLE_AUDIT_SPEC as _DELIVERABLE_AUDIT_SPEC,
    )
except ImportError:  # pragma: no cover - canon module unreadable: fail loud, not stale
    raise

_AUDIT_SPEC_BY_KEY = {s["key"]: s for s in _DELIVERABLE_AUDIT_SPEC}

_HTML_OPENINGS = (b"<html", b"<!doctype")

def _leading_ok(cat: str, head: bytes) -> bool:
    """True when `head` (the first bytes of the file) is what this kind must start
    with. deck = ZIP container, PDFs = %PDF, audio = ID3 or an MPEG frame sync,
    HTML = an opening html/doctype tag, video = the ftyp box at offset 4."""
    if cat == "deck_pptx":
        return head.startswith(b"PK\x03\x04")
    if cat in ("deck_pdf", "guide_pdf", "speech_pdf"):
        return head.startswith(b"%PDF")
    if cat == "audio_mp3":
        return head.startswith(b"ID3") or (
            len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    if cat == "teleprompter_html":
        low = head[:512].lower()
        return any(marker in low for marker in _HTML_OPENINGS)
    if cat == "webinar_mp4":
        return head[4:8] == b"ftyp"
    return False

def _leading_desc(cat: str) -> str:
    return {
        "deck_pptx": "a ZIP/OOXML container (PK\\x03\\x04)",
        "deck_pdf": "a PDF (%PDF)",
        "guide_pdf": "a PDF (%PDF)",
        "speech_pdf": "a PDF (%PDF)",
        "audio_mp3": "an MP3 (ID3 tag or MPEG frame sync)",
        "teleprompter_html": "an HTML document (<!DOCTYPE or <html)",
        "webinar_mp4": "an MP4 (ftyp box at offset 4)",
    }.get(cat, "the bytes this kind must start with")

def check_af_dh1(package_dir: Path) -> str:
    """AF-DH1 hygiene gate over the resolved client package dir. Returns '' on PASS,
    or a specific failure reason. Enforces: exactly the seven whitelisted client files,
    correctly named; no extra/wrongly-named file; no forbidden subdir; pptx/pdf carry
    the -FINAL suffix; no .md guide/speech; and — PD-203 — every found file clears the
    DELIVERABLE_AUDIT_SPEC byte floor for its slot and starts with the bytes that kind
    requires. (teleprompter_html is warn-only at stage 1 — see CLIENT_PACKAGE_WARN_ONLY.)"""
    if not package_dir.is_dir():
        return f"AF-DH1: client package dir {package_dir} does not exist"
    found = {}
    for child in sorted(package_dir.iterdir()):
        nm = child.name
        if child.is_dir():
            if nm in FORBIDDEN_SUBDIRS:
                return f"AF-DH1: forbidden dev directory in client package: {nm}/"
            return f"AF-DH1: unexpected subdirectory in client package: {nm}/"
        # Format check: a .md guide/speech is an explicit fail (must be .pdf).
        low = nm.lower()
        if low.endswith(".md") and ("presenter-guide" in low or "presenters-speech" in low
                                    or "presenter-speech" in low):
            return f"AF-DH1: guide/speech present as .md (must be .pdf): {nm}"
        for bad in BLOCKLIST_SUFFIXES:
            if nm.endswith(bad):
                return f"AF-DH1: blocklisted dev artifact in client package: {nm}"
        cat = _categorize(nm)
        if not cat:
            return f"AF-DH1: file not on the seven-item whitelist: {nm}"
        if cat in found:
            return (f"AF-DH1: two files map to the same client slot {cat!r}: "
                    f"{found[cat]} + {nm}")
        # PD-203 (1): the name is not the deliverable — the FILE must clear the
        # canon's byte floor and start with the bytes its kind requires.
        spec = _AUDIT_SPEC_BY_KEY.get(cat) or {}
        floor = int(spec.get("min_bytes") or 0)
        size = child.stat().st_size
        if floor and size < floor:
            return (f"AF-DH1: {nm} is {size} bytes, below the {floor}-byte floor "
                    f"for {cat} in DELIVERABLE_AUDIT_SPEC")
        try:
            with child.open("rb") as fh:
                head = fh.read(512)
        except OSError as exc:
            return f"AF-DH1: {nm} could not be read ({exc}) — fail-closed"
        if not _leading_ok(cat, head):
            return (f"AF-DH1: {nm} does not start with the bytes a {cat} must — "
                    f"expected {_leading_desc(cat)}, got {head[:8]!r}")
        found[cat] = nm
    # W02-B4 (FIX 4): the required set is CLIENT_PACKAGE_KEYS — the same derived
    # set _categorize's map was built from — not a second hand-maintained literal.
    required = set(CLIENT_PACKAGE_KEYS)
    missing = required - set(found)
    hard_missing = missing - CLIENT_PACKAGE_WARN_ONLY
    warn_missing = missing & CLIENT_PACKAGE_WARN_ONLY
    if warn_missing:
        # Stage 1 (Rule 3.5): a warn-only key's absence is reported but does not fail
        # the gate. The count across the corpus is the stage-2 work list.
        print(f"AF-DH1 WARN: client package is missing {', '.join(sorted(warn_missing))} "
              f"(warn-only stage 1 — will be required at stage 3)")
    if hard_missing:
        return (f"AF-DH1: client package is incomplete — missing "
                f"{', '.join(sorted(hard_missing))} (have: {', '.join(sorted(found.values())) or 'nothing'})")
    return ""


def find_client_package(run_dir: Path):
    """Locate the single delivery/[DECK_SLUG]-FINAL/ client package dir, or None."""
    delivery = run_dir / "delivery"
    if not delivery.is_dir():
        return None
    candidates = [p for p in delivery.iterdir() if p.is_dir() and p.name.endswith("-FINAL")]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        return None
    # Ambiguous: more than one -FINAL package. Caller treats None-with-many as a fail.
    return candidates  # type: ignore[return-value]


def _load_json(path: Path):
    try:
        return json.loads(path.read_text())
    except Exception:  # noqa: BLE001
        return None


def _check_destinations(run_dir: Path, plan: dict) -> list:
    """SOP 9.4 ground-truth: every resolved destination must be verifiable."""
    reasons = []
    dests = plan.get("destinations") or []
    if not isinstance(dests, list) or not dests:
        reasons.append("SOP-9.4: delivery_plan.json has no resolved destinations")
        return reasons
    media = _load_json(run_dir / "working" / "checkpoints" / "media_library.json") or {}
    for d in dests:
        if not isinstance(d, dict):
            reasons.append(f"SOP-9.4: malformed destination entry: {d!r}")
            continue
        dtype = d.get("type")
        if dtype == "mac_downloads":
            anchor = d.get("verify_anchor") or ""
            ap = Path(anchor.replace("~", str(Path.home()), 1)) if anchor.startswith("~") else Path(anchor)
            if not anchor:
                reasons.append("SOP-9.4: mac_downloads destination has no verify_anchor")
            elif not ap.is_file():
                reasons.append(f"SOP-9.4: mac_downloads verify_anchor missing on disk: {anchor}")
        elif dtype == "ghl":
            # U020: the unconditional GHL upload obligation now lives in _bundle_completeness
            # (gate_ghl_media_complete). This branch is the plan-consistency check: did the
            # upload record match what the delivery_plan promised? It is correctly conditional
            # on the plan declaring a ghl destination, and deleting it would remove a working
            # check (Law 15).
            if not media.get("pptx_ghl_media_id"):
                reasons.append("AF-DELIVER/GHL: ghl destination resolved but "
                               "media_library.json has no pptx_ghl_media_id (upload record absent)")
        elif dtype == "drive":
            ids = plan.get("drive_file_ids") or media.get("drive_file_ids")
            if not ids:
                reasons.append("SOP-9.4: drive destination resolved but no drive_file_ids recorded")
        else:
            reasons.append(f"SOP-9.4: unknown/unimplemented destination type: {dtype!r}")
    return reasons


# ===========================================================================
# OUT-OF-BAND DELIVERY BOUNDARY GATE — inspects the SHIPPED ARTIFACT, fail-closed.
# ===========================================================================
# (1) ARTIFACT PROVENANCE — selectable-text detection (stdlib only, no python-pptx).
# ---------------------------------------------------------------------------
_AT_RE = re.compile(r"<a:t>(.*?)</a:t>", re.S)          # PPTX on-slide text runs
_TAG_RE = re.compile(r"<[^>]+>")


def inspect_pptx_artifact(pptx_path):
    """Open the delivered .pptx as the OOXML zip it MUST be and inspect every real
    ppt/slides/slideN.xml part for SELECTABLE native on-slide text (<a:t> runs). A
    canonical deck is full-bleed kie.ai gpt-image-2-6 images with the words BAKED IN —
    so a real slide part has NO non-empty <a:t> run (speaker notes live in a separate
    ppt/notesSlides part and are allowed). Any selectable on-slide text means the deck
    was hand-built / overlaid (python-pptx add_textbox, Google Slides / Keynote
    export), not kie-rendered.

    Returns a list of (af_code, reason). Stdlib zipfile + re only — runs on any box
    with no python-pptx dependency. Fail-closed: an artifact that cannot be opened as
    an OOXML package is REJECTED (it cannot be proven kie-baked)."""
    findings = []
    try:
        zf = zipfile.ZipFile(str(pptx_path))
    except Exception:  # noqa: BLE001
        return [(AF_NOT_KIE_RENDERED,
                 f"AF-NOT-KIE-RENDERED: delivered .pptx {pptx_path.name} is not a readable "
                 "OOXML package — it cannot be proven to be a kie-baked image-only deck "
                 "(fail-closed; a hand-built decoy is rejected).")]
    try:
        names = zf.namelist()
        slide_xmls = [n for n in names
                      if n.startswith("ppt/slides/slide") and n.endswith(".xml")
                      and "/_rels/" not in n]
        if not slide_xmls:
            findings.append((AF_NOT_KIE_RENDERED,
                f"AF-NOT-KIE-RENDERED: {pptx_path.name} has no ppt/slides/slideN.xml parts "
                "— not a real rendered deck (fail-closed)."))
            return findings
        offenders = []
        for n in sorted(slide_xmls):
            try:
                xml = zf.read(n).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                continue
            for raw in _AT_RE.findall(xml):
                txt = _TAG_RE.sub("", raw).strip()
                if txt:
                    offenders.append(f"{n.split('/')[-1]}:{txt[:48]!r}")
        if offenders:
            findings.append((AF_OVERLAY_DELIVERED,
                f"AF-OVERLAY-DELIVERED: {pptx_path.name} carries SELECTABLE native on-slide "
                "text (<a:t> runs) instead of words baked into a kie.ai image — "
                + "; ".join(offenders[:8])
                + ". A canonical deck is full-bleed gpt-image-2-6 images with NO selectable "
                "body text; this deck was HAND-BUILT (python-pptx / Google Slides / overlay), "
                "not kie-rendered. REJECTED."))
    finally:
        zf.close()
    return findings


# PDF provenance — embedded fonts + text-showing operators both present = selectable
# text. A canonical image-only PDF (exported from an image-only deck) has neither.
_PDF_FONT_RE = re.compile(rb"/(?:BaseFont|FontFile\d?)\b|/Type\s*/Font\b")
_PDF_BT_RE = re.compile(rb"\bBT\b")
_PDF_TJ_RE = re.compile(rb"(?:Tj|TJ)\b")
_PDF_STREAM_RE = re.compile(rb"stream\r?\n(.*?)endstream", re.S)


def _pdf_text_blobs(raw):
    """Yield the raw bytes plus every flate-inflated content stream, so text operators
    are visible whether or not the producer compressed the page content."""
    yield raw
    for m in _PDF_STREAM_RE.finditer(raw):
        blob = m.group(1)
        for attempt in (blob, blob.strip(b"\r\n")):
            try:
                yield zlib.decompress(attempt)
                break
            except Exception:  # noqa: BLE001
                continue


def inspect_pdf_artifact(pdf_path):
    """Best-effort, stdlib-only provenance read of a delivered .pdf. A canonical deck
    PDF is exported from an image-only .pptx: image XObjects, NO embedded fonts, NO
    text-showing operators. We REJECT only on STRONG evidence of real selectable text —
    BOTH an embedded font resource (/BaseFont | /FontFile | /Type /Font) AND BT...Tj/TJ
    text operators — so a genuinely image-only PDF is never false-failed. Returns a
    list of (af_code, reason)."""
    findings = []
    try:
        raw = pdf_path.read_bytes()
    except Exception:  # noqa: BLE001
        return [(AF_NOT_KIE_RENDERED,
                 f"AF-NOT-KIE-RENDERED: {pdf_path.name} is unreadable — cannot prove it is "
                 "an image-only kie-baked deck (fail-closed).")]
    if not raw.startswith(b"%PDF"):
        return [(AF_NOT_KIE_RENDERED,
                 f"AF-NOT-KIE-RENDERED: {pdf_path.name} is not a PDF (no %PDF header) — "
                 "fail-closed.")]
    has_font = bool(_PDF_FONT_RE.search(raw))
    has_text_ops = any(_PDF_BT_RE.search(b) and _PDF_TJ_RE.search(b)
                       for b in _pdf_text_blobs(raw))
    if has_font and has_text_ops:
        findings.append((AF_OVERLAY_DELIVERED,
            f"AF-OVERLAY-DELIVERED: {pdf_path.name} carries SELECTABLE text (embedded font "
            "resource + BT...Tj/TJ text-showing operators) instead of words baked into "
            "kie.ai images. A canonical deck PDF is image-only — no fonts, no text "
            "operators. This PDF was HAND-BUILT / overlaid, not exported from a kie-rendered "
            "image-only deck. REJECTED."))
    return findings


# ---------------------------------------------------------------------------
# (2) KIE PROVENANCE — a real kie.ai taskId per rendered slide in the manifest.
# ---------------------------------------------------------------------------
def check_kie_provenance(run_dir):
    """AF-NOT-KIE-RENDERED. Require that the process manifest's render record maps every
    slide to a REAL kie.ai taskId (not native / placeholder / empty). Mirrors the
    on-disk signal build_deck.write_process_manifest emits. Returns "" on pass, else a
    reason. A run dir with no render record / no taskIds means the images were NOT
    kie-rendered."""
    run_dir = Path(run_dir)
    pm = run_dir / "working" / "checkpoints" / "process_manifest.json"
    if not pm.is_file():
        return (f"{AF_NOT_KIE_RENDERED}: no working/checkpoints/process_manifest.json — the "
                "deck carries NO kie.ai render record, so not one slide can be proven "
                "kie-baked. A canonical deck records a kie taskId per slide.")
    obj = _load_json(pm)
    if not isinstance(obj, dict):
        return (f"{AF_NOT_KIE_RENDERED}: process_manifest.json is unreadable / not JSON — "
                "kie provenance cannot be proven (fail-closed).")
    phases = obj.get("phases")
    recs = [p for p in phases if isinstance(p, dict) and p.get("phase") == "render"] \
        if isinstance(phases, list) else []
    if not recs:
        return (f"{AF_NOT_KIE_RENDERED}: process_manifest.json carries no phase=='render' "
                "record written by build_deck.py — these slides were never baked via kie.ai.")
    rec = recs[-1]
    slides = rec.get("slides")
    if not isinstance(slides, list) or not slides:
        return (f"{AF_NOT_KIE_RENDERED}: the render record carries no per-slide entries — no "
                "slide maps to a kie.ai taskId.")
    bad, real = [], 0
    for entry in slides:
        if not isinstance(entry, dict):
            bad.append("a per-slide entry is malformed (not an object)")
            continue
        tid = entry.get("taskId")
        norm = tid.strip().lower() if isinstance(tid, str) else tid
        if norm in _BAD_TASK_IDS:
            bad.append(f"slide {entry.get('slide')!r}: taskId={tid!r} is not a real kie task id")
        else:
            real += 1
    if real == 0:
        return (f"{AF_NOT_KIE_RENDERED}: NO slide carries a real kie.ai taskId — the images "
                "were not kie-rendered (native / placeholder render). " + "; ".join(bad[:6]))
    if bad:
        return (f"{AF_NOT_KIE_RENDERED}: one or more slides lack a real kie.ai taskId — "
                + "; ".join(bad[:6]))
    return ""


# ---------------------------------------------------------------------------
# Governed-run-dir resolution + owner-skip token (the ONLY bypass).
# ---------------------------------------------------------------------------
def _is_governed(d):
    return (d is not None and Path(d).is_dir()
            and (Path(d) / "working" / "checkpoints" / "process_manifest.json").is_file())


def _resolve_governed_run_dir(artifact_path, run_dir):
    """Return the governed run dir for this artifact, or None. A governed run dir
    carries working/checkpoints/process_manifest.json. Prefer an explicit governed
    run_dir; else walk up from the artifact (the client package lives at
    run_dir/delivery/[slug]-FINAL/). None => no governed run dir => fail-closed."""
    if _is_governed(run_dir):
        return Path(run_dir)
    try:
        cur = Path(artifact_path).resolve().parent
    except Exception:  # noqa: BLE001
        return None
    for _ in range(8):
        if _is_governed(cur):
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None

# ---------------------------------------------------------------------------
# New-builder deck provenance (the runner in scripts/runner/): the same boundary
# question as the old engine's papers, answered from the new builder's own records:
# RUN.json + ledger.jsonl, the real KIE task id for every slide picture, and the
# new builder's own R53 deck rule (`runner.bundle._deck`). Old-engine checks above
# are untouched; this branch runs only for a folder that has RUN.json + ledger.
# ---------------------------------------------------------------------------
_NEW_RUNNER_ARTIFACTS = ("delivery/deck.pptx", "delivery/deck.pdf")

def _is_new_runner_run(d):
    try:
        root = Path(d)
        run = _load_json(root / "RUN.json")
    except Exception:  # noqa: BLE001
        return False
    return (root.is_dir() and isinstance(run, dict) and isinstance(run.get("run"), str)
            and (root / "ledger.jsonl").is_file())

def _resolve_runner_run_dir(artifact_path, run_dir):
    """The new builder's run folder for this artifact, or None. Only a folder with
    RUN.json (a run name) and ledger.jsonl counts."""
    if _is_new_runner_run(run_dir):
        return Path(run_dir).resolve()
    try:
        cur = Path(artifact_path).resolve().parent
    except Exception:  # noqa: BLE001
        return None
    for _ in range(8):
        if _is_new_runner_run(cur):
            return cur.resolve()
        if cur.parent == cur:
            break
        cur = cur.parent
    return None

def _runner_kie_reasons(root: Path) -> list:
    """AF-NOT-KIE-RENDERED: every slide in the new builder's outline has a real KIE
    task id and a landed picture in the run's own ledger."""
    try:
        from runner import bundle as runner_bundle
        from runner.ledger import read_lines
        numbers = runner_bundle.slide_numbers(root)
    except Exception as exc:  # noqa: BLE001 — fail-closed
        return [f"{AF_NOT_KIE_RENDERED}: the new builder's outline could not be read "
                f"({type(exc).__name__}) — kie provenance cannot be proven (fail-closed)."]
    if not numbers:
        return [f"{AF_NOT_KIE_RENDERED}: the new builder's outline names no slides — "
                "kie provenance cannot be proven (fail-closed)."]
    try:
        lines = read_lines(root / "ledger.jsonl")
    except Exception as exc:  # noqa: BLE001
        return [f"{AF_NOT_KIE_RENDERED}: the new builder's ledger is unreadable "
                f"({type(exc).__name__}) — fail-closed."]
    real, landed = {}, {}
    for line in lines:
        m = re.fullmatch(r"picture/slide-(\d+)", str(line.get("unit") or ""))
        if not m:
            continue
        n = int(m.group(1))
        if line.get("event") in ("submitted", "resent", "found_by_tag"):
            tid = line.get("task_id")
            norm = tid.strip().lower() if isinstance(tid, str) else tid
            if norm not in _BAD_TASK_IDS:
                real[n] = str(tid)
        if line.get("event") == "done" and line.get("file") == "renders/slide-%03d.png" % n:
            landed[n] = True
    missing = [n for n in numbers if n not in real or n not in landed]
    if missing:
        return [f"{AF_NOT_KIE_RENDERED}: the new builder's ledger has no real kie.ai task id "
                f"and landed picture for slide {missing[0]} — the images were not kie-rendered "
                "(fail-closed)."]
    return []

def _runner_deck_reasons(artifact_path, root: Path) -> list:
    """AF-NOT-KIE-RENDERED / AF-BUNDLE-COMPLETE for a new-builder deck artifact."""
    try:
        rel = Path(artifact_path).resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        rel = ""
    if rel not in _NEW_RUNNER_ARTIFACTS:
        return [f"{AF_NOT_KIE_RENDERED}: the new-builder gate accepts only the deck's own "
                f"delivery/deck.pptx or delivery/deck.pdf, not {Path(artifact_path).name} "
                "(fail-closed)."]
    try:
        from runner import bundle as runner_bundle
        problems = runner_bundle._deck(root)
    except Exception as exc:  # noqa: BLE001
        return [f"{AF_NOT_KIE_RENDERED}: the new builder's deck rule could not be evaluated "
                f"({type(exc).__name__}) — fail-closed."]
    reasons = []
    for problem in problems:
        unit = problem.get("unit")
        code = AF_BUNDLE_COMPLETE if unit == "pdf/deck" else AF_NOT_KIE_RENDERED
        reasons.append(f"{code}: the new builder's deck rule failed for {unit}: {problem.get('reason')}")
    reasons.extend(_runner_kie_reasons(root))
    return reasons


def _coerce_owner_skip(raw):
    out = {}
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return out
    for rec in raw:
        if not isinstance(rec, dict):
            continue
        approved = rec.get("owner_approved") is True or rec.get("approved") is True
        gate = rec.get("gate") or rec.get("af_code") or rec.get("phase_id")
        # PD-203 (2): a typed token is not an owner. The schema requires a
        # non-empty owner_msg_id; without one the record authorizes nothing.
        if (approved and gate
                and str(rec.get("approved_by", "")).strip()
                and str(rec.get("reason", "")).strip()
                and str(rec.get("owner_msg_id", "")).strip()):
            out[str(gate)] = rec
    return out

def _verify_owner_skips(index, run_dir):
    """PD-203 (2): with a run folder, a token counts ONLY when
    presentation_job.approvals.verify accepts it (its owner_msg_id resolves to a
    real owner-authored message). Unverifiable / undetermined -> dropped."""
    if run_dir is None or not index:
        return {}
    try:
        from presentation_job.approvals import verify as _verify
    except Exception:  # noqa: BLE001 — approvals absent: fail closed, no waiver
        return {}
    out = {}
    for gate, rec in index.items():
        try:
            _verify(rec, Path(run_dir))
        except Exception:  # noqa: BLE001 — forged / undetermined: authorizes nothing
            continue
        out[gate] = rec
    return out

def _load_owner_skips(run_dir):
    """Load logged owner_skip_approval tokens from a GOVERNED run dir's
    process_manifest.json. Reuses the audited canonical_render_guard loader (which
    already calls presentation_job.approvals.verify on every token) when it is
    importable; otherwise reads the manifest here and verifies each token through
    the same approvals.verify. A malformed / owner_approved:false / unverifiable
    token authorizes nothing. PD-203 (3): a token file placed BESIDE the artifact is
    no longer a source — an out-of-pipeline deck has no governed run dir, and
    AF-NO-RUN-DIR is not waivable (D-28)."""
    skips = {}
    if run_dir is not None:
        try:
            import canonical_render_guard as crg  # noqa: WPS433
            skips.update(crg.load_owner_skip_approvals(Path(run_dir)))
        except Exception:  # noqa: BLE001
            pm = Path(run_dir) / "working" / "checkpoints" / "process_manifest.json"
            obj = _load_json(pm) or {}
            index = _coerce_owner_skip(
                obj.get("owner_skip_approval", obj.get("owner_skip_approvals", [])))
            skips.update(_verify_owner_skips(index, run_dir))
    return skips


def _lead_af_code(reason):
    m = re.match(r"\s*(AF-[A-Z0-9]+(?:-[A-Z0-9]+)*)", reason)
    return m.group(1) if m else ""


# ---------------------------------------------------------------------------
# (4) BUNDLE-COMPLETENESS — the FULL deliverable set must be present.
# ---------------------------------------------------------------------------
def _bundle_completeness(run_dir, *, verify_destinations: bool = True):
    """Require the full deliverable set before delivery: the seven-file client package
    (deck pptx + deck pdf + presenter guide + presenter speech + audio + teleprompter + webinar,
    via AF-DH1 — all seven are hard-required, see
    CLIENT_PACKAGE_WARN_ONLY), the GoHighLevel upload record + destination ground-truth
    (via delivery_gate), AND the teleprompter deliverable somewhere in the run dir
    (this glob, independent of AF-DH1). A bare run dir at the delivery boundary that
    never assembled a package/plan is INCOMPLETE (this is the 1-of-12 partial-delivery
    failure). Returns a list of AF-coded reasons.

    verify_destinations=False is the PRE-TRANSPORT subset (used when the boundary gate
    runs INSIDE a transport — ghl_media_push.py / the SOP copy step — BEFORE the upload):
    the AF-DH1 seven-file package (all seven are hard-required) is still
    required, but the SOP-9.4
    destination ground-truth (the GHL upload record / mac anchor) is skipped, because
    that upload is exactly what the transport is ABOUT to perform — verifying it
    pre-upload would be circular. The artifact-intrinsic gates (overlay / kie / no-run-
    dir) are unaffected and still fully apply in gate_delivered_artifact."""
    run_dir = Path(run_dir)
    reasons = []
    # delivery_gate() returns (True, []) for BOTH a clean-complete delivery AND a
    # pre-delivery DEFER (no package AND no plan). At the delivery boundary a deck is
    # being shipped, so a DEFER means the bundle was never assembled — REJECT it.
    pkg = find_client_package(run_dir)
    plan_exists = (run_dir / "working" / "checkpoints" / "delivery_plan.json").is_file()
    if pkg is None and not plan_exists:
        reasons.append(f"{AF_BUNDLE_COMPLETE}: a deck artifact is being delivered but no "
                       "delivery/[DECK_SLUG]-FINAL/ client package and no delivery_plan.json "
                       "exist — the full deliverable set (deck + presenter speech + audio + "
                       "presenter guide + teleprompter + GoHighLevel upload record) was "
                       "never assembled. REJECTED.")
    else:
        _ok, dg = delivery_gate(run_dir, verify_destinations=verify_destinations)
        reasons.extend(dg)
        if verify_destinations:
            # C2: the GHL upload is an obligation, not an agent's option. The unconditional,
            # per-asset gate already exists — ghl_media_push.gate_ghl_media_complete (:316-388) —
            # and had zero programmatic callers. LAZY import: ghl_media_push imports this module at
            # module level (:58), so a top-level import here is circular. delivery_gate already
            # uses this pattern for ghl_media (:940) and canonical_render_guard (:489).
            try:
                import ghl_media_push
                ok_upload, upload_reasons = ghl_media_push.gate_ghl_media_complete(run_dir)
            except Exception as exc:  # noqa: BLE001 — fail-closed
                ok_upload, upload_reasons = False, [
                    f"{AF_BUNDLE_COMPLETE}: the GHL media-upload gate could not be evaluated "
                    f"({exc!r}) — fail-closed. An unverifiable upload is not an upload."]
            if not ok_upload:
                if UPLOAD_GATE_WARN_ONLY:
                    # Stage 1: gate runs, findings exist, but NOT appended to reasons.
                    # The count is the work list. Stage 3 flips to fail-closed.
                    pass
                else:
                    reasons.extend(upload_reasons)
    # Teleprompter sibling (part of the full presentation experience).
    # W02-B4 (FIX 4): the expected sibling filename comes from the canon —
    # deliverable_paths.CANONICAL_PATHS['teleprompter_html'] when the paths
    # module has landed, else the U05 spec's own filename_template — so a
    # rename in the canon cannot leave this glob stale.
    tele_expected = None
    try:
        if CANONICAL_PATHS and "teleprompter_html" in (CANONICAL_PATHS or {}):
            tele_expected = Path(CANONICAL_PATHS["teleprompter_html"]).name
    except Exception:  # noqa: BLE001 — a broken canon must not crash the gate
        tele_expected = None
    if not tele_expected:
        from presentation_job.deliverables import DELIVERABLE_AUDIT_SPEC
        tele_expected = next(
            s["filename_template"] for s in DELIVERABLE_AUDIT_SPEC
            if s["key"] == "teleprompter_html")
    tele_stem = tele_expected.rsplit(".", 1)[0]
    tele = []
    for pat in (f"**/*{tele_stem}*.html", f"**/*{tele_stem.upper()}*.html",
                f"**/*{tele_stem}*.pdf", f"**/*{tele_stem.upper()}*.pdf",
                "**/*teleprompter*.html", "**/*TELEPROMPTER*.html",
                "**/*teleprompter*.pdf", "**/*TELEPROMPTER*.pdf"):
        tele.extend(run_dir.glob(pat))
    if not tele:
        reasons.append(f"{AF_BUNDLE_COMPLETE}: the teleprompter deliverable "
                       "(teleprompter*.html/pdf) is absent from the run dir — the full "
                       "presentation experience is incomplete. REJECTED.")
    return reasons


# ---------------------------------------------------------------------------
# THE BOUNDARY GATE — fail-closed, runs for EVERY deck regardless of how produced.
# ---------------------------------------------------------------------------
def gate_delivered_artifact(artifact_path, run_dir=None, *, verify_destinations: bool = True):
    """FAIL-CLOSED delivery boundary gate over the SHIPPED ARTIFACT. Returns
    (ok, reasons). ok is False on any unwaived rejection. Inspects the artifact itself
    (selectable text / kie provenance / bundle completeness) so a hand-built or overlay
    deck cannot be delivered no matter how it was produced. The ONLY bypass is a logged
    owner_skip_approval token (gate=<AF code>); an agent may NOT self-approve.

    verify_destinations defaults to True (the full delivery-boundary check, e.g. at
    run_signature_deck.py P9-DELIVER, where the uploads have already happened). Call it
    with verify_destinations=False from a TRANSPORT (ghl_media_push.py before it uploads
    a deck, or the SOP copy/send step) so the gate runs BEFORE the deck leaves the box:
    every artifact-intrinsic gate (AF-OVERLAY-DELIVERED / AF-NOT-KIE-RENDERED /
    AF-NO-RUN-DIR) plus the AF-DH1 seven-file package (all seven are hard-required)
    are enforced, while
    the SOP-9.4 destination ground-truth (the very upload the transport is about to do)
    is deferred — so a hand-built / overlay / no-run-dir deck is REJECTED at the
    transport without the chicken-and-egg of demanding the upload record before the
    upload."""
    artifact_path = Path(artifact_path)
    if not artifact_path.is_file():
        return False, [f"{AF_NO_RUN_DIR}: delivery artifact does not exist: {artifact_path}"]
    suffix = artifact_path.suffix.lower()
    if suffix not in (".pptx", ".pdf"):
        return False, [f"{AF_NOT_KIE_RENDERED}: delivery artifact is not a .pptx/.pdf deck: "
                       f"{artifact_path.name} (fail-closed)."]

    resolved = _resolve_governed_run_dir(artifact_path, run_dir)
    runner_dir = None if resolved is not None else _resolve_runner_run_dir(artifact_path, run_dir)
    owner_skips = _load_owner_skips(resolved)

    def waived(code):
        return code in owner_skips

    reasons = []

    # (3) NO-RUN-DIR FAIL-CLOSED — a deck with no governed run dir was hand-built
    # OUTSIDE run_signature_deck.py. This is the flip of the legacy pre-delivery defer.
    # PD-203 (3) + D-28: this is NOT waivable, even by a fully-shaped owner token — a
    # deck with no run folder is never delivered on a typed token. The new builder's own
    # run folder (RUN.json + ledger.jsonl) is checked by its own rules in _runner_deck_reasons.
    if resolved is None and runner_dir is None:
        return False, [
            f"{AF_NO_RUN_DIR}: no governed run dir "
            "(working/checkpoints/process_manifest.json) could be resolved for "
            f"{artifact_path.name}. A deck with no governed run dir was hand-built "
            "OUTSIDE run_signature_deck.py and CANNOT be delivered. AF-NO-RUN-DIR is "
            "not waivable (D-28): run the deck through run_signature_deck.py."]

    # (1) ARTIFACT PROVENANCE — selectable-text / unreadable-artifact inspection.
    prov = inspect_pptx_artifact(artifact_path) if suffix == ".pptx" \
        else inspect_pdf_artifact(artifact_path)
    for code, reason in prov:
        if waived(code):
            reasons.append(f"NOTE: {code} waived by owner_skip_approval.")
        else:
            reasons.append(reason)

    # (2) KIE PROVENANCE + (4) BUNDLE — require a governed run dir to evaluate.
    if resolved is not None:
        kie = check_kie_provenance(resolved)
        if kie:
            reasons.append(f"NOTE: {AF_NOT_KIE_RENDERED} waived by owner_skip_approval."
                           if waived(AF_NOT_KIE_RENDERED) else kie)
        for r in _bundle_completeness(resolved, verify_destinations=verify_destinations):
            code = _lead_af_code(r) or AF_BUNDLE_COMPLETE
            if waived(code) or waived(AF_BUNDLE_COMPLETE):
                reasons.append(f"NOTE: {code} waived by owner_skip_approval.")
            else:
                reasons.append(r)
    elif runner_dir is not None:
        # (2) + (4) for the new builder: its own deck R53 rule and the KIE task ids in
        # its ledger (never waived; the new builder has no owner_skip_approval papers).
        reasons.extend(_runner_deck_reasons(artifact_path, runner_dir))

    hard = [r for r in reasons if not r.startswith("NOTE")]
    return (len(hard) == 0), reasons


def _deferred_run(run_dir) -> bool:
    """PD-203 (4): True when no delivery has been attempted yet — no client package
    dir AND no delivery_plan.json. The CLI turns this into the explicit NOT CHECKED
    line and the --json field deferred: true (the 2-tuple public API is unchanged)."""
    run_dir = Path(run_dir)
    return (find_client_package(run_dir) is None
            and not (run_dir / "working" / "checkpoints" / "delivery_plan.json").is_file())


def delivery_gate(run_dir: Path, *, verify_destinations: bool = True):
    """Mechanical last-mile gate. Returns (ok, reasons). Defers (ok=True, []) when no
    delivery has been attempted yet (no package dir AND no delivery_plan.json) — the
    CLI reports that state as "NOT CHECKED", never as a pass (PD-203 (4)).

    verify_destinations=False runs the PRE-TRANSPORT subset: AF-DH1 package hygiene + any
    recorded af_dh1_triggered flag, but SKIPS the SOP-9.4 destination ground-truth (the
    GHL upload record / mac anchor / drive ids) and the "no delivery_plan.json yet"
    complaint — because when the boundary gate fires INSIDE a transport (before the
    upload/copy), those destinations are exactly what is about to be written, so
    verifying them first would be circular."""
    run_dir = Path(run_dir)
    plan_path = run_dir / "working" / "checkpoints" / "delivery_plan.json"
    pkg = find_client_package(run_dir)
    plan_exists = plan_path.is_file()

    if pkg is None and not plan_exists:
        return True, []  # pre-delivery render — defer.

    if isinstance(pkg, list):
        return False, [f"AF-DH1: more than one *-FINAL client package under delivery/: "
                       f"{', '.join(p.name for p in pkg)}"]

    reasons = []
    if pkg is None:
        reasons.append("AF-DH1: a delivery_plan.json exists but no delivery/[DECK_SLUG]-FINAL/ "
                       "client package was assembled")
    else:
        dh1 = check_af_dh1(pkg)
        if dh1:
            reasons.append(dh1)

    if plan_exists:
        plan = _load_json(plan_path)
        if plan is None:
            reasons.append("SOP-9.4: working/checkpoints/delivery_plan.json is unreadable / not JSON")
        else:
            if plan.get("af_dh1_triggered"):
                reasons.append(f"AF-DH1: delivery_plan records af_dh1_triggered: "
                               f"{plan.get('af_dh1_details', 'unspecified')}")
            if verify_destinations:
                reasons.extend(_check_destinations(run_dir, plan))
    elif verify_destinations:
        reasons.append("SOP-9.4: client package exists but no delivery_plan.json "
                       "(destination resolution never ran)")

    return (len(reasons) == 0), reasons


# ---------------------------------------------------------------------------
# SELF-TEST — built-in pass + fail fixtures (no external deps, no network).
# ---------------------------------------------------------------------------
def _minimal_file_bytes(cat: str) -> bytes:
    """PD-203 (5): a REAL minimal file for a client-package slot — the leading bytes
    its kind requires + zero padding to the DELIVERABLE_AUDIT_SPEC byte floor. The
    fixtures use this so cases B-G exercise the byte/magic checks instead of the old
    one-byte placeholders that the name-only gate accepted."""
    floor = int((_AUDIT_SPEC_BY_KEY.get(cat) or {}).get("min_bytes") or 0)
    prefix = {
        "deck_pdf": b"%PDF-1.4\n",
        "guide_pdf": b"%PDF-1.4\n",
        "speech_pdf": b"%PDF-1.4\n",
        "audio_mp3": b"ID3\x04\x00\x00\x00\x00\x00\x00",
        "teleprompter_html": b"<!DOCTYPE html><html><body></body></html>",
        "webinar_mp4": b"\x00\x00\x00\x18ftypisom",
    }.get(cat, b"")
    return prefix + b"\x00" * max(0, floor - len(prefix))

def _write_minimal(path: Path, cat: str) -> Path:
    path.write_bytes(_minimal_file_bytes(cat))
    return path

def _mk_pkg(base: Path, files):
    d = base / "delivery" / "demo-deck-FINAL"
    d.mkdir(parents=True, exist_ok=True)
    for nm in files:
        cat = _categorize(nm)
        if cat == "deck_pptx":
            _mk_pptx(d / nm, with_text=False)
        elif cat:
            _write_minimal(d / nm, cat)
        else:
            (d / nm).write_text("x")  # deliberately not a whitelisted slot
    return d


def _write_plan(base: Path, plan):
    p = base / "working" / "checkpoints"
    p.mkdir(parents=True, exist_ok=True)
    (p / "delivery_plan.json").write_text(json.dumps(plan))


def _write_media(base: Path, media):
    p = base / "working" / "checkpoints"
    p.mkdir(parents=True, exist_ok=True)
    (p / "media_library.json").write_text(json.dumps(media))


# U019 (D02, ratified 2026-07-26): the six-file client package; Feature L2-G adds the
# webinar video as a SEVENTH client-package file. Named CLIENT_PACKAGE, not SIX, so a
# future addition does not have to rename it again.
CLIENT_PACKAGE = ["demo-deck-FINAL.pptx", "demo-deck-FINAL.pdf", "PRESENTER-GUIDE.pdf",
                  "PRESENTERS-SPEECH.pdf", "PRESENTER-AUDIO.mp3",
                  "presenter-teleprompter.html", "demo-deck-WEBINAR.mp4"]

_SLIDE_IMG_ONLY = (
    '<?xml version="1.0"?><p:sld xmlns:p="x" xmlns:a="y"><p:cSld><p:spTree>'
    '<p:pic><p:blipFill><a:blip r:embed="rId2"/></p:blipFill></p:pic>'
    '</p:spTree></p:cSld></p:sld>')
_SLIDE_WITH_TEXT = (
    '<?xml version="1.0"?><p:sld xmlns:p="x" xmlns:a="y"><p:cSld><p:spTree>'
    '<p:sp><p:txBody><a:p><a:r><a:t>Hand-built headline overlay</a:t></a:r>'
    '</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>')


def _mk_pptx(path: Path, with_text: bool):
    """Write a minimal OOXML .pptx zip with one slide part — image-only or with a
    selectable <a:t> text run — using stdlib zipfile only (no python-pptx). PD-203 (5):
    one stored pad entry lifts the archive over the DELIVERABLE_AUDIT_SPEC byte floor,
    so a fixture deck is a real deliverable by size as well as by magic bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    floor = int(_AUDIT_SPEC_BY_KEY["deck_pptx"]["min_bytes"])
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("ppt/slides/slide1.xml",
                    _SLIDE_WITH_TEXT if with_text else _SLIDE_IMG_ONLY)
        zf.writestr("pad.bin", b"\x00" * floor, compress_type=zipfile.ZIP_STORED)
    return path


def _write_render_manifest(base: Path, task_ids):
    """Write a process_manifest.json render record with the given per-slide taskIds."""
    p = base / "working" / "checkpoints"
    p.mkdir(parents=True, exist_ok=True)
    rec = {"phase": "render", "output_slide_count": len(task_ids),
           "slides": [{"slide": i + 1, "taskId": t} for i, t in enumerate(task_ids)]}
    (p / "process_manifest.json").write_text(json.dumps({"phases": [rec]}))


def _mk_full_run(base: Path, with_text=False, task_ids=("kie-1",), teleprompter=True):
    """Assemble a complete governed run dir: 6-file client package (deck.pptx baked as
    an OOXML zip, including the teleprompter — U019/D02), GHL upload record + plan, a
    render manifest with kie taskIds, and a run-dir teleprompter sibling. Returns the
    path to the delivered deck .pptx.

    teleprompter=True writes the teleprompter to BOTH places a client-package file must
    exist: the package copy at delivery/demo-deck-FINAL/presenter-teleprompter.html (so
    check_af_dh1 sees it) and the run-dir copy at working/teleprompter/teleprompter.html
    (so _bundle_completeness's independent glob still sees it, and CASE K still fails
    when it is absent). teleprompter=False writes NEITHER copy, so CASE K keeps proving
    what it claims."""
    pkg = base / "delivery" / "demo-deck-FINAL"
    pkg.mkdir(parents=True, exist_ok=True)
    deck = _mk_pptx(pkg / "demo-deck-FINAL.pptx", with_text=with_text)
    for nm in ("demo-deck-FINAL.pdf", "PRESENTER-GUIDE.pdf",
               "PRESENTERS-SPEECH.pdf", "PRESENTER-AUDIO.mp3",
               "demo-deck-WEBINAR.mp4"):
        _write_minimal(pkg / nm, _categorize(nm))
    # Complete GHL upload record (R3 U09 ten-piece contract): the per-deck
    # folder id, per-slide PNG uploads, and the final PPTX upload — the HARD
    # closeout gate (ghl_media_push.gate_ghl_media_complete) requires all three
    # once the webinar joined the required client-package set.
    _write_media(base, {
        "pptx_ghl_media_id": "gid",
        "ghl_folder_id": "root",
        "slides": [{"slide_number": 1, "local_path": "working/slides/slide-01.png",
                    "ghl_media_id": "img1"}],
    })
    _write_plan(base, {"destinations": [
        {"type": "ghl", "status": "uploaded"},
        {"type": "mac_downloads", "verify_anchor": str(deck)},
    ]})
    _write_render_manifest(base, list(task_ids))
    if teleprompter:
        _write_minimal(pkg / "presenter-teleprompter.html", "teleprompter_html")
        tp = base / "working" / "teleprompter"
        tp.mkdir(parents=True, exist_ok=True)
        _write_minimal(tp / "teleprompter.html", "teleprompter_html")
    return deck


def _selftest() -> int:
    fails = []

    # CASE A — pre-delivery render (nothing) -> DEFER (ok, no reasons), and the
    # deferral is identifiable so the CLI can say NOT CHECKED (PD-203 (4)).
    with tempfile.TemporaryDirectory() as t:
        ok, reasons = delivery_gate(Path(t))
        if not ok or reasons:
            fails.append(f"A defer: expected ok/empty, got ok={ok} reasons={reasons}")
        if not _deferred_run(Path(t)):
            fails.append("A defer: _deferred_run did not report the empty run dir")

    # CASE B — clean 6-file package + verified GHL + mac anchor -> PASS.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        pkg = _mk_pkg(base, CLIENT_PACKAGE)
        _write_media(base, {"pptx_ghl_media_id": "abc123"})
        _write_plan(base, {"destinations": [
            {"type": "ghl", "ghl_folder_id": "root", "status": "uploaded"},
            {"type": "mac_downloads", "verify_anchor": str(pkg / "demo-deck-FINAL.pptx")},
        ]})
        ok, reasons = delivery_gate(base)
        if not ok:
            fails.append(f"B pass: expected PASS, got reasons={reasons}")

    # CASE C — extra .md draft in the package -> AF-DH1 FAIL.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        pkg = _mk_pkg(base, CLIENT_PACKAGE + ["notes-draft.md"])
        _write_media(base, {"pptx_ghl_media_id": "abc"})
        _write_plan(base, {"destinations": [{"type": "ghl"}]})
        ok, reasons = delivery_gate(base)
        if ok or not any("AF-DH1" in r for r in reasons):
            fails.append(f"C extra-md: expected AF-DH1 FAIL, got ok={ok} reasons={reasons}")

    # CASE D — singular legacy speech name in client package -> AF-DH1 FAIL (whitelist plural).
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        bad_five = ["demo-deck-FINAL.pptx", "demo-deck-FINAL.pdf", "PRESENTER-GUIDE.pdf",
                    "PRESENTER-SPEECH.pdf", "PRESENTER-AUDIO.mp3"]
        _mk_pkg(base, bad_five)
        _write_media(base, {"pptx_ghl_media_id": "abc"})
        _write_plan(base, {"destinations": [{"type": "ghl"}]})
        ok, reasons = delivery_gate(base)
        if ok or not any("AF-DH1" in r for r in reasons):
            fails.append(f"D singular-speech: expected AF-DH1 FAIL, got ok={ok} reasons={reasons}")

    # CASE E — ghl destination but NO upload record -> FAIL.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        _mk_pkg(base, CLIENT_PACKAGE)
        _write_media(base, {})  # no pptx_ghl_media_id
        _write_plan(base, {"destinations": [{"type": "ghl", "status": "pending"}]})
        ok, reasons = delivery_gate(base)
        if ok or not any("pptx_ghl_media_id" in r for r in reasons):
            fails.append(f"E no-upload-record: expected GHL FAIL, got ok={ok} reasons={reasons}")

    # CASE F — mac_downloads verify_anchor missing on disk -> FAIL.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        _mk_pkg(base, CLIENT_PACKAGE)
        _write_plan(base, {"destinations": [
            {"type": "mac_downloads", "verify_anchor": str(base / "delivery" / "nope.pptx")},
        ]})
        ok, reasons = delivery_gate(base)
        if ok or not any("verify_anchor missing" in r for r in reasons):
            fails.append(f"F missing-anchor: expected SOP-9.4 FAIL, got ok={ok} reasons={reasons}")

    # CASE G — package incomplete (missing audio) -> AF-DH1 FAIL.
    # Exclude by NAME, not by slice position: CLIENT_PACKAGE's last element is now
    # the teleprompter, not the audio file — a positional [:-1] would silently drop
    # the wrong file and stop testing what this case's name says it tests.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        _mk_pkg(base, [f for f in CLIENT_PACKAGE if f != "PRESENTER-AUDIO.mp3"])  # no audio
        _write_plan(base, {"destinations": [{"type": "ghl"}]})
        _write_media(base, {"pptx_ghl_media_id": "abc"})
        ok, reasons = delivery_gate(base)
        if ok or not any("AF-DH1" in r and "missing" in r for r in reasons):
            fails.append(f"G incomplete: expected AF-DH1 missing FAIL, got ok={ok} reasons={reasons}")

    # === OUT-OF-BAND BOUNDARY GATE (gate_delivered_artifact) ===

    # CASE H — clean image-only deck + full governed run dir -> PASS.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        deck = _mk_full_run(base, with_text=False, task_ids=("kie-aaa", "kie-bbb"))
        # render manifest has 2 slides but package deck has 1 — align taskIds to 1.
        _write_render_manifest(base, ["kie-aaa"])
        ok, reasons = gate_delivered_artifact(deck, base)
        if not ok:
            fails.append(f"H boundary-pass: expected PASS, got {reasons}")

    # CASE H2 — selectable native on-slide text -> AF-OVERLAY-DELIVERED REJECT.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        deck = _mk_full_run(base, with_text=True, task_ids=("kie-aaa",))
        ok, reasons = gate_delivered_artifact(deck, base)
        if ok or not any("AF-OVERLAY-DELIVERED" in r for r in reasons):
            fails.append(f"H2 overlay: expected AF-OVERLAY-DELIVERED REJECT, got ok={ok} {reasons}")

    # CASE I — no governed run dir (deck in a bare dir) -> AF-NO-RUN-DIR REJECT.
    with tempfile.TemporaryDirectory() as t:
        deck = _mk_pptx(Path(t) / "loose-deck.pptx", with_text=False)
        ok, reasons = gate_delivered_artifact(deck, None)
        if ok or not any("AF-NO-RUN-DIR" in r for r in reasons):
            fails.append(f"I no-run-dir: expected AF-NO-RUN-DIR REJECT, got ok={ok} {reasons}")

    # CASE J — render record with a native (non-kie) taskId -> AF-NOT-KIE-RENDERED.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        deck = _mk_full_run(base, with_text=False, task_ids=("kie-aaa",))
        _write_render_manifest(base, ["native"])  # not a real kie bake
        ok, reasons = gate_delivered_artifact(deck, base)
        if ok or not any("AF-NOT-KIE-RENDERED" in r for r in reasons):
            fails.append(f"J not-kie: expected AF-NOT-KIE-RENDERED REJECT, got ok={ok} {reasons}")

    # CASE K — missing teleprompter sibling -> AF-BUNDLE-COMPLETE REJECT.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        deck = _mk_full_run(base, with_text=False, task_ids=("kie-aaa",), teleprompter=False)
        ok, reasons = gate_delivered_artifact(deck, base)
        if ok or not any("AF-BUNDLE-COMPLETE" in r and "teleprompter" in r for r in reasons):
            fails.append(f"K bundle: expected AF-BUNDLE-COMPLETE teleprompter REJECT, got ok={ok} {reasons}")

    # CASE L — PD-203 (3) + D-28: a typed token beside the artifact is NOT an owner.
    # A deck with no governed run folder is REJECTED even with an adjacent
    # owner_skip_approval.json present, and a token with no owner_msg_id authorizes
    # nothing at the schema level.
    with tempfile.TemporaryDirectory() as t:
        deck = _mk_pptx(Path(t) / "loose-deck.pptx", with_text=False)
        (Path(t) / "owner_skip_approval.json").write_text(json.dumps({
            "owner_approved": True, "gate": "AF-NO-RUN-DIR",
            "approved_by": "owner", "reason": "audited out-of-band delivery",
            "owner_msg_id": "msg-123"}))
        ok, reasons = gate_delivered_artifact(deck, None)
        if ok or not any("AF-NO-RUN-DIR" in r for r in reasons):
            fails.append(f"L owner-skip: expected AF-NO-RUN-DIR REJECT despite the "
                         f"adjacent token, got ok={ok} {reasons}")
        if _coerce_owner_skip({"owner_approved": True, "gate": "AF-NO-RUN-DIR",
                               "approved_by": "owner",
                               "reason": "audited out-of-band delivery"}):
            fails.append("L owner-skip: a token with no owner_msg_id was accepted")

    # CASE M — a non-zip / decoy .pptx -> AF-NOT-KIE-RENDERED (fail-closed).
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        _mk_full_run(base, with_text=False, task_ids=("kie-aaa",))
        decoy = base / "delivery" / "demo-deck-FINAL" / "demo-deck-FINAL.pptx"
        decoy.write_bytes(b"\x89PNG not a real pptx")  # a renamed image, not OOXML
        ok, reasons = gate_delivered_artifact(decoy, base)
        if ok or not any("AF-NOT-KIE-RENDERED" in r for r in reasons):
            fails.append(f"M decoy: expected AF-NOT-KIE-RENDERED REJECT, got ok={ok} {reasons}")

    # === PRE-TRANSPORT MODE (verify_destinations=False) — the gate the transport runs ===

    # CASE N — PRE-TRANSPORT: a clean governed deck whose GHL upload has NOT happened
    # yet (no pptx_ghl_media_id, plan ghl destination still pending). It MUST PASS the
    # pre-transport gate (the upload is what the transport is about to do) while the FULL
    # gate FAILS on the missing upload record — proving the transport gate is not
    # chicken-and-egg yet stays fail-closed on real provenance.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        deck = _mk_full_run(base, with_text=False, task_ids=("kie-aaa",))
        _write_render_manifest(base, ["kie-aaa"])
        _write_media(base, {})  # GHL upload record not written yet (transport pending)
        _write_plan(base, {"destinations": [
            {"type": "ghl", "status": "pending"},
            {"type": "mac_downloads", "verify_anchor": str(deck)},
        ]})
        ok_pre, r_pre = gate_delivered_artifact(deck, base, verify_destinations=False)
        if not ok_pre:
            fails.append(f"N pre-transport-pass: expected PASS pre-transport, got {r_pre}")
        ok_full, r_full = gate_delivered_artifact(deck, base, verify_destinations=True)
        if ok_full or not any("pptx_ghl_media_id" in r for r in r_full):
            fails.append(f"N full-fail: expected FULL gate to FAIL on missing upload "
                         f"record, got ok={ok_full} {r_full}")

    # CASE O — PRE-TRANSPORT still REJECTS a hand-built overlay deck: artifact provenance
    # is unaffected by verify_destinations, so a transport cannot ship an overlay deck.
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        deck = _mk_full_run(base, with_text=True, task_ids=("kie-aaa",))
        ok, reasons = gate_delivered_artifact(deck, base, verify_destinations=False)
        if ok or not any("AF-OVERLAY-DELIVERED" in r for r in reasons):
            fails.append(f"O pre-transport-overlay: expected AF-OVERLAY-DELIVERED REJECT, "
                         f"got ok={ok} {reasons}")

    # === LOWEST GHL UPLOAD CHOKEPOINT — the direct-upload_media bypass is BLOCKED (v16.1.2) ===
    # CASE P — a deck handed straight to ghl_media.upload_media (the function
    # push_deck_media wraps) WITHOUT going through the gate must be REJECTED, and the HTTP
    # opener that would perform the POST must NEVER be reached (nothing uploaded). This is
    # the exact residual bypass the verifier found. Guarded so a box without the sibling
    # Skill-48 canonical module degrades to a NOTE rather than a false failure.
    try:
        import ghl_media as _ghl  # noqa: WPS433 — the gated upload chokepoint wrapper
    except Exception as exc:  # noqa: BLE001
        print(f"  NOTE: P direct-upload bypass case skipped — ghl_media unimportable ({exc!r})")
    else:
        with tempfile.TemporaryDirectory() as t:
            loose = _mk_pptx(Path(t) / "loose-deck.pptx", with_text=False)  # no governed run dir
            posted = []

            def _sentinel(req, timeout):  # must never be reached for an ungated deck
                posted.append(1)
                raise AssertionError("HTTP opener reached — a deck was POSTed UNGATED")

            raised = None
            try:
                _ghl.upload_media(str(loose), "loc", "loose-deck.pptx", "pit", opener=_sentinel)
            except Exception as exc:  # noqa: BLE001
                raised = exc
            if raised is None:
                fails.append("P direct-upload bypass: ghl_media.upload_media(deck) did NOT "
                             "raise — the ungated-deck bypass is OPEN")
            elif type(raised).__name__ != "DeliveryGateRejected":
                fails.append(f"P direct-upload bypass: expected DeliveryGateRejected, got {raised!r}")
            if posted:
                fails.append("P direct-upload bypass: the HTTP opener was invoked — a deck "
                             "was uploaded despite the gate")
        # CASE P2 — an ordinary image handed to the SAME chokepoint is UNAFFECTED: it is not
        # a deck, so no gate runs and it uploads via the canonical path even with no run dir.
        with tempfile.TemporaryDirectory() as t:
            png = Path(t) / "slide-01.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)  # real PNG magic bytes

            class _Resp:
                def getcode(self):
                    return 200

                def read(self):
                    return b'{"fileId":"img_1","url":"https://storage.googleapis.com/msgsndr/x"}'

            try:
                res = _ghl.upload_media(str(png), "loc", "Slide 01 v1", "pit",
                                        opener=lambda r, t: _Resp())
            except Exception as exc:  # noqa: BLE001
                fails.append(f"P2 image-unaffected: ordinary image upload raised {exc!r}")
            else:
                if not isinstance(res, dict) or res.get("fileId") != "img_1":
                    fails.append(f"P2 image-unaffected: expected a clean upload, got {res!r}")

    if fails:
        print("delivery_gate selftest -> FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("delivery_gate selftest -> PASS (18 cases: A defer/pass, B clean-pass, "
          "C extra-md, D singular, E no-upload, F missing-anchor, G incomplete, "
          "H boundary-clean-pass, H2 overlay, I no-run-dir, J not-kie, K bundle, "
          "L owner-skip, M decoy, N pre-transport-upload-pending-pass, "
          "O pre-transport-overlay-reject, P direct-upload_media(deck)-BLOCKED, "
          "P2 image-unaffected)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Mechanical last-mile delivery gate (R9-F9) "
                                 "+ out-of-band fail-closed delivery boundary gate.")
    ap.add_argument("run_dir", nargs="?", help="presentation run directory")
    ap.add_argument("--artifact", help="the SHIPPED deck artifact (.pptx/.pdf) to gate "
                    "at the delivery boundary (fail-closed)")
    ap.add_argument("--run-dir", dest="run_dir_opt", help="governed run dir for --artifact")
    ap.add_argument("--pre-transport", action="store_true",
                    help="PRE-TRANSPORT mode for --artifact: run the boundary gate BEFORE a "
                    "deck leaves the box (the SOP copy/upload step). Enforces artifact "
                    "provenance (AF-OVERLAY-DELIVERED / AF-NOT-KIE-RENDERED / AF-NO-RUN-DIR) "
                    "+ the AF-DH1 seven-file package (all seven are hard-required), "
                    "but DEFERS the SOP-9.4 "
                    "destination ground-truth (the upload this transport is about to do). "
                    "Use this in delivery-concierge-sops.md before any cp/upload/send; the "
                    "full destination check runs later at run_signature_deck.py P9-DELIVER.")
    ap.add_argument("--selftest", action="store_true", help="run built-in fixtures")
    ap.add_argument("--json", action="store_true", help="emit JSON result")
    args = ap.parse_args()

    if args.selftest:
        return _selftest()

    # OUT-OF-BAND BOUNDARY MODE — inspect the shipped artifact, fail-closed.
    if args.artifact:
        rd = args.run_dir_opt or args.run_dir
        ok, reasons = gate_delivered_artifact(args.artifact, rd,
                                              verify_destinations=not args.pre_transport)
        if args.json:
            print(json.dumps({"ok": ok, "reasons": reasons}, indent=2))
        else:
            if ok:
                print("DELIVERY BOUNDARY GATE: PASS (artifact provenance + kie + bundle clean)")
                for r in reasons:
                    print("  -", r)  # NOTEs (owner-skip waivers) surface here.
            else:
                print("DELIVERY BOUNDARY GATE: REJECTED")
                for r in reasons:
                    print("  -", r)
        return 0 if ok else 1

    if not args.run_dir:
        ap.error("run_dir is required (or use --artifact / --selftest)")
    rd = Path(args.run_dir)
    if not rd.is_dir():
        print(f"delivery_gate: run_dir not a directory: {rd}", file=sys.stderr)
        return 2
    ok, reasons = delivery_gate(rd)
    deferred = ok and not reasons and _deferred_run(rd)
    if args.json:
        print(json.dumps({"ok": ok, "deferred": deferred, "reasons": reasons}, indent=2))
    else:
        if deferred:
            print("DELIVERY GATE: NOT CHECKED — no package and no plan yet")
        elif ok:
            print("DELIVERY GATE: PASS (last mile complete)")
        else:
            print("DELIVERY GATE: FAIL")
            for r in reasons:
                print("  -", r)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
