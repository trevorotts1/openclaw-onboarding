#!/usr/bin/env python3
"""agnes_plan: fixed 10-second Agnes segments and the prompts for them.

SPEC A5 (decided): the Agnes path does not ask for one clip per shot. It cuts
the delivered timeline D into ``ceil(D / 10)`` fixed windows of ``seconds
"10"``, the last one trimmed to D, behind a hard 5-minute cap. SPEC A7 gives
the lip-sync close-up prompt. Trial A measured the prompt structure that works
(RESEARCH.md test A): character bible, style bible, framing, setting, a
second-by-second nine-channel direction, physics, continuity, the text ban,
palette, expression library, self-check.

Pure functions, stdlib only: no file, no network, no key, no spend. The
5,000-20,000 character band belongs to the door (``agnes_dispatch``), which is
why ``video_prompt`` hands back the count instead of judging it.

Run: python3 -m pytest -q scripts/core/agnes_plan
"""
from __future__ import annotations

import json
import math
import os
import sys

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)
import budget_contingency as BC         # the one planning-allowance policy

def _run_card(run_dir, receipt):
    """The card record with the four picks filled in from the run folder."""
    try:
        from style_defaults import card_gate as CG
        return CG.fill_from_run(receipt, run_dir)
    except Exception:  # noqa: BLE001 - keep the plain receipt; the gate stays shut
        return receipt


TOOL_NAME = "agnes_plan"
TOOL_VERSION = "0.1.0"

#: One Agnes clip is exactly ``seconds "10"`` (SPEC A5.1; the door refuses any
#: other value locally).
SEGMENT_S = 10

#: Trevor 2026-12-01 (binding): every image-to-video clip uses TWO approved
#: pictures, a START picture (``first_frame``) and an END picture
#: (``last_frame``). 10 clips = 20 pictures; a 90 s ad = 9 clips = 18 pictures.
FRAMES_PER_CLIP = 2

#: The end picture is the moment this far before the window closes.
END_STEP_S = 0.5

#: The Agnes 5-minute cap (SPEC A5.1, Trevor 2026-10-13): 5 min = 300 s of
#: clips + the planning allowance = 450 s, which still fits the 500-second
#: day with room for a redo. The same number anchors the quota ledger
#: (agnes_quota); this module stays pure and does not import it.
AGNES_MAX_DELIVERED_S = 298

#: SPEC A5.3, restated under v3.0 section 8: need = clips x 10 x (1 + RATE).
ALLOWANCE = float(BC.multiplier())

#: SPEC A6: every still and every video prompt carries this block.
NO_TEXT_BLOCK = ("No words, letters, numbers, logos or signage anywhere in "
                 "the image.")

#: The nine channels of the trial A second-by-second direction (RESEARCH, test
#: A: body, head, face, arms, legs, hair/clothing, props, camera, light).
CHANNELS = ("body", "head", "face", "arms", "legs", "hair/clothing", "props",
            "camera", "light")


class PlanError(ValueError):
    """An input the planner cannot use. Fail loud, carry a code and a reason."""

    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code


def _bad(why):
    return PlanError("AGNES_PLAN_INPUT", why)


def _length(delivered_s):
    """The delivered length in seconds, behind the 5-minute Agnes cap."""
    if isinstance(delivered_s, bool) or not isinstance(delivered_s, (int, float)):
        raise _bad("delivered length must be seconds, got %r" % (delivered_s,))
    if delivered_s <= 0:
        raise _bad("delivered length must be over 0 s, got %r" % (delivered_s,))
    if delivered_s > AGNES_MAX_DELIVERED_S:
        raise PlanError("AGNES_LENGTH_CAP",
                        "Agnes is capped at 5 minutes: %s s delivered is over "
                        "%s s (SPEC A5.1, Trevor 2026-10-13); 7- and 10-minute "
                        "episodes are KIE-only"
                        % (delivered_s, AGNES_MAX_DELIVERED_S))
    return float(delivered_s)


def segments(delivered_s):
    """The fixed windows: ``ceil(D/10)`` of them, last one trimmed to D.

    Returns ``[{"index": 1, "start_s": 0.0, "end_s": 10.0}, ...]``; ``index``
    is 1-based so a caller can say "segment 3". Raises
    ``PlanError("AGNES_LENGTH_CAP")`` past the 5-minute cap.
    """
    d = _length(delivered_s)
    n = int(math.ceil(d / SEGMENT_S))
    return [{"index": i,
             "start_s": float((i - 1) * SEGMENT_S),
             "end_s": min(float(i * SEGMENT_S), d)}
            for i in range(1, n + 1)]


