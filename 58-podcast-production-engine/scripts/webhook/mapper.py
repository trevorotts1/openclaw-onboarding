#!/usr/bin/env python3
# =============================================================================
# PODCAST PRODUCTION ENGINE :: DETERMINISTIC INTAKE MAPPER
# webhook-design.md Section 4 (payload mapping by MEANING, not by field name)
# -----------------------------------------------------------------------------
# The same intake survey can arrive through a Convert and Flow (GoHighLevel)
# workflow webhook action, Make.com, n8n, or a direct sender. Field names,
# casing, and nesting all differ. This mapper is a DETERMINISTIC normalization
# layer (no language model, no Model Context Protocol) that runs before anything
# else touches the payload. Determinism is what makes the canonical hash stable,
# and stability is what makes dedup real (job_key.py).
#
# Algorithm (Section 4.2, in order, first hit wins per field):
#   1. Container flattening: root, then customData, data, body, payload, contact,
#      fields, answers; one level at a time, deeper nesting walked only inside
#      these known containers.
#   2. Exact alias match (per-field alias tables in aliases.json).
#   3. Fuzzy key normalization: strip every non-alphanumeric char, lowercase,
#      compare (so Contact-ID, contact id, ContactId all converge).
#   4. Value-shape validation: a mapping is accepted only if the VALUE is
#      plausible for the MEANING (enum normalization, id shape, date parse).
#   5. Tenant check (HARD): mapped location_id MUST equal the client's configured
#      Location ID; a mismatch is quarantined, never processed. This single check
#      makes cross-client contamination structurally impossible.
#   6. Required-field gate.
#   7. Unknown-extras retained verbatim for audit, excluded from the pipeline and
#      from the canonical hash. All payload text is inert DATA, never instructions
#      (prompt-injection posture, consistent with the ingest-agent hijack lesson).
#
# Per-style answer routing (E1, a pre-pass that runs BEFORE steps 2-4): the
# selected `style` is resolved FIRST, then that style's ORDERED
# survey_answer_keys_by_style keys are wired as positional q-slot aliases for THIS
# payload only (the Nth key -> q{N}_answer, BY ORDER in the list, not by the
# q-number in the internal label). A Convert and Flow survey posts EVERY style
# branch's fields on one contact with the unselected siblings blank; scoping the
# routing to the resolved style is what stops a blank -- or wrongly filled --
# same-position sibling field from colliding with a q-slot. Only the resolved
# style's keys are ever aliased, so this is TRUE positional-by-style value routing,
# not a static all-styles alias table. When the style is absent or does not
# normalize, no routing is wired and the required-field gate raises needs_input for
# the missing style, exactly as before.
#
# EXIT: 0 mapped OK / 4 needs_input (required missing OR invalid required value) /
#       5 tenant mismatch (quarantine) / 3 usage.
# USAGE:
#   python3 mapper.py map --payload FILE [--expected-location-env NAME] [--json]
#   python3 mapper.py --self-test
#
# PII / secret hygiene: the CLI never prints a VALUE. The client's configured
# Location ID is read from the environment and only compared (match / mismatch,
# never an echo). The MAPPED payload is equally sensitive (it carries the mapped
# location_id and free-text answer PII), so the CLI verdict reports field NAMES,
# status, counts, and warnings ONLY, with all canonical values and the verbatim
# unknown extras redacted, mirroring the intake handler's _safe_verdict. The
# programmatic map_payload() API still returns the full canonical dict for the
# in-process handler; only stdout is redacted.
# =============================================================================
"""Deterministic meaning-based intake mapper for the Podcast Production Engine."""

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

EXIT_OK = 0
EXIT_USAGE = 3
EXIT_NEEDS_INPUT = 4
EXIT_TENANT_MISMATCH = 5

KNOWN_CONTAINERS = ("customData", "data", "body", "payload", "contact", "fields", "answers")

CANONICAL_FIELDS = (
    "product", "mode", "style", "show_name", "host_name", "first_name", "last_name",
    "preferred_pronoun", "q1_answer", "q2_answer", "q3_answer", "q4_answer",
    "q5_answer", "q6_answer", "q7_answer", "transparency_answer", "additional_info",
    "target_runtime", "tts_model", "writing_model", "web_research_tool", "podcast_id",
    "location_id", "contact_id", "publish_timestamp", "episode_type", "explicit",
    "preset", "workflow_trigger", "retry", "_test",
)

ENUM_FIELDS = ("mode", "style", "episode_type", "explicit", "preset")
ID_FIELDS = ("location_id", "contact_id")
BOOL_FIELDS = ("retry", "_test")
ANSWER_TEXT_FIELDS = ("q1_answer", "q2_answer", "q3_answer", "q4_answer", "q5_answer",
                      "q6_answer", "q7_answer", "transparency_answer", "additional_info")
# F23: the survey product label may arrive in human words. These forms map to
# the fixed product enum; a missing value becomes basic.
PRODUCT_HUMAN_FORMS = {
    "basic": ("basic", "podcast basic", "the host tells my story"),
    "duo": ("duo", "podcast duo", "join the host in my own voice"),
    "roundtable": ("roundtable", "podcast roundtable"),
}
DEFAULT_PRODUCT = "basic"

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
# Provisioning-time placeholders (e.g. a custom value that was never filled in
# after the snapshot was installed) must never reach canonical output: they would
# otherwise pass every shape check as plausible free text.
_PLACEHOLDER_RE = re.compile(r"SET[-_ ]?AT[-_ ]?PROVISIONING", re.I)
_DEFAULT_TENANT_ENV = "PODCAST_CLIENT_LOCATION_ID"

_TS_FORMATS = (
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M", "%Y-%m-%d", "%m/%d/%Y %H:%M", "%m/%d/%Y", "%d/%m/%Y",
)


def default_tables_path():
    return str(Path(__file__).resolve().parent / "aliases.json")


def load_tables(path=None):
    p = path or default_tables_path()
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _norm_key(key):
    """Fuzzy key normalization: strip every non-alphanumeric char, lowercase."""
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def _norm_value(value):
    """Enum-value normalization for comparison: lowercase, collapse whitespace,
    strip non-alphanumeric to a single space so 'Counter Intuitive (challenge
    assumptions)' still resolves. Keeps word boundaries for contains-matching."""
    lowered = str(value).lower().strip()
    return re.sub(r"[^a-z0-9]+", " ", lowered).strip()


