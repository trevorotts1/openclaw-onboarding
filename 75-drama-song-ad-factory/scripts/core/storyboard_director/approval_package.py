"""approval_package.py: the storyboard approval message shows BOTH the written
shot card and that shot's still image (Trevor, 2026-10-09). Stdlib only.

Order: storyboard cards -> one still per shot (cheap) -> THIS approval ->
only then video (the expensive part). ``build`` refuses a shot with no card
fact or no still file; ``approve`` is the only thing that stamps
``storyboard_approved`` (the 14.1 gate kie_dispatch already enforces);
``revise_shot`` redoes one shot's still and re-sends that shot only.

Every shot card carries the repair spec's per-shot facts (Skill 75 section
5.1 item 8): the relevant line, the action, the emotional purpose, the
timing and the character. Large plans are presented as NUMBERED contact
sheets and NUMBERED card pages (ordered part numbers) so a channel limit
never swallows a shot; a small plan is still one message plus one still per
shot in order.

Selective revision (5.1 item 8): ``shot_dependencies`` / ``descendants`` /
``affected_by_revision`` model which shots derive from which (contract
``change_from_prior`` and ``continuity_constraints`` references), so revising
a named shot invalidates only that shot and its descendants while every
unaffected shot keeps its approval. ``shot_revision`` binds an approval to
the contract + still bytes; ``artifact_records`` emits the SHARED artifact
schema (core/contracts/artifact-schema.json) records for the storyboard
artifacts. Named contract consumers of that shared schema: S75-W05
(story_coverage measurement records) and S75-W03 (channel_send / intake_card
typed envelope + delivery outbox) — this module adds no private schema.

Method runs (SPEC C4, METHOD-INTEGRATION F8) add three opt-in arguments, all
defaulting to today's behaviour:
    ``method=True``        the card also carries Story beat / Music / State,
                           and ``scene_match.check_cards`` requires them.
    ``lock_token`` + ``breakthrough_s``
                           the Transformation Lock: the package is refused
                           when a present-time shot after the breakthrough
                           still shows the before-state.
    ``platform_row``       paid/social runs: the card's safe_zone boxes are
                           checked against that platform row's margins.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)

import scene_match.scene_match as SM   # noqa: E402

STILL_MISSING = "STORYBOARD_STILL_MISSING"
#: Trevor 2026-12-01: every image-to-video clip has an approved START and END
#: picture; a shot whose model takes an end picture and has none is refused.
END_STILL_MISSING = "END_STILL_MISSING"
CARD_INCOMPLETE = SM.CARD_INCOMPLETE
FOOTER = ('Say GO if you like them, or tell me which shot to change, '
          'like "shot 2: make her smile".')
#: Numbered contact sheets / card pages kick in for large plans: more than
#: this many shots, or a message past PAGE_LIMIT characters (the channel cap
#: margin the sender also uses). A small plan stays one message, unchanged.
SHEET_MAX = 6
PAGE_MAX_CARDS = 6
PAGE_LIMIT = 4000
# Method card lines (SPEC C4): shown only when the contract carries them, so
# a package built from today's contracts renders byte for byte as before.
_CARD_LINES = (("story_beat", "Story beat"),
               ("music_cue", "Music"),
               ("state", "State"))


class ApprovalError(Exception):
    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code


def _clock(s):
    m, sec = divmod(int(round(s)), 60)
    return "%d:%02d" % (m, sec)


def _characters(shot, contract):
    """The character(s) this shot carries: 14.2 character_ids first, then a
    contract-level fallback. Empty string only when the plan never said."""
    ids = (shot or {}).get("character_ids")
    if isinstance(ids, (list, tuple)):
        ids = ", ".join(str(x) for x in ids if str(x).strip())
    ids = str(ids or "").strip()
    if ids:
        return ids
    c = contract if isinstance(contract, dict) else {}
    for key in ("character", "character_id", "characters"):
        v = c.get(key)
        if isinstance(v, (list, tuple)):
            v = ", ".join(str(x) for x in v if str(x).strip())
        v = str(v or "").strip()
        if v:
            return v
    return ""


def _entry(n, shot, contract, still, end_still=None):
    c = SM.shot_card(shot, contract)
    e = {"n": n, "shot_id": shot["shot_id"],
         "time": "%s-%s" % (_clock(shot["song_start"]), _clock(shot["song_end"])),
         "line": c["line"], "meaning": c["meaning"],
         "where_action": c["where_action"], "face_emotion": c["face_emotion"],
         "still": still}
    if end_still:                      # Trevor 2026-12-01: the clip's END picture
        e["end_still"] = end_still
    # 5.1 item 8 per-shot facts: line, action, emotional purpose, timing,
    # character. Old keys above stay exactly as they were (extend, never
    # remove); these are the presentation additions.
    contract = contract if isinstance(contract, dict) else {}
    e["timing"] = e["time"]
    e["action"] = str(contract.get("character_action") or "").strip()
    e["emotional_purpose"] = c["face_emotion"] \
        or str(contract.get("visible_emotion") or "").strip()
    e["character"] = _characters(shot, contract)
    for key, _ in _CARD_LINES:
        if c.get(key):
            e[key] = c[key]
    return e


def _text(e):
    """One plain shot card. The picture itself is sent as an image beside the
    card, so no file path ever appears in the text (client words only)."""
    head = "".join("\n%s: %s" % (label, e[key]) for key, label in _CARD_LINES if e.get(key))
    lines = ["Shot %d (%s)" % (e["n"], e["time"]) + head]
    story = e.get("action") or e.get("where_action")
    if story:
        lines.append(story)
    feeling = e.get("emotional_purpose") or e.get("face_emotion")
    if feeling:
        lines.append("How it feels: %s" % feeling)
    if e.get("character"):
        lines.append("Who: %s" % e["character"])
    if e.get("meaning"):
        lines.append("What you will take from it: %s" % e["meaning"])
    if e.get("line"):
        lines.append('Words: "%s"' % e["line"])
    if e.get("end_still"):
        lines.append("Pictures: a start picture and an end picture (both attached)")
    return "\n".join(lines)


def _images(e):
    """Sender entries for one shot: ``(n, path)`` for a start-only shot, or
    ``(n, path, "start")`` and ``(n, path, "end")`` for a two-picture clip."""
    if e.get("end_still"):
        return [(e["n"], e["still"], "start"), (e["n"], e["end_still"], "end")]
    return [(e["n"], e["still"])]


def contact_sheets(items, per_sheet=SHEET_MAX):
    """Numbered contact sheets: stills grouped in shot order, each sheet
    numbered k/m with its shot range (5.3: numbered contact sheet for a large
    storyboard). A small plan is one sheet numbered 1/1."""
    groups = [items[i:i + per_sheet] for i in range(0, len(items), per_sheet)] \
        if items else [[]]
    sheets = []
    for k, g in enumerate(groups, 1):
        sheets.append({"n": k, "of": len(groups),
                       "shots": [e["shot_id"] for e in g],
                       "first": g[0]["n"] if g else 0,
                       "last": g[-1]["n"] if g else 0,
                       "caption": "Contact sheet %d/%d - shots %d-%d"
                                  % (k, len(groups),
                                     g[0]["n"] if g else 0, g[-1]["n"] if g else 0),
                       "images": [i for e in g for i in _images(e)]})
    return sheets


def card_pages(items, footer=FOOTER, limit=PAGE_LIMIT, per_page=PAGE_MAX_CARDS):
    """Numbered card pages (ordered part numbers, 5.3): the shot cards split
    at card boundaries under ``limit`` characters and ``per_page`` cards. The
    last page carries the reply footer; earlier pages name the next part."""
    pages, cur = [], []

    def flush():
        if not cur:
            return
        pages.append({"shots": [e["shot_id"] for e in cur],
                      "first": cur[0]["n"], "last": cur[-1]["n"],
                      "text": "\n\n".join(_text(e) for e in cur)})
    for e in items:
        cand = cur + [e]
        body_len = sum(len(_text(x)) + 2 for x in cand)
        if cur and (len(cand) > per_page or body_len > limit - 200):
            flush()
            cur = []
        cur.append(e)
    flush()
    out = []
    for k, p in enumerate(pages, 1):
        head = "Your shot cards, part %d of %d (shots %d-%d)" \
               % (k, len(pages), p["first"], p["last"])
        tail = footer if k == len(pages) else "(continued in part %d)" % (k + 1)
        out.append({"n": k, "of": len(pages), "shots": p["shots"],
                    "first": p["first"], "last": p["last"],
                    "text": "%s\n\n%s\n\n%s" % (head, p["text"], tail)})
    return out


def clip_pairs(ordered, start_only=()):
    """One line per 10-second clip naming the exact pair that will be sent.

    Built from ``approved_frames.clip_pair``, the same function dispatch uses,
    so the chat names what is sent. Every picture named is one the message
    shows (a lip-sync shot shows only its start picture, and a clip that
    closes inside it sends that one)."""
    from frame_support import approved_frames as AF   # noqa: PLC0415
    num = {s["shot_id"]: i for i, s in enumerate(ordered, 1)}
    rows = []
    for n in range(1, AF.clip_count(ordered) + 1):
        pair = AF.clip_pair(ordered, start_only, n)
        rows.append({"clip": n,
                     "start": {"shot": num[pair["start"][0]], "role": pair["start"][1]},
                     "end": {"shot": num[pair["end"][0]], "role": pair["end"][1]}})
    return rows


def _pairs_text(rows):
    lines = ["Clips sent to the video model (each takes one start and one end picture, "
             "all shown above):"]
    for r in rows:
        lines.append("Clip %d: start = shot %d start picture; end = shot %d %s picture"
                     % (r["clip"], r["start"]["shot"], r["end"]["shot"], r["end"]["role"]))
    return "\n".join(lines)


CAPTION_NOT_FROM_PICTURE = "CAPTION_NOT_FROM_PICTURE"


def clip_caption(clip, lyric_ids, lyrics, start_shows, end_shows):
    """The one caption a clip may carry in a chat message: the clip's own approved
    lyric lines plus what each of its two pictures really shows (the still part's own
    ``shows`` text). Nothing is typed by hand and nothing is taken from the story's
    twelve beats by position.

    ``lyrics`` is ``{lyric_id: approved text}``. Refuses ``CAPTION_NOT_FROM_PICTURE``
    when a lyric id is not approved or a picture has no ``shows`` text."""
    ids = [str(i) for i in lyric_ids or []]
    unknown = [i for i in ids if i not in (lyrics or {})]
    if unknown:
        raise ApprovalError(CAPTION_NOT_FROM_PICTURE,
                            "clip %s names lyric ids that are not approved: %s" % (clip, unknown))
    shows = [str(start_shows or "").strip(), str(end_shows or "").strip()]
    if not all(shows):
        raise ApprovalError(CAPTION_NOT_FROM_PICTURE,
                            "clip %s: a picture has no 'shows' text to caption from" % (clip,))
    words = " / ".join(lyrics[i] for i in ids)
    head = "Clip %s" % (clip,) + (' - sings "%s"' % words if words else "")
    return "%s. Start picture: %s. End picture: %s." % (
        head, shows[0].rstrip("."), shows[1].rstrip("."))


def clip_captions(clips, lyrics, parts):
    """``[{"clip", "caption"}]`` for ``clips`` (``[{"clip": n, "lyric_ids": [...]}]``),
    built from the still parts (``{"seg-N-start": {"shows": ...}, ...}``)."""
    out = []
    for c in clips:
        n = c["clip"]
        out.append({"clip": n, "caption": clip_caption(
            n, c.get("lyric_ids"), lyrics,
            (parts.get("seg-%s-start" % n) or {}).get("shows"),
            (parts.get("seg-%s-end" % n) or {}).get("shows"))})
    return out


def check_caption(caption, clip, lyric_ids, lyrics, start_shows, end_shows):
    """A caption about to be sent must be the one built from the picture; a
    hand-typed or improvised caption refuses ``CAPTION_NOT_FROM_PICTURE``."""
    want = clip_caption(clip, lyric_ids, lyrics, start_shows, end_shows)
    if str(caption).strip() != want:
        raise ApprovalError(CAPTION_NOT_FROM_PICTURE,
                            "the caption for clip %s is not built from its lyric ids and its "
                            "pictures' own 'shows' text" % (clip,))
    return want


def _run_json(run_dir, rel):
    import json
    import os
    try:
        with open(os.path.join(os.path.abspath(str(run_dir)), rel), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def run_captions(run_dir):
    """The captions to send for a whole run, built from the run's own records:
    ``creative/lyrics.json`` (approved lines), and ``storyboard/still-parts.json`` (each
    clip's ``lyric_ids`` and what each picture shows: the part's own ``shows`` text, else
    its ``picture_part``). This is the only supported source of a clip caption."""
    lyr = _run_json(run_dir, "creative/lyrics.json") or {}
    lyrics = {str(r.get("line_id")): str(r.get("text") or "")
              for r in lyr.get("lines") or [] if isinstance(r, dict) and r.get("line_id")}
    doc = _run_json(run_dir, "storyboard/still-parts.json") or {}
    parts = doc.get("parts") if isinstance(doc, dict) else None
    if not isinstance(parts, dict) or not parts:
        raise ApprovalError(CAPTION_NOT_FROM_PICTURE,
                            "storyboard/still-parts.json is not on this run")
    shows = {k: dict(v, shows=v.get("shows") or v.get("picture_part"))
             for k, v in parts.items() if isinstance(v, dict)}
    clips = sorted({int(v["clip"]) for v in shows.values() if v.get("clip") is not None})
    rows = [{"clip": n, "lyric_ids": (shows.get("seg-%d-start" % n) or {}).get("lyric_ids") or []}
            for n in clips]
    return clip_captions(rows, lyrics, shows)


def _caption_main(argv=None):
    import argparse
    import json
    import sys
    ap = argparse.ArgumentParser(
        prog="approval_package.py",
        description="Clip captions for the chat, built from the approved lyrics and the "
                    "still parts; never typed by hand.")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--check", default=None, metavar="CLIP=TEXT",
                    help="check one caption about to be sent, e.g. --check '5=Clip 5 - ...'")
    a = ap.parse_args(argv)
    try:
        rows = run_captions(a.run_dir)
        if a.check:
            n, _eq, text = a.check.partition("=")
            want = {r["clip"]: r["caption"] for r in rows}.get(int(n))
            if want is None or text.strip() != want:
                raise ApprovalError(CAPTION_NOT_FROM_PICTURE,
                                    "the caption for clip %s is not the one built from its "
                                    "lyric ids and its pictures" % n)
            rows = [{"clip": int(n), "caption": want}]
        out = {"outcome": "ok", "captions": rows}
        rc = 0
    except ApprovalError as exc:
        out = {"outcome": "rejected", "reason_code": getattr(exc, "code", None)
               or CAPTION_NOT_FROM_PICTURE, "detail": str(exc)}
        rc = 2
    json.dump(out, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return rc


def build(shots, contracts, stills, method=False, lock_token=None,
          breakthrough_s=None, platform_row=None, end_stills=None,
          start_only_shots=()):
    """Approval package, shots in song order: card + still for every shot.

    stills: {shot_id: image file path}. Raises ApprovalError when any card
    fact is missing or any still file does not exist (fail closed).
    ``end_stills`` ({shot_id: image file path}) is the approved END picture of
    every clip (Trevor 2026-12-01: 10 clips = 20 pictures). When it is given,
    every shot not named in ``start_only_shots`` (a model that takes no end
    picture, or a lip-sync shot) must have an end picture file, else
    ``END_STILL_MISSING``; the card and the message show both pictures.
    ``method`` also requires the story beat / music cue / state card facts,
    ``lock_token`` runs the Transformation Lock, ``platform_row`` checks the
    safe zones; each is off unless the caller passes it.

    Returns items/images/message as always, plus ``sheets`` (numbered contact
    sheets), ``pages`` (numbered card pages) and ``large`` (True when the
    plan is presented as sheets + pages instead of one message).
    """
    ordered = sorted(shots or [], key=lambda s: (s["song_start"], s["song_end"]))
    if not ordered:
        raise ApprovalError("STORYBOARD_EMPTY", "no shots to approve")
    bad = SM.check_cards(ordered, contracts, method=method, platform_row=platform_row)
    if bad["findings"]:
        raise ApprovalError(bad["reason_code"], "; ".join(
            "%s: %s" % (f["shot_id"], f["detail"]) for f in bad["findings"]))
    if lock_token or breakthrough_s is not None:
        lock = SM.transformation_lock(ordered, contracts, lock_token, breakthrough_s)
        if lock["findings"]:
            raise ApprovalError(lock["reason_code"], "; ".join(
                "%s: %s" % (f["shot_id"], f["detail"]) for f in lock["findings"]))
    gone = [s["shot_id"] for s in ordered
            if not os.path.isfile((stills or {}).get(s["shot_id"]) or "")]
    if gone:
        raise ApprovalError(STILL_MISSING, "no still image for: " + ", ".join(gone))
    start_only = set(start_only_shots or ())
    if end_stills is not None:
        lacking = [s["shot_id"] for s in ordered
                   if s["shot_id"] not in start_only
                   and not os.path.isfile(end_stills.get(s["shot_id"]) or "")]
        if lacking:
            raise ApprovalError(END_STILL_MISSING,
                                "no end picture for: " + ", ".join(lacking))
    items = [_entry(i, s, contracts.get(s["shot_id"]), stills[s["shot_id"]],
                    (end_stills or {}).get(s["shot_id"])
                    if end_stills is not None and s["shot_id"] not in start_only
                    else None)
             for i, s in enumerate(ordered, 1)]
    pairs = clip_pairs(ordered, start_only) if end_stills is not None else []
    ptext = _pairs_text(pairs) if pairs else ""
    message = ("Storyboard: %d shots (pictures attached). Nothing is made into video until you say go.\n\n%s\n\n%s%s"
               % (len(items), "\n\n".join(_text(e) for e in items),
                  (ptext + "\n\n") if ptext else "", FOOTER))
    sheets = contact_sheets(items)
    pages = card_pages(items)
    if ptext and pages:
        last = pages[-1]
        last["text"] = last["text"].replace("\n\n" + FOOTER, "\n\n" + ptext + "\n\n" + FOOTER) \
            if FOOTER in last["text"] else last["text"] + "\n\n" + ptext
    large = len(items) > PAGE_MAX_CARDS or len(message) > PAGE_LIMIT
    return {"items": items,
            "images": [p for e in items
                       for p in ([e["still"], e["end_still"]] if e.get("end_still")
                                 else [e["still"]])],
            "message": message, "sheets": sheets, "pages": pages,
            "clip_pairs": pairs, "large": large}


def shot_dependencies(shots, contracts):
    """Declared derivation edges: {shot_id: set(shot_ids it derives from)}.

    A shot derives from another when its 14.3 ``change_from_prior`` names that
    shot's id, its 14.2 ``continuity_constraints`` name that shot's id, or its
    ``change_from_prior`` is non-empty and the other shot is its immediate
    predecessor in song order (the statement is about that shot by
    definition). Nothing else couples two shots: an unrelated shot is never
    dragged into a revision.
    """
    ordered = sorted(shots or [], key=lambda s: (s["song_start"], s["song_end"]))
    ids = [s["shot_id"] for s in ordered]
    deps = {sid: set() for sid in ids}

    def _text_of(v):
        if isinstance(v, (list, tuple)):
            return " ".join(str(x) for x in v)
        return str(v or "")

    for i, s in enumerate(ordered):
        sid = s["shot_id"]
        contract = (contracts or {}).get(sid) or {}
        prior = ids[i - 1] if i else None
        change = _text_of(contract.get("change_from_prior")).strip()
        named = _text_of(contract.get("change_from_prior")) + " " \
            + _text_of(s.get("continuity_constraints"))
        for other in ids:
            if other != sid and other in named.split():
                deps[sid].add(other)
        if change and prior:
            deps[sid].add(prior)
    return deps


def descendants(shots, contracts, shot_ids):
    """Every transitive descendant of ``shot_ids`` (excludes the inputs):
    shots whose declared facts derive from a revised shot."""
    deps = shot_dependencies(shots, contracts)
    out, queue, seen = set(), list(shot_ids), set(shot_ids)
    while queue:
        cur = queue.pop()
        for sid, ds in deps.items():
            if cur in ds and sid not in seen:
                seen.add(sid)
                out.add(sid)
                queue.append(sid)
    return sorted(out)


def affected_by_revision(shots, contracts, revised_ids):
    """(affected, kept): selective invalidation. The revised shots plus every
    descendant are affected; every other shot keeps its standing (and its
    approval)."""
    revised = [s for s in (revised_ids or [])]
    desc = descendants(shots, contracts, revised)
    affected = sorted(set(revised) | set(desc))
    all_ids = [s["shot_id"] for s in sorted(
        shots or [], key=lambda s: (s["song_start"], s["song_end"]))]
    kept = [sid for sid in all_ids if sid not in affected]
    return affected, kept


def shot_revision(shot, contract, still_path, end_still_path=None):
    """Stable revision identity for one shot's approval binding: the contract
    and shot record bytes plus the still bytes (the spec's revision/hash
    binding — an approval survives only while this digest holds). A clip with
    an END picture also binds those bytes, so changing the end picture
    invalidates that shot's approval; with no end picture the digest is the
    same as before."""
    h = hashlib.sha256()
    h.update(json.dumps({"shot": shot, "contract": contract},
                        sort_keys=True, ensure_ascii=True,
                        default=str).encode("utf-8"))
    try:
        with open(still_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    except OSError:
        h.update(b"missing-still")
    if end_still_path is not None:
        h.update(b"|end-still|")
        try:
            with open(end_still_path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
        except (OSError, TypeError):
            h.update(b"missing-end-still")
    return h.hexdigest()


def approval_entries(shots, contracts, stills, at=None, end_stills=None,
                     start_only_shots=()):
    """Per-shot approval records: {shot_id: {status, revision, still_sha256}}.
    A clip with an end picture adds ``end_still_sha256``.

    ``status`` is "pending" until the client approves; the runner flips it to
    "approved" and back to "invalidated" on a scoped revision."""
    out = {}
    for s in sorted(shots or [], key=lambda x: (x["song_start"], x["song_end"])):
        sid = s["shot_id"]
        still = (stills or {}).get(sid) or ""
        only = sid in set(start_only_shots or ())
        end = ((end_stills or {}).get(sid)
               if end_stills is not None and not only else None)
        out[sid] = {"status": "pending",
                    "revision": shot_revision(s, (contracts or {}).get(sid), still, end),
                    "still_sha256": _file_sha(still)}
        if end:
            out[sid]["end_still_sha256"] = _file_sha(end)
        if only and end_stills is not None:
            # a lip-sync shot keeps one picture: no end receipt is stamped, and
            # a clip that closes inside it sends this shot's START picture
            out[sid]["start_only"] = True
    return out


def _file_sha(path):
    try:
        with open(path, "rb") as f:
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
            return h.hexdigest()
    except OSError:
        return ""


def artifact_records(run_id, shots, contracts, stills, stale=(), end_stills=None):
    """Shared artifact-schema records (core/contracts/artifact-schema.json)
    for every storyboard artifact: one image record per still and one json
    record for the shot contracts. Selective revision flips ``stale`` on the
    affected records only (stale-flag invalidation, schema section 22).

    Named contract consumers of this shared schema: S75-W05 (story_coverage
    measurement records) and S75-W03 (channel_send/intake_card typed envelope
    and durable delivery outbox). Keep this shape additive-only so both
    consumers keep reading the same record.
    """
    stale = set(stale or ())
    recs = []
    for s in sorted(shots or [], key=lambda x: (x["song_start"], x["song_end"])):
        sid = s["shot_id"]
        still = (stills or {}).get(sid) or ""
        sha = _file_sha(still)
        if sha:
            recs.append({"schema_version": "1.0.0",
                         "artifact_id": "storyboard.still.%s" % sid,
                         "run_id": str(run_id),
                         "stage": "storyboard", "kind": "image",
                         "path": str(still), "sha256": sha,
                         "version": 1, "stale": sid in stale,
                         "supersedes": None})
        end = (end_stills or {}).get(sid) or ""
        end_sha = _file_sha(end) if end else ""
        if end_sha:
            recs.append({"schema_version": "1.0.0",
                         "artifact_id": "storyboard.end-still.%s" % sid,
                         "run_id": str(run_id),
                         "stage": "storyboard", "kind": "image",
                         "path": str(end), "sha256": end_sha,
                         "version": 1, "stale": sid in stale,
                         "supersedes": None})
    recs.append({"schema_version": "1.0.0",
                 "artifact_id": "storyboard.contracts",
                 "run_id": str(run_id),
                 "stage": "storyboard", "kind": "json",
                 "path": "storyboard/contracts.json",
                 "sha256": hashlib.sha256(json.dumps(
                     contracts or {}, sort_keys=True, ensure_ascii=True,
                     default=str).encode("utf-8")).hexdigest(),
                 "version": 1,
                 "stale": bool(stale), "supersedes": None})
    return recs


#: Public alias: the runner composes revision messages from the same card
#: text the package renders (one format, never two).
card_text = _text


def approve(shots, contracts, stills, method=False, lock_token=None,
            breakthrough_s=None, platform_row=None, end_stills=None,
            start_only_shots=()):
    """Stamp every shot storyboard_approved, only if the full package builds."""
    build(shots, contracts, stills, method=method, lock_token=lock_token,
          breakthrough_s=breakthrough_s, platform_row=platform_row,
          end_stills=end_stills, start_only_shots=start_only_shots)
    return [dict(s, status="storyboard_approved") for s in shots]


def revise_end_still(shots, contracts, end_stills, shot_id, make_end_still):
    """Redo ONE shot's END picture only: ``make_end_still(shot_id, card)``
    makes it, the start picture and every other shot are untouched. Returns
    the new ``end_stills`` map."""
    if shot_id not in {s["shot_id"] for s in shots}:
        raise ApprovalError("SHOT_UNKNOWN", shot_id)
    shot = next(s for s in shots if s["shot_id"] == shot_id)
    card = SM.shot_card(shot, (contracts or {}).get(shot_id))
    return dict(end_stills, **{shot_id: make_end_still(shot_id, card)})


def revise_shot(shots, contracts, stills, shot_id, changes, make_still,
                method=False, lock_token=None, breakthrough_s=None, platform_row=None,
                end_stills=None, start_only_shots=()):
    """Client edit to one shot: apply ``changes`` to its contract, call
    ``make_still(shot_id, card)`` for THAT shot only, return
    (contracts, stills, message) where message re-sends only that shot.
    The client then approves again; only approve() stamps shots.
    """
    if shot_id not in {s["shot_id"] for s in shots}:
        raise ApprovalError("SHOT_UNKNOWN", shot_id)
    contracts = dict(contracts, **{shot_id: dict(contracts.get(shot_id) or {}, **changes)})
    shot = next(s for s in shots if s["shot_id"] == shot_id)
    stills = dict(stills, **{shot_id: make_still(shot_id, SM.shot_card(shot, contracts[shot_id]))})
    pkg = build(shots, contracts, stills, method=method, lock_token=lock_token,
                breakthrough_s=breakthrough_s, platform_row=platform_row,
                end_stills=end_stills, start_only_shots=start_only_shots)
    e = next(i for i in pkg["items"] if i["shot_id"] == shot_id)
    return contracts, stills, "Updated shot %d.\n\n%s\n\n%s" % (e["n"], _text(e), FOOTER)


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(_caption_main())