def lipsync_cutaways(segments, lipsync_windows):
    """Map each KIE close-up window onto the Agnes segment it covers.

    A window is ``{"start_s": 23.0, "end_s": 27.5}`` or
    ``{"start_s": 23.0, "duration_s": 4.5}``. The Agnes clip still covers its
    full 10 s and the cutaway is laid over it inside its own window, so a
    cutaway never needs a second Agnes clip (SPEC A5.1). Returns
    ``[{"start_s", "end_s", "segment_index"}]`` in the order given.
    """
    if not segments:
        raise _bad("no segments to map a lip-sync window onto")
    out = []
    for w in lipsync_windows:
        if not isinstance(w, dict) or "start_s" not in w:
            raise _bad("a lip-sync window needs start_s, got %r" % (w,))
        try:
            start = float(w["start_s"])
            end = float(w["end_s"]) if "end_s" in w else start + float(w["duration_s"])
        except (KeyError, TypeError, ValueError):
            raise _bad("a lip-sync window needs end_s or duration_s, got %r"
                       % (w,)) from None
        if math.isnan(start) or math.isnan(end) or end < start:
            raise _bad("a lip-sync window runs backwards or is not a number: %r"
                       % (w,))
        last = segments[-1]
        if start < segments[0]["start_s"] or start > last["end_s"]:
            raise _bad("lip-sync window starts at %s s, outside the %s-%s s "
                       "delivered timeline" % (start, segments[0]["start_s"],
                                               last["end_s"]))
        hit = last
        for s in segments:
            if start < s["end_s"]:
                hit = s
                break
        out.append({"start_s": start, "end_s": end,
                    "segment_index": hit["index"]})
    return out


def need(segments, shapes, frames_per_clip=FRAMES_PER_CLIP):
    """What one run costs the Agnes day: ``{"video_seconds", "images",
    "allowance_seconds"}`` (SPEC A5.2/A5.3: clips x 10 x shapes, plus the
    planning allowance from ``budget_contingency``).

    ``images`` counts a start AND an end picture per clip per shape
    (``frames_per_clip``, default 2): 9 clips = 18 pictures, 10 clips = 20.

    ``segments`` is the list from ``segments()`` (a bare clip count is
    accepted too); ``shapes`` is the list of looks the run makes, one clip and
    two stills (start and end) per shape per segment.
    """
    if isinstance(segments, bool) or not isinstance(segments, (int, float, list, tuple)):
        raise _bad("need() takes the windows from segments() or a clip count, "
                   "got %r" % (type(segments).__name__,))
    clips = int(segments) if isinstance(segments, (int, float)) else len(segments)
    if clips < 0:
        raise _bad("a run cannot have a negative clip count")
    try:
        per_shape = len(shapes)
    except TypeError:
        raise _bad("shapes must be the list of looks, got %r"
                   % (type(shapes).__name__,)) from None
    video_seconds = clips * SEGMENT_S * per_shape
    return {"video_seconds": video_seconds,
            "images": clips * per_shape * int(frames_per_clip),
            "allowance_seconds": round(video_seconds * ALLOWANCE)}


def _beats(blueprint):
    """The blueprint's story beats, ordered (SPEC C1)."""
    beats = blueprint.get("story_beats") if isinstance(blueprint, dict) else None
    if not isinstance(beats, list) or not beats:
        raise _bad("blueprint needs a non-empty story_beats[] (SPEC C1: "
                   "creative/blueprint.json)")
    return sorted(beats, key=lambda b: b.get("start_s") or 0.0)


def _beat_at(beats, t):
    """The beat covering absolute second t; a gap falls to the nearest started beat."""
    for b in beats:
        if (b.get("start_s") or 0.0) <= t < (b.get("end_s") or 0.0):
            return b
    before = [b for b in beats if (b.get("start_s") or 0.0) <= t]
    return before[-1] if before else beats[0]


def _second_row(segment, k, beat):
    """One second of the trial A nine-channel direction."""
    a = segment["start_s"] + k
    b = min(a + 1.0, segment["end_s"])
    body = (beat.get("change") or beat.get("development") or "").strip()
    if not body:
        body = "carry the beat this second belongs to"
    emotion = (beat.get("intended_emotion") or "").strip() or "neutral"
    return (
        "second %d (%.1f-%.1fs) [%s] | body: %s | head: chin level, eyes "
        "leading the body | face: %s | arms: follow the body, hands empty "
        "unless the beat names a prop | legs: planted, weight moving only "
        "where the body moves | hair/clothing: unchanged from the approved "
        "still | props: only the props this beat names | camera: one locked "
        "portrait 9:16 shot, no cut inside the second | light: the setting's "
        "own light, constant across the second"
        % (k + 1, a, b, beat.get("story_beat_id") or "unknown", body, emotion)
    )


def _expressions(beats, segment):
    """The emotions this segment's beats ask for (the expression library)."""
    names = []
    for b in beats:
        if ((b.get("end_s") or 0.0) <= segment["start_s"]
                or (b.get("start_s") or 0.0) >= segment["end_s"]):
            continue
        e = (b.get("intended_emotion") or "").strip()
        if e and e not in names:
            names.append(e)
    return "neutral baseline, then " + ", ".join(names) if names else "neutral baseline"


