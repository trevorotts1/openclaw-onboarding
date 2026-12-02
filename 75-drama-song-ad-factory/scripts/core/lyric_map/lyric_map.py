#!/usr/bin/env python3
"""lyric_map: the story beats of a picture plan come from the approved lyrics.

The approved lyric sheet (``creative/lyrics.json``) is the only source of what a
clip says. This stage runs after the song pick and before still writing:

* ``build_lyric_map`` makes one story beat per approved line, in lyric order, each
  carrying its ``lyric_ids`` and its times. Times come from the picked song's
  ``aligned-words.json``. When that file is empty, a measured transcription of the
  picked song is used and the map records which method it used. With neither, the
  build refuses ``ALIGNMENT_MISSING``: draft blueprint times never stand in.
* ``check_lyric_fidelity`` holds a set of shot seeds to the approved lines:
  ``LYRIC_NOT_APPROVED``, ``LYRIC_ORDER``, ``LYRIC_UNCOVERED``.

Stdlib only. ``build_lyric_map`` never calls a service; a transcriber is injected.
"""
from __future__ import annotations

import difflib
import glob
import json
import os
import re

SCHEMA = "blackceo.lyric-map/v1"
RELPATH = os.path.join("creative", "lyric-map.json")
LYRICS_RELPATH = os.path.join("creative", "lyrics.json")
SEEDS_RELPATH = os.path.join("storyboard", "shot-seeds.json")
MATCH_FLOOR = 0.6
MEASURED_NAME = "measured-words.json"


class LyricMapError(ValueError):
    def __init__(self, code, message, errors=None):
        super().__init__("%s: %s" % (code, message))
        self.code = code
        self.errors = errors or []


def _read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _tok(text):
    return re.sub(r"[^a-z0-9']+", "", str(text or "").lower())


def _tokens(text):
    return [t for t in (_tok(w) for w in str(text or "").split()) if t]


def _norm(text):
    return " ".join(_tokens(text))


def read_lyrics(run_dir):
    """``[(line_id, text)]`` in approved order, from creative/lyrics.json."""
    path = os.path.join(os.path.abspath(str(run_dir)), LYRICS_RELPATH)
    try:
        doc = _read_json(path)
    except (OSError, ValueError) as exc:
        raise LyricMapError("LYRICS_UNREADABLE", "%s: %s" % (LYRICS_RELPATH, exc))
    lines = doc.get("lines") if isinstance(doc, dict) else None
    out = [(str(ln.get("line_id")), str(ln.get("text") or "")) for ln in lines or []
           if isinstance(ln, dict) and ln.get("line_id") and str(ln.get("text") or "").strip()]
    if not out:
        raise LyricMapError("LYRICS_UNREADABLE", "%s holds no lines" % LYRICS_RELPATH)
    return out


def _find_aligned(run_dir, aligned_path):
    if aligned_path:
        return aligned_path
    hits = sorted(glob.glob(os.path.join(os.path.abspath(str(run_dir)), "music", "takes",
                                         "*", "*", "aligned-words.json")))
    return hits[0] if len(hits) == 1 else None


def _words(raw):
    ws = [w for w in raw or [] if isinstance(w, dict) and _tok(w.get("word"))
          and (w.get("startS") if "startS" in w else w.get("start_s")) is not None]

    def s(w):
        return float(w["startS"] if "startS" in w else w["start_s"])

    def e(w):
        v = w.get("endS") if "endS" in w else w.get("end_s")
        return float(v if v is not None else s(w))
    ws.sort(key=s)
    return [(_tok(w["word"]), s(w), e(w)) for w in ws]


def _find_measured(run_dir, measured_path):
    """The measured transcription of the picked song: ``--words-json`` or the one
    ``music/takes/*/*/measured-words.json`` on the run (same word shape as
    aligned-words.json: ``{"word", "startS", "endS"}``)."""
    if measured_path:
        return measured_path
    hits = sorted(glob.glob(os.path.join(os.path.abspath(str(run_dir)), "music", "takes",
                                         "*", "*", MEASURED_NAME)))
    return hits[0] if len(hits) == 1 else None