# -----------------------------------------------------------------------------
# Step 1: container flattening (ordered, so first-hit-wins honors precedence)
# -----------------------------------------------------------------------------
def flatten(body):
    """Return an ordered list of scalar candidates: {leaf, container, dotted, value}.
    Ordering honors the Section 4.2 precedence (first hit wins per field):
      1. scalars at the current level;
      2. one level of scalars under any NON-known-container object, captured as
         dotted candidates so explicit dotted aliases resolve (location.id) without
         recursing into arbitrary deep structure;
      3. known containers in the specified order, recursed with the same rules
         (so data.contact.first_name and answers: [{...}] both resolve)."""
    candidates = []

    def collect(node, container, prefix):
        if not isinstance(node, dict):
            return
        # (1) scalars at this level
        for key, val in node.items():
            if isinstance(val, (dict, list)):
                continue
            candidates.append({"leaf": key, "container": container,
                               "dotted": prefix + str(key), "value": val})
        # (2) one-level scalars under non-known-container objects (dotted aliases)
        for key, child in node.items():
            if isinstance(child, dict) and key not in KNOWN_CONTAINERS:
                for k2, v2 in child.items():
                    if isinstance(v2, (dict, list)):
                        continue
                    candidates.append({"leaf": k2, "container": str(key),
                                       "dotted": "%s%s.%s" % (prefix, key, k2), "value": v2})
        # (3) recurse into known containers, in the specified order
        for cname in KNOWN_CONTAINERS:
            if cname not in node:
                continue
            child = node[cname]
            child_prefix = prefix + cname + "."
            if isinstance(child, dict):
                collect(child, cname, child_prefix)
            elif isinstance(child, list):
                # e.g. answers: [{question, answer}, ...] -> flatten each dict item
                for idx, item in enumerate(child):
                    if isinstance(item, dict):
                        collect(item, cname, "%s%d." % (child_prefix, idx))

    collect(body if isinstance(body, dict) else {}, "root", "")
    return candidates


# -----------------------------------------------------------------------------
# Steps 2 and 3: alias resolution (exact pass, then fuzzy pass)
# -----------------------------------------------------------------------------
def _build_alias_index(tables):
    """Return (exact_dotted, exact_leaf, fuzzy) lookup structures mapping an alias
    to its canonical field, plus the contact-container-only alias set."""
    exact_dotted, exact_leaf, fuzzy = {}, {}, {}
    for field, aliases in tables.get("field_aliases", {}).items():
        for alias in aliases:
            if "." in alias:
                exact_dotted[alias.lower()] = field
            exact_leaf[alias.lower()] = field
            fuzzy.setdefault(_norm_key(alias), field)
    contact_only = {}
    for field, aliases in tables.get("contact_container_only_aliases", {}).items():
        for alias in aliases:
            contact_only[alias.lower()] = field
    return exact_dotted, exact_leaf, fuzzy, contact_only


def _candidate_matches_field(cand, field, exact_dotted, exact_leaf, contact_only, fuzzy, fuzzy_pass):
    leaf = str(cand["leaf"]).lower()
    dotted = str(cand["dotted"]).lower()
    if not fuzzy_pass:
        # contact-container-only aliases (e.g. bare `id` only inside a contact)
        if cand["container"] == "contact" and contact_only.get(leaf) == field:
            return True
        # dotted alias, matched by exact path or suffix (data.contact.first_name)
        for alias, fld in exact_dotted.items():
            if fld == field and (dotted == alias or dotted.endswith("." + alias)):
                return True
        return exact_leaf.get(leaf) == field
    return fuzzy.get(_norm_key(leaf)) == field


def resolve_fields(candidates, tables):
    """Assign candidates to canonical fields. Exact pass first (all fields), then
    fuzzy pass for still-unfilled fields. First hit wins per field; a candidate is
    consumed once mapped so it cannot fill a second field."""
    exact_dotted, exact_leaf, fuzzy, contact_only = _build_alias_index(tables)
    raw = {}
    provenance = {}
    consumed = [False] * len(candidates)

    for fuzzy_pass in (False, True):
        for field in _all_source_fields(tables):
            if field in raw:
                continue
            for i, cand in enumerate(candidates):
                if consumed[i]:
                    continue
                if _candidate_matches_field(cand, field, exact_dotted, exact_leaf,
                                            contact_only, fuzzy, fuzzy_pass):
                    raw[field] = cand["value"]
                    provenance[field] = cand["dotted"]
                    consumed[i] = True
                    break

    unknown = {}
    for i, cand in enumerate(candidates):
        if not consumed[i]:
            unknown[cand["dotted"]] = cand["value"]
    return raw, provenance, unknown


def _all_source_fields(tables):
    return list(tables.get("field_aliases", {}).keys())


# -----------------------------------------------------------------------------
# Step 4: value-shape validation
# -----------------------------------------------------------------------------
def normalize_enum(field, value, tables):
    """Return the canonical enum token or None. Exact normalized match first, then
    contains-match against the longest synonym so a full radio-button label with a
    trailing description still resolves."""
    table = tables.get("enum_normalization", {}).get(field, {})
    nv = _norm_value(value)
    for token, syns in table.items():
        for syn in syns:
            if nv == _norm_value(syn):
                return token
    best = None
    best_len = 0
    for token, syns in table.items():
        for syn in syns:
            ns = _norm_value(syn)
            if not ns:
                continue
            if (nv.startswith(ns + " ") or nv == ns or (" " + ns + " ") in (" " + nv + " ")) and len(ns) > best_len:
                best, best_len = token, len(ns)
    return best


def normalize_product(value):
    """Return the canonical product token for a human survey label, or None."""
    nv = _norm_value(value)
    for token, forms in PRODUCT_HUMAN_FORMS.items():
        if any(nv == _norm_value(form) for form in forms):
            return token
    return None


def _is_id_shaped(value):
    s = str(value).strip()
    if "@" in s or " " in s:
        return False
    return bool(_ID_RE.match(s))


def _parse_timestamp(value):
    s = str(value).strip()
    if not s:
        return None
    iso = s.replace("Z", "+00:00")
    try:
        datetime.fromisoformat(iso)
        return s
    except ValueError:
        pass
    for fmt in _TS_FORMATS:
        try:
            datetime.strptime(s, fmt)
            return s
        except ValueError:
            continue
    return None


def _coerce_bool(value, tables):
    return _norm_value(value) in {_norm_value(t) for t in tables.get("boolean_true_tokens", [])}


def _collapse_ws(value):
    """Trim and collapse internal runs of whitespace to single spaces (the answer
    normalization from Section 3.1 step 3), so mapper output and hash input align."""
    return re.sub(r"\s+", " ", str(value)).strip()


