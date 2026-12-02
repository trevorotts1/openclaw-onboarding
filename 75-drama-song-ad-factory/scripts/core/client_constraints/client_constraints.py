#!/usr/bin/env python3
"""client_constraints: the facts a client states, recorded once, checked before any picture.

The client's corrections (no such character, a heritage, how many clips may use one
place, words the face must never show, which clips show a device with the client's
own screens) are written ONCE to ``control/client-constraints.json``. Every picture
prompt is then checked against that file before a picture is made or paid for.

Schema (``blackceo.client-constraints/v1``), every key optional::

    max_clips_per_location   {location_id: n}
    forbidden_people         ["daughter", ...]        refused anywhere in a prompt
    forbidden_terms          ["doorway", ...]         refused anywhere in a prompt
    required_identity_phrases ["African American woman", ...]  in every lead picture
    expression_rules         ["lips together whenever the lead is in frame", ...]
    screens                  {"5/start": "phone", "7/end": "laptop"}

Refusal code: ``CLIENT_CONSTRAINT_VIOLATED`` with the list of problems. Nothing is
reserved or charged when it refuses. Stdlib only. No network, no spend, no write.
"""
from __future__ import annotations

import json
import os
import re

SCHEMA = "blackceo.client-constraints/v1"
RELPATH = os.path.join("control", "client-constraints.json")
REFUSAL = "CLIENT_CONSTRAINT_VIOLATED"

#: Expression words that may stand only on the AVOID line (the Negatives block).
EXPRESSION_WORDS = ("smile", "smiling", "grin", "grinning", "beaming", "laugh",
                    "laughing", "teeth", "open mouth", "open-mouthed")

#: The word-for-word SCREEN block every green-screen plate prompt carries.
SCREEN_BLOCK = ("SCREEN: The device screen is one flat solid pure green #00FF00 area "
                "inside a thin dark bezel, angled toward and facing the camera, fully "
                "visible, with no interface, no glare and no text on it.")
SCREEN_REQUIRED = ("solid pure green", "#00FF00", "flat", "facing the camera")

#: Each forbidden expression word with its inflections: 'laughs' and 'smiled' are the
#: same breach as 'laugh' and 'smile'.
_EXPR_FORMS = {
    "smile": r"smil(?:e|es|ed|ing)", "smiling": r"smiling",
    "grin": r"grin(?:s|ned|ning)?", "grinning": r"grinning",
    "beaming": r"beaming",
    "laugh": r"laugh(?:s|ed|ing|ter)?", "laughing": r"laughing",
    "teeth": r"teeth",
    "open mouth": r"open[ -]mouth(?:ed)?", "open-mouthed": r"open[ -]mouthed",
}
_EXPR_RX = [(w, re.compile(r"(?<![A-Za-z])(?:%s)(?![A-Za-z])" % _EXPR_FORMS[w], re.I))
            for w in EXPRESSION_WORDS]

_KEYS = ("max_clips_per_location", "forbidden_people", "forbidden_terms",
         "required_identity_phrases", "expression_rules", "screens")
_LISTS = ("forbidden_people", "forbidden_terms", "required_identity_phrases",
          "expression_rules")


class ConstraintError(ValueError):
    def __init__(self, code, message, problems=None):
        super().__init__("%s: %s" % (code, message))
        self.code = code
        self.problems = problems or []


def _word_re(term):
    return re.compile(r"(?<![A-Za-z])" + re.escape(str(term).strip()) + r"(?![A-Za-z])", re.I)


def validate(doc):
    """Problems with the file's shape (empty list = valid)."""
    if not isinstance(doc, dict):
        return ["NOT_AN_OBJECT"]
    out = []
    for k in doc:
        if k not in _KEYS and k not in ("schema", "sources", "note"):
            out.append("UNKNOWN_KEY:%s" % k)
    if doc.get("schema", SCHEMA) != SCHEMA:
        out.append("BAD_SCHEMA:%r" % (doc.get("schema"),))
    for k in _LISTS:
        v = doc.get(k, [])
        if not isinstance(v, list) or any(not isinstance(i, str) or not i.strip() for i in v):
            out.append("BAD_LIST:%s" % k)
    m = doc.get("max_clips_per_location", {})
    if not isinstance(m, dict) or any(
            not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in m.values()):
        out.append("BAD_MAP:max_clips_per_location")
    s = doc.get("screens", {})
    if not isinstance(s, dict) or any(v not in ("phone", "laptop") for v in s.values()) \
            or any(not re.match(r"^\d+/(start|end)$", str(k)) for k in s):
        out.append("BAD_MAP:screens")
    return out


