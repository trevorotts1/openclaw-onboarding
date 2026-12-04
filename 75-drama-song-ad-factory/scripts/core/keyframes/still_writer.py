#!/usr/bin/env python3
"""keyframes.still_writer: the prompt writers for the Agnes stills (F-SPD-4).

SKILL.md "Prompt writers fan out": the shots' own prompt parts are written in
parallel, one writer per 2 to 3 prompts, every writer reading the same spine,
Story Beats, World Bible, character bible and lock, and one joiner collects the
parts. The Prompt Builder assembles and stamps after the join.

Here one writer takes one clip (its START and END still = 2 prompts), so a
90-second ad is 9 writers working at once. Each writer is one dispatch through
the run's BUILD binding (``ai_models.admit_dispatch`` / ``record_attempt``) with
a receipt; the joiner writes ``storyboard/still-parts.json``. A writer's part is
checked in code before it is kept: the place must be a locked World Bible place,
the camera facts must pass ``camera_shot_rules.build_shot_brief``, no look-banned
word, and no repeated filler (Skill 63's padding test).

The model call itself is a seam: ``call(request, admission) -> {raw_text,
response_model, resolved_provider_model, response_id, provider}``.
``openrouter_call`` is the production seam for an ``openrouter`` route.

    python3 still_writer.py write --run-dir RUN --delivered-s 90 --attempt-prefix still-writer-1
    python3 still_writer.py check --run-dir RUN --attempt-id still-check-1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)

TOOL_NAME = "keyframes.still_writer"
PROMPT_REVISION = "still-picture-part/v1"
PARTS_RELPATH = os.path.join("storyboard", "still-parts.json")
PARTS_SCHEMA = "blackceo.skill75.still-parts/v1"
#: F-SPD-4: one writer per 2 to 3 prompts. One clip = 2 prompts.
PROMPTS_PER_WRITER = 2

WRITER_INSTRUCTION = """You write the shot part of still-picture prompts for an image model.
Use only the run's approved records in this message as sources: the story beat, the approved sung line(s) of the moment (lyric_text on each still, with lyric_ids; the picture shows what that line is about and never writes it), the shot seed, the World Bible, the approved character bible, the look lock and the camera vocabulary. Never invent a person, a place, a prop, a name or an event the records do not hold. The only named person is the approved character; any other person the records mention is referred to as the records refer to them (for example "her mother"), never by an invented name.
For each still listed under STILLS, return one object:
  still_id: as given.
  location_id: exactly the location_id given on the still. Both stills of one clip use ONE place (the clip's main place); a change of place happens between clips, never inside one. Never describe another place.
  time_of_day: the time this moment happens as plain words from the World Bible era (for example "pre-dawn", "early morning", "full daylight"). No digits and no clock time.
  crowd_state: "empty" when the approved character is alone in the place, otherwise a short state name.
  set_pieces_in_view: the set pieces from this place's layout features that THIS frame shows, copied by name from the World Bible, at least one. The list and your picture_part must agree exactly: every set piece your picture_part shows or mentions (the armchair, the side table, the counter, the car, the window and so on) is in this list, and a set piece not in this list is never mentioned in picture_part. The dashboard is the glowing screen on the counter: any glowing screen your picture_part shows IS the dashboard and must be listed by that name. The dashboard appears only when the beat or its scene shows it.
  brief: {framing, angle, camera_move, lens_mm, f_number, emotion, content_mode, lighting, eyeline} chosen only from CAMERA VOCABULARY; lens_mm and f_number must match the emotion's row in emotion_lens_aperture.
  picture_part: the frozen moment in plain sentences: who is where in the place, body pose, head and eyes, hands and what they touch, face and the visible emotion, the props of this beat and where they sit, framing and composition in the 9:16 frame, what the light from the place's own sources does at this time of day on her face and the room. START is the first beat of the action, before it moves; END is the closing pose of the clip's action. The two stills of one clip share place, wardrobe and light, yet each is written fresh: no sentence of the START part is repeated in the END part.
  sources: the record fields each fact came from (for example "beat SB-02.development", "world.locations[loc_kitchen_001].layout").
People and light, checked by the second model: describe a person only with the facts the records give; where the records give another person no gender, age, looks or clothing, write "the other caregiver" and "their", never she, he, her or his, and add no looks and no clothing (no coat, sleeve, scarf or bag). Use the place's lighting record as it is: its source and its direction are fixed (a window light that is "low and sideways" stays low and sideways at every hour; only its brightness and colour follow the time of day), and START and END of one clip use the same light direction.
Text rules, checked in code (a part that breaks them is refused and you write it again): no clock time or clock reading anywhere (a clock may be in view, its face turned away or unreadable); no quoted speech and no sentence a person says (describe the emotion and the action instead); never name the product, the brand or an app (a phone shows a glowing screen whose content is not readable); never use the words words, caption, sign, logo, lettering or text.
Length: the assembled prompt is FIXED_CHARS of locked blocks, plus the place block (PLACE_BLOCK_CHARS for your location), plus about 400 characters of beat and brief text, plus your picture_part. Write a picture_part that brings the total near TARGET characters, never under FLOOR and never over CAP. Do not repeat anything the locked blocks or the place block already say (never write the Wardrobe block's own phrases, for example the accessories' names, again; show what the light does to them instead); every sentence must add a new fact about this moment. No padding, no repeated sentences.
Return JSON only: {"stills": [ ... ]}."""

CHECK_INSTRUCTION = """You check still-picture shot parts written by another model.
Use only the run's approved records in this message as sources. For every still, confirm: every fact traces to the records named in its sources; the only named person is the approved character and any other person is referred to as the records refer to them; the location is exactly the location_id given on the still and the time fit the beat and the World Bible; a person the records do not describe is given no gender, age, looks or clothing; the light's source and direction are the place's lighting record, and START and END of a clip share the same light direction; both stills of one clip are in the same place; no clock time or clock reading; no quoted speech; no product or brand name; no on-screen words; every set piece in view is in the World Bible place and shown by this beat, and the picture part names no set piece (a glowing screen on the counter is the dashboard) that its set_pieces_in_view list leaves out; no padding or repeated sentences; START and END of a clip share place, wardrobe and light.
Return JSON only: {"pass": true|false, "problems": [{"still_id": "...", "problem": "..."}]}."""

#: Refusals the writer is asked to redo (the code checks name what to fix).
REDO_CODES = frozenset({"STILL_TEXT_INVITATION", "STILL_PLACE_MISMATCH",
                        "STILL_SET_PIECE_UNKNOWN", "STILL_SET_PIECE_NOT_IN_BEAT",
                        "STILL_SET_PIECE_UNLISTED", "STILL_SET_PIECE_MISSING",
                        "STILL_PROMPT_LENGTH", "STYLE_WORD_BANNED", "PICTURE_PROMPT_PADDED",
                        "STILL_PART_RESTATES_LOCK",
                        "STILL_TIME_OF_DAY_NOT_PLAIN", "STILL_PART_REPEATED"})
REDO_LIMIT = 3
CHECK_RELPATH = os.path.join("storyboard", "still-check.json")
CHECK_SCHEMA = "blackceo.skill75.still-check/v1"


class WriterError(ValueError):
    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code


def _sha(obj):
    data = obj if isinstance(obj, (bytes, bytearray)) else json.dumps(
        obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _read(run_dir, rel):
    try:
        with open(os.path.join(run_dir, rel), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _world_content(world):
    """The World Bible content a writer reads (provenance and seal dropped)."""
    return {k: v for k, v in world.items()
            if k not in ("provenance", "seal", "dependencies", "content_digest")}


def brand_names(run_dir):
    """The names a still never carries: the offer, brand and product of brief.json."""
    brief = _read(run_dir, "brief.json")
    brief = brief if isinstance(brief, dict) else {}
    return [brief[k].strip() for k in ("offer", "brand", "product")
            if isinstance(brief.get(k), str) and brief[k].strip()]


def _scene_of(beat, world, AP):
    """The World Bible scene of a story beat (SB-07 / SC-07, else the scene sharing the
    most words): what the scene shows and the set pieces it uses are approved records
    of what the beat puts in view."""
    scenes = [s for s in (world.get("scenes") or []) if isinstance(s, dict)]
    if not isinstance(beat, dict) or not scenes:
        return None
    n = AP._num(beat.get("story_beat_id"))
    for sc in scenes:
        if n is not None and AP._num(sc.get("scene_id")) == n:
            return {k: sc.get(k) for k in ("scene_id", "location_id", "action", "uses")}
    mine = AP._words(beat.get("development")) | AP._words(beat.get("change"))
    best = max(scenes, key=lambda sc: len(mine & AP._words(sc.get("action"))))
    if mine & AP._words(best.get("action")):
        return {k: best.get(k) for k in ("scene_id", "location_id", "action", "uses")}
    return None


def _lyrics_and_constraints(run_dir):
    """``(lyric_map, constraints)`` the writers read. A run with approved lyrics needs its
    lyric map, and the shot seeds on disk must follow those lyrics, before any writer
    is asked for a picture (``LYRIC_MAP_MISSING`` / the lyric fidelity code)."""
    from client_constraints import client_constraints as CC
    from lyric_map import lyric_map as LM
    try:
        constraints = CC.load(run_dir)
    except CC.ConstraintError as exc:
        raise WriterError(exc.code, str(exc)) from None
    lyric_map = None
    if os.path.isfile(os.path.join(run_dir, "creative", "lyrics.json")):
        lyric_map = LM.load_lyric_map(run_dir)
        if lyric_map is None:
            raise WriterError("LYRIC_MAP_MISSING", "creative/lyric-map.json is not on this run; "
                              "build it with scripts/core/lyric_map/lyric_map.py build "
                              "--run-dir RUN before the writers start")
        try:
            fid = LM.check_lyric_fidelity(run_dir)
        except LM.LyricMapError as exc:
            raise WriterError(exc.code, str(exc)) from None
        if fid["outcome"] != "ok":
            raise WriterError(fid["reason_code"], "storyboard/shot-seeds.json does not follow the "
                              "approved lyrics: %s" % json.dumps(fid["errors"])[:500])
    return lyric_map, constraints


def _seed_for(f, seeds, seed_list):
    """The shot seed of one still. A blueprint run keys its seeds by the blueprint's
    ``story_beat_id`` (SB-NN); a run with approved lyrics keys them by the lyric-map beat
    (LB-NN). Then the seed is the one whose approved line the still is written to: among the
    seeds that carry a line of the still's window (``lyric_ids``), the one the picture's
    moment sits in (``moment_lyric_ids``) when there are several; with no line ids, the lyric
    seed whose song window holds the picture's second. Otherwise the blueprint's own key."""
    window = {str(i) for i in (f.get("lyric_ids") or [])}
    moment = {str(i) for i in (f.get("moment_lyric_ids") or [])}
    if window:
        hits = [sd for sd in seed_list if window & {str(i) for i in sd.get("lyric_ids") or []}]
        if len(hits) > 1:
            hits = [sd for sd in hits if moment & {str(i) for i in sd.get("lyric_ids") or []}] \
                or hits
        if hits:
            return hits[0]
    t = f.get("t_s")
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        for sd in seed_list:
            a, z = sd.get("song_start"), sd.get("song_end")
            if sd.get("lyric_source") == "lyric_map" and isinstance(a, (int, float)) \
                    and isinstance(z, (int, float)) and a <= t < z:
                return sd
    return seeds.get(f.get("story_beat_id"))


def packets(run_dir, delivered_s, root=None):
    """The writer packets: one per clip, every writer reading the same records."""
    from agnes_plan import agnes_plan as AP
    from keyframes import picture_lock as LK
    from keyframes import picture_prompt as PP
    from prompt_templates import prompt_builder as PB
    from prompt_templates import prompt_templates as PT
    from camera_shot_rules import vocabulary as V
    run_dir = os.path.abspath(str(run_dir))
    blueprint = _read(run_dir, os.path.join("creative", "blueprint.json"))
    if not isinstance(blueprint, dict):
        raise WriterError("BLUEPRINT_MISSING", "creative/blueprint.json is not on this run")
    lock, world = LK.build_picture_lock(run_dir, root=root)
    seed_list = [s for s in ((_read(run_dir, os.path.join(
        "storyboard", "shot-seeds.json")) or {}).get("seeds") or []) if isinstance(s, dict)]
    seeds = {s.get("shot_id"): s for s in seed_list}
    lyric_map, constraints = _lyrics_and_constraints(run_dir)
    bible = _read(run_dir, LK.CHARACTER_BIBLE_RELPATH)
    floor, target, cap, band_src = PB.agnes_image_band()
    fixed = "\n\n".join("%s: %s" % (k.replace("_", " ").title(), v)
                        for k, v in PB._blocks(lock))
    place_chars = {p["location_id"]: len(PP.place_block(p, "empty", ""))
                   for p in world.get("locations") or [] if p.get("location_id")}
    roles = (PT.load("manifest", root=root).get("frame_roles") or {})
    beats = {b.get("story_beat_id"): b for b in blueprint.get("story_beats") or []}
    common = {
        "world_bible": _world_content(world),
        "character_bible": bible,
        "locked_blocks": dict(PB._blocks(lock)),
        "frame_roles": {r: roles.get(r) for r in ("start", "end")},
        "camera_vocabulary": V.full_vocabulary(),
        "never_name": brand_names(run_dir),
        "budget": {"FIXED_CHARS": len(fixed), "PLACE_BLOCK_CHARS": place_chars,
                   "FLOOR": floor, "TARGET": target, "CAP": cap, "band_source": band_src},
    }
    out = []
    for seg in AP.segments(delivered_s):
        plan = AP.still_plan(seg, blueprint, world, lyric_map, constraints)
        stills = []
        for role in ("start", "end"):
            f = plan[role]
            stills.append({"still_id": "seg-%d-%s" % (seg["index"], role), "role": role,
                           "clip": seg["index"], "t_s": f["t_s"],
                           "location_id": f.get("location_id"),
                           "window": [seg["start_s"], seg["end_s"]],
                           "beat": beats.get(f["story_beat_id"]),
                           "scene": _scene_of(beats.get(f["story_beat_id"]), world, AP),
                           "shot_seed": (_seed_for(f, seeds, seed_list) or {}).get("contract"),
                           "lyric_ids": f.get("lyric_ids") or [],
                           "lyric_text": f.get("lyric_text") or ""})
        out.append({"writer_id": "clip-%d" % seg["index"], "stills": stills, "common": common,
                    "_ctx": {"segment": seg, "blueprint": blueprint}})
    return out, lock, world


def build_request(packet, instruction=WRITER_INSTRUCTION, feedback=None):
    body = dict(packet["common"])
    body["STILLS"] = packet["stills"]
    head = instruction
    if feedback:
        head += ("\n\nYOUR PREVIOUS ANSWER WAS REFUSED BY THE CODE CHECKS: %s\n"
                 "Write every still again and fix exactly that." % feedback)
    content = head + "\n\nRECORDS (JSON):\n" + json.dumps(body, ensure_ascii=False)
    return {"tool": TOOL_NAME, "prompt_revision": PROMPT_REVISION,
            "writer_id": packet.get("writer_id"),
            "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_object"}}


def _json_of(text):
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    try:
        return json.loads(t)
    except ValueError as exc:
        raise WriterError("STILL_WRITER_UNPARSEABLE", "model output is not JSON: %s" % exc)


def validate_part(part, still, world, lock, brand_names=()):
    """Code checks on one writer part; returns the brief. Refuses by name."""
    import re
    from camera_shot_rules import brief as CB
    from keyframes import picture_prompt as PP
    from keyframes import still_text as ST
    from prompt_templates import prompt_builder as PB
    sid = still["still_id"]
    place = PP.place_for(world, part.get("location_id"))
    if place is None:
        raise WriterError("STILL_PLACE_UNKNOWN", "%s names %r, not a locked World Bible place"
                          % (sid, part.get("location_id")))
    if still.get("location_id") and part.get("location_id") != still["location_id"]:
        raise WriterError("STILL_PLACE_MISMATCH",
                          "%s is in %r but this clip's one place is %r; both pictures of a clip "
                          "use the clip's main place" % (sid, part.get("location_id"),
                                                         still["location_id"]))
    tod = str(part.get("time_of_day") or "")
    if re.search(r"\d", tod):
        raise WriterError("STILL_TIME_OF_DAY_NOT_PLAIN",
                          "%s time_of_day %r carries a digit; say pre-dawn, early morning, "
                          "full daylight (no clock time)" % (sid, tod))
    in_view = part.get("set_pieces_in_view")
    if not isinstance(in_view, list) or not [x for x in in_view if str(x).strip()]:
        raise WriterError(PP.STILL_SET_PIECE_MISSING,
                          "%s lists no set piece in view; list every set piece of %s that the "
                          "frame shows (at least one), copied by name from the World Bible"
                          % (sid, part.get("location_id")))
    beat = still.get("beat") or {}
    scene = still.get("scene") or {}
    beat_text = " ".join([str(beat.get(k) or "") for k in ("development", "change")]
                         + [str(scene.get("action") or "")]
                         + [str(u) for u in scene.get("uses") or []]).lower()
    for name in part.get("set_pieces_in_view") or []:
        if PP.feature_match(place, str(name)) is None:
            raise WriterError("STILL_SET_PIECE_UNKNOWN",
                              "%s lists %r in view; it is not a set piece of %s"
                              % (sid, name, part.get("location_id")))
        if "dashboard" in str(name).lower() and "dashboard" not in beat_text:
            raise WriterError("STILL_SET_PIECE_NOT_IN_BEAT",
                              "%s shows the dashboard but beat %s (and its scene) does not"
                              % (sid, beat.get("story_beat_id")))
    b = part.get("brief") or {}
    try:
        brief = CB.build_shot_brief(sid, b.get("framing"), b.get("angle"), b.get("camera_move"),
                                    b.get("lens_mm"), b.get("f_number"), b.get("emotion"),
                                    b.get("content_mode") or "music", lighting=b.get("lighting"),
                                    eyeline=b.get("eyeline"))
    except CB.BriefError as exc:
        raise WriterError("STILL_BRIEF_INVALID", "%s: %s %s" % (sid, exc.code, exc))
    text = str(part.get("picture_part") or "").strip()
    if not text:
        raise WriterError("STILL_PART_EMPTY", "%s has no picture_part" % sid)
    missing = PP.unlisted_set_pieces(place, in_view, text)
    if missing:
        raise WriterError(PP.STILL_SET_PIECE_UNLISTED,
                          "%s shows %s in its picture_part but set_pieces_in_view does not list "
                          "%s; list it, or take it out of the picture_part"
                          % (sid, "; ".join(missing), "it" if len(missing) == 1 else "them"))
    try:
        ST.assert_clean(" ".join([text, tod, str(part.get("crowd_state") or ""),
                                  brief["prompt"]]), brand_names, where=sid)
    except ST.StillTextError as exc:
        raise WriterError(ST.STILL_TEXT_INVITATION, str(exc))
    low = text.lower()
    for w in lock.get("banned_words") or []:
        if str(w).lower() in low:
            raise WriterError("STYLE_WORD_BANNED", "%s uses %r" % (sid, w))
    for ph in lock.get("owned_phrases") or []:       # each fact once, in the block that owns it
        if str(ph).lower() in low:
            raise WriterError("STILL_PART_RESTATES_LOCK",
                              "%s repeats %r, which the locked Wardrobe block already says; "
                              "describe what the picture shows of it (how it sits, catches the "
                              "light), never the same words" % (sid, ph))
    if PB._padded(text):
        raise WriterError(PB.PICTURE_PROMPT_PADDED, "%s repeats filler" % sid)
    return brief


def dispatch_writer(run_dir, packet, call, attempt_id, record_lock, world, lock,
                    role="build", instruction=WRITER_INSTRUCTION, feedback=None):
    """One writer: admit the BUILD binding, call, record the attempt, check, receipt."""
    from choice_card.intake_card import ai_models as AM
    from keyframes import still_text as ST
    adm = AM.admit_dispatch(run_dir, role)
    if not adm.get("ok"):
        raise WriterError("STILL_WRITER_NOT_ADMITTED", "%s: %s"
                          % (adm.get("error_code"), adm.get("reason") or adm.get("message")))
    request = build_request(packet, instruction, feedback)
    response = call(request, adm)
    raw = response.get("raw_text") or ""
    with record_lock:                     # model-bindings.json has one writer at a time
        rec = AM.record_attempt(
            run_dir, role, attempt_id, requested_model=adm["binding"]["model_id"],
            resolved_provider_model=response.get("resolved_provider_model"),
            response_model=response.get("response_model"), route=adm["binding"]["route"],
            request_receipt=_sha(request), response_evidence="response_metadata",
            response_provider=response.get("provider"))
    if not rec.get("ok"):
        raise WriterError("STILL_WRITER_UNPROVEN", "%s: %s"
                          % (rec.get("error_code"), rec.get("reason") or rec.get("message")))
    receipt = {"writer_id": packet["writer_id"], "attempt_id": attempt_id, "role": role,
               "prompt_revision": PROMPT_REVISION, "request_sha256": _sha(request),
               "raw_sha256": _sha(raw.encode("utf-8")), "response_id": response.get("response_id"),
               "response_model": response.get("response_model"), "lock_sha256": lock["sha256"]}
    doc = _json_of(raw)
    if role != "build":
        return doc, receipt
    got = {s.get("still_id"): s for s in doc.get("stills") or [] if isinstance(s, dict)}
    parts = {}
    for still in packet["stills"]:
        part = got.get(still["still_id"])
        if not part:
            raise WriterError("STILL_PART_MISSING", "%s returned no %s"
                              % (packet["writer_id"], still["still_id"]))
        brief = validate_part(part, still, world, lock, brand_names(run_dir))
        parts[still["still_id"]] = {
            "still_id": still["still_id"], "clip": still["clip"], "role": still["role"],
            "story_beat_id": (still.get("beat") or {}).get("story_beat_id"),
            "location_id": part["location_id"], "time_of_day": part.get("time_of_day"),
            "crowd_state": part.get("crowd_state") or "empty",
            "set_pieces_in_view": [str(x) for x in part.get("set_pieces_in_view") or []],
            "brief_prompt": ST.fix_light_join(brief["prompt"]), "brief": {k: brief[k] for k in (
                "framing", "angle", "camera_move", "lens_mm", "f_number", "emotion",
                "lighting", "eyeline")},
            "lyric_ids": [str(i) for i in still.get("lyric_ids") or []],
            "picture_part": part["picture_part"].strip(), "sources": part.get("sources") or [],
            "attempt_id": attempt_id}
    _no_repeats_across(parts)
    return parts, receipt


def _no_repeats_across(parts):
    """The START and END parts of one clip repeat no sentence (8 words or more)."""
    import re
    by_clip = {}
    for row in parts.values():
        by_clip.setdefault(row["clip"], []).append(row)
    for clip, rows in by_clip.items():
        seen = {}
        for row in rows:
            for sent in re.split(r"(?<=[.!?])\s+", row["picture_part"]):
                key = " ".join(re.findall(r"[a-z0-9']+", sent.lower()))
                if len(key.split()) < 8:
                    continue
                if key in seen and seen[key] != row["still_id"]:
                    raise WriterError("STILL_PART_REPEATED",
                                      "clip %d: %s repeats a sentence of %s (%r); write each "
                                      "picture fresh" % (clip, row["still_id"], seen[key], sent[:90]))
                seen.setdefault(key, row["still_id"])


def check_lengths(run_dir, packet, parts, world, lock, root=None):
    """Assemble this clip's two real prompts from the parts just written and refuse
    (``STILL_PROMPT_LENGTH``) one that falls outside the Agnes band, naming its length,
    the band and the target. Nothing is ever padded: the writer is asked for more
    facts, or fewer."""
    from agnes_plan import agnes_plan as AP
    from prompt_templates import prompt_builder as PB
    from prompt_templates import prompt_templates as PT
    ctx = packet.get("_ctx")
    if not ctx:
        return
    floor, target, cap, _ = PB.agnes_image_band()
    try:
        AP.still_prompts(ctx["segment"], ctx["blueprint"], lock, world=world, parts=parts,
                         provider=PB.AGNES_IMAGE, brand_names=brand_names(run_dir), root=root,
                         text_entry=_read(run_dir, os.path.join("storyboard", "text-record.json")))
    except PT.PromptTemplateError as exc:
        if exc.code not in ("PICTURE_PROMPT_BELOW_FLOOR", "PICTURE_PROMPT_ABOVE_CAP"):
            raise
        raise WriterError("STILL_PROMPT_LENGTH",
                          "the assembled prompt is outside the Agnes band %d-%d characters (%s); "
                          "aim at about %d characters in total: add only new facts about this "
                          "moment (never repeat, never pad), or cut what repeats"
                          % (floor, cap, exc, target)) from None
    except AP.PlanError as exc:
        if exc.code not in ("STILL_SET_PIECE_UNLISTED", "STILL_SET_PIECE_MISSING"):
            raise
        raise WriterError(exc.code, str(exc)) from None


def dispatch_with_redo(run_dir, packet, call, attempt_id, record_lock, world, lock,
                       feedback=None):
    """One writer; a part the code checks refuse for text, place or set pieces is
    written again (up to REDO_LIMIT tries), the refusal handed back to the model.
    ``feedback`` is what the CHECK binding said about an earlier answer, if any."""
    for n in range(REDO_LIMIT):
        aid = attempt_id if n == 0 else "%s-redo%d" % (attempt_id, n + 1)
        try:
            parts, receipt = dispatch_writer(run_dir, packet, call, aid, record_lock, world,
                                             lock, feedback=feedback)
            check_lengths(run_dir, packet, parts, world, lock)
            return parts, receipt
        except WriterError as exc:
            if exc.code not in REDO_CODES or n + 1 >= REDO_LIMIT:
                raise
            feedback = str(exc)


def failed_clips(run_dir):
    """``{clip: feedback text}`` for every clip the last CHECK failed on this run's
    current parts (what the writers of those clips are told to fix)."""
    doc = _read(run_dir, CHECK_RELPATH)
    parts = _read(run_dir, PARTS_RELPATH)
    if not isinstance(doc, dict) or not isinstance(parts, dict):
        return {}
    out = {}
    for clip, row in (doc.get("clips") or {}).items():
        if isinstance(row, dict) and row.get("pass") is not True \
                and row.get("parts_sha256") == parts_sha(parts, int(clip)):
            said = "; ".join("%s: %s" % (p.get("still_id"), p.get("problem"))
                             if isinstance(p, dict) else str(p) for p in row.get("problems") or [])
            out[int(clip)] = "the second model's check failed this clip: " + (said or "no detail")
    return out


def write(run_dir, delivered_s, call, attempt_prefix, root=None, redo_failed=False,
          only_clips=None):
    """Fan out every writer at once, join, write storyboard/still-parts.json.

    ``redo_failed`` rewrites only the clips the last CHECK failed (handing each writer
    the check's problems) and keeps the other clips' parts as they are. ``only_clips``
    (a list of clip numbers) rewrites just those clips and keeps the parts already
    written against the same lock. A clip whose writer is refused after its redos does
    not throw the others away: the clips that passed are saved and the refusal is raised
    afterwards as ``STILL_WRITER_PARTIAL`` naming the clips still to write."""
    run_dir = os.path.abspath(str(run_dir))
    pks, lock, world = packets(run_dir, delivered_s, root=root)
    keep = {}
    notes = {}
    if redo_failed:
        notes = failed_clips(run_dir)
        old = _read(run_dir, PARTS_RELPATH) or {}
        if not notes or old.get("lock_sha256") != lock["sha256"]:
            raise WriterError("STILL_REDO_NOTHING", "no failed clip on the current parts and lock")
        keep = old
        pks = [p for p in pks if int(p["writer_id"].split("-")[1]) in notes]
    elif only_clips:
        old = _read(run_dir, PARTS_RELPATH) or {}
        keep = old if old.get("lock_sha256") == lock["sha256"] else {}
        pks = [p for p in pks if int(p["writer_id"].split("-")[1]) in set(only_clips)]
    rlock = threading.Lock()
    with ThreadPoolExecutor(max_workers=len(pks)) as pool:     # F-SPD-4: all at once
        futs = [pool.submit(dispatch_with_redo, run_dir, p, call,
                            "%s-%s" % (attempt_prefix, p["writer_id"]), rlock, world, lock,
                            notes.get(int(p["writer_id"].split("-")[1])))
                for p in pks]
        results, failed = [], {}
        for p, f in zip(pks, futs):
            try:
                results.append(f.result())
            except WriterError as exc:
                failed[int(p["writer_id"].split("-")[1])] = exc
    if failed and not results:          # nothing to save: the refusal itself, by its own code
        raise failed[min(failed)]
    parts = dict(keep.get("parts") or {})
    redone = ({int(p["writer_id"].split("-")[1]) for p in pks}
              if (redo_failed or only_clips) else set())
    receipts = [r for r in keep.get("receipts") or []
                if int(str(r.get("writer_id")).split("-")[1]) not in redone]
    for got, receipt in results:
        parts.update(got)
        receipts.append(receipt)
    receipts.sort(key=lambda r: int(str(r.get("writer_id")).split("-")[1]))
    doc = {"schema": PARTS_SCHEMA, "lock_sha256": lock["sha256"], "lock_sources": lock["sources"],
           "world": lock["world"], "writers": len(receipts), "prompts": len(parts),
           "parts": parts, "receipts": receipts}
    path = os.path.join(run_dir, PARTS_RELPATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
    if failed:
        raise WriterError("STILL_WRITER_PARTIAL", "clips %s were refused after %d tries (%s); the "
                          "other clips are saved in %s, write the missing ones again with "
                          "--clips" % (sorted(failed), REDO_LIMIT, "; ".join(
                              str(e) for _, e in sorted(failed.items()))[:400], PARTS_RELPATH))
    return path, doc


def parts_sha(doc, clip):
    """The sha of one clip's two written parts (what the check read)."""
    rows = {sid: row for sid, row in (doc.get("parts") or {}).items()
            if sid.startswith("seg-%d-" % clip)}
    return _sha(rows)


def clip_results(verdict, parts_doc, clips):
    """``{"1": {pass, problems, parts_sha256}}`` from the check verdict: a clip passes
    only when the verdict lists no problem against it (or against no still at all)
    and the verdict is a pass or names problems elsewhere."""
    problems = [p for p in (verdict.get("problems") or []) if p]
    overall = verdict.get("pass") is True
    out = {}
    for n in clips:
        mine = [p for p in problems if isinstance(p, dict)
                and str(p.get("still_id") or "").startswith("seg-%d-" % n)]
        stray = [p for p in problems if not (isinstance(p, dict) and str(
            p.get("still_id") or "").startswith("seg-"))]
        ok = not mine and not stray and (overall or bool(problems))
        out[str(n)] = {"pass": ok, "problems": mine + stray,
                       "parts_sha256": parts_sha(parts_doc, n)}
    return out


def clip_check_problem(idx, parts_doc, lock, check_doc):
    """Why clip ``idx`` is not cleared by the CHECK binding, or None when it is."""
    if not isinstance(check_doc, dict):
        return "no GLM check on this run (%s is missing)" % CHECK_RELPATH.replace(os.sep, "/")
    if check_doc.get("lock_sha256") != lock.get("sha256"):
        return "the check read an older lock; check again"
    row = (check_doc.get("clips") or {}).get(str(idx))
    if not isinstance(row, dict):
        return "the check did not cover clip %d" % idx
    if row.get("parts_sha256") != parts_sha(parts_doc, idx):
        return "the writers' parts for clip %d changed after the check; check again" % idx
    if row.get("pass") is not True:
        return "the check failed clip %d: %s" % (idx, json.dumps(row.get("problems"), ensure_ascii=False)[:600])
    return None


def check(run_dir, call, attempt_id, delivered_s, root=None):
    """The CHECK binding reads every part against the same records, and its verdict
    is kept per clip in ``storyboard/still-check.json`` (``write_still_files``
    refuses a clip whose check failed or is missing: STILL_CHECK_NOT_PASSED)."""
    from keyframes import picture_prompt as PP
    run_dir = os.path.abspath(str(run_dir))
    doc = _read(run_dir, PARTS_RELPATH)
    if not isinstance(doc, dict):
        raise WriterError("STILL_PARTS_MISSING", "%s is not on this run" % PARTS_RELPATH)
    pks, lock, world = packets(run_dir, delivered_s, root=root)

    def _written(s):
        w = doc["parts"].get(s["still_id"])
        if isinstance(w, dict):
            place = PP.place_for(world, w.get("location_id"))
            if place is not None:     # the exact place block the prompt will carry
                w = dict(w, rendered_place_block=PP.place_block(
                    place, w.get("crowd_state"), w.get("time_of_day"),
                    in_view=w.get("set_pieces_in_view")))
        return w

    packet = {"writer_id": "check", "common": pks[0]["common"],
              "stills": [dict(s, written=_written(s)) for p in pks for s in p["stills"]]}
    verdict, receipt = dispatch_writer(run_dir, packet, call, attempt_id, threading.Lock(),
                                       world, lock, role="check", instruction=CHECK_INSTRUCTION)
    clips = [s["clip"] for p in pks for s in p["stills"][:1]]
    out = {"schema": CHECK_SCHEMA, "lock_sha256": lock["sha256"], "attempt_id": attempt_id,
           "pass": verdict.get("pass") is True, "problems": verdict.get("problems") or [],
           "clips": clip_results(verdict, doc, clips), "receipt": receipt}
    path = os.path.join(run_dir, CHECK_RELPATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)
    return verdict, receipt


def _shared_utils():
    for anc in Path(__file__).resolve().parents:
        if (anc / "shared-utils" / "llm_score.py").is_file():
            return anc / "shared-utils"
    raise WriterError("SHARED_UTILS_MISSING", "shared-utils/llm_score.py is not installed")


def openrouter_call(request, admission):
    """Production seam for an ``openrouter`` route: the bound model, the key from
    the box's secret stores (shared-utils llm_score, never printed)."""
    su = str(_shared_utils())
    if su not in sys.path:
        sys.path.insert(0, su)
    import llm_score as LS
    if admission["binding"]["route"] != "openrouter":
        raise WriterError("ROUTE_UNSUPPORTED", "bound route %r is not openrouter"
                          % admission["binding"]["route"])
    keys = LS.openrouter_api_keys()
    if not keys:
        raise WriterError("OPENROUTER_KEY_MISSING", "OPENROUTER_API_KEY did not resolve")
    body = {"model": admission["binding"]["dispatch"]["openrouter-direct"],
            "messages": request["messages"]}
    if request.get("response_format"):
        body["response_format"] = request["response_format"]
    payload = LS._post_chat(LS.OPENROUTER_CHAT_URL,
                            {"Authorization": "Bearer " + keys[0],
                             "Content-Type": "application/json"}, body, timeout=600)
    model = payload.get("model")
    return {"raw_text": LS._extract_message(payload), "response_model": model,
            "resolved_provider_model": model, "response_id": payload.get("id"),
            "provider": payload.get("provider")}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="still_writer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write")
    c = sub.add_parser("check")
    for p in (w, c):
        p.add_argument("--run-dir", required=True)
        p.add_argument("--delivered-s", type=float, required=True)
    w.add_argument("--attempt-prefix", required=True)
    w.add_argument("--redo-failed", action="store_true",
                   help="rewrite only the clips the last check failed")
    w.add_argument("--clips", type=int, nargs="+", default=None,
                   help="rewrite only these clips and keep the other saved parts")
    c.add_argument("--attempt-id", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "write":
            path, doc = write(a.run_dir, a.delivered_s, openrouter_call, a.attempt_prefix,
                              redo_failed=a.redo_failed, only_clips=a.clips)
            out = {"outcome": "ok", "path": path, "writers": doc["writers"],
                   "prompts": doc["prompts"]}
        else:
            verdict, receipt = check(a.run_dir, openrouter_call, a.attempt_id, a.delivered_s)
            out = {"outcome": "ok" if verdict.get("pass") else "rejected",
                   "verdict": verdict, "receipt": receipt}
    except Exception as exc:                                     # noqa: BLE001
        out = {"outcome": "rejected", "reason_code": getattr(exc, "code", None)
               or type(exc).__name__, "detail": str(exc)}
    json.dump(out, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if out["outcome"] == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