def validate_and_normalize(raw, tables):
    """Apply value-shape validation. Returns (canonical, warnings, invalid). A
    field whose value is implausible for its meaning is DROPPED with a warning;
    if it was a required field, its absence is caught later by the
    required-field gate. invalid lists optional fields that were PRESENT but
    unusable (product, publish_timestamp); map_payload routes those to
    needs_input instead of silently dropping them."""
    canonical = {}
    warnings = []
    invalid = []
    for field, value in raw.items():
        if value is None or (isinstance(value, str) and value.strip() == "" and field not in BOOL_FIELDS):
            continue
        if isinstance(value, str) and _PLACEHOLDER_RE.search(value):
            warnings.append("field %s carries an unfilled provisioning placeholder; dropped" % field)
            if field in ("product", "publish_timestamp"):
                invalid.append(field)
            continue
        if field == "product":
            token = normalize_product(value)
            if token is None:
                warnings.append("field product value did not normalize to a known product; needs_input")
                invalid.append("product")
                continue
            canonical[field] = token
        elif field in ENUM_FIELDS:
            token = normalize_enum(field, value, tables)
            if token is None:
                warnings.append("field %s value did not normalize to a known enum; dropped" % field)
                continue
            canonical[field] = token
        elif field in ID_FIELDS:
            if not _is_id_shaped(value):
                warnings.append("field %s value is not a plausible identifier; dropped" % field)
                continue
            canonical[field] = str(value).strip()
        elif field == "publish_timestamp":
            parsed = _parse_timestamp(value)
            if parsed is None:
                warnings.append("field publish_timestamp value is not a parseable date; needs_input")
                invalid.append("publish_timestamp")
                continue
            canonical[field] = parsed
        elif field in BOOL_FIELDS:
            canonical[field] = _coerce_bool(value, tables)
        elif field in ANSWER_TEXT_FIELDS:
            canonical[field] = _collapse_ws(value)
        else:
            canonical[field] = value if not isinstance(value, str) else value.strip()
    if "product" not in canonical and "product" not in invalid:
        canonical["product"] = DEFAULT_PRODUCT
    return canonical, warnings, invalid


# -----------------------------------------------------------------------------
# Step 5: tenant check (HARD). Step 6: required-field gate.
# -----------------------------------------------------------------------------
def tenant_check(canonical, expected_location_id):
    """Return True when the mapped location_id equals the client's configured
    Location ID. A missing configured value is a mismatch (fail closed): we never
    process a payload we cannot tenant-prove. The expected value is never printed."""
    if not expected_location_id:
        return False
    return str(canonical.get("location_id", "")).strip() == str(expected_location_id).strip()


def required_missing(canonical, tables):
    """Return the ordered list of required fields that are absent (Section 4.2.6).
    Never guesses a guest name, show name, style, Podbean id, Location ID, or the
    workflow trigger."""
    missing = []
    for field in tables.get("required_fields_base", []):
        if not str(canonical.get(field, "")).strip():
            missing.append(field)
    if canonical.get("mode") == "interview_style_podcast":
        for field in tables.get("required_fields_interview_extra", []):
            if not str(canonical.get(field, "")).strip():
                missing.append(field)
    style = canonical.get("style")
    slots = tables.get("survey_answer_keys_by_style", {}).get(style) if style else None
    required_slots = tables.get("required_answer_slots_default", [])
    if isinstance(slots, list) and slots:
        required_slots = ["q%d_answer" % (i + 1) for i in range(len(slots))]
    for slot in required_slots:
        has_slot = str(canonical.get(slot, "")).strip()
        has_transparency = str(canonical.get("transparency_answer", "")).strip()
        if not has_slot and not (slot == required_slots[-1] and has_transparency):
            missing.append(slot)
    return missing


# -----------------------------------------------------------------------------
# Two-pass style-aware answer-key routing (TRUE positional value routing, E1)
# -----------------------------------------------------------------------------
# survey_answer_keys_by_style maps each style path to the ORDERED list of that
# style's real Convert and Flow survey field keys (podcast_survey__barry_q1,
# __brene_q1, __dan_q1, __jia_q1, ...). A survey posts EVERY style branch's fields
# on one contact; the unselected sibling branches arrive BLANK (see
# PODCAST-SNAPSHOT-BUILD-MANIFEST.md Section A Group 2). The Nth key of the
# SELECTED style fills q<N>_answer positionally -- by ORDER in the list, not by the
# q-number embedded in the internal label (so counter_intuitive's second key
# `podcast_survey__barry_q6` fills q2_answer, and provocative's third key
# `podcast_survey__dan_q7` fills q3_answer). The routing is style-SCOPED: only the
# resolved style's keys are wired as q-slot aliases, so a blank -- or even wrongly
# populated -- same-position field from an UNSELECTED sibling style is never an
# alias and can never collide with a q-slot. This is what closes the E1 gap:
# previously len(keys) sized the required-field gate but the key STRINGS routed
# nothing, so an inbound podcast_survey__barry_q1 fell into unknown_extras instead
# of landing in q1_answer.
def _resolve_mode_token(candidates, tables):
    """Resolve mode before selecting a mode-owned style field."""
    mode_aliases = tables.get("field_aliases", {}).get("mode", [])
    raw, _prov, _unknown = resolve_fields(
        candidates, {"field_aliases": {"mode": mode_aliases}}
    )
    return normalize_enum("mode", raw.get("mode"), tables) if "mode" in raw else None


def _tables_for_mode(tables, mode_token):
    """Return a copy with the authoritative style source for this mode.

    Personal intake writes its dedicated Personal selector.  It must not fall
    back to the shared Interview selector, which may carry a stale value from a
    prior submission on the same contact.  Missing dedicated Personal data is a
    needs-input condition, never permission to guess from the shared field.
    """
    if mode_token != "personal_podcast_style":
        return tables
    variant = "select_your_presentation_style_personal_podcast"
    shared = "podcast_survey_writing_style"
    aliases = {field: list(values)
               for field, values in tables.get("field_aliases", {}).items()}
    # Generic upstream keys (style / presentationStyle) remain valid because
    # they carry a payload value rather than an old shared contact field.  Only
    # the shared survey field is excluded on Personal intake.
    aliases["style"] = [variant] + [alias for alias in aliases.get("style", [])
                                  if alias != shared and alias != variant]
    scoped = dict(tables)
    scoped["field_aliases"] = aliases
    return scoped


