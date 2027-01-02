#!/usr/bin/env python3
# =============================================================================
# PODCAST PRODUCTION ENGINE :: JOB KEY + CANONICAL SUBMISSION HASH
# webhook-design.md Section 3.1 (a redelivered webhook can never make a second
# episode)
# -----------------------------------------------------------------------------
# The invariant: one distinct submission produces at most one episode and at most
# one publish, no matter how many times its webhook is delivered.
#
#   job_key = "pd-" + <contact_id> + "-" + first16hex( sha256(canonical_submission) )
#
# - contact_id anchors the key to a person (extracted by the mapper).
# - product and invitation_id are hashed too: the same answers sent for another
#   product or a new guest invitation are a different job. The default product
#   (basic) is left out of the hash so submissions that predate product keep
#   their key; legacy_job_key() recomputes the pre-change key for older jobs.
# - canonical_submission is built AFTER meaning-mapping, from CANONICAL FIELDS ONLY
#   (HASH_FIELDS below), so the same submission arriving via Make.com and via a
#   Convert and Flow (GoHighLevel) webhook (different field spellings, same
#   meaning) hashes identically. Every contact-authored survey answer participates,
#   including the transparency answer (podcast_interview_smiq), so two submissions
#   that differ only in that answer are correctly treated as two distinct episodes.
# - Volatile transport fields (delivery timestamps, event ids, execution ids,
#   signatures, retry counters, _test flags, routing hints like writing_model /
#   web_research_tool / workflow_trigger) are EXCLUDED so they cannot defeat dedup.
#
# Normalization (Section 3.1 step 3): trim whitespace, collapse internal runs of
# whitespace in answer text to single spaces, lowercase enum values, drop
# empty/null fields. Serialize as key=value lines sorted by key, joined with
# newlines; hash that. Deterministic and stdlib-only, so the hash is stable across
# machines and OpenClaw versions.
#
# Consequences: an identical redelivery collides (dedup fires); the same contact
# submitting a genuinely NEW survey (any hashed answer changed) produces a new
# hash and a new episode, which is correct for a weekly Personal Podcast.
#
# EXIT: 0 OK / 2 cannot build (no contact_id) / 3 usage.
# USAGE:
#   python3 job_key.py compute --canonical FILE   (JSON of mapped canonical fields)
#   python3 job_key.py --self-test
# =============================================================================
"""Deterministic job key and canonical submission hash for the Podcast Engine."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

EXIT_OK = 0
EXIT_NO_CONTACT = 2
EXIT_USAGE = 3

JOB_KEY_PREFIX = "pd-"
HASH_HEX_LEN = 16

# The Section 3.1 canonical fields (order irrelevant: we sort by key).
# transparency_answer is included: the mapper maps podcast_interview_smiq/smiq to a
# DISTINCT transparency_answer canonical field (not a q-slot in this slice, because
# the per-style positional q-slot table is deferred to onboarding W1.24). It is a
# real, contact-authored survey answer, so two submissions differing ONLY in the
# transparency answer are genuinely different and MUST produce different job keys;
# excluding it would let the second submission be deduped as a false duplicate and
# no episode would be created. This closes that dedup hole and reconciles Section
# 3.1's field list with Section 4.2's intent that the transparency answer be a
# hashed style-path answer.
HASH_FIELDS = (
    "mode", "style", "show_name", "host_name", "first_name", "last_name",
    "preferred_pronoun", "q1_answer", "q2_answer", "q3_answer", "q4_answer",
    "q5_answer", "q6_answer", "q7_answer", "transparency_answer", "additional_info",
    "target_runtime", "tts_model", "podcast_id", "location_id", "contact_id",
    "publish_timestamp", "episode_type", "explicit", "product", "invitation_id",
)

ENUM_HASH_FIELDS = ("mode", "style", "episode_type", "explicit", "product")
ANSWER_HASH_FIELDS = ("q1_answer", "q2_answer", "q3_answer", "q4_answer", "q5_answer",
                      "q6_answer", "q7_answer", "transparency_answer", "additional_info")
# The fields this key contract gained after the first release, and the original
# field set a job stored before that change was keyed on.
ADDED_HASH_FIELDS = ("product", "invitation_id")
LEGACY_HASH_FIELDS = tuple(f for f in HASH_FIELDS if f not in ADDED_HASH_FIELDS)
# The default product was never part of the original key. Leaving it out keeps
# every submission without a non-default product on its pre-change key.
DEFAULT_PRODUCT = "basic"


def _normalize_value(field, value):
    """Defensive normalization so the hash is stable regardless of how carefully
    the caller pre-normalized the canonical dict."""
    if value is None:
        return None
    text = str(value)
    if field in ANSWER_HASH_FIELDS:
        text = re.sub(r"\s+", " ", text)
    text = text.strip()
    if field in ENUM_HASH_FIELDS:
        text = text.lower()
    if text == "":
        return None
    return text


def build_canonical_submission(canonical, fields=None):
    """Return the canonical submission string that gets hashed. Only the given
    fields (HASH_FIELDS by default) are considered; empty/null fields are
    dropped; the default product is omitted; lines are key=value sorted by key
    and newline-joined."""
    lines = []
    for field in (HASH_FIELDS if fields is None else fields):
        norm = _normalize_value(field, canonical.get(field))
        if norm is None:
            continue
        if field == "product" and norm == DEFAULT_PRODUCT:
            continue
        lines.append("%s=%s" % (field, norm))
    lines.sort()
    return "\n".join(lines)


def _hash16(payload):
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:HASH_HEX_LEN]


def canonical_hash(canonical):
    return _hash16(build_canonical_submission(canonical))


def compute_job_key(canonical):
    """Return (job_key, error). error is set when contact_id is absent (the key
    cannot be anchored to a person; the caller must route to needs_input)."""
    contact_id = _normalize_value("contact_id", canonical.get("contact_id"))
    if not contact_id:
        return None, "contact_id absent: cannot anchor a job key"
    return "%s%s-%s" % (JOB_KEY_PREFIX, contact_id, canonical_hash(canonical)), None


def legacy_job_key(canonical):
    """Return (job_key, error) under the pre-change field set. A dedup lookup
    can use it to find a job stored before product and invitation_id were
    hashed, but only when that stored payload carries the same invitation_id
    and product; otherwise a new invitation with identical answers would be
    swallowed as a duplicate."""
    contact_id = _normalize_value("contact_id", canonical.get("contact_id"))
    if not contact_id:
        return None, "contact_id absent: cannot anchor a job key"
    payload = build_canonical_submission(canonical, LEGACY_HASH_FIELDS)
    return "%s%s-%s" % (JOB_KEY_PREFIX, contact_id, _hash16(payload)), None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compute the Podcast Engine job key.")
    ap.add_argument("cmd", nargs="?", choices=("compute",))
    ap.add_argument("--canonical", help="path to a JSON dict of mapped canonical fields")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", dest="self_test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if args.cmd != "compute":
        ap.error("a command is required (compute) or --self-test")
    if not args.canonical or not Path(args.canonical).is_file():
        ap.error("compute needs --canonical FILE")
    try:
        canonical = json.loads(Path(args.canonical).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("FATAL: cannot read --canonical: %s" % exc, file=sys.stderr)
        return EXIT_USAGE

    job_key, err = compute_job_key(canonical)
    if err:
        print("ERROR: %s" % err, file=sys.stderr)
        return EXIT_NO_CONTACT
    if args.json:
        print(json.dumps({"job_key": job_key, "hash16": canonical_hash(canonical)}, indent=2))
    else:
        print(job_key)
    return EXIT_OK


# =============================================================================
# SELF-TEST
# =============================================================================
def self_test():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok = ok and bool(cond)
        print("  [%s] %s" % ("PASS" if cond else "MISS", name))

    base = {
        "mode": "interview_style_podcast", "style": "counter_intuitive",
        "contact_id": "CNT000000000000000wxyz", "location_id": "LOC0000000000000000abcd",
        "podcast_id": "pb-99", "first_name": "Dana",
        "q1_answer": "Everyone optimizes for speed; I optimize for silence.",
        "publish_timestamp": "2026-07-06T10:00:00Z", "explicit": "no",
    }
    k1, e1 = compute_job_key(base)
    check("job key built", e1 is None and k1 is not None)
    check("pd- prefix", k1.startswith("pd-"))
    check("contact_id anchored in key", "CNT000000000000000wxyz" in k1)
    check("hash suffix is 16 hex", bool(re.search(r"-[0-9a-f]{16}$", k1)))

    # Identical redelivery collides
    k1b, _ = compute_job_key(dict(base))
    check("identical redelivery collides", k1 == k1b)

    # Same submission, different field spelling/order/whitespace still collides
    reordered = {}
    for key in reversed(list(base.keys())):
        reordered[key] = base[key]
    reordered["q1_answer"] = "Everyone   optimizes for speed;   I optimize for silence."
    k1c, _ = compute_job_key(reordered)
    check("reorder + extra whitespace collides", k1 == k1c)

    # Volatile transport fields do NOT affect the key
    volatile = dict(base)
    volatile.update({"_test": True, "retry": True, "writing_model": "kimi-2.6",
                     "web_research_tool": "perplexity", "workflow_trigger": "field_change",
                     "eventId": "evt-abc", "delivery_ts": "2026-07-06T10:00:01Z"})
    k1d, _ = compute_job_key(volatile)
    check("volatile fields ignored", k1 == k1d)

    # A genuinely new survey (one hashed answer changed) diverges
    changed = dict(base)
    changed["q1_answer"] = "Everyone optimizes for speed; I optimize for depth."
    k2, _ = compute_job_key(changed)
    check("one-answer change diverges", k2 != k1)

    # Two submissions differing ONLY in the transparency (SMIQ) answer are distinct
    # episodes, not a false duplicate (the dedup hole this field closes).
    trans_a = dict(base)
    trans_a["transparency_answer"] = "I disclose the AI assist up front."
    trans_b = dict(base)
    trans_b["transparency_answer"] = "I keep the production process private."
    kta, _ = compute_job_key(trans_a)
    ktb, _ = compute_job_key(trans_b)
    check("transparency answer is hashed (differs -> new job)", kta != ktb)
    check("transparency answer changes the base key", kta != k1)
    # ... and an identical transparency answer still collides (whitespace-normalized)
    trans_a2 = dict(base)
    trans_a2["transparency_answer"] = "I disclose   the AI assist up front. "
    kta2, _ = compute_job_key(trans_a2)
    check("identical transparency answer collides", kta == kta2)

    # A changed style diverges (enum is hashed)
    styled = dict(base)
    styled["style"] = "vulnerable"
    k3, _ = compute_job_key(styled)
    check("style change diverges", k3 != k1)

    # Enum case-insensitivity: PERSONAL vs personal do not create two jobs
    a = {"contact_id": "Cx1234567", "mode": "PERSONAL_PODCAST_STYLE", "style": "Vulnerable"}
    b = {"contact_id": "Cx1234567", "mode": "personal_podcast_style", "style": "vulnerable"}
    ka, _ = compute_job_key(a)
    kb, _ = compute_job_key(b)
    check("enum case folds to one key", ka == kb)

    # No contact_id -> error, no key
    k4, e4 = compute_job_key({"mode": "personal_podcast_style"})
    check("no contact_id -> error", k4 is None and e4 is not None)

    # Product and invitation identity: the same answers sent for another
    # product or a new invitation are a new job. The default product is left
    # out of the hash so submissions with no invitation keep their current key,
    # and legacy_job_key() still recomputes the pre-change key for older jobs.
    with_basic = dict(base)
    with_basic["product"] = "basic"
    kp_basic, _ = compute_job_key(with_basic)
    check("default product keeps the pre-change key", kp_basic == k1)
    with_duo = dict(base)
    with_duo["product"] = "duo"
    kp_duo, _ = compute_job_key(with_duo)
    check("another product diverges", kp_duo != k1)
    inv_a = dict(base)
    inv_a["invitation_id"] = "2027-01-01T10:00:00Z"
    inv_b = dict(base)
    inv_b["invitation_id"] = "2027-01-02T10:00:00Z"
    ka, _ = compute_job_key(inv_a)
    kb, _ = compute_job_key(inv_b)
    check("new invitation with same answers diverges", ka != kb)
    ka2, _ = compute_job_key(dict(inv_a))
    check("same invitation redelivery collides", ka2 == ka)
    legacy, legacy_err = legacy_job_key(inv_a)
    check("legacy key matches the pre-change key", legacy_err is None and legacy == k1)
    check("invitation key differs from legacy key", ka != legacy)
    base_legacy, _ = legacy_job_key(base)
    check("no invitation keeps current key", base_legacy == k1)

    print("== job_key self-test: %s ==" % ("ALL ASSERTIONS PASSED" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