def load(run_dir):
    """The run's constraints, or None when the run has none. A file that is there but
    unreadable or malformed refuses (never silently ignored)."""
    path = os.path.join(os.path.abspath(str(run_dir)), RELPATH)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ConstraintError("CLIENT_CONSTRAINTS_UNREADABLE", "%s: %s" % (RELPATH, exc))
    bad = validate(doc)
    if bad:
        raise ConstraintError("CLIENT_CONSTRAINTS_INVALID", "%s: %s" % (RELPATH, "; ".join(bad)))
    return doc


def split_expression_rules(rules):
    """``(positive, negative)`` clauses. A clause that names a forbidden expression word
    belongs on the AVOID line; the rest is written into the expression block."""
    pos, neg = [], []
    rx = [r for _w, r in _EXPR_RX]
    for rule in rules or []:
        for clause in re.split(r"\s*[,;]\s*", str(rule)):
            clause = clause.strip().rstrip(".")
            if not clause:
                continue
            (neg if any(r.search(clause) for r in rx) else pos).append(clause)
    return pos, neg


def avoid_text(text):
    """``(main, avoid)``: the prompt without, and with only, its AVOID paragraphs
    (a paragraph that starts ``AVOID:`` or ``Negatives:``)."""
    main, avoid = [], []
    for para in re.split(r"\n\s*\n", text or ""):
        (avoid if re.match(r"\s*(AVOID|Negatives)\s*:", para, re.I) else main).append(para)
    return "\n\n".join(main), "\n\n".join(avoid)


def _p(where, problem, detail=None):
    d = {"where": where, "problem": problem}
    if detail is not None:
        d["detail"] = detail
    return d


def check_prompt(text, constraints, *, where="prompt", lead=True, screen=None,
                 look_block=None, banned_words=(), logical_key=None):
    """Problems (a list of dicts) for ONE picture prompt."""
    c = constraints or {}
    out = []
    text = text or ""
    main, _avoid = avoid_text(text)
    for term in list(c.get("forbidden_people", [])) + list(c.get("forbidden_terms", [])):
        if _word_re(term).search(text):
            out.append(_p(where, "FORBIDDEN_TERM", term))
    for term, rx in _EXPR_RX:
        if rx.search(main):
            out.append(_p(where, "EXPRESSION_WORD_OUTSIDE_AVOID", term))
    if lead:
        low = text.lower()
        for need in c.get("required_identity_phrases", []):
            if need.lower() not in low:
                out.append(_p(where, "REQUIRED_IDENTITY_MISSING", need))
        pos, _neg = split_expression_rules(c.get("expression_rules", []))
        for clause in pos:
            if clause.lower() not in low:
                out.append(_p(where, "EXPRESSION_RULE_MISSING", clause))
    own = main.replace(look_block, " ") if look_block else main
    for w in banned_words or ():
        if str(w).strip() and _word_re(w).search(own):
            out.append(_p(where, "LOOK_BANNED_WORD", w))
    if screen:
        for need in SCREEN_REQUIRED:
            if need.lower() not in text.lower():
                out.append(_p(where, "SCREEN_SPEC_MISSING", need))
    elif "#00ff00" in text.lower():
        out.append(_p(where, "GREEN_SCREEN_IN_NON_SCREEN_PICTURE"))
    return out


def check_locations(clip_locations, constraints):
    """``clip_locations`` {clip_number: location_id} against max_clips_per_location."""
    out = []
    limits = (constraints or {}).get("max_clips_per_location") or {}
    counts = {}
    for clip in sorted(clip_locations):
        loc = clip_locations[clip]
        counts.setdefault(loc, []).append(clip)
    for loc, n in limits.items():
        used = counts.get(loc, [])
        if len(used) > n:
            out.append(_p("plan", "LOCATION_OVER_LIMIT",
                          "%s is used by clips %s, the client allows %d" % (loc, used, n)))
    return out