def build_lyric_map(run_dir, *, aligned_path=None, measured_path=None, transcriber=None):
    """The map as a dict. Refuses by name (``LyricMapError``) and writes nothing."""
    lines = read_lyrics(run_dir)
    path = _find_aligned(run_dir, aligned_path)
    method, source, words = None, None, []
    if path:
        try:
            words = _words(_read_json(path))
        except (OSError, ValueError):
            words = []
        if words:
            method, source = "aligned_words", os.path.relpath(path, os.path.abspath(str(run_dir)))
    if not words:
        mpath = _find_measured(run_dir, measured_path)
        if mpath:
            try:
                words = _words(_read_json(mpath))
            except (OSError, ValueError) as exc:
                raise LyricMapError("MEASURED_WORDS_UNREADABLE", "%s: %s" % (mpath, exc))
            if words:
                method = "measured_transcription"
                source = os.path.relpath(os.path.abspath(mpath), os.path.abspath(str(run_dir)))
    if not words and callable(transcriber):
        words = _words(transcriber(run_dir))
        if words:
            method, source = "measured_transcription", "transcriber"
    if not words:
        raise LyricMapError(
            "ALIGNMENT_MISSING",
            "no word timing for the picked song: aligned-words.json is %s and no measured "
            "transcription was supplied (put a measured transcription of the picked song "
            "beside it as %s, or pass --words-json); draft blueprint times are never used "
            "instead" % ("empty" if path else "not found or not unique", MEASURED_NAME))
    beats, cursor = [], 0
    for n, (lid, text) in enumerate(lines, 1):
        want = _tokens(text)
        best = None
        for i in range(cursor, len(words) - len(want) + 1):
            got = [w[0] for w in words[i:i + len(want)]]
            score = difflib.SequenceMatcher(None, want, got).ratio()
            if best is None or score > best[0] + 1e-9:
                best = (score, i)
            if score == 1.0:
                break
        if best is None or best[0] < MATCH_FLOOR:
            raise LyricMapError("ALIGNMENT_LINE_NOT_FOUND",
                                "approved line %s (%r) was not found in the picked song's words, "
                                "after the line before it" % (lid, text))
        i = best[1]
        beats.append({"beat_id": "LB-%02d" % n, "lyric_ids": [lid], "lyric_text": text,
                      "start_s": round(words[i][1], 3),
                      "end_s": round(words[i + len(want) - 1][2], 3),
                      "match": round(best[0], 3)})
        cursor = i + len(want)
    return {"schema": SCHEMA, "method": method, "timing_source": source,
            "story_beats": beats}


def write_lyric_map(run_dir, **kw):
    """Build and write creative/lyric-map.json. Never overwrites an existing map."""
    path = os.path.join(os.path.abspath(str(run_dir)), RELPATH)
    if os.path.exists(path):
        raise LyricMapError("LYRIC_MAP_EXISTS", "%s is already on this run" % RELPATH)
    doc = build_lyric_map(run_dir, **kw)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, sort_keys=True)
    return doc


def load_lyric_map(run_dir):
    """The run's lyric map, or None when it has none."""
    path = os.path.join(os.path.abspath(str(run_dir)), RELPATH)
    try:
        doc = _read_json(path)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("story_beats"), list) else None


def lyric_moment(lyric_map, t):
    """The lyric beat sung at second ``t``: the one covering it, else the last one that
    started before it, else the first. None for a map with no beats."""
    rows = [b for b in (lyric_map or {}).get("story_beats") or [] if isinstance(b, dict)]
    if not rows:
        return None
    for b in rows:
        a, z = b.get("start_s"), b.get("end_s")
        if a is not None and z is not None and float(a) <= t < float(z):
            return b
    before = [b for b in rows if b.get("start_s") is not None and float(b["start_s"]) <= t]
    return before[-1] if before else rows[0]