def _resolve_style_token(candidates, tables):
    """Pass 1: resolve ONLY the selected style token from the router field(s)
    (podcast_survey_writing_style, the personal-podcast select field, or any other
    `style` alias) using the same exact/fuzzy alias machinery, then enum-normalize
    to a canonical style id. Returns None when the style is absent or does not
    normalize -- in which case NO per-style routing is wired and the required-field
    gate raises needs_input for the missing style, unchanged."""
    style_aliases = tables.get("field_aliases", {}).get("style", [])
    mini_tables = {"field_aliases": {"style": style_aliases}}
    raw, _prov, _unknown = resolve_fields(candidates, mini_tables)
    if "style" not in raw:
        return None
    return normalize_enum("style", raw["style"], tables)


def _augment_field_aliases_for_style(tables, style_token):
    """Pass 2 wiring: return a tables dict whose q<N>_answer alias lists gain the
    SELECTED style's N-th survey answer key (survey_answer_keys_by_style[style][i]
    -> q{i+1}_answer), and NO sibling style's keys. Returns `tables` unchanged when
    the style is unresolved or has no key list, so the generic q/question/answer
    aliases still cover non-survey upstreams. A shallow copy is made so the loaded
    tables (and every other caller) are never mutated."""
    keys = None
    if style_token:
        keys = tables.get("survey_answer_keys_by_style", {}).get(style_token)
    if not isinstance(keys, list) or not keys:
        return tables
    new_aliases = {field: list(aliases)
                   for field, aliases in tables.get("field_aliases", {}).items()}
    for i, key in enumerate(keys):
        if not isinstance(key, str) or not key.strip():
            continue
        slot = "q%d_answer" % (i + 1)
        bucket = new_aliases.setdefault(slot, [])
        if key not in bucket:
            bucket.append(key)
    augmented = dict(tables)
    augmented["field_aliases"] = new_aliases
    return augmented


# -----------------------------------------------------------------------------
# Top-level mapping entry point
# -----------------------------------------------------------------------------
def map_payload(body, tables=None, expected_location_id=None):
    """Run the full deterministic pipeline. Returns a verdict dict:
       {status, canonical, raw, unknown_extras, warnings, provenance, missing}
       status in: mapped | needs_input | tenant_mismatch."""
    tables = tables or load_tables()
    candidates = flatten(body)
    # Two-pass value routing (E1): resolve the selected style FIRST, then wire ONLY
    # that style's survey answer keys positionally (key[i] -> q{i+1}_answer) before
    # the main resolve pass, so a blank same-position field from an unselected
    # sibling style can never collide with a q-slot. Enum normalization, the tenant
    # check, and required_missing keep reading the base tables (unchanged behavior).
    mode_token = _resolve_mode_token(candidates, tables)
    mode_tables = _tables_for_mode(tables, mode_token)
    style_token = _resolve_style_token(candidates, mode_tables)
    eff_tables = _augment_field_aliases_for_style(mode_tables, style_token)
    raw, provenance, unknown = resolve_fields(candidates, eff_tables)
    canonical, warnings, invalid = validate_and_normalize(raw, tables)

    result = {
        "canonical": canonical,
        "raw": body,
        "unknown_extras": unknown,
        "warnings": warnings,
        "provenance": provenance,
        "missing": [],
        "status": "mapped",
    }

    # Tenant check is HARD and runs before the required-field gate: a wrong-tenant
    # payload is quarantined, never processed, even if it is otherwise complete.
    if not tenant_check(canonical, expected_location_id):
        result["status"] = "tenant_mismatch"
        return result

    missing = required_missing(canonical, tables)
    for field in invalid:
        if field not in missing:
            missing.append(field)
    if missing:
        result["status"] = "needs_input"
        result["missing"] = missing
    return result