def check_prompts(run_dir, prompts, constraints=None, *, banned_words=None,
                  look_block=None):
    """Check a set of prompts. ``prompts`` is a list of dicts ``{key, text,
    clip, location_id, lead, screen}``. Returns ``{"verdict", "problems"}``;
    never raises for a violation. ``constraints`` defaults to the run's file."""
    c = constraints if constraints is not None else load(run_dir)
    problems = []
    for p in prompts:
        problems += check_prompt(p.get("text"), c, where=p.get("key") or "prompt",
                                 lead=p.get("lead", True), screen=p.get("screen"),
                                 look_block=look_block, banned_words=banned_words or ())
    if c:
        clips = {}
        for p in prompts:
            if p.get("clip") is not None and p.get("location_id"):
                clips.setdefault(p["clip"], p["location_id"])
        problems += check_locations(clips, c)
    return {"verdict": "FAIL" if problems else "PASS", "problems": problems,
            "reason_code": REFUSAL if problems else None}


def _read_json(run_dir, rel):
    try:
        with open(os.path.join(os.path.abspath(str(run_dir)), rel), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def check_plan(run_dir, constraints=None):
    """Plan-level problems for the whole run, read from what is ON DISK:

    * lyric order and coverage: ``storyboard/shot-seeds.json`` against
      ``creative/lyrics.json`` (``LYRIC_NOT_APPROVED``, ``LYRIC_ORDER``,
      ``LYRIC_UNCOVERED``; a missing seeds file is ``LYRIC_SEEDS_MISSING``);
    * location limits: the place each clip's still part names, against
      ``max_clips_per_location``.

    A run with neither lyrics nor limits has nothing to check here."""
    run = os.path.abspath(str(run_dir))
    out = []
    if os.path.isfile(os.path.join(run, "creative", "lyrics.json")):
        from lyric_map import lyric_map as LM
        try:
            fid = LM.check_lyric_fidelity(run)
        except LM.LyricMapError as exc:
            if exc.code != "LYRICS_UNREADABLE":      # a sheet with no lines is not a lyric run
                out.append(_p("plan", "LYRIC_SEEDS_MISSING" if exc.code == "SEEDS_UNREADABLE"
                              else exc.code, str(exc)))
        else:
            for e in fid["errors"]:
                out.append(_p(e.get("where") or "plan", e["code"], e.get("detail")))
    limits = (constraints or {}).get("max_clips_per_location")
    if limits:
        parts = (_read_json(run, os.path.join("storyboard", "still-parts.json")) or {}).get(
            "parts") or {}
        clips = {}
        for key, row in parts.items():
            m = re.match(r"^seg-(\d+)-(start|end)$", str(key))
            if m and isinstance(row, dict) and row.get("location_id"):
                clips.setdefault(int(m.group(1)), row["location_id"])
        out += check_locations(clips, constraints)
    return out


def gate_zero(run_dir, prompt, request=None):
    """Gate 0 of the paid door, image jobs only. -> None when open, else a refusal
    dict ``{reason_code, detail, problems}``. Besides the prompt, the whole plan on disk is
    held to the approved lyrics (order, coverage) and the location limits (``check_plan``).
    A run with no constraints file and no lyric sheet passes."""
    if not run_dir:
        return None
    try:
        c = load(run_dir)
    except ConstraintError as exc:
        return {"reason_code": exc.code, "detail": str(exc), "problems": []}
    plan = check_plan(run_dir, c)
    if not c and not plan:
        return None
    req = request if isinstance(request, dict) else {}
    key = str(req.get("logical_key") or "")
    screen = bool(re.match(r"^plate-seg-", key))
    problems = list(plan)
    if c:
        problems += check_prompt(prompt, c, where=key or "image prompt",
                                 lead=req.get("lead_in_frame", True) is not False,
                                 screen=screen or None)
    if problems:
        return {"reason_code": REFUSAL, "problems": problems,
                "detail": "%d problem(s): %s" % (len(problems), "; ".join(
                    "%s %s" % (x["problem"], x.get("detail", "")) for x in problems[:8]))}
    return None