def check_lyric_fidelity(run_dir, seeds=None):
    """Hold shot seeds to the approved lines. ``seeds`` defaults to the run's
    ``storyboard/shot-seeds.json``. Returns ``{"outcome", "reason_code", "errors"}``."""
    lines = read_lyrics(run_dir)
    approved = [lid for lid, _t in lines]
    by_id = dict(lines)
    texts = {_norm(t) for _i, t in lines}
    if seeds is None:
        try:
            doc = _read_json(os.path.join(os.path.abspath(str(run_dir)), SEEDS_RELPATH))
        except (OSError, ValueError) as exc:
            raise LyricMapError("SEEDS_UNREADABLE", "%s: %s" % (SEEDS_RELPATH, exc))
        seeds = doc.get("seeds") if isinstance(doc, dict) else doc
    errors, used = [], []
    for s in seeds or []:
        if not isinstance(s, dict):
            continue
        where = str(s.get("shot_id") or s.get("beat_id") or "seed")
        ids = [str(i) for i in (s.get("lyric_ids") or [])]
        used += ids
        text = s.get("lyric_text")
        if isinstance(text, str) and text.strip():
            pieces = [p for p in re.split(r"\n| / ", text) if p.strip()]
            bad = [p for p in pieces if _norm(p) not in texts]
            if bad:
                errors.append({"code": "LYRIC_NOT_APPROVED", "where": where, "detail": bad})
            elif ids and [_norm(p) for p in pieces] != [_norm(by_id.get(i, "")) for i in ids]:
                errors.append({"code": "LYRIC_NOT_APPROVED", "where": where,
                               "detail": "lyric_text does not match its lyric_ids %s" % ids})
        unknown = [i for i in ids if i not in by_id]
        if unknown:
            errors.append({"code": "LYRIC_NOT_APPROVED", "where": where,
                           "detail": "unknown lyric ids %s" % unknown})
    known = [i for i in used if i in by_id]
    missing = [i for i in approved if i not in known]
    if missing:
        errors.append({"code": "LYRIC_UNCOVERED", "where": "plan", "detail": missing})
    if known != [i for i in approved if i in known]:
        errors.append({"code": "LYRIC_ORDER", "where": "plan",
                       "detail": "lyric ids run %s, the approved order is %s" % (known, approved)})
    first = errors[0]["code"] if errors else None
    return {"outcome": "rejected" if errors else "ok", "reason_code": first,
            "errors": errors}


def main(argv=None):
    import argparse
    import sys
    ap = argparse.ArgumentParser(
        prog="lyric_map.py",
        description="Build creative/lyric-map.json from the approved lyrics and the picked "
                    "song's word timing; or check a run's seeds against the approved lines.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write creative/lyric-map.json (never overwrites)")
    b.add_argument("--run-dir", required=True)
    b.add_argument("--aligned-words", default=None)
    b.add_argument("--words-json", default=None,
                   help="measured transcription of the picked song, used when "
                        "aligned-words.json is empty")
    c = sub.add_parser("check", help="check storyboard/shot-seeds.json against the lyrics")
    c.add_argument("--run-dir", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "build":
            doc = write_lyric_map(a.run_dir, aligned_path=a.aligned_words,
                                  measured_path=a.words_json)
            out = {"outcome": "ok", "method": doc["method"],
                   "timing_source": doc["timing_source"], "beats": len(doc["story_beats"]),
                   "path": RELPATH}
        else:
            out = check_lyric_fidelity(a.run_dir)
    except LyricMapError as exc:
        out = {"outcome": "rejected", "reason_code": exc.code, "detail": str(exc)}
    json.dump(out, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if out.get("outcome") == "ok" else 2


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(main())
