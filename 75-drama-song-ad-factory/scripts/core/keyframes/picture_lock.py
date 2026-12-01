#!/usr/bin/env python3
"""keyframes.picture_lock: the picture lock's fixed blocks, built from the run's
own records (plan 3H.1). Nothing here is hand text about a run: every block is
copied from a locked record, and a missing or unapproved record refuses by name.

    look        control/look-lock.json  style_blocks.h3_block + keyframe_clause + palette
    identity    character/bible.json    every identity field of every approved character
    place       (none)                  the lock carries no place: nothing in the World Bible
                                        is true of every still (each place, its time of day and
                                        its set pieces come only from the still's own place block)
    wardrobe    character/bible.json    wardrobe_rules + accessories
    expression  character/bible.json    expression_range
    text_rules  agnes_plan.NO_TEXT_BLOCK
    negatives   minimax-h3 fragments BASE_NEGATIVES + prohibited_drift + World never_list

The per-shot place (one location, the facts of THAT frame) is NOT here: it is added to the
shot's own part by ``keyframes.picture_prompt.place_block``.

Stdlib only. No network, no spend, no write.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)

LOOK_LOCK_RELPATH = os.path.join("control", "look-lock.json")
CHARACTER_BIBLE_RELPATH = os.path.join("character", "bible.json")
CHARACTER_APPROVAL_RELPATH = os.path.join("character", "approval.json")
#: The one World Bible path (the run writes world/bible.json, like
#: character/bible.json and continuity/bible.json).
WORLD_BIBLE_RELPATH = os.path.join("world", "bible.json")
#: Read only when the canonical file is absent (older runs).
WORLD_BIBLE_LEGACY_RELPATH = os.path.join("world", "world-bible.json")

#: Character-bible fields that are not identity text.
_NOT_IDENTITY = frozenset({"id", "approved_reference_asset_ids", "wardrobe_rules",
                           "accessories", "expression_range", "prohibited_drift"})
#: The lock's text blocks that must carry no text invitation (``text_rules`` is the one
#: block that talks about words, to ban them).
TEXT_CHECKED_BLOCKS = ("look", "identity", "wardrobe", "expression", "negatives")


from keyframes import still_text as _ST  # noqa: E402
from keyframes.picture_prompt import _fact as fact  # noqa: E402  one renderer for record facts


class LockError(ValueError):
    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code


def _read(run_dir, rel):
    path = os.path.join(os.path.abspath(str(run_dir)), rel)
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError):
        return None, None


def read_world(run_dir):
    """``(world, relpath, sha256)``; the canonical path first, then the legacy one."""
    for rel in (WORLD_BIBLE_RELPATH, WORLD_BIBLE_LEGACY_RELPATH):
        doc, sha = _read(run_dir, rel)
        if isinstance(doc, dict):
            return doc, rel, sha
    return None, None, None


def _label(key):
    return key.replace("_", " ").capitalize()


def _approved_characters(run_dir):
    bible, bible_sha = _read(run_dir, CHARACTER_BIBLE_RELPATH)
    approval, approval_sha = _read(run_dir, CHARACTER_APPROVAL_RELPATH)
    if not isinstance(bible, dict) or not bible.get("characters"):
        raise LockError("CHARACTER_BIBLE_MISSING", "%s is not on this run" % CHARACTER_BIBLE_RELPATH)
    if not isinstance(approval, dict) or approval.get("status") != "approved":
        raise LockError("CHARACTER_NOT_APPROVED", "%s is not approved" % CHARACTER_APPROVAL_RELPATH)
    if approval.get("bible_revision") != bible.get("revision"):
        raise LockError("CHARACTER_NOT_APPROVED",
                        "approval is for bible revision %r, the bible is revision %r"
                        % (approval.get("bible_revision"), bible.get("revision")))
    return bible, {CHARACTER_BIBLE_RELPATH: bible_sha, CHARACTER_APPROVAL_RELPATH: approval_sha}


def _check_cast(world, bible):
    """Every World Bible cast_ref names an approved character at its revision."""
    ids = {c.get("id") for c in bible["characters"] if isinstance(c, dict)}
    for ref in world.get("cast_refs") or []:
        cid = (ref or {}).get("character_id")
        if cid not in ids or (ref or {}).get("identity_revision") != bible.get("revision"):
            raise LockError("WORLD_CAST_NOT_APPROVED",
                            "World Bible cast_ref %r is not an approved character at bible "
                            "revision %r; re-author the World Bible from the approved cast"
                            % (ref, bible.get("revision")))


def _brands(run_dir):
    """The names a still never carries: the offer, brand and product of brief.json."""
    brief, _ = _read(run_dir, "brief.json")
    brief = brief if isinstance(brief, dict) else {}
    return [brief[k].strip() for k in ("offer", "brand", "product")
            if isinstance(brief.get(k), str) and brief[k].strip()]


def _negatives(world, bible, root=None, brands=(), owned=""):
    from prompt_templates import prompt_templates as PT
    h3 = PT.load("model", "minimax-h3", root=root)
    items = list((h3.get("fragments") or {}).get("BASE_NEGATIVES") or [])
    for c in bible["characters"]:
        items += ["no %s" % d for d in (c.get("prohibited_drift") or []) if str(d).strip()]
    items += [str(n).strip() for n in (world.get("never_list") or []) if str(n).strip()]
    items = [t for t in (_ST.still_safe(i, brands) for i in items) if t]
    # One ban per clause (a compound item is split), a statement that talks about
    # words ("first-frame words stay exact", "no new writing", "no lettering") is not
    # a ban for a still (the Text Rules block carries the ban on words) and is dropped,
    # and exact or near-exact duplicates from the three sources are merged.
    clauses = []
    for it in items:
        clauses.extend(c for c in _ST.split_bans(it) if not _ST.invites_text(c)
                       and not _ST.invitations(c))
    clauses = _ST.dedupe(clauses)
    if owned:       # a ban that only restates a fact an earlier block already states
        clauses = _ST.drop_restated(clauses, owned)
    return "; ".join(clauses) + "."


def build_picture_lock(run_dir, root=None):
    """The lock ``prompt_builder.assemble`` reads: ``{version, blocks, banned_words,
    fingerprints, sources, sha256}``. Refuses by name; never invents a block."""
    from style_defaults import look_lock as LL
    from agnes_plan import agnes_plan as AP
    look, look_sha = _read(run_dir, LOOK_LOCK_RELPATH)
    if not isinstance(look, dict):
        raise LockError("LOOK_LOCK_MISSING", "%s is not on this run" % LOOK_LOCK_RELPATH)
    if not LL.verify_fingerprint(look):
        raise LockError("LOOK_LOCK_FINGERPRINT", "%s does not match its fingerprint" % LOOK_LOCK_RELPATH)
    sb = look.get("style_blocks") or {}
    if not all(str(sb.get(k) or "").strip() for k in LL.REQUIRED_BLOCKS):
        raise LockError("LOOK_LOCK_MISSING", "look lock lacks %s" % (LL.REQUIRED_BLOCKS,))
    world, world_rel, world_sha = read_world(run_dir)
    if world is None:
        raise LockError("WORLD_BIBLE_MISSING", "%s is not on this run" % WORLD_BIBLE_RELPATH)
    bible, char_srcs = _approved_characters(run_dir)
    _check_cast(world, bible)
    brands = _brands(run_dir)

    # The palette sentence lives in the h3 block and again in look.palette: merge the
    # three sources and keep each sentence once, then drop a closing sentence that only
    # restates what the sentences before it say.
    look_text = _ST.dedupe_sentences_union(
        _ST.dedupe_sentences(sb["h3_block"], sb["keyframe_clause"], look.get("palette")))
    # Each fact once, in the block that owns it: wardrobe and accessories belong to
    # Wardrobe, so Identity leaves out a clause they already say; a ban never restates
    # a fact the blocks before it state.
    identity, wardrobe, expression, owned_phrases = [], [], [], []
    for c in bible["characters"]:
        who = str(c.get("name") or c.get("id")).strip()
        wr = "; ".join(t for t in (fact(c.get("wardrobe_rules")), fact(c.get("accessories"))) if t)
        if wr:
            wardrobe.append(_ST.tidy("%s wears %s." % (who, wr)))
            owned_phrases += [t.strip() for t in wr.split(";") if len(t.strip().split()) >= 3]
        fields = []
        for k, v in c.items():
            if k in _NOT_IDENTITY:
                continue
            clauses = _ST.drop_restated([t.strip() for t in fact(v).split(";") if t.strip()], wr)
            if clauses:
                fields.append("%s: %s" % (_label(k), "; ".join(clauses)))
        identity.append(_ST.tidy("%s (approved character %s, bible revision %s). %s."
                                 % (who, c.get("id"), bible.get("revision"), ". ".join(fields))))
        if fact(c.get("expression_range")):
            expression.append(_ST.tidy("%s's expression range: %s." % (who, fact(c["expression_range"]))))
    # The lock carries no place block: nothing the World Bible says is true of every
    # still (its places differ, its light changes by place and hour, its set pieces and
    # time jumps belong to one still). Each still's place comes only from its own
    # place block (``keyframes.picture_prompt.place_block``).
    owned = " ".join([look_text] + identity + wardrobe + expression)
    blocks = {"look": _ST.tidy(look_text), "identity": " ".join(identity),
              "wardrobe": " ".join(wardrobe), "expression": " ".join(expression),
              "text_rules": AP.NO_TEXT_BLOCK,
              "negatives": _negatives(world, bible, root, brands, owned)}
    blocks = {k: v for k, v in blocks.items() if v}
    for k in TEXT_CHECKED_BLOCKS:       # the whole lock is checked, not only the shot part
        found = _ST.invitations(blocks.get(k, ""), brands)
        if found:
            raise LockError(_ST.STILL_TEXT_INVITATION,
                            "the lock's %s block invites on-screen text: %s"
                            % (k, "; ".join("%s %r" % kv for kv in found[:6])))
    sources = {LOOK_LOCK_RELPATH: look_sha, world_rel: world_sha}
    sources.update(char_srcs)
    lock = {"version": look.get("version"), "blocks": blocks,
            "banned_words": list(look.get("banned_words") or []),
            "owned_phrases": owned_phrases,
            "fingerprints": [], "sources": sources,
            "world": {"path": world_rel, "revision": world.get("revision"),
                      "content_digest": world.get("content_digest")}}
    lock["sha256"] = hashlib.sha256(json.dumps(
        {"blocks": blocks, "sources": sources}, sort_keys=True).encode("utf-8")).hexdigest()
    return lock, world