def video_prompt(segment, blueprint, bibles):
    """The Agnes video prompt for one segment, and its character count.

    ``segment`` is a window from ``segments()``; ``blueprint`` is
    ``creative/blueprint.json`` as SPEC C1; ``bibles`` is
    ``{"character": <character bible text>, "style": <style bible text>}`` for
    the approved look. Returns ``(prompt, len(prompt))`` -- the 5,000-20,000
    character band is the door's judgement, not this module's.
    """
    for key in ("character", "style"):
        text = bibles.get(key) if isinstance(bibles, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise _bad("bibles needs a non-empty %r section" % (key,))
    for key in ("index", "start_s", "end_s"):
        if key not in segment:
            raise _bad("segment needs %r; pass a window from segments()" % key,)
    beats = _beats(blueprint)

    span = segment["end_s"] - segment["start_s"]
    seconds = max(1, int(math.ceil(span - 1e-9)))
    rows = [_second_row(segment, k, _beat_at(beats, segment["start_s"] + k))
            for k in range(seconds)]

    sections = [
        ("AGNES VIDEO PROMPT - 10-second segment %d (%.1f-%.1f s), one "
         "continuous shot, seconds \"10\", keyframe mode, first_frame is the "
         "approved START still and last_frame is the approved END still for "
         "this window"
         % (segment["index"], segment["start_s"], segment["end_s"])),
        "CHARACTER BIBLE\n" + bibles["character"].strip(),
        "STYLE BIBLE\n" + bibles["style"].strip(),
        "FRAMING\n"
        "Portrait 9:16, one continuous shot for the whole 10 seconds, the "
        "storyboard card's own framing, head fully inside the frame, the face "
        "visible whenever the beat turns on an expression, nothing important "
        "in the caption safe zones.",
        "SETTING\n"
        "The approved storyboard setting for this window: same room, same "
        "furniture placement, same time of day and same weather as the still; "
        "no new objects and no background change inside the segment.",
        "SECOND-BY-SECOND DIRECTION (9 channels each)\n" + "\n".join(rows),
        "PHYSICS\n"
        "Motion is solid and continuous: gravity, contact and weight are real "
        "- feet push off the floor, hands meet objects, cloth and hair follow "
        "the movement with a natural lag. No floating, no teleporting, no limb "
        "stretch, no passing through furniture, no impossible holds, no speed "
        "ramps and no slow motion.",
        "CONTINUITY\n"
        "The character keeps the same face, build, hair and wardrobe as the "
        "approved stills in every frame; the opening frame matches first_frame "
        "exactly and motion continues out of it, and the closing frame lands "
        "on last_frame exactly; props stay where they were "
        "put; no re-staging, no costume or lighting change, no cut.",
        "TEXT BAN\n" + NO_TEXT_BLOCK,
        "PALETTE\n"
        "Only the colours of the approved style bible and the still: same "
        "hues, same values, no colour drift between seconds, no new colours, "
        "no filter change.",
        "EXPRESSION LIBRARY\n" + _expressions(beats, segment),
        "SELF-CHECK BEFORE FINISHING\n"
        "The face matches the approved reference in every frame; all nine "
        "channels above are obeyed in every second; no words anywhere; no "
        "extra limbs and no warped hands; no wardrobe or background change; "
        "the last frame matches last_frame.",
    ]
    prompt = "\n\n".join(sections)
    return prompt, len(prompt)


def _num(text):
    """The trailing number of an id like ``SB-05`` or ``SC-05`` (5), else None."""
    tail = str(text or "").rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _words(text):
    import re
    return {w for w in re.findall(r"[a-z0-9']+", str(text or "").lower()) if len(w) > 3}


def beat_place(beat, scenes):
    """The place a story beat happens in: the World Bible scene with the same
    number (SB-05 / SC-05), else the scene whose action shares the most words with
    the beat. None when the world holds no scene for it."""
    scenes = [s for s in scenes or [] if isinstance(s, dict) and s.get("location_id")]
    if not scenes:
        return None
    n = _num(beat.get("story_beat_id"))
    for sc in scenes:
        if n is not None and _num(sc.get("scene_id")) == n:
            return sc["location_id"]
    mine = _words(beat.get("development")) | _words(beat.get("change"))
    best = max(scenes, key=lambda sc: len(mine & _words(sc.get("action"))))
    return best["location_id"] if mine & _words(best.get("action")) else None


def place_spans(segment, blueprint, world):
    """``[(location_id, start_s, end_s)]``: where this window's seconds are spent,
    one entry per story beat that overlaps it, in time order."""
    beats = _beats(blueprint)
    scenes = (world or {}).get("scenes") if isinstance(world, dict) else None
    lo, hi = float(segment["start_s"]), float(segment["end_s"])
    out = []
    for b in beats:
        a, z = max(lo, float(b.get("start_s") or 0.0)), min(hi, float(b.get("end_s") or 0.0))
        if z <= a:
            continue
        place = beat_place(b, scenes)
        if place:
            out.append((place, a, z))
    return out


def dominant_place(segment, blueprint, world):
    """``(location_id, start_s, end_s)``: the place covering most of this window's
    seconds, with the first and last second it holds inside the window; the change
    of place happens at a clip boundary, never inside a clip. None without a world."""
    spans = place_spans(segment, blueprint, world)
    if not spans:
        return None
    secs = {}
    for place, a, z in spans:
        secs[place] = secs.get(place, 0.0) + (z - a)
    best = max(secs.values())
    place = next(p for p, _, _ in spans if secs[p] == best)       # a tie goes to the earlier
    mine = [(a, z) for p, a, z in spans if p == place]
    return place, min(a for a, _ in mine), max(z for _, z in mine)


def plan_locations(blueprint, world, parts=None):
    """``{clip_number: location_id}`` for the whole plan: each 10-second window's
    dominant place, unless the clip's still part names its own place (the place the
    picture is really written in wins, as ``still_prompts`` does). A window with no
    place is left out."""
    beats = _beats(blueprint)
    end = max(float(b.get("end_s") or 0.0) for b in beats)
    out = {}
    for seg in segments(min(max(end, 1.0), AGNES_MAX_DELIVERED_S)):
        n = seg["index"]
        own = ((parts or {}).get("seg-%d-start" % n) or {}).get("location_id") \
            or ((parts or {}).get("seg-%d-end" % n) or {}).get("location_id")
        place = dominant_place(seg, blueprint, world) if world else None
        loc = own or (place[0] if place else None)
        if loc:
            out[n] = loc
    return out


def check_location_limits(blueprint, world, constraints, parts=None):
    """Refuse ``LOCATION_OVER_LIMIT`` when the plan uses a place in more clips than the
    client's ``max_clips_per_location`` allows (still parts that name their own place
    override the blueprint's)."""
    from client_constraints import client_constraints as CC
    bad = CC.check_locations(plan_locations(blueprint, world, parts), constraints)
    if bad:
        raise PlanError("LOCATION_OVER_LIMIT", "; ".join(str(b["detail"]) for b in bad))


def lyrics_in_window(segment, lyric_map):
    """``{"lyric_ids", "lyric_text"}``: the approved lines the lyric map places in this
    clip's window (a line belongs to the clip that holds its start)."""
    ids, texts = [], []
    lo, hi = float(segment["start_s"]), float(segment["end_s"])
    for b in (lyric_map or {}).get("story_beats") or []:
        a = b.get("start_s")
        if a is not None and lo <= float(a) < hi:
            ids += [str(i) for i in b.get("lyric_ids") or []]
            texts.append(str(b.get("lyric_text") or ""))
    return {"lyric_ids": ids, "lyric_text": " / ".join(t for t in texts if t)}


def still_plan(segment, blueprint, world=None, lyric_map=None, constraints=None,
               parts=None):
    """The two pictures one clip needs: ``{"start": facts, "end": facts}``.

    The start picture is the story beat at the window's first second; the end
    picture is the beat a small step before the window closes. Each row is
    plain facts (time, beat id, what changes, the intended emotion) that
    ``still_prompts`` feeds through the prompt templates.

    With the World Bible (``world``) both pictures of one clip use ONE place: the
    segment's dominant place, the place covering most of its seconds. Both frames
    are taken inside that place's seconds (the start no earlier than the first, the
    end no later than a step before the last), so the beat each frame shows really
    happens there; the change of place happens at a clip boundary. Each row then
    carries ``location_id``.
    """
    for key in ("index", "start_s", "end_s"):
        if key not in segment:
            raise _bad("segment needs %r; pass a window from segments()" % key)
    beats = _beats(blueprint)
    if constraints and world:
        check_location_limits(blueprint, world, constraints, parts)
    t_start = float(segment["start_s"])
    t_end = max(t_start, float(segment["end_s"]) - END_STEP_S)
    place = dominant_place(segment, blueprint, world) if world else None
    if place:
        t_start = max(t_start, place[1])
        t_end = max(t_start, min(t_end, place[2] - END_STEP_S))
    out = {}
    for role, t in (("start", t_start), ("end", t_end)):
        beat = _beat_at(beats, t)
        moment = None
        if lyric_map:
            # The beat of a picture is the one the approved line sung at this second
            # belongs to; the draft blueprint only names the story stage of that line.
            from lyric_map import lyric_map as LM
            moment = LM.lyric_moment(lyric_map, t)
            if moment and moment.get("start_s") is not None and moment.get("end_s") is not None:
                beat = _beat_at(beats, (float(moment["start_s"]) + float(moment["end_s"])) / 2.0)
        out[role] = {
            "role": role, "segment": segment["index"], "t_s": round(t, 3),
            "story_beat_id": beat.get("story_beat_id") or "unknown",
            "action": (beat.get("change") or beat.get("development")
                       or "carry the beat this moment belongs to").strip(),
            "emotion": (beat.get("intended_emotion") or "").strip() or "neutral",
        }
        if place:
            out[role]["location_id"] = place[0]
        if lyric_map:
            out[role].update(lyrics_in_window(segment, lyric_map))
            out[role]["moment_lyric_ids"] = [str(i) for i in (moment or {}).get("lyric_ids") or []]
    return out


def still_prompts(segment, blueprint, lock, world=None, text_entry=None,
                  root=None, parts=None, provider=None, brand_names=(),
                  lyric_map=None, constraints=None):
    """Both picture prompts for one clip, from the prompt templates.

    Returns ``{"start": {prompt, chars, stamp}, "end": {...}}``. Each shot
    part is built by ``keyframes.picture_prompt.build_picture_prompt`` and
    assembled by ``prompt_templates.prompt_builder.assemble`` with the locked
    role sentence, so both land inside the manifest ``picture_prompt_band``
    with no padding and no hand-written text. A thin spec refuses by name
    (``PICTURE_PROMPT_BELOW_FLOOR``); this never fills it.

    ``parts`` is the joined writer output (``storyboard/still-parts.json``
    ``parts``, keyed ``seg-N-ROLE``): each still's place, camera brief and the
    writer's own ``picture_part`` (F-SPD-4, ``keyframes.still_writer``).
    ``provider`` ``"agnes-image"`` sizes against the Agnes Image house band.
    ``thin_fields`` names only the facts this still really lacks.

    Both pictures of a clip use ONE place (``STILL_PLACE_CHANGES_IN_CLIP``), and a
    shot part that invites on-screen text (a clock reading, quoted speech, the
    product name, "words/caption/sign/logo") is refused ``STILL_TEXT_INVITATION``
    when the run records no text for it.
    """
    from keyframes import picture_prompt as PP
    from keyframes import still_text as ST
    from prompt_templates import prompt_builder as PB
    plan = still_plan(segment, blueprint, world, lyric_map, constraints, parts)
    places = {(parts or {}).get("seg-%d-%s" % (segment["index"], r), {}).get("location_id")
              or plan[r].get("location_id") or segment.get("location_id")
              for r in ("start", "end")}
    if len(places) > 1:
        raise PlanError("STILL_PLACE_CHANGES_IN_CLIP",
                        "clip %d has its start and end pictures in %s; both frames of one "
                        "clip use ONE place, the change of place is at a clip boundary"
                        % (segment["index"], " and ".join(sorted(str(p) for p in places))))
    out = {}
    for role in ("start", "end"):
        f = plan[role]
        sid = "seg-%d-%s" % (f["segment"], role)
        w = (parts or {}).get(sid) or {}
        action = f["action"]
        beat_line = "Clip %d, %s picture, beat %s." % (f["segment"], role, f["story_beat_id"])
        if text_entry or not ST.invitations(action, brand_names):
            beat_line += " What this moment shows: %s." % action.rstrip(".")
        beat_line += " Intended emotion: %s." % f["emotion"].rstrip(".")
        camera = ST.fix_light_join((w.get("brief_prompt") or "").strip().rstrip("."))
        if w and not [x for x in w.get("set_pieces_in_view") or [] if str(x).strip()]:
            raise PlanError(PP.STILL_SET_PIECE_MISSING,
                            "%s: the writer listed no set piece in view; the picture names the "
                            "set pieces the frame shows, never all of the place's" % sid)
        part = " ".join(x for x in (
            beat_line, ("Camera and light: %s." % camera) if camera else "",
            (w.get("picture_part") or "").strip()) if x)
        shot = {"shot_id": sid,
                "picture_part": ST.tidy(part),
                "location_id": (w.get("location_id") or f.get("location_id")
                                or segment.get("location_id")),
                "crowd_state": w.get("crowd_state") or segment.get("crowd_state"),
                "time_of_day": w.get("time_of_day") or segment.get("time_of_day"),
                "set_pieces_in_view": w.get("set_pieces_in_view"),
                "writer_part": (w.get("picture_part") or "").strip()}
        thin = [name for name, have in (
            ("action", w.get("picture_part")), ("framing", camera),
            ("camera", camera), ("light", world is not None and shot["location_id"]))
            if not have]
        try:
            shot_part = PP.build_picture_prompt(shot, text_entry=text_entry,
                                                world=world)
        except PP.PromptError as exc:
            raise PlanError(exc.code, str(exc)) from None
        try:
            built = PB.assemble({"shot_part": shot_part, "frames_per_clip": 2,
                                 "thin_fields": thin},
                                lock, frame_role=role, root=root, provider=provider)
        except PB.PT.PromptTemplateError as exc:
            raise PB.PT.PromptTemplateError(
                exc.code, "still %s: %s" % (sid, str(exc).split(": ", 1)[-1])) from None
        if not text_entry:
            # the WHOLE assembled prompt (lock and role sentence included) is checked;
            # only the Text Rules block, which bans words, may name them
            whole = built["prompt"].replace("Text Rules: " + NO_TEXT_BLOCK, " ")
            try:
                ST.assert_clean(whole, brand_names, where="still %s (whole prompt)" % sid)
            except ST.StillTextError as exc:
                raise PlanError(ST.STILL_TEXT_INVITATION, str(exc)) from None
        built["role"] = role
        out[role] = built
    return out


def closeup_prompt(character):
    """The Agnes Image prompt that makes a lip-sync close-up (SPEC A7).

    Front-facing or at most three-quarter head-and-shoulders, face large in
    frame, soft even light, nothing over the mouth, neutral, lips gently
    closed or slightly parted, no teeth showing, no words. The picture used
    for a lip-sync shot is never smiling (Trevor 2026-10-13, both paths).

    This is the Agnes still prompt: it MAKES the close-up the lip-sync picture
    gate then measures (``lip_sync/lip_gate/image_gate.closeup_prompt`` is the
    same rule set as a check on the picture, plus SPEC A6's no-words block,
    which is why the wording lives here and is not imported).
    """
    if not isinstance(character, str) or not character.strip():
        raise _bad("character description is required")
    parts = [
        character.strip().rstrip("."),
        "head-and-shoulders close-up, front-facing or at most a slight "
        "three-quarter turn, never profile, no steep up or down angle",
        "the face fills a large share of the frame, head centred, eyes to lens",
        "soft even light across the whole face, no shadow across the mouth",
        "nothing over the mouth: no hand, no microphone, no hair across the "
        "face, no hat brim, no scarf",
        "neutral expression, lips gently closed or slightly parted, no teeth "
        "showing, never a smiling picture for a lip-sync shot",
        "sharp focus on the eyes and lips, plain background separated from "
        "the head",
    ]
    return ". ".join(p.rstrip(".") for p in parts) + ". " + NO_TEXT_BLOCK


def _require_check_passed(idx, parts_doc, lock, check_doc):
    """The CHECK binding's verdict for THIS clip must be on the run and be a pass
    (``STILL_CHECK_NOT_PASSED``): missing, stale (the writers or the lock changed
    since it ran), failed, or a problem listed against either picture of the clip."""
    from keyframes import still_writer as SW
    why = SW.clip_check_problem(idx, parts_doc, lock, check_doc)
    if why:
        raise PlanError("STILL_CHECK_NOT_PASSED",
                        "clip %d cannot get picture files: %s; run keyframes/still_writer.py "
                        "check (and have the writers redo what it names) first" % (idx, why))


_IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"), (b"RIFF", "webp"))
_REF_EXTS = (".jpg", ".jpeg", ".png", ".webp")
_REF_DIRS = ("", "character/reference", "character/references", "character")


def _reference_path(base, asset_id):
    """Where an approved reference asset id lives on the run: the id as a path, or a
    file in the character folders whose name or stem is the id."""
    aid = str(asset_id).strip()
    for d in _REF_DIRS:
        for name in [aid] + [aid + e for e in _REF_EXTS]:
            cand = os.path.normpath(os.path.join(base, d, name))
            if cand.startswith(base + os.sep) and os.path.isfile(cand):
                return cand
    return None


def _data_uri(path):
    """The reference picture as ``data:image/...;base64,...``. Refused by name when the
    file is empty or not a picture, so a bad file never goes out as a request body."""
    import base64
    import binascii
    with open(path, "rb") as fh:
        raw = fh.read()
    kind = next((k for m, k in _IMAGE_MAGIC if raw.startswith(m)), None)
    if kind == "webp" and raw[8:12] != b"WEBP":
        kind = None
    if not raw or kind is None:
        raise PlanError("REFERENCE_NOT_AN_IMAGE", "%s is not a png, jpeg or webp picture"
                        % os.path.basename(path))
    enc = base64.b64encode(raw).decode("ascii")
    try:                      # the placeholder check runs on the encoded string itself
        if base64.b64decode(enc, validate=True) != raw or "{{" in enc or "}}" in enc:
            raise ValueError
    except (binascii.Error, ValueError):
        raise PlanError("REFERENCE_NOT_AN_IMAGE", "%s did not encode cleanly"
                        % os.path.basename(path)) from None
    return "data:image/%s;base64,%s" % (kind, enc)


def reference_images(base, bible):
    """Every approved reference asset id of every approved character, as data URIs
    (request ``image[]``). ``[]`` when the bible names none; a named asset that is not
    on the run refuses ``REFERENCE_ASSET_MISSING`` rather than being dropped."""
    out, seen = [], set()
    for c in (bible or {}).get("characters") or []:
        for aid in (c or {}).get("approved_reference_asset_ids") or []:
            if aid in seen:
                continue
            seen.add(aid)
            path = _reference_path(base, aid)
            if path is None:
                raise PlanError("REFERENCE_ASSET_MISSING",
                                "approved reference %r is on no character folder of this run; "
                                "the picture would be made without the face the client approved"
                                % (aid,))
            out.append(_data_uri(path))
    return out


def check_plan_follows_lyrics(base, windows, lyric_map, parts):
    """What is ON DISK must follow the approved lyrics: the run's own
    ``storyboard/shot-seeds.json`` (what the shot stage wrote) and the still parts the
    writers wrote (``lyric_ids`` of every part). Refuses by name; never reads a map it
    just built to hold the map to itself.

    * seeds on disk: ``LYRIC_NOT_APPROVED`` / ``LYRIC_ORDER`` / ``LYRIC_UNCOVERED``
      (a seed made from draft blueprint cues carries text that is not an approved line);
    * each part's ``lyric_ids`` must be the lines the map places in its clip's window
      (``PARTS_NOT_FROM_LYRICS``), in lyric order, covering every line once the parts
      of every clip are there."""
    from lyric_map import lyric_map as LM
    try:
        fid = LM.check_lyric_fidelity(base)
    except LM.LyricMapError as exc:
        raise PlanError(exc.code, str(exc)) from None
    if fid["outcome"] != "ok":
        raise PlanError(fid["reason_code"], "storyboard/shot-seeds.json does not follow the "
                        "approved lyrics: %s" % json.dumps(fid["errors"])[:600])
    seeds, wrong, whole = [], [], True
    for w in windows:
        row = (parts or {}).get("seg-%d-start" % w["index"])
        if not isinstance(row, dict):
            whole = False
            continue
        want = lyrics_in_window(w, lyric_map)["lyric_ids"]
        for role in ("start", "end"):
            r = (parts or {}).get("seg-%d-%s" % (w["index"], role))
            if isinstance(r, dict) and [str(i) for i in r.get("lyric_ids") or []] != want:
                wrong.append("seg-%d-%s has lyric_ids %s, the approved lines in its window are %s"
                             % (w["index"], role, r.get("lyric_ids"), want))
        seeds.append({"shot_id": "seg-%d" % w["index"], "lyric_ids": row.get("lyric_ids") or []})
    if wrong:
        raise PlanError("PARTS_NOT_FROM_LYRICS", "the still parts were not written from the "
                        "approved lyrics; write them again: " + "; ".join(wrong[:6]))
    fid = LM.check_lyric_fidelity(base, seeds)
    errs = [e for e in fid["errors"] if whole or e["code"] != "LYRIC_UNCOVERED"]
    if errs:
        raise PlanError(errs[0]["code"], "the still parts do not follow the approved lyrics: %s"
                        % json.dumps(errs)[:600])


def write_still_files(run_dir, segment_index, total_clips=None, delivered_s=None,
                      root=None):
    """Write one clip's two picture jobs: prompt text and request, per role.

    Reads the run's own ``creative/blueprint.json``, the picture lock built by
    ``keyframes.picture_lock`` (look lock + approved character bible + the
    World Bible at ``world/bible.json``), the writers' joined parts
    (``storyboard/still-parts.json``, ``keyframes.still_writer``) and
    ``storyboard/text-record.json`` when present, builds both prompts through
    ``still_prompts`` against the Agnes Image house band (never hand-written)
    and writes, for each role in ``start`` and ``end``::

        generation/segments/segment-N-ROLE.prompt.txt
        generation/segments/segment-N-ROLE-req.json

    Those are the two files the ``agnes-keyframes`` row reads. A thin spec
    refuses by name and writes nothing. Returns ``{"role": {"prompt", "request",
    "chars"}}``.
    """
    base = os.path.abspath(str(run_dir))

    def _read(rel):
        try:
            with open(os.path.join(base, rel), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    if delivered_s is None:
        if total_clips is None:
            raise _bad("write_still_files needs total_clips or delivered_s")
        delivered_s = int(total_clips) * SEGMENT_S
    windows = segments(delivered_s)
    idx = int(segment_index)
    if idx < 1 or idx > len(windows):
        raise _bad("segment %r is outside 1..%d" % (segment_index, len(windows)))
    from keyframes import picture_lock as LK
    from prompt_templates import prompt_builder as PB
    blueprint = _read("creative/blueprint.json")
    if not isinstance(blueprint, dict):
        raise PlanError("BLUEPRINT_MISSING", "creative/blueprint.json is not on this run")
    try:
        lock, world = LK.build_picture_lock(base, root=root)
    except LK.LockError as exc:
        raise PlanError(exc.code, str(exc)) from None
    parts_doc = _read("storyboard/still-parts.json")
    if not isinstance(parts_doc, dict) or not isinstance(parts_doc.get("parts"), dict):
        raise PlanError("STILL_PARTS_MISSING", "storyboard/still-parts.json is not on this "
                        "run; run keyframes/still_writer.py write first")
    if parts_doc.get("lock_sha256") != lock["sha256"]:
        raise PlanError("STILL_PARTS_STALE", "the writers read lock %s, the run's lock is "
                        "now %s; write the parts again" % (parts_doc.get("lock_sha256"),
                                                          lock["sha256"]))
    attempts = {a.get("attempt_id") for a in
                ((_read("model-bindings.json") or {}).get("attempts") or [])}
    for role in ("start", "end"):
        row = parts_doc["parts"].get("seg-%d-%s" % (idx, role)) or {}
        if row.get("attempt_id") not in attempts:
            raise PlanError("STILL_PART_UNPROVEN", "seg-%d-%s has no recorded build "
                            "attempt in model-bindings.json" % (idx, role))
    _require_check_passed(idx, parts_doc, lock, _read("storyboard/still-check.json"))
    brief = _read("brief.json") or {}
    brands = [brief[k] for k in ("offer", "brand", "product") if isinstance(brief.get(k), str)]
    from client_constraints import client_constraints as CC
    try:
        constraints = CC.load(base)
    except CC.ConstraintError as exc:
        raise PlanError(exc.code, str(exc)) from None
    lyric_map = None
    if os.path.isfile(os.path.join(base, "creative", "lyrics.json")):
        from lyric_map import lyric_map as LM
        lyric_map = LM.load_lyric_map(base)
        if lyric_map is None:
            raise PlanError("LYRIC_MAP_MISSING", "creative/lyric-map.json is not on this run; "
                            "build it with: python3 scripts/core/lyric_map/lyric_map.py build "
                            "--run-dir RUN (add --words-json MEASURED when aligned-words.json "
                            "is empty)")
        check_plan_follows_lyrics(base, windows, lyric_map, parts_doc["parts"])
    if constraints and world:
        check_location_limits(blueprint, world, constraints, parts_doc["parts"])
    built = still_prompts(windows[idx - 1], blueprint, lock, world=world,
                          text_entry=_read("storyboard/text-record.json"),
                          root=root, parts=parts_doc["parts"],
                          provider=PB.AGNES_IMAGE, brand_names=brands,
                          lyric_map=lyric_map, constraints=constraints)
    screens = (constraints or {}).get("screens") or {}
    for role in ("start", "end"):
        if screens.get("%d/%s" % (idx, role)):
            built[role]["prompt"] = built[role]["prompt"].rstrip() + "\n\n" + CC.SCREEN_BLOCK
            built[role]["chars"] = len(built[role]["prompt"])
    problems = []
    for role in ("start", "end"):
        problems += CC.check_prompt(
            built[role]["prompt"], constraints, where="clip %d %s" % (idx, role),
            screen=screens.get("%d/%s" % (idx, role)),
            look_block=(lock.get("blocks") or {}).get("look"),
            banned_words=lock.get("banned_words") or ())
    if problems:
        raise PlanError(CC.REFUSAL, "%d problem(s), nothing written: %s" % (
            len(problems), "; ".join("%s %s %s" % (x["where"], x["problem"], x.get("detail", ""))
                                     for x in problems[:8])))
    images = reference_images(base, _read("character/bible.json"))
    receipt = _run_card(base, _read("control/card-receipt.json") or {})
    seg_dir = os.path.join(base, "generation", "segments")
    os.makedirs(seg_dir, exist_ok=True)
    out = {}
    for role in ("start", "end"):
        row = built[role]
        prompt_path = os.path.join(seg_dir, "segment-%d-%s.prompt.txt" % (idx, role))
        req_path = os.path.join(seg_dir, "segment-%d-%s-req.json" % (idx, role))
        with open(prompt_path, "w", encoding="utf-8") as fh:
            fh.write(row["prompt"])
        screen = screens.get("%d/%s" % (idx, role))
        request = {"segment": idx, "frame_role": role, "chars": row.get("chars"),
                   "prompt_stamp": row.get("stamp"), "card_receipt": receipt,
                   "logical_key": "%s-seg-%d-%s" % ("plate" if screen else "keyframe", idx, role)}
        if screen:
            request["screen"] = screen
        if images:
            request["image"] = list(images)
        with open(req_path, "w", encoding="utf-8") as fh:
            json.dump(request, fh, indent=2, sort_keys=True)
        out[role] = {"prompt": prompt_path, "request": req_path,
                     "chars": row.get("chars")}
    return out


def main(argv=None):
    """``still-files``: write both picture jobs for one segment (no spend)."""
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="agnes_plan")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sf = sub.add_parser("still-files", help="Write the start and end picture "
                        "prompt and request files for one segment.")
    sf.add_argument("--run-dir", required=True)
    sf.add_argument("--segment", type=int, required=True)
    sf.add_argument("--clips", type=int, default=None)
    sf.add_argument("--delivered-s", type=float, default=None)
    a = ap.parse_args(argv)
    try:
        out = write_still_files(a.run_dir, a.segment, total_clips=a.clips,
                                delivered_s=a.delivered_s)
    except PlanError as exc:
        json.dump({"outcome": "rejected", "reason_code": getattr(exc, "code", "AGNES_PLAN"),
                   "detail": str(exc)}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    except Exception as exc:                          # noqa: BLE001
        code = getattr(exc, "code", None) or "AGNES_STILL_FILES_FAILED"
        json.dump({"outcome": "rejected", "reason_code": code, "detail": str(exc)},
                  sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    json.dump({"outcome": "ok", "files": out}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
