#!/usr/bin/env python3
"""approved_frames: bind each Agnes clip's two pictures to what the client approved.

Trevor 2026-12-01: the client approves exactly the pictures that will be sent.
The chat approval shows a START and an END picture per shot
(``storyboard/stills.json`` + ``storyboard/end-stills.json``) and the approval
record (``storyboard/approval.json``) keeps each picture's sha256. An Agnes clip
is a fixed 10-second window, so clip N takes the START picture of the shot that
is on screen when the window opens and the END picture of the shot that is on
screen when it closes. The picture files a clip sends (``generation/segments/
segment-N/keyframe-seg-N-{start,end}.png``) must hash to those receipts: a
changed picture, either one, is refused by name before anything is uploaded or
sent.

stdlib only; reads the run folder, writes only the adopted picture copies.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil

SEGMENT_S = 10
REFUSAL = "AGNES_PICTURE_NOT_APPROVED"
#: The binding cannot be read at all (module missing, no approval record, no
#: readable shot timeline). Refused by name, never skipped.
UNAVAILABLE = "AGNES_FRAME_BINDING_UNAVAILABLE"


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc


def _sha(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return ""


FRAME_EXTS = (".png", ".jpg")   # the still door saves what Agnes sent


_FP = []


def _frame_paths():
    """``frame_paths`` loaded by file path (this module may be imported as a
    package member or as a bare file; the finder sits beside it either way)."""
    if not _FP:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "s75_frame_paths", os.path.join(os.path.dirname(
                os.path.abspath(__file__)), "frame_paths.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _FP.append(mod)
    return _FP[0]


def segment_path(run_dir, n, role):
    """Segment ``n``'s ``role`` picture: the .png or .jpg that exists.

    Same finder as every other reader (``frame_paths``): the plain name, else
    the highest ``-rN`` retry name. When none exists this is the .png path
    (where an approved picture is copied to, and what a "missing" message
    names).
    """
    return _frame_paths().picture_path(run_dir, n, role)


def _shots(run_dir):
    sb = os.path.join(str(run_dir), "storyboard")
    for name in ("shot-list.json", "gate.json"):
        doc = _read(os.path.join(sb, name))
        shots = doc.get("shots") if isinstance(doc, dict) else doc
        if isinstance(shots, list) and shots and all(
                isinstance(s, dict) and "song_start" in s for s in shots):
            return sorted(shots, key=lambda s: (s["song_start"], s["song_end"]))
    return []


def _shot_at(shots, t):
    for s in shots:
        if s["song_start"] <= t < s["song_end"]:
            return s
    return shots[-1] if t >= shots[-1]["song_end"] else shots[0]


def clip_count(shots):
    """How many 10-second clips the shot timeline spans."""
    end = max(float(s["song_end"]) for s in shots)
    return max(1, int(-(-end // SEGMENT_S)))


def clip_pair(shots, start_only, n):
    """Which picture clip ``n`` sends, as ``{"start": (shot_id, role), "end": (shot_id, role)}``.

    The START picture is the start picture of the shot on screen when the
    window opens; the END picture is the end picture of the shot on screen
    when it closes. A lip-sync shot keeps one picture, so a window that closes
    inside one sends that shot's START picture (the client was shown it) as its
    end. The approval message and dispatch both read this one function, so what
    the client sees in chat is what is sent.
    """
    start_only = set(start_only or ())
    t0 = (int(n) - 1) * SEGMENT_S
    t1 = int(n) * SEGMENT_S - 0.001
    a = _shot_at(shots, t0)["shot_id"]
    b = _shot_at(shots, t1)["shot_id"]
    return {"start": (a, "start"), "end": (b, "start" if b in start_only else "end")}


def approved_state(run_dir):
    """The approval record when the client approved, else None."""
    st = _read(os.path.join(str(run_dir), "storyboard", "approval.json"))
    if isinstance(st, dict) and st.get("state") == "approved" and isinstance(st.get("shots"), dict):
        return st
    return None


def expected(run_dir, n):
    """``{"start": {shot_id, sha256, source}, "end": {...}}`` for clip ``n``.

    None when the binding cannot be read (no approved storyboard, or an
    unreadable shot timeline); ``refusal`` turns that into a named refusal.
    """
    st = approved_state(run_dir)
    shots = _shots(run_dir)
    if st is None or not shots:
        return None
    sb = os.path.join(str(run_dir), "storyboard")
    start_only = [sid for sid, e in st["shots"].items()
                  if isinstance(e, dict) and e.get("start_only")]
    pair = clip_pair(shots, start_only, n)
    out = {}
    for role in ("start", "end"):
        sid, which = pair[role]
        key, src = (("still_sha256", "stills.json") if which == "start"
                    else ("end_still_sha256", "end-stills.json"))
        receipt = (st["shots"].get(sid) or {}).get(key)
        listing = _read(os.path.join(sb, src)) or {}
        out[role] = {"shot_id": sid, "sha256": receipt or "",
                     "source": listing.get(sid) if isinstance(listing, dict) else None}
    return out


def adopt(run_dir, n):
    """Copy the approved pictures into clip ``n``'s picture slots when a slot is empty."""
    want = expected(run_dir, n)
    if want is None:
        return False
    for role, row in want.items():
        dest = segment_path(run_dir, n, role)
        src = row["source"]
        if (os.path.isfile(dest) and os.path.getsize(dest) > 0) or not src:
            continue
        if row["sha256"] and _sha(src) == row["sha256"]:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(src, dest)
    return True


def refusal(run_dir, n):
    """None when both of clip ``n``'s pictures are the approved ones, else a refusal dict."""
    want = expected(run_dir, n)
    if want is None:
        return {"reason_code": UNAVAILABLE, "role": "both", "segment": int(n),
                "detail": "the approved start and end pictures for clip %d cannot be "
                          "read (no approved storyboard on record, or the shot "
                          "timeline in storyboard/shot-list.json is unreadable); "
                          "nothing is sent." % int(n)}
    for role in ("start", "end"):
        row = want[role]
        got = _sha(segment_path(run_dir, n, role))
        if not row["sha256"]:
            return {"reason_code": REFUSAL, "role": role, "segment": int(n),
                    "detail": "shot %s has no approved %s picture on record; nothing is sent."
                              % (row["shot_id"], role)}
        if got != row["sha256"]:
            return {"reason_code": REFUSAL, "role": role, "segment": int(n),
                    "detail": "clip %d's %s picture is not the one the client approved "
                              "for shot %s (approved sha256 %s, file sha256 %s); "
                              "nothing is sent. Restore the approved picture or show the "
                              "client the new one for a fresh approval."
                              % (n, role, row["shot_id"], row["sha256"][:12], (got or "none")[:12])}
    return None