# =============================================================================
# CLI
# =============================================================================
def _load_body(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def safe_map_verdict(result):
    """Redacted verdict for the CLI: field NAMES, status, counts, and warnings only.
    The canonical VALUES (mapped location_id and free-text answer PII) and the
    verbatim unknown extras are never emitted, matching intake_handler._safe_verdict.
    Provenance and unknown-extra keys are source KEY PATHS (structure, not content),
    which are safe to show for debugging."""
    return {
        "status": result.get("status"),
        "mapped_fields": sorted(result.get("canonical", {}).keys()),
        "missing": result.get("missing", []),
        "warnings": result.get("warnings", []),
        "provenance": {k: result["provenance"][k]
                       for k in sorted(result.get("provenance", {}))},
        "unknown_extra_keys": sorted(result.get("unknown_extras", {}).keys()),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Deterministic Podcast Engine intake mapper.")
    ap.add_argument("cmd", nargs="?", choices=("map",))
    ap.add_argument("--payload", help="path to the raw inbound JSON body")
    ap.add_argument("--tables", help="path to aliases.json (default: sibling file)")
    ap.add_argument("--expected-location-env", default=_DEFAULT_TENANT_ENV,
                    help="env var holding the client's configured Location ID (value never printed)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", dest="self_test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if args.cmd != "map":
        ap.error("a command is required (map) or --self-test")
    if not args.payload or not Path(args.payload).is_file():
        ap.error("map needs --payload FILE")

    tables = load_tables(args.tables)
    expected = os.environ.get(args.expected_location_env)
    try:
        body = _load_body(args.payload)
    except (OSError, ValueError) as exc:
        print("FATAL: cannot read --payload: %s" % exc, file=sys.stderr)
        return EXIT_USAGE

    result = map_payload(body, tables, expected_location_id=expected)
    # Never emit the raw body OR any canonical value (both may carry PII: mapped
    # location_id, free-text answers). The CLI reports the redacted safe verdict.
    if args.json:
        print(json.dumps(safe_map_verdict(result), indent=2, sort_keys=True))
    else:
        print("status: %s" % result["status"])
        print("mapped fields: %s" % ", ".join(sorted(result["canonical"].keys())))
        if result["missing"]:
            print("missing required: %s" % ", ".join(result["missing"]))
        for w in result["warnings"]:
            print("warning: %s" % w)
    if result["status"] == "tenant_mismatch":
        return EXIT_TENANT_MISMATCH
    if result["status"] == "needs_input":
        return EXIT_NEEDS_INPUT
    return EXIT_OK


# =============================================================================
# SELF-TEST
# =============================================================================
def self_test():
    tables = load_tables()
    ok = True

    def check(name, cond):
        nonlocal ok
        ok = ok and bool(cond)
        print("  [%s] %s" % ("PASS" if cond else "MISS", name))

    loc = "LOC0000000000000000abcd"
    # Convert and Flow (GoHighLevel) workflow shape: custom values under customData
    ghl = {
        "customData": {
            "production_mode": "Interview Style Podcast",
            "presentation_style": "Counter Intuitive (challenge the obvious)",
            "my_preferred_pronoun": "she/her",
            "podbean_podcast_id": "pb-99887766",
            "show_name": "The Quiet Edge",
            "guest_first_name": "Dana",
            "question_1": "  Everyone   optimizes for speed; I optimize for silence. ",
            "podcast_interview_smiq": "I will disclose the AI assist up front.",
            "podcast_survey__additional_info": "Loves jazz.",
        },
        "contact": {"id": "CNT000000000000000wxyz", "first_name": "Dana", "last_name": "Reyes"},
        "location": {"id": loc},
        "eventId": "evt-transient-123",
        "timestamp": "2026-07-06T10:00:00Z",
    }
    r = map_payload(ghl, tables, expected_location_id=loc)
    c = r["canonical"]
    check("GHL: status mapped", r["status"] == "mapped")
    check("GHL: mode normalized", c.get("mode") == "interview_style_podcast")
    check("GHL: style normalized from radio label", c.get("style") == "counter_intuitive")
    check("GHL: contact_id from contact-container `id`", c.get("contact_id") == "CNT000000000000000wxyz")
    check("GHL: location_id from location.id", c.get("location_id") == loc)
    check("GHL: podcast_id via podbean alias", c.get("podcast_id") == "pb-99887766")
    check("GHL: q1 whitespace collapsed", c.get("q1_answer") == "Everyone optimizes for speed; I optimize for silence.")
    check("GHL: transport eventId not mapped", "eventId" not in c.values() and "evt-transient-123" in r["unknown_extras"].values())

    # Make.com shape: flat data container, camelCase, human enum forms. Vulnerable
    # has 2 real answer slots (E1: survey_answer_keys_by_style.vulnerable), so a
    # complete submission answers both q1 and q2.
    mk = {
        "data": {
            "mode": "Personal", "style": "vulnerable",
            "contactId": "CNTmakemakemake123456", "locationId": loc,
            "podcastId": "pb-55", "firstName": "Sam", "q1": "My failure taught me everything.",
            "q2": "Warm, unhurried, and direct.",
        }
    }
    r2 = map_payload(mk, tables, expected_location_id=loc)
    check("Make: status mapped", r2["status"] == "mapped")
    check("Make: mode Personal -> personal_podcast_style", r2["canonical"].get("mode") == "personal_podcast_style")
    check("Make: fuzzy contactId -> contact_id", r2["canonical"].get("contact_id") == "CNTmakemakemake123456")

    # n8n shape: nested body container, snake and dash mixed. Provocative has 3 real
    # answer slots (E1: survey_answer_keys_by_style.provocative); the transparency
    # answer (podcast_interview_smiq) covers only the LAST slot (q3_answer) via the
    # required_missing() fallback, so a complete submission still answers q2 directly.
    n8 = {
        "body": {
            "Production-Mode": "interview", "writing_style": "Provocative",
            "contact_id": "CNTn8nn8nn8nn8n000001", "location_id": loc,
            "podcast_id": "pb-1", "first_name": "Lee", "show_name": "Edges",
            "host_name": "Lee", "answer_1": "Comfort is the enemy.",
            "answer_2": "The evidence that overturns it.",
            "podcast_interview_smiq": "Transparent about sponsorship.",
        }
    }
    r3 = map_payload(n8, tables, expected_location_id=loc)
    check("n8n: fuzzy Production-Mode -> interview", r3["canonical"].get("mode") == "interview_style_podcast")
    check("n8n: style Provocative", r3["canonical"].get("style") == "provocative")
    check("n8n: status mapped (interview extras present)", r3["status"] == "mapped")

    # Tenant mismatch: correct shape, wrong location
    r4 = map_payload(mk, tables, expected_location_id="SOMEOTHERTENANTID99999")
    check("tenant mismatch quarantined", r4["status"] == "tenant_mismatch")

    # Missing required style -> needs_input, names the field
    bad = {"data": {"mode": "Personal", "contactId": "CNTaaaaaaaaaaaaaaaaa1",
                    "locationId": loc, "podcastId": "pb-2", "firstName": "Ann",
                    "q1": "x"}}
    r5 = map_payload(bad, tables, expected_location_id=loc)
    check("missing style -> needs_input", r5["status"] == "needs_input" and "style" in r5["missing"])

    # Interview mode missing host_name/show_name -> needs_input
    inc = {"data": {"mode": "Interview", "style": "passionate",
                    "contactId": "CNTbbbbbbbbbbbbbbbbb2", "locationId": loc,
                    "podcastId": "pb-3", "firstName": "Ivy", "q1": "y",
                    "podcast_interview_smiq": "z"}}
    r6 = map_payload(inc, tables, expected_location_id=loc)
    check("interview missing show/host -> needs_input", r6["status"] == "needs_input"
          and "show_name" in r6["missing"] and "host_name" in r6["missing"])

    # Email in an id field is rejected by value-shape validation (dropped -> missing)
    spoof = {"data": {"mode": "Personal", "style": "vulnerable",
                      "contactId": "attacker@evil.example", "locationId": loc,
                      "podcastId": "pb-4", "firstName": "Ed", "q1": "q"}}
    r7 = map_payload(spoof, tables, expected_location_id=loc)
    check("email-shaped contact_id rejected -> needs_input", r7["status"] == "needs_input"
          and "contact_id" in r7["missing"])

    # _test coercion to bool
    tflag = dict(mk["data"]); tflag["_test"] = "true"
    r8 = map_payload({"data": tflag}, tables, expected_location_id=loc)
    check("_test coerced to bool true", r8["canonical"].get("_test") is True)

    # CLI safe verdict redacts every PII VALUE (location_id, answer text, unknown
    # extras) while still reporting field NAMES for debugging.
    leaky = map_payload(ghl, tables, expected_location_id=loc)
    safe = safe_map_verdict(leaky)
    blob = json.dumps(safe)
    check("safe verdict keeps field names", "location_id" in safe["mapped_fields"]
          and "transparency_answer" in safe["mapped_fields"])
    check("safe verdict hides location_id value", loc not in blob)
    check("safe verdict hides answer PII", "optimizes for silence" not in blob
          and "disclose the AI assist" not in blob)
    check("safe verdict hides unknown-extra values", "evt-transient-123" not in blob)
    check("safe verdict exposes no canonical values key", "canonical" not in safe and "raw" not in safe)

    # E1: survey_answer_keys_by_style ships filled with the REAL legacy GHL survey
    # field keys (PODCAST-SNAPSHOT-BUILD-MANIFEST.md Section A Group 2), one entry
    # per style, in the exact positional order the required-field gate expects
    # (the Nth key corresponds to q<N>_answer). Pin the exact lists so a future
    # accidental edit (typo, dropped key, wrong order) fails loudly.
    survey_keys = tables.get("survey_answer_keys_by_style", {})
    check("E1: counter_intuitive keys", survey_keys.get("counter_intuitive")
          == ["podcast_survey__barry_q1", "podcast_survey__barry_q6"])
    check("E1: vulnerable keys", survey_keys.get("vulnerable")
          == ["podcast_survey__brene_q1", "podcast_survey__brene_q6"])
    check("E1: provocative keys", survey_keys.get("provocative")
          == ["podcast_survey__dan_q1", "podcast_survey__dan_q2", "podcast_survey__dan_q7"])
    check("E1: passionate keys", survey_keys.get("passionate")
          == ["podcast_survey__jia_q1", "podcast_survey__jia_q6", "podcast_survey__jia_q7"])

    # E1: required_missing() sizes the required-slot gate from len(survey_answer_
    # keys_by_style[style]) (mapper.py step 6). Counter Intuitive has 2 real answer
    # slots, so a submission with only q1 answered must still be needs_input naming
    # q2_answer; Provocative has 3, so q1+q2 alone must still name q3_answer missing.
    ci_partial = {"data": {"mode": "Personal", "style": "counter_intuitive",
                           "contactId": "CNTe1e1e1e1e1e1e1e1e1e1", "locationId": loc,
                           "podcastId": "pb-e1-1", "firstName": "Robin",
                           "q1": "Thesis answer for the E1 self-test."}}
    r9 = map_payload(ci_partial, tables, expected_location_id=loc)
    check("E1: CI 1-of-2 slots -> needs_input naming q2_answer",
          r9["status"] == "needs_input" and "q2_answer" in r9["missing"]
          and "q1_answer" not in r9["missing"])

    ci_full = dict(ci_partial["data"]); ci_full["q2"] = "Tone answer for the E1 self-test."
    r10 = map_payload({"data": ci_full}, tables, expected_location_id=loc)
    check("E1: CI 2-of-2 slots -> mapped", r10["status"] == "mapped")

    pro_partial = {"data": {"mode": "Personal", "style": "provocative",
                            "contactId": "CNTe1e1e1e1e1e1e1e1e1e2", "locationId": loc,
                            "podcastId": "pb-e1-2", "firstName": "Sam",
                            "q1": "Popular assumption on trial.", "q2": "Overturning evidence."}}
    r11 = map_payload(pro_partial, tables, expected_location_id=loc)
    check("E1: Provocative 2-of-3 slots -> needs_input naming q3_answer",
          r11["status"] == "needs_input" and "q3_answer" in r11["missing"])

    # The existing last-slot transparency fallback (required_missing, step 6) still
    # covers Provocative's 3rd slot when the SMIQ transparency answer is present.
    pro_partial_smiq = dict(pro_partial["data"])
    pro_partial_smiq["podcast_interview_smiq"] = "Transparent about the methodology."
    r12 = map_payload({"data": pro_partial_smiq}, tables, expected_location_id=loc)
    check("E1: Provocative 2-of-3 slots + transparency -> mapped (last-slot fallback)",
          r12["status"] == "mapped")

    # -------------------------------------------------------------------------
    # E1 (VALUE ROUTING, the deeper gap): the REAL Convert and Flow survey shape.
    # A survey posts EVERY style branch's fields on one contact; the UNSELECTED
    # siblings arrive BLANK. Style is resolved FIRST, then ONLY the selected
    # style's keys are wired positionally, so a sibling's same-position field can
    # never bleed into a q-slot. Before this fix the real keys were not aliased at
    # all -- podcast_survey__barry_q1 fell into unknown_extras, never q1_answer.
    # -------------------------------------------------------------------------
    def ghl_survey(style_label, extra=None, contact="CNTe1routetesttest01"):
        cd = {
            "podcast_mode": "Personal Podcast Style",
            "select_your_presentation_style_personal_podcast": style_label,
            # every per-style branch key present; only the selected style's are filled
            "podcast_survey__barry_q1": "", "podcast_survey__barry_q6": "",
            "podcast_survey__brene_q1": "", "podcast_survey__brene_q6": "",
            "podcast_survey__dan_q1": "", "podcast_survey__dan_q2": "",
            "podcast_survey__dan_q7": "",
            "podcast_survey__jia_q1": "", "podcast_survey__jia_q6": "",
            "podcast_survey__jia_q7": "",
            "podcast_interview_smiq": "I almost shut it all down last winter.",
            "podcast_survey__additional_info": "Keep the tone warm.",
        }
        if extra:
            cd.update(extra)
        return {"customData": cd, "contact": {"id": contact, "first_name": "Nia"},
                "location": {"id": loc}, "podbean_podcast_id": "pb-e1-route"}

    # Counter Intuitive selected: barry_q1 -> q1_answer, barry_q6 -> q2_answer.
    ci = ghl_survey("Counter Intuitive", {
        "podcast_survey__barry_q1": "Slower decisions compounded into faster growth.",
        "podcast_survey__barry_q6": "Warm, deliberate, a little contrarian.",
    })
    rci = map_payload(ci, tables, expected_location_id=loc)
    cci = rci["canonical"]
    check("E1 route: CI style resolved first", cci.get("style") == "counter_intuitive")
    check("E1 route: real key barry_q1 -> q1_answer (was unknown_extras before)",
          cci.get("q1_answer") == "Slower decisions compounded into faster growth.")
    check("E1 route: real key barry_q6 -> q2_answer positionally by ORDER (not q6)",
          cci.get("q2_answer") == "Warm, deliberate, a little contrarian.")
    check("E1 route: q1_answer provenance is the barry key, not a sibling",
          "barry_q1" in rci["provenance"].get("q1_answer", ""))
    check("E1 route: CI complete -> mapped", rci["status"] == "mapped")

    # No-bleed (the deeper E1 case): a POPULATED sibling field at the SAME position
    # must NOT map, because routing is style-SCOPED, not merely blank-dropping.
    ci_bleed = ghl_survey("Counter Intuitive", {
        "podcast_survey__barry_q1": "The correct counter-intuitive thesis.",
        "podcast_survey__barry_q6": "The correct tone.",
        "podcast_survey__brene_q1": "WRONG vulnerable thesis that must never map.",
        "podcast_survey__dan_q1": "WRONG provocative thesis that must never map.",
    })
    rb = map_payload(ci_bleed, tables, expected_location_id=loc)
    check("E1 no-bleed: q1_answer is the SELECTED style's answer",
          rb["canonical"].get("q1_answer") == "The correct counter-intuitive thesis.")
    check("E1 no-bleed: no sibling style's value ever entered the canonical record",
          "WRONG vulnerable thesis" not in json.dumps(rb["canonical"])
          and "WRONG provocative thesis" not in json.dumps(rb["canonical"]))
    check("E1 no-bleed: unmapped sibling keys retained as inert unknown_extras",
          any("brene_q1" in k for k in rb["unknown_extras"]))

    # Provocative has THREE keys in a non-1:1 label order: dan_q1 -> q1, dan_q2 ->
    # q2, dan_q7 -> q3. Proves positional-by-ORDER, and that a blank barry sibling
    # at position 1 does not collide.
    prov = ghl_survey("Provocative", {
        "podcast_mode": "Interview Style Podcast",
        "podcast_survey__dan_q1": "The safe path is the risky one.",
        "podcast_survey__dan_q2": "Every cautious case study that still failed.",
        "podcast_survey__dan_q7": "Sharp, direct, unafraid.",
        "show_name": "The Unfiltered Founder", "host_name": "Dana",
    }, contact="CNTe1provoke0000001")
    rp2 = map_payload(prov, tables, expected_location_id=loc)
    cp2 = rp2["canonical"]
    check("E1 route: Provocative dan_q1 -> q1_answer", cp2.get("q1_answer") == "The safe path is the risky one.")
    check("E1 route: Provocative dan_q2 -> q2_answer", cp2.get("q2_answer") == "Every cautious case study that still failed.")
    check("E1 route: Provocative dan_q7 -> q3_answer (3rd key -> 3rd slot, not q7)",
          cp2.get("q3_answer") == "Sharp, direct, unafraid.")
    check("E1 route: q3_answer provenance is the dan_q7 key",
          "dan_q7" in rp2["provenance"].get("q3_answer", ""))
    check("E1 route: Provocative complete interview -> mapped", rp2["status"] == "mapped")

    # Partial (real keys): CI with only barry_q1 filled and NO transparency answer
    # -> needs_input naming q2_answer (barry_q6 blank; sibling blanks cannot
    # substitute), and q1_answer is NOT flagged since it did route.
    ci_partial_real = ghl_survey("Counter Intuitive", {
        "podcast_survey__barry_q1": "Only the thesis was answered.",
        "podcast_interview_smiq": "",
    })
    rpr = map_payload(ci_partial_real, tables, expected_location_id=loc)
    check("E1 route: CI real-key partial -> needs_input naming q2_answer",
          rpr["status"] == "needs_input" and "q2_answer" in rpr["missing"]
          and "q1_answer" not in rpr["missing"])

    # Last-slot transparency fallback preserved with real keys: barry_q6 (last
    # required slot) blank but the SMIQ transparency answer present -> still mapped.
    ci_fallback_real = ghl_survey("Counter Intuitive", {
        "podcast_survey__barry_q1": "Thesis present, tone slot left blank.",
    })
    rfr = map_payload(ci_fallback_real, tables, expected_location_id=loc)
    check("E1 route: CI real-key blank last slot + transparency -> mapped (fallback preserved)",
          rfr["status"] == "mapped")

    # Style resolved from the PERSONAL-variant selector when the primary is absent.
    pv = {
        "customData": {
            "podcast_mode": "Personal Podcast Style",
            "select_your_presentation_style_personal_podcast": "Counterintuitive",
            "podcast_survey__barry_q1": "Personal-variant routed thesis.",
            "podcast_survey__barry_q6": "Personal-variant tone.",
        },
        "contact": {"id": "CNTe1personalvar001", "first_name": "Sam"},
        "location": {"id": loc}, "podbean_podcast_id": "pb-e1-pv",
    }
    rpv = map_payload(pv, tables, expected_location_id=loc)
    check("E1 route: style resolved from personal-variant field",
          rpv["canonical"].get("style") == "counter_intuitive")
    check("E1 route: personal-variant barry_q1 routed via the resolved style",
          rpv["canonical"].get("q1_answer") == "Personal-variant routed thesis.")

    # -------------------------------------------------------------------------
    # R-09 / onb-1 mandate: preset and episode_type both resolve to VALID,
    # DISTINCTLY-HASHED canonical values. Under OPTION A preset is a true
    # canonical field (CANONICAL_FIELDS + ENUM_FIELDS + field_aliases.preset +
    # enum_normalization.preset), so an intake-supplied preset is normalized to a
    # PRESET_ENUM token that resolve_preset() honors, while episode_type is a
    # hashed enum. The two must map INDEPENDENTLY (no alias collision) and each
    # must normalize to a valid token. preset is hash-EXCLUDED (per
    # payload-schema.json x-canonical-hash-note, like retry/_test), so the
    # distinctly-hashed check applies to episode_type; preset's check is that it
    # resolves to a valid, in-enum token distinct from episode_type's token.
    # -------------------------------------------------------------------------
    import job_key as _jk
    PRESET_TOKENS = ("interview", "solo", "season_strategy", "episode_asset_pack")
    EP_TOKENS = ("full", "trailer", "bonus")

    def _base_for(slot_contact):
        return {"data": {"mode": "Personal", "style": "vulnerable",
                         "contactId": slot_contact, "locationId": loc,
                         "podcastId": "pb-r09", "firstName": "Pat", "q1": "y"}}

    # preset: an explicit intake value normalizes to a valid PRESET_ENUM token.
    pp = _base_for("CNTr09preset00000001")
    pp["data"]["preset"] = "Season Strategy"
    rpp = map_payload(pp, tables, expected_location_id=loc)
    check("R-09: preset resolves to a valid PRESET_ENUM token",
          rpp["canonical"].get("preset") in PRESET_TOKENS
          and rpp["canonical"].get("preset") == "season_strategy")

    # preset alias routing: output_preset alias also lands in preset (not episode_type).
    ppa = _base_for("CNTr09preset00000002")
    ppa["data"]["output_preset"] = "episode asset pack"
    rppa = map_payload(ppa, tables, expected_location_id=loc)
    check("R-09: preset alias output_preset -> preset canonical (not episode_type)",
          rppa["canonical"].get("preset") == "episode_asset_pack"
          and "episode_type" not in rppa["canonical"])

    # episode_type: an explicit intake value normalizes to a valid enum token.
    et = _base_for("CNTr09episod0000001")
    et["data"]["episode_type"] = "trailer"
    ret = map_payload(et, tables, expected_location_id=loc)
    check("R-09: episode_type resolves to a valid enum token",
          ret["canonical"].get("episode_type") in EP_TOKENS
          and ret["canonical"].get("episode_type") == "trailer")

    # preset and episode_type map INDEPENDENTLY in one payload (no collision).
    both = _base_for("CNTr09both000000001")
    both["data"]["preset"] = "interview"
    both["data"]["episode_type"] = "bonus"
    rboth = map_payload(both, tables, expected_location_id=loc)
    check("R-09: preset and episode_type resolve independently (distinct tokens)",
          rboth["canonical"].get("preset") == "interview"
          and rboth["canonical"].get("episode_type") == "bonus"
          and rboth["canonical"].get("preset") != rboth["canonical"].get("episode_type"))

    # episode_type is hashed: two submissions differing ONLY in episode_type
    # produce distinct job keys (the distinctly-hashed check).
    et_full = _base_for("CNTr09hash000000001")
    et_full["data"]["episode_type"] = "full"
    et_trailer = _base_for("CNTr09hash000000001")
    et_trailer["data"]["episode_type"] = "trailer"
    ret_f = map_payload(et_full, tables, expected_location_id=loc)
    ret_t = map_payload(et_trailer, tables, expected_location_id=loc)
    kf, _ = _jk.compute_job_key(ret_f["canonical"])
    kt, _ = _jk.compute_job_key(ret_t["canonical"])
    check("R-09: episode_type is distinctly hashed (full vs trailer diverge)",
          kf is not None and kt is not None and kf != kt)

    # preset is hash-EXCLUDED: two submissions differing ONLY in preset produce
    # the SAME job key (preset never defeats dedup, matching the schema note).
    pe_solo = _base_for("CNTr09hash000000002")
    pe_solo["data"]["preset"] = "solo"
    pe_int = _base_for("CNTr09hash000000002")
    pe_int["data"]["preset"] = "interview"
    rpe_s = map_payload(pe_solo, tables, expected_location_id=loc)
    rpe_i = map_payload(pe_int, tables, expected_location_id=loc)
    ks, _ = _jk.compute_job_key(rpe_s["canonical"])
    ki, _ = _jk.compute_job_key(rpe_i["canonical"])
    check("R-09: preset is hash-excluded (solo vs interview collide)",
          ks is not None and ki is not None and ks == ki)

    # Unfilled provisioning placeholders: a custom value still carrying
    # SET_AT_PROVISIONING (or its dash/space spellings) is dropped by value-shape
    # validation, so the required-field gate names the field instead of letting the
    # literal placeholder travel into an episode or a Podbean id.
    ph = {"customData": {"production_mode": "Personal Podcast Style",
                         "presentation_style": "Vulnerable",
                         "podcast_id": "SET_AT_PROVISIONING",
                         "show_name": "SET_AT_PROVISIONING",
                         "host_name": "Set-At-Provisioning",
                         "question_1": "Placeholder probe answer."},
          "contact": {"id": "CNTplaceholderprobe001", "first_name": "Pia"},
          "location": {"id": loc}}
    rph = map_payload(ph, tables, expected_location_id=loc)
    check("placeholder: SET_AT_PROVISIONING dropped -> needs_input naming podcast_id",
          rph["status"] == "needs_input" and "podcast_id" in rph["missing"]
          and "SET_AT_PROVISIONING" not in json.dumps(rph["canonical"]))

    # visual_description: the Convert and Flow quick-visual-description survey field
    # carries through to canonical (it is deliberately NOT in HASH_FIELDS, so it can
    # never change a job key).
    vdp = dict(ghl); vdp["customData"] = dict(ghl["customData"])
    vdp["customData"]["visual_description"] = "sunset"
    rvd = map_payload(vdp, tables, expected_location_id=loc)
    check("visual_description carried into canonical",
          rvd["canonical"].get("visual_description") == "sunset")

    # Product: a missing product still defaults to basic, a known human label
    # normalizes, and a value that is PRESENT but not recognized goes to
    # needs_input naming product instead of silently becoming basic.
    check("missing product still defaults to basic",
          r2["canonical"].get("product") == "basic")
    ok_prod = {"data": dict(mk["data"], product="Join the host in my own voice")}
    r_op = map_payload(ok_prod, tables, expected_location_id=loc)
    check("known duo product label maps to duo",
          r_op["canonical"].get("product") == "duo")
    bad_prod = {"data": dict(mk["data"], product="Podcast Platinum")}
    r_bp = map_payload(bad_prod, tables, expected_location_id=loc)
    check("unrecognized product -> needs_input naming product",
          r_bp["status"] == "needs_input" and "product" in r_bp["missing"])
    check("unrecognized product is not defaulted to basic",
          "product" not in r_bp["canonical"])

    # Release date: parseable dates are kept; a PRESENT but unreadable date
    # goes to needs_input instead of being dropped so the episode publishes
    # immediately. A missing date stays optional.
    bad_date = {"data": dict(mk["data"], date_for_release="sometime next week")}
    r_bd = map_payload(bad_date, tables, expected_location_id=loc)
    check("unreadable release date -> needs_input naming publish_timestamp",
          r_bd["status"] == "needs_input" and "publish_timestamp" in r_bd["missing"])
    good_date = {"data": dict(mk["data"], date_for_release="2027-02-14")}
    r_gd = map_payload(good_date, tables, expected_location_id=loc)
    check("readable release date kept",
          r_gd["status"] == "mapped"
          and r_gd["canonical"].get("publish_timestamp") == "2027-02-14")
    check("missing release date stays optional", "publish_timestamp" not in r2["canonical"])

    # Campaign, ad and Facebook lead identifiers sent by the template have
    # canonical homes and pass through; an absent value is never invented.
    attrib = {"data": dict(mk["data"], campaign_name="Spring Launch",
                           campaign_id="camp-1", ad_name="Guest Story A",
                           ad_id="ad-1", facebook_lead_id="fb-lead-123",
                           lead_form_id="form-9")}
    r_at = map_payload(attrib, tables, expected_location_id=loc)
    cat = r_at["canonical"]
    check("campaign, ad and Facebook lead identifiers kept",
          r_at["status"] == "mapped"
          and cat.get("campaign_name") == "Spring Launch"
          and cat.get("campaign_id") == "camp-1"
          and cat.get("ad_name") == "Guest Story A"
          and cat.get("ad_id") == "ad-1"
          and cat.get("facebook_lead_id") == "fb-lead-123"
          and cat.get("lead_form_id") == "form-9")
    check("absent campaign, ad and lead identifiers are not invented",
          all(k not in r2["canonical"] for k in (
              "campaign_name", "campaign_id", "ad_name", "ad_id",
              "facebook_lead_id", "lead_form_id")))

    print("== mapper self-test: %s ==" % ("ALL ASSERTIONS PASSED" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
